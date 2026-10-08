"""Single-host deployment helper. Never prints credentials or removes data volumes."""
import argparse
import json
import os
from pathlib import Path
import re
import secrets
import subprocess

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_ENV = ROOT / 'deploy/.env'


def initialize(path, port):
    values = {'POSTGRES_PASSWORD': secrets.token_hex(24), 'WORKER_TOKEN': secrets.token_hex(24),
              'TENANT_TOKENS': json.dumps({'owner': secrets.token_hex(24)}, separators=(',', ':')),
              'RELAY_PORT': str(port), 'TENANT_CAPACITY': '100', 'RELAY_DOMAIN': 'localhost'}
    path.parent.mkdir(parents=True, exist_ok=True)
    # Exclusive creation: rerunning init cannot rotate a live database password.
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, 'w') as output:
        output.write(''.join(f"{key}='{value}'\n" for key, value in values.items()))
    print(f'Created {path} with mode 600. Read the owner token locally to connect.')


def read_config(path):
    if path.stat().st_mode & 0o077:
        raise ValueError('Credential file must have mode 600 or stricter')
    values = {}
    for line in path.read_text().splitlines():
        if not line.strip() or line.lstrip().startswith('#'):
            continue
        key, value = line.split('=', 1)
        key, value = key.strip(), value.strip()
        if value.startswith("'") and value.endswith("'"):
            value = value[1:-1]
        if key in values:
            raise ValueError('Duplicate configuration key')
        values[key] = value
    return values


def validate(values, tls=False):
    # Hex makes passwords URL-safe and disallows Compose expansion characters.
    if not re.fullmatch(r'[0-9a-f]{48,128}', values.get('POSTGRES_PASSWORD', '')):
        raise ValueError('Database password must be 48–128 lowercase hex characters')
    worker = values.get('WORKER_TOKEN', '')
    tokens = json.loads(values.get('TENANT_TOKENS', '{}'))
    if not isinstance(tokens, dict) or not tokens:
        raise ValueError('TENANT_TOKENS must be a nonempty object')
    all_tokens = [worker, *tokens.values()]
    if any(not isinstance(v, str) or not re.fullmatch(r'[0-9a-f]{48,128}', v) for v in all_tokens):
        raise ValueError('Use independent 48–128-character hex authentication tokens')
    if len(set(all_tokens)) != len(all_tokens) or any(not isinstance(k, str) or not k for k in tokens):
        raise ValueError('Workspace names must be nonempty and all tokens distinct')
    if not 1024 <= int(values.get('RELAY_PORT', '18088')) <= 65535:
        raise ValueError('RELAY_PORT must be 1024–65535')
    if not 1 <= int(values.get('TENANT_CAPACITY', '100')) <= 10000:
        raise ValueError('TENANT_CAPACITY must be 1–10000')
    if tls and not re.fullmatch(r'(?=.{1,253}$)[a-zA-Z0-9](?:[a-zA-Z0-9.-]*[a-zA-Z0-9])?\.[a-zA-Z]{2,63}', values.get('RELAY_DOMAIN', '')):
        raise ValueError('TLS requires a real DNS domain in RELAY_DOMAIN')


def compose(env_file, project='relay-deploy', sudo=False, decisions=False, tls=False):
    command = (['sudo', '-n', '--preserve-env=RELEASE_TAG'] if sudo else []) + ['docker', 'compose', '--project-name', project,
               '--env-file', str(env_file), '-f', str(ROOT / 'deploy/compose.yaml')]
    if decisions:
        command += ['--profile', 'decisions']
    if tls:
        command += ['--profile', 'tls']
    return command


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('init', 'check', 'up', 'status', 'down', 'backup'))
    parser.add_argument('--env-file', type=Path, default=DEFAULT_ENV)
    parser.add_argument('--project', default='relay-deploy')
    parser.add_argument('--port', type=int, default=18088, help='Used only by init')
    parser.add_argument('--release', help='For rollback/status: an existing image tag; defaults to current commit')
    parser.add_argument('--sudo', action='store_true')
    parser.add_argument('--decisions', action='store_true')
    parser.add_argument('--tls', action='store_true')
    parser.add_argument('--no-build', action='store_true', help='Use existing tagged images, including for rollback')
    parser.add_argument('--allow-dirty', action='store_true', help='Local verification only; marks images as worktree builds')
    parser.add_argument('--backup-file', type=Path)
    parser.add_argument('--wait-timeout', type=int, default=300)
    args = parser.parse_args()
    path = args.env_file.resolve()
    if args.action == 'init':
        if not 1024 <= args.port <= 65535:
            parser.error('port must be 1024–65535')
        initialize(path, args.port)
        return
    validate(read_config(path), args.tls)
    current = subprocess.check_output(['git', 'rev-parse', '--short=12', 'HEAD'], cwd=ROOT, text=True).strip()
    dirty = bool(subprocess.check_output(['git', 'status', '--porcelain'], cwd=ROOT, text=True).strip())
    release = args.release or current
    if args.action == 'up' and not args.no_build:
        if args.release and args.release != current:
            parser.error('Use --no-build to deploy an older release; rebuilding would replace its images')
        if dirty and not args.allow_dirty:
            parser.error('Commit changes before deployment, or use --allow-dirty for local verification')
        if dirty:
            release = 'worktree-' + current
    if not re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9_.-]{0,127}', release):
        parser.error('Invalid release image tag')
    env = {**os.environ, 'RELEASE_TAG': release}
    env.pop('COMPOSE_PROFILES', None)
    # Prevent shell configuration from silently overriding the credential file.
    for key in read_config(path):
        env.pop(key, None)
    env['RELEASE_TAG'] = release
    command = compose(path, args.project, args.sudo, args.decisions, args.tls)
    subprocess.run(command + ['config', '--quiet'], env=env, check=True)
    if args.action == 'check':
        print(f'Configuration valid; release {release}. No credentials displayed.')
    elif args.action == 'up':
        # A rollback uses old tagged images. Rebuilding them would replace history.
        options = ['--no-build'] if args.no_build else ['--build']
        subprocess.run(command + ['up', '-d', '--wait', '--wait-timeout', str(args.wait_timeout), *options], env=env, check=True)
        print(f'Deployment {args.project} uses release {release}. Run status and a smoke test before exposing it.')
    elif args.action == 'status':
        subprocess.run(command + ['ps'], env=env, check=True)
    elif args.action == 'down':
        subprocess.run(command + ['down'], env=env, check=True)
        print('Stopped containers; persistent volumes retained.')
    elif args.action == 'backup':
        if args.backup_file is None:
            parser.error('backup requires --backup-file')
        # Restrict the new dump and do not replace an existing backup.
        fd = os.open(args.backup_file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            with os.fdopen(fd, 'wb') as output:
                subprocess.run(command + ['exec', '-T', 'postgres', 'pg_dump', '-U', 'relay', '-d', 'relay', '-Fc'], env=env, stdout=output, check=True)
        except BaseException:
            args.backup_file.unlink(missing_ok=True)
            raise
        print(f'Wrote restricted logical backup to {args.backup_file}; test restoration separately.')


if __name__ == '__main__':
    try:
        main()
    except (ValueError, FileNotFoundError, FileExistsError, json.JSONDecodeError):
        # Do not echo raw configuration/JSON parsing failures containing secrets.
        raise SystemExit('Invalid deployment configuration or file path. Check the deployment guide; credentials were not displayed.')
