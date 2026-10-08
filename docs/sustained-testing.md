# Sustained load and recovery testing

`scripts/soak.py` runs repeatable invoice traffic against an isolated deployment.
It checks confirmed acceptance, same-key replay, extraction totals, sampled
review/export, persistent canary reads and a final database audit of every
invoice in the run. Raw events, periodic resource samples and reports stay in
ignored `artifacts/`. Credentials are never part of those reports.

## Start a dedicated stack

```bash
python3 scripts/deploy.py init --env-file deploy/.env-load --port 18090
# Optionally lower TENANT_CAPACITY in that restricted file to exercise admission.
python3 scripts/deploy.py up --env-file deploy/.env-load --project relay-load-smoke --decisions
python3 scripts/soak.py --env-file deploy/.env-load --project relay-load-smoke \
  --release "$(git rev-parse --short=12 HEAD)" --seconds 10800 \
  --models --faults --scaling --output artifacts/soak-three-hours
```

Add `--sudo` where needed. Use an existing running image tag for `--release` if
the harness checkout is newer than the application images. The runner verifies
API/worker tags before starting. Reusing an output directory is rejected.
Project names must end in `-smoke`; faults affect only that Compose project.
SIGINT/SIGTERM stop offering work and initiate reconciliation/cleanup.

## Workload cycle

| Phase | Duration | Offered invoices/s | PDF share |
|---|---:|---:|---:|
| Steady | 10 min | 1 | 10% |
| Ramp | 5 min | 5 | 20% |
| Burst | 5 min | 20 for 20 s, then 0.5 for 40 s | 10% |
| Overload | 2 min | 50 | 10% |
| Worker pause | 3 min | 2 | 40% |
| API restart | 3 min | 3 | 20% |
| PostgreSQL crash | 3 min | 2 | 20% |
| PDF-heavy | 5 min | 2 | 80% |
| Recovery | 5 min | 1 | 10% |

Cycles repeat until the run's drain window. Ten percent of completed invoices
also go through review/export. `--models` requests an actual local shadow
decision periodically. `--scaling` alternates one and two invoice workers between
cycles. The default generator has 64 bounded workflows; generator drops and
schedule lag are reported separately from API admission rejection.
PDF and review selection are randomized. `--seed` records an optional selection
seed; timing, admission and generator drops still affect which jobs run. The
summary includes actual accepted text/PDF counts rather than treating configured
shares as observed counts.

`--faults` pauses invoice execution for 70 seconds, restarts the API, and crashes
PostgreSQL with a 15-second outage. The database restart policy is temporarily
disabled to make that outage intentional, then restored. Fault recovery requires
three successive fresh readiness responses. That metric measures API readiness;
invoice completion latency and the final audit check processing recovery.

For a short harness pilot, compress phases with `--phase-scale .02`, set
`--seconds 180 --drain-seconds 15 --fault-hold 3`, and use a fresh output directory.
This tests the runner and fault plumbing, not sustained uptime. CI runs a shorter
fault-free mixed-load check in addition to the existing recovery tests.

## Read the evidence

* **Raw sampled availability:** no retries on liveness/readiness/canary probes.
  Each failed attempt remains in the denominator. Network failure is status 0;
  malformed JSON is -1. This is a sampling measurement, not a production SLO.
* **Time estimate:** sample-and-hold up/down seconds between probe completions,
  with the maximum sample gap recorded. Outage edges are uncertain by that gap.
* **Overload:** 429 means bounded rejection. It is reported separately from 5xx,
  network errors, generator saturation and correctness failures.
* **Latency:** nearest-rank p50/p95/p99 for HTTP operations, time-to-review and
  actual decision inference. Retries are counted rather than hidden.
* **Integrity:** accepted IDs, source fingerprints, totals, approval revisions
  and audit counts are reconciled against persisted SQL records at the end.
  Requests without confirmed responses and additional persisted invoices are
  reported separately; neither is silently declared lost or successful.
  After completion, `scripts/audit_sources.py --run artifacts/soak-three-hours`
  with the same environment/project/release arguments independently compares each
  submission's exact text/PDF fixture with the hashes and stored source bytes.
  It also summarizes recorded extraction wall time by submission phase and input
  format; this excludes API submission, queue waiting and client polling.
* **Resources:** container CPU/memory/I/O, host load, disk space and authenticated
  queue/counter metrics. A disk guard stops the run below 3 GiB free.

The generator, database, API and workers share the same host. Results include
CPU contention and generator limits; they are not an isolated service capacity
ceiling. Fault-injection phases must be separated from ordinary availability when
interpreting the report. These synthetic labeled invoices do not measure arbitrary
invoice extraction quality, OCR, model accuracy, multi-host failover or host-loss HA.

`python3 scripts/summarize_soak.py --run artifacts/soak-three-hours` emits a compact
JSON summary with per-phase counts/latencies, fault-phase versus other availability,
sampled container resources and queue/disk observations. Fault grouping includes
the entire planned fault phase; it is not the exact outage interval. Resource
maxima are sampled values, and replica samples are pooled by service.
Live summaries are provisional: periodic report counters and the growing ledger
can represent different checkpoints. Use the finalized report for comparisons.

For a resource/queue chart, install the optional
`scripts/requirements-analysis.txt` in a virtual environment and run
`python scripts/plot_soak.py --run artifacts/soak-three-hours --output artifacts/soak.png`.
The chart preserves replicas and missing samples, uses a logarithmic memory scale,
and marks planned fault starts. Host disk includes other workspace activity.

After the run, review the report and logs before merging any correction. Stop the
test stack with `scripts/deploy.py down` using the same environment/project/profiles;
it retains data volumes. Do not use volume deletion as benchmark cleanup on an
existing deployment.

## Check a resumable event reader

Run `scripts/event_audit.py` alongside the soak with the same `--env-file`,
`--project`, `--release`, optional `--sudo`, a `--seconds` duration and a separate
new `--output` directory. It retains its cursor across unsuccessful requests,
validates ascending batches, and compares every observed event through the saved
cursor against SQL at the end. Sequence gaps are allowed: rolled-back transactions
and other tenants can consume IDs. This comparison includes earlier jobs in the
tenant and excludes commits after the final cursor. Keep PostgreSQL available for
the final audit and stop the stack only after both drivers have finished.

## Kill the actual model process

`scripts/decision_fault.py` accepts the same environment/project/release arguments
and a new `--output` JSON file. It requires one running decision worker, approves
a synthetic invoice, waits for its real Laya job to begin, then SIGKILLs that
Python process inside that container. The deployment restart policy must recover
the worker. An explicit `docker kill` is treated as a manual container stop and
suppresses automatic restart, so it would test a different recovery path. The drill
requires a later attempt to succeed, correct same-key replay, matching source
provenance and unchanged approval/extraction. Attempt outcomes and recovery time
are recorded. Run during a phase with admission headroom and keep its evidence
separate from the regular soak's planned faults. Model recovery is not a quality
or host-loss availability test.

See Docker's [restart-policy behavior](https://docs.docker.com/engine/containers/start-containers-automatically/)
for manual-stop and process-exit differences.
