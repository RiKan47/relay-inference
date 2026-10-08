# Architecture walkthrough

Relay turns a supplied invoice into a reviewed, exportable record. Each expensive
stage is independently recoverable. PostgreSQL is the authority for progress;
the browser, MCP host and workers may all disconnect without losing accepted work.

```mermaid
flowchart LR
  Browser[Invoice inbox] --> API[Go API]
  MCP[MCP stdio adapter] --> API
  API --> DB[(PostgreSQL)]
  Rules[Rules / PDF worker] <-->|claim · heartbeat · fenced finish| API
  Decision[Optional CPU decision worker] <-->|independent shadow job| API
  DB --> Evidence[Immutable extraction + source hash]
  Evidence --> Human[Human review]
  Human --> Approved[Revisioned approved record]
  Approved --> CSV[CSV export]
```

[Open the static diagram](diagrams/architecture-0.svg).

## One invoice

```mermaid
sequenceDiagram
  participant Client
  participant API
  participant DB as PostgreSQL
  participant Worker
  Client->>API: Upload bytes + idempotency key
  API->>DB: Transaction: source, document, job, event
  DB-->>API: Commit
  API-->>Client: Accepted document ID
  Worker->>API: Claim invoice-rules-v1
  API->>DB: Lock queued job, issue lease generation + token
  Worker->>Worker: Extract fields + evidence
  Worker->>API: Finish with current lease token
  API->>DB: Transaction: result + needs_review + event
  Client->>API: Optional request decision
  API->>DB: Snapshot extraction, enqueue linked shadow job
  Client->>API: Review with expected document revision
  API->>DB: Lock document, validate, append review + approved record
  Client->>API: Export approved CSV
```

[Open the static diagram](diagrams/architecture-1.svg).

The decision worker reads the immutable extraction snapshot, not an unsaved form
or a corrected approval. Its job has a separate deadline, attempt history and
lease. Its result includes source and extraction fingerprints, policy version
and exact checkpoint. Decision completion never writes document review state.
Approval need not wait for it.

## A worker disappears

```mermaid
sequenceDiagram
  participant Old as Worker A
  participant DB as API / PostgreSQL
  participant New as Worker B
  Old->>DB: Claim generation 1
  Old--xDB: Heartbeats lost
  DB->>DB: Lease expires, schedule retry
  New->>DB: Claim generation 2
  Old->>DB: Late finish with generation-1 token
  DB-->>Old: 409 stale lease
  New->>DB: Finish with generation-2 token
  DB-->>New: Result committed
```

[Open the static diagram](diagrams/architecture-2.svg).

Computation can happen twice. Only a currently leased attempt can publish. A lost
success response may yield a later 409 even though the first publication
committed; the worker treats durable job state as authority. External payments
are outside this workflow and would require a separate side-effect protocol.

## Boundaries and costs

* Tenant tokens scope reads, uploads and reviews. Trusted workers use a separate
  credential and cannot be given to a browser or MCP host.
* Tenant admission limits bound unfinished jobs. Worker concurrency bounds
  active execution; model workers claim only their own model type.
* PDF parsing has byte/page limits, a subprocess timeout and memory limits.
* Job transitions append events in the same transaction. A global advisory lock
  orders event allocation through commit; that correctness choice limits scale.
* API processes can scale independently of workers. PostgreSQL remains one
  authority; Compose does not provide database high availability.
* Rules extraction is a baseline for labeled text, not arbitrary invoice OCR.
  The optional typed model supplies review advice, not extraction or approval.

See [operations](operations.md), [invoice workflow](invoice-workflow.md) and
[decision experiments](decision-models.md) for runnable paths and measured limits.
