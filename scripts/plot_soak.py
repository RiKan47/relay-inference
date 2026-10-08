"""Plot periodic resource/queue samples from a soak ledger (optional matplotlib)."""
import argparse
from datetime import datetime
import json
from pathlib import Path
import re

from summarize_soak import memory_mib


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    report = json.loads((args.run / 'report.json').read_text())
    events = [json.loads(line) for line in (args.run / 'events.ndjson').read_text().splitlines()]
    samples = [event for event in events if event['event'] == 'resources']
    start = datetime.fromisoformat(report['started_utc']).timestamp()
    fig, axes = plt.subplots(3, 1, figsize=(11, 8), sharex=True, layout='constrained')
    series, disk, queue = {}, [], []
    for sample in samples:
        minute = (datetime.fromisoformat(sample['utc']).timestamp() - start) / 60
        disk.append((minute, sample['disk_free_bytes'] / 1024**3))
        metrics = sample.get('metrics') or ''
        counts = {state: int(number) for state, number in re.findall(r'relay_jobs\{state="([a-z]+)"\} (\d+)', metrics)}
        queue.append((minute, counts.get('queued') + counts.get('running') if 'queued' in counts and 'running' in counts else float('nan')))
        for container in sample['containers']:
            memory = memory_mib(container['MemUsage'].split('/')[0])
            if memory is not None:
                series.setdefault(container['Name'], []).append((minute, memory))
    for name, values in series.items():
        # Preserve replicas separately so scaling does not look like a memory jump.
        label = re.sub(r'^.*-smoke-', '', name)
        observed = dict(values)
        minutes = [value[0] for value in disk]
        memory = [observed.get(minute, float('nan')) for minute in minutes]
        axes[0].plot(minutes, [value if value > 0 else float('nan') for value in memory], label=label, linewidth=1.2)
    axes[0].set_ylabel('Container memory (MiB)')
    axes[0].set_yscale('log')
    axes[0].legend(loc='upper left', ncol=2, fontsize=8)
    axes[1].plot(*zip(*queue), color='#2563eb', linewidth=1.2)
    axes[1].set_ylabel('Unfinished jobs')
    axes[2].plot(*zip(*disk), color='#15803d', linewidth=1.2)
    axes[2].set_ylabel('Host disk free (GiB)')
    axes[2].set_xlabel('Elapsed minutes')
    for event in events:
        if event['event'] == 'fault_start':
            minute = (datetime.fromisoformat(event['utc']).timestamp() - start) / 60
            for axis in axes:
                axis.axvline(minute, color='#dc2626', alpha=.4, linewidth=.8)
    for axis in axes:
        axis.grid(alpha=.2)
    fig.suptitle('Relay mixed-load soak: periodic observations on one shared host')
    fig.text(.01, -.025, 'Memory uses a logarithmic scale. Red lines mark planned fault starts. Samples can miss peaks; disk includes other workspace activity.', fontsize=8)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(args.output, dpi=160, bbox_inches='tight')
    plt.close(fig)
    print(args.output)


if __name__ == '__main__':
    main()
