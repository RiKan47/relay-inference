"""Disconnect only the development decision fixture; verify health and reconnect."""
import argparse
import json
from pathlib import Path
import subprocess
import time

ROOT = Path(__file__).resolve().parents[1]


def run(sudo):
    docker = (['sudo', '-n'] if sudo else []) + ['docker']

    def call(arguments):
        return subprocess.check_output(docker + arguments, cwd=ROOT, text=True).strip()

    identifier = call(['compose', '--profile', 'test-decisions', 'ps', '-q', 'decision-fixture'])
    if not identifier:
        raise RuntimeError('Start the development test-decisions profile first')
    networks = json.loads(call(['inspect', '--format', '{{json .NetworkSettings.Networks}}', identifier]))
    if len(networks) != 1:
        raise RuntimeError('Expected one development network')
    network = next(iter(networks))
    aliases = networks[network]['Aliases'] or []

    def wait(expected, timeout):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if call(['inspect', '--format', '{{.State.Health.Status}}', identifier]) == expected:
                return
            time.sleep(1)
        raise TimeoutError('Worker health did not become ' + expected)

    wait('healthy', 20)
    call(['network', 'disconnect', network, identifier])
    try:
        wait('unhealthy', 60)
    finally:
        options = [value for alias in aliases for value in ('--alias', alias)]
        call(['network', 'connect', *options, network, identifier])
    wait('healthy', 30)
    print('Worker readiness: healthy → disconnected/unhealthy → reconnected/healthy passed')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--sudo', action='store_true')
    run(parser.parse_args().sudo)
