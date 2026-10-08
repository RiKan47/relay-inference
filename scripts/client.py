"""Small API client with bounded retries for idempotent or read-only calls."""
import json
import random
import time
import urllib.error
import urllib.request


class Client:
    def __init__(self, url="http://localhost:8088", token="relay-demo-local-token"):
        self.url = url.rstrip("/")
        self.token = token

    def call(self, method, path, body=None, key=None, retries=5):
        headers = {"Authorization": "Bearer " + self.token, "Content-Type": "application/json"}
        if key is not None:
            headers["Idempotency-Key"] = key
        for attempt in range(retries):
            request = urllib.request.Request(self.url + path, data=json.dumps(body).encode() if body is not None else None, headers=headers, method=method)
            try:
                with urllib.request.urlopen(request, timeout=5) as response:
                    raw = response.read()
                    return response.status, json.loads(raw) if raw else None
            except urllib.error.HTTPError as error:
                with error:
                    raw = error.read()
                    data = json.loads(raw) if raw else None
                if error.code < 500 or attempt == retries - 1:
                    return error.code, data
            except (OSError, urllib.error.URLError):
                if attempt == retries - 1:
                    raise
            time.sleep(min(2, 0.2 * 2 ** attempt) + random.random() * 0.1)
        raise RuntimeError("request retries exhausted")

    def submit(self, body, key):
        status, job = self.call("POST", "/v1/jobs", body, key)
        if status not in (200, 202):
            raise RuntimeError(f"submission returned {status}: {job}")
        return job

    def wait(self, job_id, timeout=90):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            status, job = self.call("GET", "/v1/jobs/" + job_id)
            if status != 200:
                raise RuntimeError(f"job read returned {status}: {job}")
            if job["state"] in ("succeeded", "failed", "cancelled"):
                return job
            time.sleep(0.25)
        raise TimeoutError("job did not reach a terminal state")


def example(model="deterministic"):
    return {"text": "The invoice includes an extra charge. Please refund the duplicate payment.", "labels": [{"name": "billing", "description": "invoice payment refund billing charge"}, {"name": "technical", "description": "application crash connection failure device troubleshooting"}, {"name": "account", "description": "password reset login profile account access"}], "model": model}
