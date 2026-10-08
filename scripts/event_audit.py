"""Observe durable event cursors through a soak, then compare against SQL.

Start alongside soak.py on the same isolated deployment. Sequence gaps are valid;
the audit checks committed events rather than assuming contiguous IDs.
"""
import argparse
from collections import Counter
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import subprocess
import time

from deploy import ROOT, compose, read_config, validate
from soak import HTTP, Stats


class Cursor:
    def __init__(self):
        self.after = 0
        self.seen = set()
        self.latest = {}

    def consume(self, batch):
        # Validate the whole response before advancing a resumable cursor.
        previous = self.after
        for event in batch:
            if not isinstance(event['id'], int) or event['id'] <= previous:
                raise ValueError('Event IDs must increase beyond the saved cursor')
            if not isinstance(event['job_id'], str) or not isinstance(event['state'], str):
                raise ValueError('Event job and state must be strings')
            previous = event['id']
        for event in batch:
            self.seen.add(event['id'])
            self.latest[event['job_id']] = event['state']
        self.after = previous


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--env-file', type=Path, required=True)
    parser.add_argument('--project', default='relay-load-smoke')
    parser.add_argument('--release', required=True)
    parser.add_argument('--seconds', type=int, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--sudo', action='store_true')
    args = parser.parse_args()
    if not args.project.endswith('-smoke') or args.seconds < 1:
        parser.error('Use an isolated *-smoke project and positive duration')
    config = read_config(args.env_file)
    validate(config)
    tenant, token = next(iter(json.loads(config['TENANT_TOKENS']).items()))
    # Tenant enters a SQL literal below; restrict this audit helper accordingly.
    if not tenant.replace('_', '').isalnum():
        parser.error('Audit tenant must contain only letters, digits and underscores')
    args.output.mkdir(parents=True, exist_ok=False)
    source = subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True).strip()
    stats, cursor, counts = Stats(), Cursor(), Counter()
    http = HTTP('http://127.0.0.1:' + config['RELAY_PORT'], token, stats)
    started = time.monotonic()
    errors = []
    with (args.output / 'events.ndjson').open('w') as ledger:
        os.chmod(args.output / 'events.ndjson', 0o600)
        while time.monotonic() - started < args.seconds:
            status, batch = http.call('observation', 'events', 'GET', '/v1/events?after=' + str(cursor.after))
            counts['status_' + str(status)] += 1
            if status == 200:
                try:
                    cursor.consume(batch or [])
                    for event in batch or []:
                        ledger.write(json.dumps(event) + '\n')
                    ledger.flush()
                except (ValueError, TypeError, KeyError) as error:
                    errors.append(str(error))
                    break
            # Catch up quickly; avoid continuously hammering an empty stream.
            time.sleep(.02 if status == 200 and batch and len(batch) == 100 else .5)
    command = compose(args.env_file.resolve(), args.project, args.sudo)
    env = dict(os.environ, RELEASE_TAG=args.release)
    for key in config:
        env.pop(key, None)
    env.pop('COMPOSE_PROFILES', None)
    query = f"SELECT id,job_id,state FROM events WHERE tenant_id='{tenant}' AND id<={cursor.after} ORDER BY id"
    raw = subprocess.check_output(command + ['exec', '-T', 'postgres', 'psql', '-U', 'relay', '-d', 'relay', '-At', '-F', '\t', '-c', query], env=env, text=True, timeout=30)
    persisted, latest = set(), {}
    for line in raw.splitlines():
        identifier, job, state = line.split('\t')
        persisted.add(int(identifier))
        latest[job] = state
    missing = persisted - cursor.seen
    unexpected = cursor.seen - persisted
    mismatched = [job for job, state in latest.items() if cursor.latest.get(job) != state]
    report = {'source_commit': source, 'started_utc': datetime.fromtimestamp(time.time() - (time.monotonic() - started), timezone.utc).isoformat(),
              'elapsed_seconds': round(time.monotonic() - started, 3), 'cursor': cursor.after,
              'observed_events': len(cursor.seen), 'persisted_events_through_cursor': len(persisted),
              'missing_events': len(missing), 'unexpected_events': len(unexpected),
              'latest_state_mismatches': len(mismatched), 'validation_errors': errors,
              'requests': dict(counts), 'scope': 'All tenant events through the saved cursor, including earlier pilot jobs; events committed after that cursor are outside the comparison.'}
    (args.output / 'report.json').write_text(json.dumps(report, indent=2) + '\n')
    print(json.dumps(report, indent=2), flush=True)
    raise SystemExit(bool(missing or unexpected or mismatched or errors))


if __name__ == '__main__':
    main()
