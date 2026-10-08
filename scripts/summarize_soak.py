"""Summarize raw soak evidence without turning a local run into an SLO."""
import argparse
from collections import defaultdict
from datetime import datetime
import json
from pathlib import Path
import re


def memory_mib(text):
    match = re.fullmatch(r'([0-9.]+)(B|kB|MB|GB|KiB|MiB|GiB)', text.strip())
    if not match:
        return None
    factors = {'B': 1, 'kB': 1000, 'MB': 1000**2, 'GB': 1000**3,
               'KiB': 1024, 'MiB': 1024**2, 'GiB': 1024**3}
    return float(match[1]) * factors[match[2]] / 1024**2


def summarize(directory):
    report = json.loads((directory / 'report.json').read_text())
    plans = {p['phase']: p for p in report.get('phase_plan', [])}
    start = datetime.fromisoformat(report['started_utc']).timestamp()
    starts, resources, accepted_formats = {}, [], defaultdict(lambda: {'text': 0, 'pdf': 0})
    for line in (directory / 'events.ndjson').read_text().splitlines():
        event = json.loads(line)
        if event['event'] == 'phase_start':
            starts[event['phase']] = datetime.fromisoformat(event['utc']).timestamp()
            plans.setdefault(event['phase'], event)
        elif event['event'] == 'resources':
            resources.append(event)
        elif event['event'] == 'accepted':
            accepted_formats[event['phase']]['pdf' if event['pdf'] else 'text'] += 1
    ends = list(starts.values())[1:] + [start + report['elapsed_seconds']]
    durations = {phase: max(0, end - began) for (phase, began), end in zip(starts.items(), ends)}
    phases, availability = [], defaultdict(lambda: {'successful': 0, 'attempted': 0})
    injected = {fault['phase']: fault['kind'] for fault in report['faults']}
    for name, phase in report['phases'].items():
        counts = phase['counts']
        seconds = durations.get(name)
        plan = plans.get(name, {})
        fault = plan.get('planned_fault') or injected.get(name)
        group = 'fault_phase' if fault else 'other'
        for operation, sample in phase['availability'].items():
            aggregate = availability[group + ':' + operation]
            aggregate['successful'] += sample['successful']
            aggregate['attempted'] += sample['attempted']
        phases.append({'phase': name, 'seconds_including_final_drain': round(seconds, 3) if seconds else None,
                       'worker_count': plan.get('worker_count'), 'planned_fault': fault,
                       'offered': counts.get('offered', 0), 'accepted': counts.get('accepted', 0),
                       'accepted_formats': accepted_formats.get(name, {'text': 0, 'pdf': 0}),
                       'valid_completed': counts.get('valid_completed', 0),
                       'admission_rejected': counts.get('admission_rejected', 0),
                       'generator_dropped': counts.get('generator_dropped', 0),
                       'submission_unconfirmed': counts.get('submission_unconfirmed', 0),
                       'time_to_review_ms': phase['latency_ms'].get('ready'),
                       'readiness': phase['availability'].get('probe_readiness')})
    container_samples = defaultdict(list)
    queue_samples = []
    for sample in resources:
        for container in sample['containers']:
            match = re.search(r'-(decision-worker|invoice-worker|postgres|api)-\d+$', container['Name'])
            service = match[1] if match else container['Name']
            memory = memory_mib(container['MemUsage'].split('/')[0])
            if memory is not None:
                container_samples[service].append((sample['utc'], memory, float(container['CPUPerc'].rstrip('%'))))
        metrics = sample.get('metrics') or ''
        queue = {state: int(number) for state, number in re.findall(r'relay_jobs\{state="([a-z]+)"\} (\d+)', metrics)}
        if queue:
            queue_samples.append(queue)
    containers = {service: {'samples': len(values), 'first_memory_mib': round(values[0][1], 3),
                            'last_memory_mib': round(values[-1][1], 3), 'max_sampled_memory_mib': round(max(v[1] for v in values), 3),
                            'max_sampled_cpu_percent_one_core': max(v[2] for v in values)}
                  for service, values in container_samples.items()}
    for aggregate in availability.values():
        aggregate['ratio'] = aggregate['successful'] / aggregate['attempted'] if aggregate['attempted'] else None
    return {'source_commit': report['source_commit'], 'running_release': report['running_release'],
            'finished': report['finished'], 'elapsed_seconds': report['elapsed_seconds'],
            'provisional': not report['finished'],
            'accepted_jobs': report['accepted_jobs'], 'reconciled_jobs': report['reconciled_jobs'],
            'database_audit': report['database_audit'], 'correctness_errors': report['correctness_errors'],
            'availability_groups': dict(availability), 'phases': phases, 'faults': report['faults'],
            'containers': containers, 'resource_samples': len(resources),
            'empty_container_samples': sum(not r['containers'] for r in resources),
            'max_sampled_unfinished_jobs': max((q.get('queued', 0) + q.get('running', 0) for q in queue_samples), default=None),
            'disk_free_first_gib': round(resources[0]['disk_free_bytes'] / 1024**3, 3) if resources else None,
            'disk_free_last_gib': round(resources[-1]['disk_free_bytes'] / 1024**3, 3) if resources else None,
            'scope': 'Fault grouping covers entire planned fault phases, not just injected outages. Other includes setup, drain, overload and scaling. Resource maxima are sampled observations; worker samples pool replicas. Phase completion counts follow submission phase, not completion timestamps.'}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run', type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(summarize(args.run), indent=2))


if __name__ == '__main__':
    main()
