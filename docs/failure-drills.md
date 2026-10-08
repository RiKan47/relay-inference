# Local failure drills

Drain active demo jobs before running these checks. The destructive runner affects only the local Relay Compose stack: it kills a fixture worker and PostgreSQL and restarts the API. Do not point it at another deployment.

```bash
python3 scripts/http_checks.py
python3 scripts/fault_drills.py
# On the development VM, add --sudo if Docker needs sudo -n.
```

The runner records expired-result rejection, expired-heartbeat rejection, stale-generation rejection after takeover, actual worker SIGKILL recovery, live-worker network partition/reconnect fencing, accepted-job/idempotency recovery across API restart, and committed-result preservation after PostgreSQL SIGKILL/WAL recovery. Raw artifacts record the source commit and dirty-worktree flag. Failed assertions stop the drill rather than printing a successful summary.

These drills establish behavior for the local topology. They do not establish availability during a host failure, database failover, cross-region recovery, or arbitrarily long partitions. A model call may outlive a lease; the fence protects publication rather than preempting compute.
