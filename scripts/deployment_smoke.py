"""Exercise an isolated *-smoke deployment, including restart and full-table restore."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import time
import urllib.request
import uuid

from client import Client
from deploy import ROOT, compose, read_config, validate
from invoice_demo import body, wait_document


def run(args):
    if not args.project.endswith('-smoke'):
        raise ValueError('Use a dedicated project ending in -smoke; this drill restarts services')
    config = read_config(args.env_file)
    validate(config)
    token = next(iter(json.loads(config['TENANT_TOKENS']).values()))
    url = 'http://127.0.0.1:' + config['RELAY_PORT']
    client = Client(url, token)
    env = {**os.environ, 'RELEASE_TAG': args.release}
    env.pop('COMPOSE_PROFILES', None)
    for key in config:
        env.pop(key, None)
    env['RELEASE_TAG'] = args.release
    command = compose(args.env_file.resolve(), args.project, args.sudo)

    def execute(arguments, **kwargs):
        return subprocess.run(command + arguments, env=env, check=True, capture_output=True, **kwargs).stdout

    # Inspect only selected non-secret container properties.
    ids = execute(['ps', '-q']).decode().split()
    docker = (['sudo', '-n'] if args.sudo else []) + ['docker']
    inspection = subprocess.check_output(docker + ['inspect', '--format', '{{.Name}} {{.HostConfig.ReadonlyRootfs}} {{.Config.Image}} {{json .NetworkSettings.Ports}}', *ids], text=True)
    for line in inspection.splitlines():
        if '-postgres-' in line:
            assert 'HostPort' not in line, 'Database published a host port'
        if '-api-' in line:
            assert ' true ' in line and '127.0.0.1' in line, 'API must be readonly and loopback-bound'
            assert ':' + args.release + ' ' in line, 'Running API differs from the requested release'
        if '-invoice-worker-' in line:
            assert ' true ' in line, 'Worker must be readonly'
            assert ':' + args.release + ' ' in line, 'Running worker differs from the requested release'
    checks = []
    for filename in ('valid.txt', 'valid.pdf'):
        key = uuid.uuid4().hex
        status, doc = client.call('POST', '/v1/documents', body(filename), key)
        assert status == 202, doc
        doc = wait_document(client, doc['id'])
        assert not doc['validation_issues'], doc
        status, approved = client.call('POST', '/v1/documents/' + doc['id'] + '/review',
                                       {'decision': 'approved', 'revision': 0, 'record': doc['extraction']['record'], 'note': 'Isolated deployment smoke'})
        assert status == 200 and approved['revision'] == 1, approved
        checks.append((doc['id'], key, filename))
    assert Client(url, 'invalid-token').call('GET', '/v1/documents')[0] == 401
    execute(['restart', 'postgres', 'api', 'invoice-worker'])
    deadline = time.monotonic() + 60
    while True:
        try:
            with urllib.request.urlopen(url + '/readyz', timeout=2) as response:
                if response.status == 200:
                    break
        except OSError:
            pass
        if time.monotonic() > deadline:
            raise TimeoutError('Restart did not recover API readiness')
        time.sleep(.5)
    for identifier, key, filename in checks:
        status, replay = client.call('POST', '/v1/documents', body(filename), key)
        assert status == 200 and replay['id'] == identifier and replay['status'] == 'approved', replay
        request = urllib.request.Request(url + '/v1/documents/' + identifier + '/export', headers={'Authorization': 'Bearer ' + token})
        with urllib.request.urlopen(request, timeout=5) as response:
            assert response.status == 200 and response.read(), 'Approved export lost'

    prefix = ['exec', '-T', 'postgres']

    def sql(database, query):
        return execute(prefix + ['psql', '-U', 'relay', '-d', database, '-At', '-c', query])

    def manifest(database):
        # Compare every application table, including sources, leases, decisions,
        # event IDs and review audit. Pause submissions for this idle-stack drill.
        rows = []
        for table in ('tenants', 'jobs', 'documents', 'document_reviews', 'document_decisions', 'attempts', 'events'):
            rows.append(table.encode() + b'\n' + sql(database, f'SELECT row_to_json(t)::text FROM {table} t ORDER BY row_to_json(t)::text'))
        return b'\n'.join(rows)

    assert sql('relay', "SELECT count(*) FROM jobs WHERE state IN ('queued','running')").strip() == b'0'
    original = manifest('relay')
    dump = execute(prefix + ['pg_dump', '-U', 'relay', '-d', 'relay', '-Fc'])
    database = 'relay_restore_' + uuid.uuid4().hex[:12]
    created = False
    try:
        execute(prefix + ['createdb', '-U', 'relay', database])
        created = True
        execute(prefix + ['pg_restore', '-U', 'relay', '-d', database], input=dump)
        assert original == manifest(database), 'Restored application state differs'
    finally:
        if created:
            execute(prefix + ['dropdb', '-U', 'relay', database])
    report = {'passed': True, 'release': args.release,
              'script_source_commit': subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True).strip(),
              'dirty_worktree': bool(subprocess.check_output(['git', 'status', '--porcelain'], cwd=ROOT, text=True).strip()),
              'checks': ['private ports', 'readonly API/worker', 'running release identity', 'text and PDF review/export', 'invalid authentication', 'service restart', 'idempotent replay', 'full application-table restore'],
              'restore_manifest_sha256': hashlib.sha256(original).hexdigest(), 'backup_bytes': len(dump),
              'scope': 'Isolated single-host Compose stack; no domain/TLS certificate issuance or host-loss HA tested'}
    (ROOT / 'artifacts').mkdir(exist_ok=True)
    (ROOT / 'artifacts/deployment-smoke.json').write_text(json.dumps(report, indent=2) + '\n')
    print(json.dumps(report, indent=2))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--env-file', type=Path, required=True)
    parser.add_argument('--project', default='relay-deploy-smoke')
    parser.add_argument('--release', required=True)
    parser.add_argument('--sudo', action='store_true')
    run(parser.parse_args())
