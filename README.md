# Relay Inference

A durable, multi-worker platform for asynchronous document inference. Submit a classification job, track its progress, and retrieve a versioned result even if a worker dies halfway through execution.

The control plane is written in Go. Python workers run local models. PostgreSQL owns job state, leases, and committed results. Docker Compose provides the local deployment.

## Development

The implementation is being built in reviewable phases. See [the roadmap](docs/roadmap.md) for acceptance criteria and [architecture decisions](docs/decisions/001-durable-jobs.md) for the initial design.

A job may execute more than once after a failure. A lease token fences obsolete workers from committing a result. This distinction is central to the system: durable result publication does not imply exactly-once computation.
