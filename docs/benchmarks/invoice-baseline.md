# Invoice baseline measurement

Measured on 2026-10-08 on the local two-CPU ARM64 VM. One invoice worker, two execution slots, Go API, PostgreSQL and k6 shared the same host. Inputs were the fixed synthetic text invoice in `scripts/invoice_load.js`, processed with `invoice-rules-v1`. The optional classification model worker was also present but this workload did not use it.

| Measure | Observation |
|---|---:|
| Configured arrivals | 5 documents/second for 30 seconds |
| Completed documents | 151 |
| Correct idempotent replays | 151 / 151 |
| Valid extracted records | 151 / 151 |
| HTTP requests | 997 |
| HTTP failures / dropped iterations | 0 / 0 |
| p95 time from upload to review-ready | 716 ms |
| p95 HTTP request duration | 3.77 ms |

Time-to-review includes polling at 100 ms intervals. The duration metric combines submission, replay and polling requests; it is not pure routing overhead. Scheduling at the duration boundary produced 151 iterations. These are a low-rate baseline with a repeated tiny input, not maximum throughput, general extraction accuracy, sustained-soak evidence, GPU performance or model latency.

The test ran against the invoice/MCP baseline commit recorded in the [machine-readable result](invoice-baseline.json), with uncommitted operations scripts and console-only edits. The load script hash is included. Backend document processing matched that commit.

A separate idle-stack logical backup/restore drill restored 165 documents into a disposable database and matched document fingerprints, extraction data, approved records, revisions and job states. The backup stayed in ignored local artifacts; only its size and manifest digest are published. This proves that local drill, not high availability or remote disaster recovery.

Repeat with the commands in [operations](../operations.md). Increase input diversity, payload size, arrival rate and duration separately; change only one dimension at a time and preserve the configuration and results.
