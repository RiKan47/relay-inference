# Transition event ordering

A database sequence gives an allocation order, not a commit order. A consumer that reads event 12 while the transaction holding event 11 is still uncommitted could skip event 11 permanently after advancing its cursor.

The transition trigger takes a transaction-scoped advisory lock before allocating an event ID. This serializes allocation and publication through commit, making the simple ID cursor safe in this implementation. It also introduces a shared write bottleneck. Control-plane benchmarks must include this cost.

Read-only requests and model execution do not take this lock. Heartbeats do not create state-transition events. High-volume deployments should measure this design and consider WAL/CDC-based delivery or explicit consumer acknowledgments rather than silently removing the ordering constraint.
