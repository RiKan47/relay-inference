#!/usr/bin/env python3
"""Submit a durable classification job and wait for its result."""
import argparse
import json
import os
import time
from client import Client, example

parser = argparse.ArgumentParser()
parser.add_argument("--url", default="http://localhost:8088")
parser.add_argument("--model", choices=["deterministic", "minilm"], default="deterministic")
parser.add_argument("--key", default="demo-" + str(time.time_ns()))
args = parser.parse_args()
client = Client(args.url, os.getenv("TENANT_TOKEN", "relay-demo-local-token"))
job = client.submit(example(args.model), args.key)
print("submitted", job["id"])
job = client.wait(job["id"])
print(json.dumps(job, indent=2))
raise SystemExit(0 if job["state"] == "succeeded" else 1)
