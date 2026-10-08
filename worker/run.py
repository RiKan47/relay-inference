"""Bounded worker process; leases fence publication after uncertain failures."""
import json
from datetime import datetime, timezone
import logging
import os
import random
import signal
import socket
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor

from models import Deterministic, MiniLM
from invoices import InvoiceEngine
from decisions import DecisionFixture, LayaDecision
from health import contacted

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")


class Client:
    def __init__(self, base, token):
        self.base = base.rstrip("/")
        self.token = token

    def post(self, path, body):
        request = urllib.request.Request(
            self.base + path,
            data=json.dumps(body).encode(),
            headers={"Authorization": "Bearer " + self.token, "Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(request, timeout=5) as response:
                raw = response.read()
                contacted(response.status)
                return response.status, json.loads(raw) if raw else None
        except urllib.error.HTTPError as error:
            contacted(error.code)
            return error.code, None


def execute(client, engine, job, stopped):
    finished = threading.Event()
    lost = threading.Event()

    def heartbeat():
        # Database-provided lease duration bounds renewal frequency.
        interval = max(0.25, min(5.0, (datetime.fromisoformat(job["lease_until"].replace("Z", "+00:00")) - datetime.now(timezone.utc)).total_seconds() / 3))
        while not finished.wait(interval):
            try:
                status, _ = client.post(
                    f"/internal/jobs/{job['id']}/heartbeat",
                    {"lease_token": job["lease_token"]},
                )
                if status == 409:
                    lost.set()
                    return
                if status != 200:
                    logging.warning("heartbeat status=%s job=%s", status, job["id"])
            except (OSError, urllib.error.URLError):
                logging.warning("heartbeat connection failed job=%s", job["id"])

    thread = threading.Thread(target=heartbeat, daemon=True)
    thread.start()
    try:
        delay = float(os.getenv("TEST_DELAY_SECONDS", "0"))
        if delay:
            time.sleep(delay)
        result = engine.predict(job["input"])
        payload = {"lease_token": job["lease_token"], "result": result}
    except Exception as error:
        logging.exception("inference failed job=%s", job["id"])
        payload = {"lease_token": job["lease_token"], "error": type(error).__name__}
    try:
        # Retry uncertain network/5xx publication while heartbeat is active.
        # A 409 may mean a prior response was lost after commit; never overwrite it.
        for attempt in range(3):
            if lost.is_set():
                logging.warning("publication skipped after lease loss job=%s", job["id"])
                return
            try:
                status, _ = client.post(f"/internal/jobs/{job['id']}/finish", payload)
                if status in (200, 409):
                    logging.info("job=%s generation=%s publication_status=%s", job["id"], job["attempt"], status)
                    return
                if status < 500:
                    logging.error("result rejected job=%s status=%s", job["id"], status)
                    return
            except (OSError, urllib.error.URLError):
                pass
            time.sleep(0.2 * (2 ** attempt))
        logging.warning("publication uncertain; lease recovery will resolve job=%s", job["id"])
    finally:
        finished.set()
        thread.join(timeout=6)


def main():
    stopped = threading.Event()
    for signum in (signal.SIGTERM, signal.SIGINT):
        signal.signal(signum, lambda *_: stopped.set())
    kind = os.getenv("MODEL", "minilm")
    if kind not in ("minilm", "deterministic", "invoice-rules-v1", "decision-fixture", "laya-typed-v1"):
        raise SystemExit("unsupported MODEL")
    engine = {"minilm": MiniLM, "deterministic": Deterministic, "invoice-rules-v1": InvoiceEngine, "decision-fixture": DecisionFixture, "laya-typed-v1": LayaDecision}[kind]()
    client = Client(os.getenv("RELAY_URL", "http://localhost:8080"), os.environ["WORKER_TOKEN"])
    worker = os.getenv("WORKER_ID", socket.gethostname())
    concurrency = int(os.getenv("WORKER_CONCURRENCY", "2"))
    if not 1 <= concurrency <= 4:
        raise SystemExit("WORKER_CONCURRENCY must be 1 to 4")
    active = set()
    logging.info("worker=%s model=%s revision=%s concurrency=%s", worker, kind, engine.revision, concurrency)
    with ThreadPoolExecutor(max_workers=concurrency) as pool:
        while not stopped.is_set():
            active = {f for f in active if not f.done()}
            if len(active) >= concurrency:
                stopped.wait(0.1)
                continue
            try:
                status, job = client.post("/internal/claim", {"worker_id": worker, "model": kind})
                if status == 200:
                    active.add(pool.submit(execute, client, engine, job, stopped))
                    continue
                if status not in (204, 429):
                    logging.error("claim rejected status=%s", status)
            except (OSError, urllib.error.URLError):
                logging.warning("claim connection failed")
            stopped.wait(0.5 + random.random() * 0.2)
    logging.info("worker drained")


if __name__ == "__main__":
    main()
