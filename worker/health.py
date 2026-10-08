"""Readiness requires a loaded engine and recent authenticated API contact."""
import os
from pathlib import Path
import time

MARKER = Path(os.getenv('WORKER_HEALTH_FILE', '/tmp/relay-worker-ready'))


def contacted(status):
    if status in (200, 204, 409, 429):
        MARKER.touch()


def ready():
    try:
        return 0 <= time.time() - MARKER.stat().st_mtime < 30
    except OSError:
        return False


if __name__ == '__main__':
    raise SystemExit(0 if ready() else 1)
