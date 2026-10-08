# Sustained-load checkpoint — 2026-10-08

The run was stopped at the user's request after 5,920.211 seconds (98.7 minutes).
The requested 9,460-second schedule was not completed. This is a checkpoint,
not a completed endurance qualification or a production availability claim.

## Verified results

- 20,301 confirmed accepted invoices; all eventually succeeded. SQL found
  20,302 persisted invoices including the approved canary, no confirmed missing
  invoices, and no extraction or approval-record mismatches.
- Independent SHA-256 checks matched each persisted text/PDF source to its
  submitted fixture and stored bytes.
- The event observer's 64,133 events matched SQL through cursor 64,195, with
  zero missing, unexpected, or latest-state mismatches. This includes earlier
  pilot jobs; events after the observer's saved cursor are outside the check.
- Six planned fault injections recovered: invoice-worker pause, API restart,
  and PostgreSQL crash, each repeated in two cycles.
- A separate real CPU decision-worker process crash recovered through automatic
  container restart and lease retry in 46.176 seconds; see
  [decision recovery](decision-recovery.md).

## Shutdown caveat

The original runner reported one accepted job unfinished during immediate
SIGTERM shutdown, producing two audit errors for that same job. A subsequent
independent SQL check found that job succeeded and all accepted invoices were
present. The original report is preserved under local artifacts; the follow-up
[reconciliation](soak-checkpoint-stop-reconciliation.json) preserves its errors.
The harness's normal drain was interrupted, so its exit status was unsuccessful.

## Scaling observation

Matched 120-second overload phases offered 6,000 requests each. One worker
accepted 1,890; two workers accepted 3,241. Remaining requests were rejected by
capacity controls. Completed burst phases accepted 1,945/2,100 with one worker
and 2,100/2,100 with two. This single shared two-CPU host experiment is evidence
of improved acceptance under these conditions, not linear scaling or maximum
throughput. Invoice extraction throughput is distinct from LLM inference.

## Reproduction and boundaries

Backend images: `b42fa10009db`. Soak driver at start:
`6435662015f0c1666ebed8cdeda7a092f6f6ef17`. Independent source audit:
`d701a17c49c86b1a29a7ce91c87201ca10c7cded`.
See [sustained testing](../sustained-testing.md) for commands and interpretation.
The isolated test containers were stopped; persistent volumes and local raw
artifacts were retained. The regular development deployment was left running.

A longer completed soak, repeated independent performance trials, database HA,
GPU measurements, real customer accuracy, and public cloud operation remain
unverified. Shadow decisions remain advisory and never approve invoices.

Evidence: [source audit](soak-checkpoint-source-audit.json),
[event comparison](soak-checkpoint-events.json).
