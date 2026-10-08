# Roadmap

Each phase is implemented on a pushed branch and merged into main after its checks pass.

1. **Durable control plane:** tenant-scoped job submission, request idempotency, bounded admission, worker leases, fenced result commits, retries, cancellation, and expiry. Integration tests must race actual PostgreSQL transactions.
2. **Inference workers:** independent Python workers, heartbeats, bounded parallelism, model version reporting, local CPU model execution, and reproducible classification examples.
3. **Product workflow:** browser job console, batch evaluation against a labeled dataset, result provenance, rejection of invalid model output, and quality/latency reports.
4. **Failure recovery:** worker kill/restart, lease takeover, stale completions, API restarts, database restart and retry exhaustion. Save machine-readable drill results.
5. **Performance and operations:** k6 admission/idempotency tests, throughput and queue-delay measurements, metrics, load shedding, deployment/runbook checks and a sustained soak runner.
6. **Release:** clean Docker setup, CI integration checks, walkthrough, measured guarantees/limits, dependency review and reproducible release artifacts.

Completion means repeatable workflows, meaningful failure tests and reviewed operational documentation. Features and throughput targets are not claims until verified. Capacity measurements distinguish control-plane overhead from actual model inference.

Optional later work: GPU workers, autoscaling, object storage, a highly available database deployment, external model providers and load tests on separate machines. These are not part of the initial guarantees.

## Available hardware

Initial deployment uses this two-CPU ARM64 VM. An RTX 5070 laptop is available for a later worker deployment; its OS, VRAM and driver/runtime compatibility are not yet recorded. GPU execution is not part of the current measurements. The selected product is an invoice-processing inbox. Classification remains a separate starter workload and quality fixture. Invoice milestones add durable text/PDF input, evidence-backed baseline extraction, validated human review, approved export and a tenant-scoped MCP adapter. Model-based extraction and OCR remain future milestones requiring quality evaluation.
