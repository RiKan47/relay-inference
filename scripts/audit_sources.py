"""Compare a soak's submitted fixture ledger with persisted source bytes."""
import argparse
import base64
from collections import defaultdict
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess

from deploy import ROOT, compose, read_config, validate
from soak import percentile


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--env-file', type=Path, required=True)
    parser.add_argument('--project', default='relay-load-smoke')
    parser.add_argument('--release', required=True)
    parser.add_argument('--run', type=Path, required=True)
    parser.add_argument('--sudo', action='store_true')
    args = parser.parse_args()
    if not args.project.endswith('-smoke'):
        parser.error('Use an isolated *-smoke project')
    config = read_config(args.env_file)
    validate(config)
    report = json.loads((args.run / 'report.json').read_text())
    if not report['finished']:
        parser.error('Wait for the soak to finish before auditing')
    ledger = {}
    for line in (args.run / 'events.ndjson').read_text().splitlines():
        event = json.loads(line)
        if event['event'] in ('accepted', 'unconfirmed_submission'):
            ledger[event['key']] = event
    if not ledger:
        parser.error('No submissions in this ledger')
    prefix = next(iter(ledger)).split('-')[0]
    if not re.fullmatch(r'[0-9a-f]{32}', prefix) or any(not key.startswith(prefix + '-') for key in ledger):
        parser.error('Expected one synthetic run prefix')
    query = f"SELECT j.id,j.idempotency_key,d.source_hash,j.input,coalesce(d.extraction->>'latency_ms','') FROM jobs j JOIN documents d ON d.job_id=j.id WHERE j.idempotency_key LIKE 'document:{prefix}-%' ORDER BY j.id"
    env = dict(os.environ, RELEASE_TAG=args.release)
    for key in config:
        env.pop(key, None)
    env.pop('COMPOSE_PROFILES', None)
    raw = subprocess.check_output(compose(args.env_file.resolve(), args.project, args.sudo) + ['exec', '-T', 'postgres', 'psql', '-U', 'relay', '-d', 'relay', '-At', '-F', '\t', '-c', query], env=env, text=True, timeout=45)
    hashes = [hashlib.sha256((ROOT / 'examples/invoices' / name).read_bytes()).hexdigest() for name in ('valid.txt', 'valid.pdf')]
    errors, observed, unconfirmed = [], set(), 0
    extraction_times = defaultdict(list)
    for line in raw.splitlines():
        identifier, key, document_hash, source, latency = line.split('\t', 4)
        key = key.removeprefix('document:')
        event = ledger.get(key)
        if key == prefix + '-canary':
            expected_hash = hashes[0]
        elif event:
            observed.add(key)
            expected_hash = hashes[int(event['pdf'])]
            unconfirmed += event['event'] == 'unconfirmed_submission'
            if event.get('id', identifier) != identifier:
                errors.append({'id': identifier, 'reason': 'accepted ID differs from persisted key'})
        else:
            errors.append({'id': identifier, 'reason': 'persisted key absent from submission ledger'})
            continue
        source = json.loads(source)['document']
        if event and latency:
            extraction_times[(event['phase'], 'pdf' if event['pdf'] else 'text')].append(float(latency))
        actual_hash = hashlib.sha256(base64.b64decode(source['content'], validate=True)).hexdigest()
        if any(value != expected_hash for value in (document_hash, source['sha256'], actual_hash)):
            errors.append({'id': identifier, 'reason': 'submitted fixture, document hash or stored bytes differ'})
    for key, event in ledger.items():
        if event['event'] == 'accepted' and key not in observed:
            errors.append({'id': event['id'], 'reason': 'confirmed submission missing'})
    result = {'audit_source_commit': subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True).strip(),
              'dirty_worktree': bool(subprocess.check_output(['git', 'status', '--porcelain'], cwd=ROOT, text=True).strip()),
              'soak_source_commit': report['source_commit'], 'running_release': args.release,
              'persisted_invoices_including_canary': len(raw.splitlines()), 'ledger_submissions': len(ledger),
              'unconfirmed_submissions_persisted': unconfirmed, 'errors': errors,
              'extraction_wall_ms_by_submission_phase': {phase + ':' + format_: {'count': len(values), 'p50': percentile(values, .5), 'p95': percentile(values, .95), 'p99': percentile(values, .99)} for (phase, format_), values in sorted(extraction_times.items())},
              'scope': 'Exact text/PDF fixture association by idempotency key and SHA-256 of persisted bytes. Extraction wall time includes parsing/subprocess startup and excludes submission, queueing and client polling.'}
    (args.run / 'source-audit.json').write_text(json.dumps(result, indent=2) + '\n')
    print(json.dumps(result, indent=2))
    raise SystemExit(bool(errors))


if __name__ == '__main__':
    main()
