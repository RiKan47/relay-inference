# API

Tenant calls use `Authorization: Bearer <tenant-token>`. Worker calls use a separate worker token. Tenant identity is selected by the configured token, never by a caller-provided tenant ID.

- `POST /v1/jobs`: JSON text, labels (`name`, `description`), model (`minilm` or `deterministic`), optional `deadline_seconds` (default 300), optional `max_attempts` (default 3). Requires `Idempotency-Key`. New jobs return 202, identical replay 200, conflicting input 409 and full tenant capacity 429.
- `GET /v1/jobs`: the latest 100 tenant jobs.
- `GET /v1/jobs/{id}`: current job state and committed result. Lease tokens are omitted.
- `POST /v1/jobs/{id}/cancel`: prevent further publication for an unfinished job. Terminal results stay terminal.
- `GET /v1/events?after=0`: at most 100 durable transition events for the tenant. Advance the cursor to the last received event ID. Sequence allocation is serialized through commit to prevent a late transaction from appearing behind an already-consumed cursor.
- `POST /internal/claim`: `worker_id` and `model`; returns a leased job including its token, or 204 when no eligible work exists.
- `POST /internal/jobs/{id}/heartbeat`: `lease_token`; expired, cancelled or superseded leases return 409.
- `POST /internal/jobs/{id}/finish`: `lease_token` and either `result` or `error`; bounded retries back off, exhausted attempts fail.
- `GET /healthz`: process liveness. `GET /readyz`: database reachability.
- `GET /metrics`: authenticated with the worker token. Counters belong to each API process; job gauges reflect the shared database.

The maximum text is 32,000 bytes, with 2–12 distinct labels. Input HTTP bodies are bounded at 128 KiB. The admission limit applies to queued plus running jobs, not the complete retained history. HTTP identity tokens are local-development authentication; deploy behind TLS and a secret-management policy before allowing remote access.
