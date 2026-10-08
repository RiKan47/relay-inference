# Workers

A worker loads one engine and claims only its model type. A process runs at most four jobs; the default is two. Background heartbeats maintain publication rights while inference executes. A crash, lease loss, or cancellation may leave local compute running briefly, but the API rejects its obsolete result.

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
