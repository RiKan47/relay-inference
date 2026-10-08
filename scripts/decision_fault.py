"""Kill an executing CPU decision worker and verify independent review survives."""
import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import subprocess
import time
import uuid

from client import Client
from deploy import ROOT, compose, read_config, validate
from invoice_demo import body, wait_document


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--env-file', type=Path, required=True)
    parser.add_argument('--project', default='relay-load-smoke')
    parser.add_argument('--release', required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--sudo', action='store_true')
    args = parser.parse_args()
    if not args.project.endswith('-smoke') or args.output.exists():
        parser.error('Use an isolated *-smoke project and a new output file')
    config = read_config(args.env_file)
    validate(config)
    source = subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True).strip()
    dirty = bool(subprocess.check_output(['git', 'status', '--porcelain'], cwd=ROOT, text=True).strip())
    client = Client('http://127.0.0.1:' + config['RELAY_PORT'], next(iter(json.loads(config['TENANT_TOKENS']).values())))
    env = dict(os.environ, RELEASE_TAG=args.release)
    for key in config:
        env.pop(key, None)
    env.pop('COMPOSE_PROFILES', None)
    command = compose(args.env_file.resolve(), args.project, args.sudo, decisions=True)

    def execute(arguments):
        return subprocess.check_output(command + arguments, env=env, timeout=45)

    identifiers = execute(['ps', '-q', 'decision-worker']).decode().split()
    assert len(identifiers) == 1, 'Drill requires exactly one decision worker'
    docker = (['sudo', '-n'] if args.sudo else []) + ['docker']
    image = subprocess.check_output(docker + ['inspect', '--format', '{{.Config.Image}}', identifiers[0]], text=True).strip()
    assert image.endswith(':' + args.release), 'Model worker differs from the reported release'
    restart_before = int(subprocess.check_output(docker + ['inspect', '--format', '{{.RestartCount}}', identifiers[0]], text=True))
    status, doc = client.call('POST', '/v1/documents', body('valid.txt'), uuid.uuid4().hex)
    assert status == 202, doc
    doc = wait_document(client, doc['id'])
    path = '/v1/documents/' + doc['id']
    status, approved = client.call('POST', path + '/review', {'revision': 0, 'decision': 'approved', 'record': doc['extraction']['record'], 'note': 'Synthetic model-recovery drill'})
    assert status == 200, approved
    key = uuid.uuid4().hex
    status, job = client.call('POST', path + '/decisions', {'model': 'laya-typed-v1'}, key)
    assert status == 202, job
    deadline = time.monotonic() + 240
    while time.monotonic() < deadline:
        status, current = client.call('GET', '/v1/jobs/' + job['id'])
        assert status == 200, current
        if current['state'] == 'running':
            break
        assert current['state'] == 'queued', current
        time.sleep(.1)
    assert current['state'] == 'running', 'Decision never began'
    first_attempt = current['attempt']
    started = time.monotonic()
    killed_utc = datetime.now(timezone.utc).isoformat()
    try:
        # Docker kill is a manual container stop and suppresses restart policy.
        # Kill the application process from inside instead; docker-init exits and
        # the daemon observes an unexpected process failure.
        crash = """from pathlib import Path
import os, signal
matches = []
for p in Path('/proc').iterdir():
    if not p.name.isdigit():
        continue
    try:
        if p.joinpath('cmdline').read_bytes().split(bytes([0]))[:2] == [b'python', b'run.py']:
            matches.append(int(p.name))
    except OSError:
        pass
assert len(matches) == 1, matches
os.kill(matches[0], signal.SIGKILL)
"""
        subprocess.run(docker + ['exec', identifiers[0], 'python', '-c', crash], check=True, capture_output=True, timeout=10)
        while time.monotonic() < deadline:
            status, current = client.call('GET', '/v1/jobs/' + job['id'])
            assert status == 200, current
            if current['state'] == 'succeeded':
                break
            assert current['state'] not in ('failed', 'cancelled'), current
            time.sleep(.5)
        assert current['state'] == 'succeeded' and current['attempt'] > first_attempt, current
        restart_after = int(subprocess.check_output(docker + ['inspect', '--format', '{{.RestartCount}}', identifiers[0]], text=True))
        assert restart_after > restart_before, 'Automatic container restart was not observed'
        status, replay = client.call('POST', path + '/decisions', {'model': 'laya-typed-v1'}, key)
        assert status == 200 and replay['id'] == job['id'], replay
        status, final = client.call('GET', path)
        assert status == 200 and final['status'] == 'approved' and final['revision'] == 1, final
        assert final['approved_record'] == approved['approved_record'] and final['extraction'] == doc['extraction'], final
        assert current['result']['source_sha256'] == doc['source_sha256'] and current['result']['mode'] == 'shadow', current
        query = f"SELECT generation,outcome FROM attempts WHERE job_id='{job['id']}' ORDER BY generation"
        attempts = execute(['exec', '-T', 'postgres', 'psql', '-U', 'relay', '-d', 'relay', '-At', '-F', '\t', '-c', query]).decode().splitlines()
        result = {'passed': True, 'source_commit': source, 'dirty_worktree': dirty,
                  'running_release': args.release, 'killed_utc': killed_utc,
                  'completion_after_kill_seconds': round(time.monotonic() - started, 3),
                  'first_attempt': first_attempt, 'final_attempt': current['attempt'], 'attempt_outcomes': attempts,
                  'restart_count_before': restart_before, 'restart_count_after': restart_after,
                  'inference_latency_ms': current['result']['latency_ms'],
                  'injection': 'SIGKILL application process inside the container; automatic restart policy',
                  'checks': ['actual CPU model process SIGKILL', 'expired lease retry', 'same-key replay', 'approved record and immutable extraction unchanged', 'result source provenance'],
                  'scope': 'Single-host cached-checkpoint recovery; this does not establish model accuracy, peak throughput or host-loss availability.'}
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(result, indent=2) + '\n')
        print(json.dumps(result, indent=2), flush=True)
    finally:
        # Restore service even if an assertion fails; preserve volumes and images.
        execute(['up', '-d', '--no-build', '--no-deps', 'decision-worker'])


if __name__ == '__main__':
    main()
