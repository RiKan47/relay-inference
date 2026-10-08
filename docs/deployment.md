# Deploy on one Linux host

The deployment stack separates credentials and persistent data from a reviewed
application release. It uses a loopback API port, an internal PostgreSQL service,
read-only API/worker filesystems, bounded resources and automatic process restart.
An optional Caddy entry point supplies HTTPS for a configured domain.

```mermaid
flowchart LR
  User[Browser / remote MCP client] -->|HTTPS 443| Edge[Caddy]
  Edge -->|private Docker network| API[Go API]
  Operator[Local operator / SSH tunnel] -->|127.0.0.1:18088| API
  API --> PG[(PostgreSQL volume)]
  Worker[Invoice worker] --> API
  Decision[Optional decision worker] --> API
  Decision --> Cache[Checkpoint cache volume]
```

[Open the static diagram](diagrams/deployment-0.svg).

## First installation

Use a committed checkout and Docker Compose v2. The base inbox needs about 2 CPU
cores and 2 GiB available memory. Allow at least another 4 GiB for the optional
decision container and several GiB of disk for images, weights and retained
documents. These are tested development allocations, not capacity guarantees.

```bash
python3 scripts/deploy.py init
python3 scripts/deploy.py check
python3 scripts/deploy.py up
python3 scripts/deploy.py status
```

Add `--sudo` to helper commands if your account uses passwordless sudo for Docker.
`init` creates ignored `deploy/.env` with independent random database, worker and
owner-workspace credentials, mode 600. It refuses to replace an existing file.
Open that file locally to retrieve the owner token; never copy it into Git or
terminal recordings. Connect at `http://127.0.0.1:18088/invoices`, or tunnel the
loopback port over SSH. PostgreSQL has no published host port.

Image tags use the checkout's 12-character commit. The helper refuses dirty
builds by default. `--allow-dirty` is for local verification and prefixes the tag
with `worktree-`. Application tags identify source, not immutable signed image
digests; base-image tags and unpinned transitive dependencies can change on rebuild.

## Local decision model

```bash
python3 scripts/deploy.py up --decisions
```

Initial setup downloads the pinned checkpoint into a persistent, worker-owned
cache. The model has one execution slot and a 4 GiB container memory limit.
Worker health requires recent authenticated API contact after engine loading;
it expires after 30 seconds without contact. Model startup gets a 300-second
grace period. Adjust `--wait-timeout` when a first download needs longer.
Compose health does not prove model quality or restart an unhealthy running
process automatically; restart policy covers process exits.

## HTTPS on a domain

Point an owned DNS name at the host, allow inbound TCP 80/443, and set
`RELAY_DOMAIN` in `deploy/.env`. Then:

```bash
python3 scripts/deploy.py check --tls
python3 scripts/deploy.py up --tls
```

Only this explicit profile publishes public ports. Caddy blocks `/internal/*`
and `/metrics` at the public edge; workers continue using the internal API.
Certificate data is persisted. A real domain/certificate issuance has not been
tested in this workspace; the Caddy configuration has been validated locally.
Keep all selected profiles (`--tls`, `--decisions`) on subsequent `up` commands.

## Update and rollback

Before upgrading, stop new submissions and take a backup:

```bash
python3 scripts/deploy.py backup --backup-file /secure/location/relay-before-upgrade.dump
# Check out the reviewed new commit, preserving deploy/.env and volumes.
python3 scripts/deploy.py up
python3 scripts/deploy.py status
# Roll back to images already built under a known commit tag:
python3 scripts/deploy.py up --release OLD_COMMIT_TAG --no-build
```

Do not rebuild an old tag during rollback. Retain its images on the host, or
save them to a registry/image archive before image cleanup. The helper prevents
rebuilding a named older release. Database migrations currently add compatible
tables; future incompatible migrations need a separate rollback/restore plan.
The helper does not automate schema rollback or promise zero-downtime upgrades.
`down` stops containers and retains volumes. Never use `down -v` on retained data.

Backup files are created exclusively with mode 600; interrupted failed dumps
are removed. The backup helper produces a logical dump, not a restore guarantee.
The isolated drill below restores to a unique disposable database and compares
every application's table, then drops only that disposable database.

## Repeatable deployment drill

Run against an isolated stack; the smoke command rejects project names without
the `-smoke` suffix because it restarts services. It never removes data volumes.

```bash
python3 scripts/deploy.py init --env-file deploy/.env-smoke --port 18089
python3 scripts/deploy.py up --env-file deploy/.env-smoke --project relay-deploy-smoke
python3 scripts/deployment_smoke.py --env-file deploy/.env-smoke \
  --project relay-deploy-smoke --release "$(git rev-parse --short=12 HEAD)"
python3 scripts/deploy.py down --env-file deploy/.env-smoke --project relay-deploy-smoke
```

The drill checks private ports, read-only containers, PDF/text review/export,
authentication, restart persistence, same-key replay and full-table restore.
It writes a credential-free report in `artifacts/deployment-smoke.json`.
CI runs this drill as well as the development-stack invoice/decision/MCP smoke tests.

The [2026-10-08 local check](benchmarks/deployment-check.json) passed against
release `9288790ca37f` with verification script commit `099656a`. It restored a
21,741-byte logical dump with an identical full application-table manifest.
A fresh optional model cache and actual shadow decision also passed. The worker
readiness network drill passed disconnected/unhealthy and reconnected/healthy.
These are local checks; public certificate issuance and host-loss recovery are
outside their scope.

This is a single-host deployment. Monitor disk growth, failed/queued jobs and
resource limits; completed sources and audits are retained. Host-loss recovery
requires off-host backups. Multi-user identity, database HA, retention and a
tested public hosting target remain separate operating work.
