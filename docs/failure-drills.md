# Local failure drills

Drain active demo jobs before running these checks. The destructive runner affects only the local Relay Compose stack: it kills a fixture worker and PostgreSQL and restarts the API. Do not point it at another deployment.

```bash
python3 scripts/http_checks.py
python3 scripts/fault_drills.py
# On the development VM, add --sudo if Docker needs sudo -n.
```

The runner records expired-result rejection, expired-heartbeat rejection, stale-generation rejection after takeover, actual worker SIGKILL recovery, live-worker network partition/reconnect fencing, accepted-job/idempotency recovery across API restart, and committed-result preservation after PostgreSQL SIGKILL/WAL recovery. Raw artifacts record the source commit and dirty-worktree flag. Failed assertions stop the drill rather than printing a successful summary.

These drills establish behavior for the local topology. They do not establish availability during a host failure, database failover, cross-region recovery, or arbitrarily long partitions. A model call may outlive a lease; the fence protects publication rather than preempting compute.

Worker readiness has a separate network drill:

```bash
docker compose --profile test-decisions up -d --build --wait
python3 scripts/worker_health_drill.py
```

It disconnects only the development decision-fixture container, waits for its
API-contact marker to expire and health to become unhealthy, restores its network
aliases in a `finally` block, then requires healthy status again. It does not
test model accuracy or replace the stale-publication partition drill above.

An isolated deployment can also exercise a crash of the actual CPU model process
with `scripts/decision_fault.py`. Its [measured recovery](benchmarks/decision-recovery.md)
checks automatic container restart, lease retry and unchanged human approval.
The [sustained-testing guide](sustained-testing.md) documents its arguments and
the longer mixed-load recovery scenarios.
