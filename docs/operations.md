# Operating the local deployment

## Health and backlog

`GET /healthz` checks the API process; `GET /readyz` checks PostgreSQL access. `GET /metrics` requires the worker token and exposes request, stale-publication and admission-rejection counters plus job-state gauges. Counters are per API process and reset on restart. Job gauges come from PostgreSQL. There is no built-in monitoring server or alert delivery.

```bash
docker compose ps
docker compose logs --tail 100 api invoice-worker
curl -H 'Authorization: Bearer relay-worker-local-token' http://localhost:8088/metrics
```

Watch queued/running jobs, failed jobs, repeated lease expiry and admission rejections. A growing queue with ready API/database suggests insufficient worker capacity or stuck parsing; readiness failure suggests database connectivity. Stop accepting new external traffic when readiness fails. Do not interpret a `needs_review` backlog as execution failure—it needs people to review records.

| Symptom | Check and response |
|---|---|
| Submission returns 429 | Respect `Retry-After`, retain the same idempotency key and retry after capacity frees. Increasing the limit only increases the possible backlog. |
| Submission response is lost | Replay the same key and identical input to recover the authoritative job ID. A timeout does not establish whether the transaction committed. |
| API live, readiness fails | Inspect PostgreSQL status/connectivity and logs. Preserve its volume; replacing the database would discard the state needed for recovery. |
| API ready, execution queue remains full | Inspect worker health, model identity and logs. Confirm workers claim the requested model and check CPU/memory before scaling. |
| Worker process exits | The persistent deployment restart policy can restart it; an interrupted job may wait for lease expiry before another attempt can publish. |
| Worker is running but unhealthy | A Docker health check does not itself restart a live process. Diagnose loss of API contact, startup or stalled compute before restarting it. |
| Container was manually stopped/killed | Start it explicitly. Docker suppresses the restart policy after a manual stop. |

The [measured model recovery](benchmarks/decision-recovery.md) demonstrates a
process crash and automatic restart, distinct from a manual container stop.
Use deployment helper commands with the same environment, project and existing
release tag when restoring that installation; do not rebuild an unrelated
checkout or remove volumes as a recovery step.

## Capacity and recovery

The default unfinished-job limit is 100 per tenant. Admission returns 429 with `Retry-After: 2` rather than accepting an unbounded execution backlog. Each worker process runs two concurrent tasks by default, capped at four. Source bytes remain in PostgreSQL after completion, so the pending limit does **not** bound total retained disk usage. Apply a retention/export policy before sustained external use.

```bash
docker compose up -d --scale invoice-worker=3 invoice-worker
python3 scripts/fault_drills.py       # add --sudo when Docker needs sudo
```

The fault runner is destructive to the local demo stack: it restarts API/database/workers and disconnects a temporary worker. Use it only on this project's idle development deployment. Its published results cover deterministic classification job recovery. Invoice publication uses the same lease/fencing path, with additional transaction and competing-review tests.

Parsing/extraction is CPU bounded by the Compose worker limits. PDF parsing also runs in a subprocess with a 30-second timeout. Stopping a worker can requeue unfinished work after its lease expires. Cancellation fences publication; it is not guaranteed to interrupt every running computation immediately.

## Backups

```bash
python3 scripts/backup_check.py        # add --sudo if needed
```

This requires an idle local stack, takes a custom-format `pg_dump`, restores it into a uniquely named temporary database, compares document/state/approved-record manifests, and drops only that temporary database. The dump and report stay in ignored `artifacts/`. The original database remains in place. Concurrent uploads/reviews can cause the manifest comparison to fail; repeat while idle.

The volume is persistence, not a backup. A local logical restore drill does not prove remote disaster recovery, replication or high availability. Store production backups outside the host and test restoration into a separate environment.

## Load and bounded soak

The [sustained test runner](sustained-testing.md) adds mixed PDF/text phases,
bounded overload, raw availability probes, worker scaling, optional model traffic
and injected failures with a final full-run integrity audit. Use its dedicated
deployment rather than combining the idle demo fault runner with k6 traffic.

With k6 installed:

```bash
k6 run --summary-export artifacts/invoice-load.json scripts/invoice_load.js
# Optional longer bounded run; this creates 900 documents at one per second.
RATE=1 DURATION=15m RUN_ID=local-soak k6 run scripts/invoice_load.js
```

The default run submits five synthetic text invoices per second for 30 seconds, repeats every idempotency key, polls each document and checks its record. Thresholds require no failed requests/checks/dropped iterations, correct replay identity, valid fields and p95 time-to-review below ten seconds. This measures a small rules workload on one machine, not model inference throughput or a production capacity ceiling. Keep backup/fault drills separate from a normal load run.

See [the measured load result](benchmarks/invoice-baseline.md). Stop with Ctrl-C. Longer runs retain sources/results and require disk monitoring; there is no automatic retention daemon.

## Deployment boundary

Compose binds the API and database to loopback and uses obvious development credentials. Remote use needs TLS, real secrets, individual reviewer authentication/roles, a storage retention policy, backup automation and a database availability plan. The MCP integration is local stdio with one tenant identity. No GPU or cloud service is required for the baseline.
