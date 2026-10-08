# Document review and source storage

## Context

Invoice extraction needs a durable input, traceable output and a clear boundary between processing success and acceptance of a financial record. A second storage service would introduce upload/finalization failure cases before there is evidence that the document size requires it.

## Decision

Keep bounded source bytes in the job input and document metadata in PostgreSQL. Insert both transactionally. Execute parsing and extraction as one leased task. Publish the extraction and review-ready state in the job completion transaction. Store approved data separately and serialize review decisions with a row lock plus an expected revision.

Require human approval even for valid arithmetic. Use integers for money; validate again on the server after edits. Expose submission and inspection through MCP, with approval available in the application API/UI only.

## Consequences

This makes acceptance, recovery and review races testable using a single authority. It grows database backups and returns large job inputs to authorized callers. It does not scale to arbitrary document sizes. The baseline supports fixed invoice layouts; model extraction and OCR need separate evaluation. Logical stages are not a durable workflow DAG. Workspace authentication is insufficient for individual reviewer attribution in a production deployment.
