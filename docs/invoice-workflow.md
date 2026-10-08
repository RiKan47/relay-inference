# Invoice processing

Relay is an inbox for turning invoice documents into reviewed records. An operations user uploads a document, checks extracted fields against source evidence, corrects mistakes, then exports an approved CSV. It never initiates a payment.

```mermaid
flowchart LR
    Browser[Invoice inbox] --> API[Go API]
    Assistant[MCP client] --> MCP[Local stdio adapter]
    MCP --> API
    API --> DB[(PostgreSQL: source + jobs + records)]
    DB --> Worker[Leased Python worker]
    Worker --> Parse[Parse text / PDF]
    Parse --> Extract[Versioned extractor]
    Extract --> Publish[Fenced publication]
    Publish --> DB
    DB --> Review[Human review + validation]
    Review --> Export[Approved CSV]
```

## Try it

```bash
docker compose up -d --build --wait
python3 scripts/invoice_demo.py
```

Open **http://localhost:8088/invoices**. Connect using `relay-demo-local-token`, the development token in `.env.example`. Submit the prefilled example, or choose `examples/invoices/valid.pdf`. The document should reach `needs_review`. Approve it and download its CSV.

Next upload `examples/invoices/mismatched-total.txt`. Subtotal 80.00 plus tax 8.00 disagrees with total 99.00. Approval fails until you correct total to **8800 minor units**. The original extraction remains unchanged; the reviewed record is stored separately.

The demo checks duplicate submission, tenant isolation, blocked export before approval, bad-total rejection, correction, one review audit record, stale-review conflict, and CSV contents. All sample documents are synthetic.

## Guarantees and decisions

- Source bytes, fingerprint, document metadata and the job are inserted in **one PostgreSQL transaction**. Acceptance follows commit. For the 1 MiB limit this avoids a separate object-store consistency problem; it also increases database and backup size. Larger documents belong in object storage with a deliberate upload-finalization protocol.
- The worker parses and extracts within one leased execution. These are logical processing stages, **not independently durable DAG nodes**. A retry repeats the entire document operation.
- Result publication and the transition to review are atomic and fenced by the current lease. Computation can repeat; an obsolete worker cannot publish over a successor or an approved record.
- Monetary values are integers in minor units. The server validates date, supported currency, nonnegative bounded amounts and `subtotal + tax = total` before accepting approval.
- Every result needs human review, including results with no validation issues. Passing checks does not establish document authenticity or accounting correctness.
- Review uses a row lock and expected revision. A concurrent or repeated stale review receives 409. The extraction is immutable; approval/rejection records a separate audit entry. This release permits one final review decision, with no reopening.
- Tenant tokens protect documents, jobs, reviews and exports. Tokens identify a workspace, not an individual reviewer. Per-user identity, roles and SSO are later deployment work.
- CSV export requires approval and neutralizes spreadsheet formula prefixes in vendor and invoice identifiers.

## Current extraction contract

`invoice-rules-v1` is a deterministic baseline for explicitly labeled lines: `Vendor`, `Invoice` / `Invoice number`, `Date`, `Currency`, `Subtotal`, `Tax`, `Total`. Dates use `YYYY-MM-DD`; amounts use a decimal point and at most two decimal places. USD, EUR and GBP are supported. Evidence links each extracted field to a complete source line. Duplicate fields abstain rather than picking one silently.

PDFs must have text, be unencrypted and contain at most 16 pages. Extracted text is capped at 32,000 UTF-8 bytes. There is no OCR or general freeform invoice understanding yet. PDF parsing runs in a subprocess with a 30-second timeout and a 384 MiB Unix address-space limit. The whole PDF worker has a 512 MiB memory limit and one CPU in Compose. Parser failures retry within the configured attempt/deadline bounds; a bad document can end as a failed job. The browser exposes that job state.

The API checks result schema, extractor identity, fingerprint and evidence-line membership. For text input it also compares the extracted text with the saved source. Workers are trusted services; these checks do not independently prove PDF extraction fidelity or the meaning of a field.

The existing MiniLM classification worker remains an optional actual local-model workload. It is not the invoice extractor. A model-based invoice extractor must be evaluated against this baseline before promotion.

## API

All endpoints require `Authorization: Bearer <tenant-token>`.

| Endpoint | Behavior |
|---|---|
| `POST /v1/documents` | JSON `filename`, `media_type`, `content_base64`; requires `Idempotency-Key`; 202 new / 200 replay / 409 changed input / 429 admission limit |
| `GET /v1/documents` | Latest 100 tenant documents |
| `GET /v1/documents/{id}` | Record, extraction, evidence, job state and server validation issues |
| `GET /v1/documents/{id}/reviews` | Durable review audit |
| `POST /v1/documents/{id}/review` | Expected `revision`, `decision` approved/rejected, `note`; approval includes complete `record`; 400 invalid / 409 stale or not ready |
| `GET /v1/documents/{id}/export` | Approved CSV; 409 before approval |

A changed document or intentionally new processing run needs a new idempotency key. Uploads are capped at 1 MiB; UTF-8 text at 32,000 bytes. Document and classification keys use distinct namespaces internally.
