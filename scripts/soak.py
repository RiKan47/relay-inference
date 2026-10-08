"""Bounded mixed invoice load, raw availability probes and opt-in local faults.

Only an isolated loopback deployment with a project ending '-smoke' is supported.
Reports distinguish admission rejection, client saturation, server failure and
correctness. A synthetic single-host run does not establish a production SLO.
"""
import argparse
import base64
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import random
import shutil
import signal
import subprocess
import threading
import time
import urllib.error
import urllib.request
import uuid

from deploy import ROOT, compose, read_config, validate


PHASES = [
    ('steady', 600, 1, .1, None),
    ('ramp', 300, 5, .2, None),
    ('burst', 300, 20, .1, None),
    ('overload', 120, 50, .1, None),
    ('worker_pause', 180, 2, .4, 'worker_pause'),
    ('api_restart', 180, 3, .2, 'api_restart'),
    ('database_crash', 180, 2, .2, 'database_crash'),
    ('pdf_heavy', 300, 2, .8, None),
    ('recovery', 300, 1, .1, None),
]


def percentile(values, quantile):
    if not values:
        return None
    values = sorted(values)
    return round(values[max(0, math.ceil(quantile * len(values)) - 1)], 3)


class Stats:
    def __init__(self):
        self.lock = threading.RLock()
        self.counts = Counter()
        self.latencies = defaultdict(list)
        self.errors = []
        self.faults = []
        self.accepted = {}
        self.last_ok = {}
        self.probes = defaultdict(lambda: [0, 0])
        self.probe_windows = defaultdict(lambda: [0.0, 0.0, 0.0])
        self.previous_probe = {}

    def count(self, phase, metric, number=1):
        with self.lock:
            self.counts[(phase, metric)] += number

    def request(self, phase, operation, status, latency):
        with self.lock:
            self.counts[(phase, f'{operation}_status_{status}')] += 1
            self.latencies[(phase, operation)].append(latency)
            if operation.startswith('probe_'):
                now = time.monotonic()
                previous = self.previous_probe.get(operation)
                if previous:
                    old_phase, checked, old_status = previous
                    gap = now - checked
                    window = self.probe_windows[(old_phase, operation)]
                    window[0 if old_status == 200 else 1] += gap
                    window[2] = max(window[2], gap)
                self.previous_probe[operation] = (phase, now, status)
                self.probes[(phase, operation)][0] += 1
                self.probes[(phase, operation)][1] += status == 200
                if status == 200:
                    self.last_ok[operation] = time.monotonic()

    def issue(self, phase, reason, identifier=None):
        with self.lock:
            self.counts[(phase, 'correctness_errors')] += 1
            if len(self.errors) < 30:
                self.errors.append({'phase': phase, 'reason': reason, 'id': identifier})

    def snapshot(self):
        with self.lock:
            phases = sorted({key[0] for key in self.counts})
            result = {}
            for phase in phases:
                result[phase] = {'counts': {key[1]: value for key, value in self.counts.items() if key[0] == phase},
                                 'latency_ms': {key[1]: {'count': len(values), 'p50': percentile(values, .5), 'p95': percentile(values, .95), 'p99': percentile(values, .99), 'max': round(max(values), 3)} for key, values in self.latencies.items() if key[0] == phase},
                                 'availability': {key[1]: {'successful': value[1], 'attempted': value[0], 'ratio': value[1] / value[0]} for key, value in self.probes.items() if key[0] == phase and value[0]},
                                 'sampled_time': {key[1]: {'estimated_up_seconds': round(value[0], 3), 'estimated_down_seconds': round(value[1], 3), 'max_sample_gap_seconds': round(value[2], 3), 'method': 'sample-and-hold between probe completion times; outage edges uncertain by the sample gap'} for key, value in self.probe_windows.items() if key[0] == phase}}
            return {'phases': result, 'correctness_errors': list(self.errors), 'faults': list(self.faults),
                    'accepted_jobs': len(self.accepted), 'reconciled_jobs': sum(value.get('terminal', False) for value in self.accepted.values())}


class HTTP:
    def __init__(self, url, token, stats):
        self.url, self.token, self.stats = url, token, stats

    def call(self, phase, operation, method, path, body=None, key=None, raw=False):
        started = time.monotonic()
        headers = {'Authorization': 'Bearer ' + self.token, 'Content-Type': 'application/json'}
        if key:
            headers['Idempotency-Key'] = key
        request = urllib.request.Request(self.url + path, data=json.dumps(body).encode() if body is not None else None, headers=headers, method=method)
        status, payload = 0, None
        try:
            with urllib.request.urlopen(request, timeout=4) as response:
                status = response.status
                content = response.read()
                payload = content if raw else json.loads(content)
        except urllib.error.HTTPError as error:
            status = error.code
            error.close()
        except OSError:
            status = 0
        except ValueError:
            status = -1
            pass
        self.stats.request(phase, operation, status, (time.monotonic() - started) * 1000)
        return status, payload


class Runner:
    def __init__(self, args):
        self.args, self.stats = args, Stats()
        config = read_config(args.env_file)
        validate(config)
        self.http = HTTP('http://127.0.0.1:' + config['RELAY_PORT'], next(iter(json.loads(config['TENANT_TOKENS']).values())), self.stats)
        self.worker = HTTP(self.http.url, config['WORKER_TOKEN'], self.stats)
        env = dict(os.environ)
        for key in config:
            env.pop(key, None)
        env.pop('COMPOSE_PROFILES', None)
        env['RELEASE_TAG'] = args.release
        self.env = env
        self.command = compose(args.env_file.resolve(), args.project, args.sudo, args.models)
        self.docker = (['sudo', '-n'] if args.sudo else []) + ['docker']
        self.stop = threading.Event()
        self.phase = 'setup'
        self.run_id = uuid.uuid4().hex
        self.slots = threading.BoundedSemaphore(args.concurrency)
        self.output = args.output
        self.output.mkdir(parents=True, exist_ok=False)
        self.events_lock = threading.Lock()
        self.events = open(self.output / 'events.ndjson', 'w', buffering=1)
        os.chmod(self.output / 'events.ndjson', 0o600)
        self.payloads = []
        for filename in ('valid.txt', 'valid.pdf'):
            data = (ROOT / 'examples/invoices' / filename).read_bytes()
            self.payloads.append({'filename': filename, 'media_type': 'application/pdf' if filename.endswith('.pdf') else 'text/plain', 'content_base64': base64.b64encode(data).decode()})
        self.source = subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True).strip()
        self.dirty = bool(subprocess.check_output(['git', 'status', '--porcelain'], cwd=ROOT, text=True).strip())
        self.started = time.monotonic()
        self.started_utc = datetime.now(timezone.utc).isoformat()
        self.end = self.started + args.seconds
        self.early_stop = None
        self.canary = None
        self.audit = None
        self.phase_plan = []
        self.worker_count = 1

    def execute(self, arguments, **kwargs):
        return subprocess.run(self.command + arguments, env=self.env, check=True, capture_output=True, timeout=45, **kwargs).stdout

    def event(self, data):
        data = {'utc': datetime.now(timezone.utc).isoformat(), **data}
        with self.events_lock:
            self.events.write(json.dumps(data) + '\n')

    def stable(self, phase, operation, method, path, body=None, key=None, raw=False):
        # Every attempt is counted. Retries never conceal raw probe availability.
        for attempt in range(3):
            status, data = self.http.call(phase, operation, method, path, body, key, raw)
            if status and status < 500:
                return status, data
            if self.stop.wait(.3 * 2 ** attempt):
                break
        return status, data

    def workflow(self, phase, pdf=False, review=False):
        identifier = None
        started = time.monotonic()
        payload = self.payloads[int(pdf)]
        key = self.run_id + '-' + uuid.uuid4().hex
        try:
            status, doc = self.stable(phase, 'submit', 'POST', '/v1/documents', payload, key)
            if status == 429:
                self.stats.count(phase, 'admission_rejected')
                return
            if status not in (200, 202):
                self.stats.count(phase, 'submission_unconfirmed')
                self.event({'event': 'unconfirmed_submission', 'phase': phase, 'key': key, 'status': status, 'pdf': pdf})
                return
            identifier = doc['id']
            with self.stats.lock:
                if identifier in self.stats.accepted:
                    self.stats.issue(phase, 'distinct keys returned the same ID', identifier)
                self.stats.accepted[identifier] = {'phase': phase, 'key': key, 'pdf': pdf, 'terminal': False}
            self.stats.count(phase, 'accepted')
            self.event({'event': 'accepted', 'phase': phase, 'id': identifier, 'key': key, 'pdf': pdf})
            status, replay = self.stable(phase, 'replay', 'POST', '/v1/documents', payload, key)
            if status == 200 and replay['id'] == identifier:
                self.stats.count(phase, 'replay_correct')
            elif status in (200, 202):
                self.stats.issue(phase, 'idempotency replay mismatch', identifier)
            else:
                self.stats.count(phase, 'replay_unconfirmed')
            deadline = min(time.monotonic() + 140, self.end)
            while time.monotonic() < deadline and not self.stop.is_set():
                status, doc = self.http.call(phase, 'poll', 'GET', '/v1/documents/' + identifier)
                if status == 200 and doc['job_state'] in ('failed', 'cancelled'):
                    self.stats.issue(phase, 'accepted valid fixture failed or cancelled', identifier)
                    return
                if status == 200 and doc['status'] == 'needs_review':
                    if doc['validation_issues'] or doc['extraction']['record']['total_minor'] != 13200:
                        self.stats.issue(phase, 'invalid extracted record', identifier)
                        return
                    with self.stats.lock:
                        self.stats.accepted[identifier]['terminal'] = True
                        self.stats.latencies[(phase, 'ready')].append((time.monotonic() - started) * 1000)
                    self.stats.count(phase, 'valid_completed')
                    if review:
                        body = {'revision': 0, 'decision': 'approved', 'record': doc['extraction']['record'], 'note': 'Synthetic isolated soak'}
                        status, approved = self.stable(phase, 'review', 'POST', '/v1/documents/' + identifier + '/review', body)
                        if status == 409:
                            status, approved = self.stable(phase, 'review_recovery', 'GET', '/v1/documents/' + identifier)
                        if status != 200:
                            self.stats.count(phase, 'review_unconfirmed')
                            return
                        if approved['status'] != 'approved' or approved['revision'] != 1 or approved['approved_record'] != doc['extraction']['record']:
                            self.stats.issue(phase, 'review record/revision mismatch', identifier)
                            return
                        status, exported = self.stable(phase, 'export', 'GET', '/v1/documents/' + identifier + '/export', raw=True)
                        if status == 200 and b'13200' in exported:
                            self.stats.count(phase, 'review_export_correct')
                        elif status == 200:
                            self.stats.issue(phase, 'export missing approved total', identifier)
                        else:
                            self.stats.count(phase, 'export_unconfirmed')
                    return
                self.stop.wait(.5)
            self.stats.count(phase, 'pending_client_timeout')
        except Exception as error:
            self.stats.issue(phase, type(error).__name__, identifier)
        finally:
            self.slots.release()

    def probes(self):
        while not self.stop.is_set() and time.monotonic() < self.end:
            phase = self.phase
            self.http.call(phase, 'probe_liveness', 'GET', '/healthz')
            self.http.call(phase, 'probe_readiness', 'GET', '/readyz')
            if self.canary:
                status, doc = self.http.call(phase, 'probe_canary', 'GET', '/v1/documents/' + self.canary['id'])
                if status == 200 and (doc.get('status') != 'approved' or doc.get('approved_record') != self.canary['approved_record'] or doc.get('source_sha256') != self.canary['source_sha256']):
                    self.stats.issue(phase, 'canary changed after commit', self.canary['id'])
            self.stop.wait(1)

    def resources(self):
        while not self.stop.is_set():
            disk = shutil.disk_usage(ROOT).free
            try:
                identifiers = self.execute(['ps', '-q']).decode().split()
                raw = subprocess.check_output(self.docker + ['stats', '--no-stream', '--format', '{{json .}}', *identifiers], text=True, timeout=10)
                containers = [json.loads(line) for line in raw.splitlines() if line]
            except (OSError, subprocess.SubprocessError):
                containers = []
                self.stats.count(self.phase, 'resource_collection_failed')
            metric_status, metrics = self.worker.call(self.phase, 'metrics', 'GET', '/metrics', raw=True)
            self.event({'event': 'resources', 'phase': self.phase, 'disk_free_bytes': disk, 'load_average': os.getloadavg(), 'containers': containers,
                        'metrics_status': metric_status, 'metrics': metrics.decode() if metric_status == 200 else None})
            if disk < 3 * 1024**3:
                self.early_stop = 'disk guard: less than 3 GiB free'
                self.stop.set()
            self.write_report(False)
            snapshot = self.stats.snapshot()
            print(json.dumps({'phase': self.phase, 'elapsed_seconds': round(time.monotonic() - self.started), 'accepted': snapshot['accepted_jobs'], 'completed': snapshot['reconciled_jobs'], 'correctness_errors': len(snapshot['correctness_errors']), 'disk_free_gib': round(disk / 1024**3, 2)}), flush=True)
            self.stop.wait(30)

    def fault(self, kind):
        phase = self.phase
        began = time.monotonic()
        started_utc = datetime.now(timezone.utc).isoformat()
        self.event({'event': 'fault_start', 'phase': phase, 'kind': kind})
        try:
            if kind == 'worker_pause':
                self.execute(['pause', 'invoice-worker'])
                try:
                    self.stop.wait(min(70, self.args.fault_hold))
                finally:
                    self.execute(['unpause', 'invoice-worker'])
            elif kind == 'api_restart':
                self.execute(['restart', 'api'])
            elif kind == 'database_crash':
                identifier = self.execute(['ps', '-q', 'postgres']).decode().strip()
                subprocess.run(self.docker + ['update', '--restart=no', identifier], check=True, capture_output=True)
                try:
                    self.execute(['kill', '-s', 'SIGKILL', 'postgres'])
                    self.stop.wait(min(15, self.args.fault_hold))
                finally:
                    try:
                        self.execute(['start', 'postgres'])
                    finally:
                        subprocess.run(self.docker + ['update', '--restart=unless-stopped', identifier], check=True, capture_output=True)
            ended = time.monotonic()
            # Require three consecutive fresh readiness probes, separately counted.
            streak = 0
            deadline = min(self.end, ended + 60)
            while time.monotonic() < deadline and not self.stop.is_set():
                status, _ = self.http.call(phase, 'fault_recovery', 'GET', '/readyz')
                streak = streak + 1 if status == 200 else 0
                if streak == 3:
                    break
                self.stop.wait(1)
            recovered = streak == 3
            record = {'phase': phase, 'kind': kind, 'started_utc': started_utc, 'injection_seconds': round(ended - began, 3), 'api_ready_after_restore_seconds': round(time.monotonic() - ended, 3), 'recovered': recovered}
            with self.stats.lock:
                self.stats.faults.append(record)
            self.event({'event': 'fault_end', **record})
            if not recovered and not self.stop.is_set():
                self.stats.issue(phase, 'service failed to recover')
        except Exception as error:
            self.stats.issue(phase, 'fault controller: ' + type(error).__name__)

    def model_probe(self):
        while not self.stop.is_set() and time.monotonic() + 180 < self.end:
            self.stop.wait(60)
            if self.stop.is_set():
                break
            phase = self.phase
            status, job = self.stable(phase, 'decision_submit', 'POST', '/v1/documents/' + self.canary['id'] + '/decisions', {'model': 'laya-typed-v1'}, uuid.uuid4().hex)
            if status in (200, 202):
                identifier = job['id']
                deadline = min(self.end, time.monotonic() + 180)
                while time.monotonic() < deadline and not self.stop.is_set():
                    status, job = self.http.call(phase, 'decision_poll', 'GET', '/v1/jobs/' + identifier)
                    if status == 200 and job['state'] == 'succeeded':
                        self.stats.count(phase, 'decision_completed')
                        with self.stats.lock:
                            self.stats.latencies[(phase, 'decision_inference')].append(job['result']['latency_ms'])
                        break
                    if status == 200 and job['state'] in ('failed', 'cancelled'):
                        self.stats.count(phase, 'decision_failed')
                        break
                    self.stop.wait(1)
                else:
                    self.stats.count(phase, 'decision_client_timeout')
            else:
                self.stats.count(phase, 'decision_submission_unconfirmed')
            self.stop.wait(180)

    def write_report(self, finished):
        snapshot = self.stats.snapshot()
        report = {'source_commit': self.source, 'dirty_worktree': self.dirty, 'running_release': self.args.release,
                  'started_utc': self.started_utc, 'elapsed_seconds': round(time.monotonic() - self.started, 3),
                  'finished': finished, 'early_stop': self.early_stop, 'fault_injection_enabled': self.args.faults,
                  'scope': 'Synthetic mixed text/PDF invoices, single shared 2-CPU ARM64 host; raw sampled availability includes injected faults; not a production SLO or real invoice/model accuracy estimate.',
                  'concurrency_limit': self.args.concurrency, 'requested_seconds': self.args.seconds,
                  'generator_seed': self.args.seed,
                  'database_audit': self.audit, 'phase_plan': self.phase_plan, **snapshot}
        temp = self.output / 'report.tmp'
        temp.write_text(json.dumps(report, indent=2) + '\n')
        temp.replace(self.output / 'report.json')

    def audit_database(self):
        query = f"""SELECT d.job_id,j.state,d.status,d.source_hash,d.revision,
            coalesce(d.extraction->'record'->>'total_minor',''),
            coalesce(d.approved_record->>'total_minor',''),
            (SELECT count(*) FROM document_reviews r WHERE r.job_id=d.job_id),j.attempt
            FROM documents d JOIN jobs j ON j.id=d.job_id
            WHERE j.idempotency_key LIKE 'document:{self.run_id}-%' ORDER BY d.job_id"""
        raw = self.execute(['exec', '-T', 'postgres', 'psql', '-U', 'relay', '-d', 'relay', '-At', '-F', '\t', '-c', query]).decode()
        hashes = [hashlib.sha256(base64.b64decode(p['content_base64'])).hexdigest() for p in self.payloads]
        observed = set()
        retries, maximum_attempt = 0, 0
        for line in raw.splitlines():
            identifier, state, status, source_hash, revision, extracted, approved, reviews, attempt = line.split('\t')
            observed.add(identifier)
            retries += int(attempt) > 1
            maximum_attempt = max(maximum_attempt, int(attempt))
            if state != 'succeeded' or status not in ('needs_review', 'approved') or source_hash not in hashes or extracted != '13200':
                self.stats.issue('audit', 'persisted fixture state/source/record mismatch', identifier)
            accepted = self.stats.accepted.get(identifier)
            expected_hash = hashes[int(accepted['pdf'])] if accepted else hashes[0] if identifier == self.canary['id'] else None
            if expected_hash and source_hash != expected_hash:
                self.stats.issue('audit', 'persisted source differs from the submitted fixture', identifier)
            if status == 'approved' and (revision != '1' or approved != '13200' or reviews != '1'):
                self.stats.issue('audit', 'persisted approval or audit mismatch', identifier)
        expected = set(self.stats.accepted) | {self.canary['id']}
        for identifier in expected - observed:
            self.stats.issue('audit', 'confirmed accepted invoice missing from database', identifier)
        self.audit = {'persisted_invoices': len(observed), 'confirmed_invoices_including_canary': len(expected),
                      'additional_unconfirmed_persisted': len(observed - expected), 'confirmed_missing': len(expected - observed),
                      'invoices_with_retries': retries, 'maximum_attempt': maximum_attempt,
                      'manifest_sha256': hashlib.sha256(raw.encode()).hexdigest()}

    def run(self):
        from client import Client
        from invoice_demo import wait_document
        for service in ('api', 'invoice-worker'):
            identifiers = self.execute(['ps', '-q', service]).decode().split()
            if not identifiers:
                raise RuntimeError('Required service is not running')
            for identifier in identifiers:
                image = subprocess.check_output(self.docker + ['inspect', '--format', '{{.Config.Image}}', identifier], text=True).strip()
                if not image.endswith(':' + self.args.release):
                    raise RuntimeError('Running service does not match the reported release')
            if service == 'invoice-worker':
                self.worker_count = len(identifiers)
        client = Client(self.http.url, self.http.token)
        status, doc = client.call('POST', '/v1/documents', self.payloads[0], self.run_id + '-canary')
        assert status == 202, 'Cannot initialize soak canary'
        doc = wait_document(client, doc['id'])
        status, self.canary = client.call('POST', '/v1/documents/' + doc['id'] + '/review', {'revision': 0, 'decision': 'approved', 'record': doc['extraction']['record'], 'note': 'Persistent synthetic soak canary'})
        assert status == 200
        threads = [threading.Thread(target=self.probes), threading.Thread(target=self.resources)]
        if self.args.models:
            threads.append(threading.Thread(target=self.model_probe))
        for thread in threads:
            thread.start()
        faults = []
        cycle = 0
        try:
            with ThreadPoolExecutor(max_workers=self.args.concurrency) as pool:
                while not self.stop.is_set() and time.monotonic() < self.end - self.args.drain_seconds:
                    cycle += 1
                    if self.args.scaling:
                        self.worker_count = 1 if cycle % 2 else 2
                        self.execute(['up', '-d', '--no-deps', '--no-build', '--scale', 'invoice-worker=' + str(self.worker_count), 'invoice-worker'])
                    for name, duration, rate, pdf, injection in PHASES:
                        if self.stop.is_set() or time.monotonic() >= self.end - self.args.drain_seconds:
                            break
                        self.phase = f'{cycle}_{name}'
                        plan = {'phase': self.phase, 'rate': rate, 'pdf_fraction': pdf, 'worker_count': self.worker_count,
                                'planned_fault': injection if self.args.faults else None}
                        self.phase_plan.append(plan)
                        self.event({'event': 'phase_start', **plan})
                        begin = time.monotonic()
                        phase_end = min(begin + duration * self.args.phase_scale, self.end - self.args.drain_seconds)
                        next_request, injected = begin, False
                        while not self.stop.is_set() and time.monotonic() < phase_end:
                            now = time.monotonic()
                            if self.args.faults and injection and not injected and now - begin >= min(15, max(1, (phase_end - begin) / 4)):
                                thread = threading.Thread(target=self.fault, args=(injection,))
                                thread.start()
                                faults.append(thread)
                                injected = True
                            if now >= next_request:
                                self.stats.count(self.phase, 'offered')
                                if self.slots.acquire(blocking=False):
                                    pool.submit(self.workflow, self.phase, random.random() < pdf, random.random() < .1)
                                else:
                                    self.stats.count(self.phase, 'generator_dropped')
                                actual_rate = .5 if name == 'burst' and (now - begin) % 60 >= 20 else rate
                                next_request += 1 / actual_rate
                                if next_request < now - 1:
                                    self.stats.count(self.phase, 'generator_schedule_lag')
                                    next_request = now
                            self.stop.wait(min(.05, max(0, next_request - time.monotonic())))
                        for thread in faults:
                            thread.join(timeout=90)
                        faults.clear()
                self.phase = 'drain'
            # Reconcile every confirmed accepted job, not merely the latest 100.
            pending = [(identifier, value) for identifier, value in self.stats.accepted.items() if not value['terminal']]
            for identifier, value in pending:
                status, doc = self.stable('drain', 'reconcile', 'GET', '/v1/documents/' + identifier)
                if status == 200 and doc['job_state'] == 'succeeded' and doc.get('extraction') and doc['extraction']['record']['total_minor'] == 13200:
                    value['terminal'] = True
                    self.stats.count('drain', 'reconciled_late')
                else:
                    self.stats.issue('drain', 'accepted job unresolved at end', identifier)
            self.audit_database()
        finally:
            self.stop.set()
            for thread in faults + threads:
                thread.join(timeout=90)
            self.write_report(True)
            self.events.close()
        report = self.stats.snapshot()
        print(json.dumps({'finished': True, 'elapsed_seconds': round(time.monotonic() - self.started), 'accepted': report['accepted_jobs'], 'reconciled': report['reconciled_jobs'], 'errors': report['correctness_errors'], 'faults': report['faults']}, indent=2), flush=True)
        return 1 if report['correctness_errors'] or self.early_stop else 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--env-file', type=Path, required=True)
    parser.add_argument('--project', default='relay-load-smoke')
    parser.add_argument('--release', required=True)
    parser.add_argument('--seconds', type=int, default=10800)
    parser.add_argument('--concurrency', type=int, default=64)
    parser.add_argument('--seed', type=int, help='Optional seed for fixture/review selection; timing and overload still affect the run')
    parser.add_argument('--drain-seconds', type=int, default=150)
    parser.add_argument('--phase-scale', type=float, default=1)
    parser.add_argument('--fault-hold', type=float, default=70)
    parser.add_argument('--faults', action='store_true')
    parser.add_argument('--models', action='store_true')
    parser.add_argument('--scaling', action='store_true', help='Alternate one and two invoice workers between cycles')
    parser.add_argument('--sudo', action='store_true')
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    if not args.project.endswith('-smoke') or args.seconds <= args.drain_seconds or not 1 <= args.concurrency <= 128 or args.phase_scale <= 0 or args.fault_hold < 0:
        parser.error('Use an isolated *-smoke project, bounded concurrency and positive run/phase durations')
    if args.seed is not None:
        random.seed(args.seed)
    runner = Runner(args)
    for signum in (signal.SIGTERM, signal.SIGINT):
        signal.signal(signum, lambda *_: runner.stop.set())
    raise SystemExit(runner.run())


if __name__ == '__main__':
    main()
