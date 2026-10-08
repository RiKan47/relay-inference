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
# Shadow invoice decisions

`POST /v1/documents/{id}/decisions` requires a tenant token, a caller-supplied
`Idempotency-Key`, and a completed extraction. Body: `{"model":"laya-typed-v1"}`
or the explicitly non-ML `decision-fixture`. The default is Laya. It returns a
202 job; an identical replay returns 200. Reusing a key with a different model
returns 409. Keys are scoped to document and tenant. Each new job occupies one
unfinished-job admission slot.

`GET /v1/documents/{id}/decisions` lists the latest 100 linked jobs, without
input snapshots or lease tokens. Unknown/foreign documents return 404. Shadow
results carry checkpoint, policy, source/extraction SHA-256, queue probabilities,
support probability, truncation and inference latency. None of these fields
changes review state. Without a compatible worker, jobs wait and eventually
expire; requesting a job does not start or download a model.
