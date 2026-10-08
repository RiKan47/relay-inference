# Workers

A worker loads one engine and claims only its model type. A process runs at most four jobs; the default is two. Background heartbeats maintain publication rights while inference executes. A crash, lease loss, or cancellation may leave local compute running briefly, but the API rejects its obsolete result.

Container readiness requires engine initialization and authenticated API contact
within the last 30 seconds. Claims and execution heartbeats refresh the marker;
authentication failures and server errors do not. Health checks distinguish a
loaded, connected worker from a process waiting for a model download.

`deterministic` is a word-overlap fixture engine for fault/load tests. It is not a learned model. `minilm` uses mean-pooled normalized embeddings from a pinned `all-MiniLM-L6-v2` checkpoint. It compares the document to supplied label descriptions and abstains below a cosine-similarity heuristic of 0.25. Scores are not calibrated probabilities. Inputs are truncated at 256 tokens and report that fact.

Successful results include the selected label (or abstention), all label similarities, model name/checkpoint revision, truncation flag, and measured model-call latency. The API validates the label set, selected maximum, score range and model identity before publication.

## Run

```bash
docker compose up -d --build
python3 scripts/demo.py
# First ML setup downloads CPU dependencies and the pinned model.
docker compose --profile ml up -d --build model-worker
python3 scripts/demo.py --model minilm
```

Or create a Python environment, install `worker/requirements.txt`, and run:

```bash
RELAY_URL=http://localhost:8088 WORKER_TOKEN=relay-worker-local-token MODEL=minilm python worker/run.py
```

`TEST_DELAY_SECONDS` is a fixture delay for worker-kill drills. Do not use it for throughput claims. Keep worker tokens private; authorized workers are trusted execution agents, and a correct result schema does not establish model accuracy.

References: [model card and pooling implementation](https://huggingface.co/sentence-transformers/all-MiniLM-L6-v2).

## Typed invoice decisions

`laya-typed-v1` loads the Apache-2.0
[Laya typed-decisions checkpoint](https://huggingface.co/convaiinnovations/laya),
revision `7b928d828b7b0e022f929d9bd2e44165aa270148`, in a separate CPU environment.
It answers a three-way review queue question and an evidence-support question.
The source, proposed record and evidence are structured context, bounded to 1024
tokens; results flag truncation. The SDK's four-decimal queue scores are
renormalized to sum to one. This does not calibrate them.

```bash
python3 -m venv .venv-decision
.venv-decision/bin/pip install --index-url https://download.pytorch.org/whl/cpu torch==2.12.0
.venv-decision/bin/pip install -r worker/requirements-decision.txt
RELAY_URL=http://localhost:8088 WORKER_TOKEN=relay-worker-local-token MODEL=laya-typed-v1 WORKER_CONCURRENCY=1 .venv-decision/bin/python worker/run.py
# In another terminal:
python3 scripts/decision_demo.py --model laya-typed-v1
.venv-decision/bin/python scripts/evaluate_decisions.py
```

`decision-fixture` is a test stub and needs no model download. Enable the
`test-decisions` Compose profile for CI and local control-plane tests. Neither
engine changes approval or final review routing. Snapshot hashes and typed
output checks establish provenance/schema, not the correctness of the model.
