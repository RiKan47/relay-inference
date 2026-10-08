# Relay Inference

A durable document-processing inbox. Upload an invoice, inspect extracted fields and source evidence, correct validation issues, and export an approved record—even when a worker fails during processing.

The control plane is written in Go. Python workers run local models. PostgreSQL owns job state, leases, and committed results. Docker Compose provides the local deployment.

## Invoice inbox

```bash
docker compose up -d --build --wait
python3 scripts/invoice_demo.py
```

Open **http://localhost:8088/invoices** and connect with the local demo token `relay-demo-local-token`. Try the synthetic PDF and incorrect-total examples in `examples/invoices/`. The [workflow walkthrough](docs/invoice-workflow.md) explains what happens and the storage/review decisions. The first invoice extractor is a versioned rules baseline; local model classification remains available separately.

An [MCP adapter](integrations/mcp/README.md) lets assistants submit and inspect documents through the same tenant-scoped API.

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

## Operations and verification

For a persistent installation with generated credentials and an optional HTTPS
entry point, follow [deployment](docs/deployment.md). The deployment smoke drill
checks review/export, restart persistence and a full-table backup restore.

The [operations guide](docs/operations.md) covers health, queues, scaling, backup restoration and repeatable k6 runs. The [invoice baseline](docs/benchmarks/invoice-baseline.md) records the measured workload and its limits. Worker partitions and service crashes are covered by [failure drills](docs/failure-drills.md); Go race tests cover competing claims, publication and reviews.

The [architecture walkthrough](docs/architecture.md) diagrams the upload, review,
decision and worker-recovery paths. An optional [typed decision worker](docs/decision-models.md)
records review recommendations over immutable extraction snapshots. It never approves invoices.

```bash
docker compose --profile decisions up -d --build decision-worker
python3 scripts/decision_demo.py --model laya-typed-v1
```

First setup downloads CPU dependencies and a pinned checkpoint. Allow 4 GiB for
the decision container. Model quality is evaluated separately from job durability.
