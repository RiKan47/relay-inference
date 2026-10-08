# CPU decision-worker recovery

On 2026-10-08, `scripts/decision_fault.py` killed the Python Laya process while a
shadow decision was running. Docker restarted the container automatically. The
expired lease was retried, and attempt two published successfully. Same-key
replay returned the original job; the approved record, revision and immutable
extraction stayed unchanged.

| Observation | Result |
|---|---:|
| Completion after process SIGKILL | 46.176 s |
| Attempts | 1 expired, 2 succeeded |
| Docker restart counter | 0 → 1 |
| Successful attempt inference time | 15.248 s |

The [raw report](decision-recovery.json) records the clean drill source
`f82f71c4fdbacb3d2dfafbaa8352274013f4569c` and application images
`b42fa10009db`. The checkpoint was already cached. The test shared a two-CPU ARM64
VM with mixed invoice load and an event observer. It measures local process/lease
recovery, not model accuracy, peak inference throughput or availability after
losing the host or database.

An initial injector used `docker kill`, which Docker treats as a manual stop and
does not automatically restart. That run needed a manual start. The corrected
injector kills the application inside the container and requires an increased
restart counter; only that corrected run supports the automatic-restart result.

See [the sustained-testing guide](../sustained-testing.md) for reproduction and
the distinction between readiness, restart policy and durable recovery.
