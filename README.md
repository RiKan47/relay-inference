# Relay Inference

A durable, multi-worker platform for asynchronous document inference. Submit a classification job, track its progress, and retrieve a versioned result even if a worker dies halfway through execution.

The control plane is written in Go. Python workers run local models. PostgreSQL owns job state, leases, and committed results. Docker Compose provides the local deployment.

## Development

The implementation is being built in reviewable phases. See [the roadmap](docs/roadmap.md) for acceptance criteria and [architecture decisions](docs/decisions/001-durable-jobs.md) for the initial design.

A job may execute more than once after a failure. A lease token fences obsolete workers from committing a result. This distinction is central to the system: durable result publication does not imply exactly-once computation.

## Run the control plane

```bash
cp .env.example .env
docker compose up -d --wait postgres
DATABASE_URL='postgres://relay:relay-local@localhost:55432/relay?sslmode=disable' \
TENANT_TOKENS='{"demo":"relay-demo-local-token","other":"relay-other-local-token"}' \
WORKER_TOKEN='relay-worker-local-token' go run ./cmd/relay
```

The Go integration suite uses a dedicated test schema per test against a real database:

```bash
TEST_DATABASE_URL='postgres://relay:relay-local@localhost:55432/relay?sslmode=disable' go test -race -count=1 ./...
```

See the [API contract](docs/api.md) and [event cursor decision](docs/decisions/002-event-cursors.md).

## End-to-end demo

```bash
docker compose up -d --build --wait
python3 scripts/demo.py
# Scale execution separately from admission.
docker compose up -d --scale worker=3 worker
# Enable actual local inference.
docker compose --profile ml up -d --build --wait model-worker
python3 scripts/demo.py --model minilm
```

The default workers use a deterministic fixture engine. Actual model execution is opt-in because its first setup downloads CPU PyTorch and a pinned checkpoint. See [worker behavior](worker/README.md).

Open `http://localhost:8088` for the job console. Use the local demo tenant token from `.env.example`, submit a document, and inspect the selected category, model revision and execution attempts. The console stores no token in browser storage.

[Batch evaluation](docs/evaluation.md) runs a labeled fixture through the same durable API and records quality separately from job success.
