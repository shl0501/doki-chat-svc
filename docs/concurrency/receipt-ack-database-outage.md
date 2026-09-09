# Database unavailable before receipt ACK

Implementation only; no service, Docker, database operation, or live fault has been executed for this scenario.

`replica_fixture --fault control-ack-db-outage --http-replicas 2` reuses the exact committed control-apply/ACK-entry barrier and existing 240-second scenario budget. The original observer disconnects after accepted. Independent reads require canonical dialogue, APPLIED receipt, history, and a still-live exact source claim before any disruption. HTTP fast-path application cannot substitute for the control APPLIED observation.

The helper resolves the runtime-created PostgreSQL container only after matching its random name, 64-character ID, capacity label, pinned image, exact loopback published port, and private password-file mount. All stop/start operations use that same verified ID. No name-based fallback, user container discovery, lease modification, or product change is allowed. Stop has a five-second Docker grace and ten-second CLI bound. Restart is attempted even after an uncertain stop response, with a bounded 30-second readiness check, inside the existing scenario deadline. Runtime retains responsibility for final archive/removal.

Only after the owned container is observed stopped is the target ACK barrier released. A timer or local capacity rejection is insufficient: the actual target ACK must raise the transport error whose cause proves an unexpected HTTP response was received. The exact event/digest and owned control PID are recorded. The database restarts before recovery polling; success requires its exact receipt ACK and source tombstone plus unchanged canonical/turn/history rows. Existing final inventory, end/history, and resource checks still gate the fixture. ACK retry while the original lease remains valid is allowed; duplicate apply is not required.

This is a shared disposable PostgreSQL outage before source ACK. It does **not** demonstrate recovery from an unknown ACK commit followed by response loss. That remains a separate V2 gap. First-failure artifacts remain private and intact. The source transport's fixed error classification is an explicit harness dependency: a changed classification causes failure, not inferred proof.

Cancellation retains and shields the stop task, joins its bounded subprocess work before restart, and shields the ordered cleanup from repeated cancellation. No stop/start overlap is permitted. The original cancellation still propagates after cleanup. Each inspect/stop CLI call is bounded by ten seconds and the remaining shared scenario deadline (the stop path has two inspections and one stop, at most thirty seconds without an earlier deadline).

Offline validation: 52 focused tests, including wrong ownership, wrong boundary/identity, missing actual HTTP failure, effect multiplicity, and barrier release/transport failure. No live correctness qualification is claimed.
