# Durable jobs through a database authority

## Decision

Use PostgreSQL as the authoritative job/result store and a Go API as the only writer. Workers claim jobs through the API rather than accessing SQL directly. Multiple API instances share the same database.

Claims use row locks and SKIP LOCKED. Every claim increments an attempt generation and issues a fresh random lease token. Renewal and completion require the active token and a live database-clock lease. Result publication and state transition share one transaction. An expired worker may keep computing but cannot publish over a newer attempt.

Request idempotency is scoped to a tenant. Reusing a key with different canonical input is a conflict, rather than silent reuse. Admission is serialized per tenant and bounded by the number of unfinished jobs.

Retries are bounded and delayed. A deadline prevents unbounded waiting. Cancellation invalidates publication rights, although a running model call may finish locally.

## Consequences

The application has one SQL authority; it does not implement Raft/Paxos. API replication improves process availability, not database availability. A durable PostgreSQL deployment, backups and operational recovery remain essential.

This keeps correctness boundaries concrete while allowing work on multi-worker scheduling, tenant isolation, inference provenance and failure recovery. External side effects are not supported by the initial worker contract: fencing protects this result store, not arbitrary third-party systems.

Reference: [PostgreSQL locking clauses](https://www.postgresql.org/docs/current/sql-select.html#SQL-FOR-UPDATE-SHARE).
