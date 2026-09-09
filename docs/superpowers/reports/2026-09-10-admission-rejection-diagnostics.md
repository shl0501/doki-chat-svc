# Admission rejection diagnostics

The normal-1000 frozen run's main Chat log contains 24 `generation.admission` events, all at active=16, with cumulative rejection counts 1–24. This corrects the earlier inspection of telemetry.jsonl alone: owner-limit rejection was already observable. The request artifact had 25 generation-capacity responses at that inspection; existing events lack a request identifier/time, so an exact one-to-one attribution was not established.

New diagnostics preserve all responses, limits, timeouts and retry behavior:

- `assessment.admission_rejected` records only fixed `rejectionReason` and count=1. Reasons distinguish `sql_lock_timeout` (55P03), `capacity_limit`, `backfill_required`, and `backlog_limit`. A lock timeout does not identify the particular lock, blocker, or root cause. No SQL, exception message/context, arguments or business identifiers are emitted.
- `db.call_rejected` records allowlisted `operationName` (unknown names become `other`), `queue_full` or `wait_timeout`, active futures, waiting callers, and a cumulative count per runner/operation/reason. Counters saturate at one million and have a fixed finite label space. They count rejected pre-submission attempts, including retries; they are not distinct failed user requests. Existing owner admission events remain separate.

Six new behavioral checks failed before implementation. The final focused suite passes 96 tests, including unchanged runner behavior, event validation, fixed reason mapping, unrelated SQL error passthrough, unknown callable/argument privacy, and saturated counters. Lint passes. No live workload or database query was launched for this change.
