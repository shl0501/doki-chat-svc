# Local integration and rollout reference — not release approval

This reference records implemented contracts and remaining gates. It does not authorize deployment, environment changes, migration execution, pushing branches, or flag activation. It does not declare a supported user count. The matched reserved-slot experiment was still running when this document was written; no result is assumed.

## Recorded sources and retained work

| Component | Reference | Scope |
|---|---|---|
| Chat | `27d987df` | Includes generation ownership, receipts/counters/state, session/execution reads, exact terminal-attempt guards, and new PostgreSQL fence tests. |
| API | `e1c483b4441b40ffc0d536e9fa3edea8cdba1ac2` | Includes role separation, receipt recovery/due handling, production socket abort, diagnostics and default-OFF reservation experiment. |
| iOS | `07a76710149c6aee74e901600b1be6e7b6c352bc` | Retained in `/private/tmp/frontend-concurrency-stream-contract-20260910`; prior recovery503/permanentFAILED and RTC connection/reconnect epoch fixes. Original checkout was preserved. |
| Deployments | `2b85b994c6181cc522de8851e4d3903e9d002f82` | Retained in `/private/tmp/deployments-api-protocol-entrypoint-20260910`; local API command uses the production protocol entrypoint. No deployment was executed. |

See [iOS evidence](2026-09-10-ios-stream-contract.md), [voice path limits](2026-09-10-voice-path-contract.md), and [deployment routing audit](2026-09-10-fleet-control-routing-audit.md). Actual device voice playback, vendor RTC/gateway behavior, provider quota and multi-host capacity remain unverified.

## Schema and binary compatibility gates

Chat head is **`0021_generation_recovery_index`**. The additive chain after existing0014 is0015_run_events →0016_session_heads →0017_run_state_delivery →0018_accepted_attempt_index →0019_capacity_accounting →0020_assessment_counters →0021_generation_recovery_index. It adds delivery/capacity ledgers, session heads, producer-backed run-state delivery, scalar accounting/cutover and accepted/terminal recovery indexes. Older0001–0014 migrations are not rewritten by this redesign. [Schema reference](../../deployment/chat-svc-schema.md).

API head is **`070_generation_recovery_due`**. After existing066_chat_lifecycle_commands, the chain is067_chat_run_event_receipts →068_committed_turn_marker →069_run_control_projection →070_generation_recovery_due. These persist exact receipt application/ACK identity, committed history markers, completion cursors and bounded recovery/quarantine ownership.

Supported binary/schema pairs must be checked before serving traffic. These binaries reference the new schema even when behavioral rollout flags are OFF; flags are not a substitute for migration compatibility. Apply additive schemas under an approved maintenance/drain procedure before starting binaries that require them. New Chat migration DDL uses local500ms lock and10s statement bounds; these are transactional, not concurrent-index guarantees. A timeout must leave migration state unchanged and be investigated rather than bypassed. API070 also bounds its DDL; do not assume every historical API migration has the same deadline wrapper.

Old writer overlap is not justified merely because a migration is additive. Accounting cutover must retain exact existing debt/reservations and compatible DB triggers; old readers/writers and semantic versions must be validated against the installed schema. Do not truncate histories, receipts or credits to make a gate pass. New execution-state reads and session heads preserve full dialogue/pinning semantics; they do not impose a FREECHAT history cap.

Application rollback is not schema downgrade. Chat0014 blocks downgrade with unacknowledged lifecycle commands;0015 rejects retained delivery data,0017 active state delivery,0019 retained lifecycle reservations, and0020 accepted credits. API067 and069 require unused receipt/control tables before downgrade, and070 preserves owned recovery/quarantine work. Even ACKed identity tombstones/projections may intentionally prevent downgrade. Retain the compatible consumers, projectors and schema until every required durable effect and ACK is accounted for; do not delete identity records as a rollback shortcut.

## Actual code defaults

These are code defaults, not assertions about deployed environment values.

| Component | Setting | Default |
|---|---|---|
| Chat | `GENERATION_EXECUTION_MODE` | `worker` in bare RuntimeSettings; deployment inline selection is explicit |
| Chat | `RQC_LIFECYCLE_COMMANDS_ENABLED` | false |
| Chat | `RQC_PROCESS_OWNED_GENERATION_ENABLED` | false |
| Chat | `RQC_RUN_EVENTS_ENABLED` | false |
| Chat | `RQC_SESSION_HEADS_ENABLED` | false |
| Chat | `RQC_EXECUTION_STATE_ENABLED` | false |
| Chat | `RQC_GENERATION_FLEET_BUDGET_PATH` | unset |
| API | `API_PROCESS_ROLE` | `combined` |
| API | `API_FLEET_BUDGET_MANIFEST`, `API_FLEET_PROCESS_GROUP` | unset |
| API | `CHAT_STREAM_ENABLED` | false |
| API | `CHAT_STREAM_BOUNDED_RELAY_ENABLED` | false |
| API | `CHAT_HISTORY_BATCH_ENABLED` | false |
| API | `CHAT_LIFECYCLE_COMMANDS_ENABLED` | false |
| API | `CHAT_RUN_EVENTS_ENABLED` | false |
| API | `CHAT_BOUND_RUN_ADMISSION_ENABLED` | false |
| API | `CHAT_EVENT_DRIVEN_RECOVERY_ENABLED` | false |
| API | `CHAT_RECEIPT_RESERVED_SLOT_ENABLED` | false, experiment only |
| API | `API_PROVIDER_CAPACITY_MODE` | `shadow` |

Chat assessment admission policy is database-owned (`off`, `shadow`, `enforce`); its schema default is `shadow`, not a new environment rollout flag. Actual configured policy and legacy debt must be read during an authorized rollout. API event-driven recovery validation requires run-events, lifecycle-commands and batch-history flags. Reserved receipt mode requires at least two control slots. Other rollout ordering below is a reviewed integration gate, not an assertion that every dependency is automatically enforced by Settings.

## Compatible activation sequence from approved plans

1. Establish the exact binary/schema inventory, content pins, original behavior and resource evidence first. Keep new behavior flags OFF while integrating compatible binaries and additive schemas. Preserve failing baseline reports.
2. Verify finite admission and lifecycle acceptance, then process-owned Chat generation plus bounded API relay with compatible clients. Accepted disconnect must detach only observation; provider shutdown, exact terminal commit and counted owner cleanup remain independent. Client same-key/attempt recovery and real socket backpressure are gates before activation.
3. Before enabling delivery publication/consumption, deploy compatible Chat C6 and API A2/A3 to **all** relevant processes. Preserve immutable versioned identity, exact token/digest ACK, old SSE fallback, and both terminal/state arrival orders. API normal fast-path removal is not a prerequisite for initial C7 validation.
4. Enable minimal control/bound-run reads and API A4 event-driven recovery only after receipt/history comparison and recovery correctness pass. A4 removes normal completion polling; it must retain accepted-work recovery and exact cutoff checks. Already accepted work continues consuming/ACKing when flags are disabled.
5. Enable session-head/execution-state paths only after scalar selection, full prompt/ancestor, incremental serialization and projection parity evidence is accepted. Do not treat reduced historical reads as permission to remove dialogue context.
6. Introduce API role separation and replica allocation only through an explicit fleet manifest and fixed-total comparison. Increasing replica count alone is not proof of capacity. Provider, DB, queue-byte, file-descriptor and surge/drain totals must fit declared allocations.
7. Evaluate the reserved receipt slot, if needed, as a separate default-OFF one-factor experiment. Do not combine it with batch ACK, additional consumers, increased limits or a relaxed failure threshold. No production recommendation follows from implementation or unit tests.

This sequence follows [Chat plan](../plans/2026-09-09-concurrency-chat.md), [API plan](../plans/2026-09-09-concurrency-api.md) and [verification plan](../plans/2026-09-09-concurrency-verification.md). Plan checkboxes are not the execution evidence ledger.

## API process and server contract

Use the production entrypoint **`python -m app.server`** (reference only; not executed here). It selects the bounded H11/HttpTools production protocol via `auto_protocol()`. Arbitrary `uvicorn app.main:app` invocation does not establish the same response-abort capability. A process/worker count is a fleet-budget input, not a free multiplier.

- `API_PROCESS_ROLE=http`: serves product routes and bounded local observers; no generation-recovery, receipt, lifecycle completion or finalization control pollers. An observer is still needed to see cross-process call/end progress.
- `API_PROCESS_ROLE=control`: durable control/recovery/receipt workers and protected capacity/health surfaces; no product SSE pool or HTTP observer fanout.
- `API_PROCESS_ROLE=combined`: local-compatible default with both responsibilities. It is not evidence for production replica topology.

Split roles require `API_FLEET_BUDGET_MANIFEST` plus a matching `API_FLEET_PROCESS_GROUP`. Startup checks the actual configured process allocation; manifests must include peak replicas/workers/surge and pool/queue limits. The experiment uses control4/HTTP4/DB6, but these are **test allocations**, not recommended capacity. Code defaults include control2, finalization HTTP4 and observer128; actual configuration must be recorded. Reserved-slot ON partitions existing control capacity into normal(total−1) and receipt1 with the same global waiter bound; idle receipt capacity cannot be borrowed.

## Evidence and unresolved gates

[Default regression ledger](2026-09-10-final-default-regressions.json) records Chat7339 non-PG3379 passing and545 distinct PG tests across an initial run plus a corrected environment supplement. The original missing-pg_dump failure is preserved; this is not one clean full PG run. API corrected full default suite at67dc197 passed1311 with87 skipped; later diagnostics/reservation changes have focused tests and independent review, not an assumed full-suite result at e1c483b.

The new Chat terminal-shortcut fence has eight deterministic tests and independent review. [Fence report](stale-terminal-attempt-2026-09-10/README.md) distinguishes this from the newly added real PostgreSQL tests: the subsequent focused PostgreSQL run passed 24 tests in 13.14 seconds at frozen Chat1bcd6ea5. [Actual PostgreSQL evidence](terminal-attempt-pg-2026-09-10/README.md) records the log hash and precise snapshot scope; this is not a full-suite rerun at that source.

[Normal1000 two-Chat/two-HTTP report](normal1000-final-2-2026-09-10/README.md) remains **FAIL**:1200-second deadline, partial cohort, no final business audit. Runtime cleanup is not call drain. [Rejection attribution](normal1000-final-2-2026-09-10/rejection-paths.md) separates local observer/binding rejection from deadline-shaped responses; cleanup used four concurrent slots, not one globally sequential request.

[Production abort probe](api-bp-production-abort-2026-09-10/README.md) observed delegated production abort, socket closure while held, canonical completion and resource release. Both original strict cases remain **NOT_EXERCISED** for the4.9-second blocked-send criterion; detach cause/age was not recorded. Artificial comment padding is fault injection, not ordinary payload capacity. Earlier real failures remain preserved.

Real voice playback/RTC end behavior, vendor quotas, multi-host operation and all remaining V-BP/V-CAP target gates require their own evidence. Local schema tests, Simulator tests, source reviews and selected smokes do not convert the observed capacity failures into a release approval.

## Subsequent matched trial and fault results

The [matched receipt-slot OFF/ON trial](receipt-slot-pair-2026-09-10/README.md) completed with **both FAIL** at the unchanged1,200-second limit. Within the matched300-call paced cohort, retry-inclusive end p95 was89.072s OFF and49.977s ON; receipt admission rejections were95 and0. Cleanup throughput remained approximately0.95 recorded attempts/s with four lanes, so this is not a1,000-user capacity qualification. Default reservation remains OFF. [Archive audit](../../concurrency/receipt-slot-pair-archive-audit.md) verifies accepted-terminal durability while separately preserving unfinished calls and state delivery.

The [post-apply/pre-ACK control SIGKILL](../../concurrency/post-apply-control-kill-live-evidence.md) passed at Chat1bcd6ea5/APIe1c483b: natural lease expiry, exact duplicate replay, unchanged domain effects and exact ACK. This is an eight-call correctness case, not residual capacity. The subsequent owned-DB-outage case exercised the intended ACK failure and recovered exact ACK/effects, but its overall run failed when an assessment remained unfinished at the first end deadline. That [raw FAIL](../../concurrency/ack-db-outage-first-failure.md) is preserved; eventual assessment recovery was not observed before teardown. [Remaining cleanup delay analysis](../../concurrency/cleanup-polling-hypothesis.md) separates measured throughput from the still-unconfirmed polling hypothesis.

The [subsequent eventual-recovery observation](../../concurrency/ack-db-outage-eventual-recovery.md) at frozen Chat8e8d8b29/APIe1c483b retained the initial end failure and overall exit1/FAIL. Within the unchanged240-second case budget, the exact assessment changed from RUNNING/claim1 to DONE/claim2 after the original120-second expiry, released its credit and advanced its cursor. The repeated end and all final canonical/history/inventory audits succeeded; owned cleanup completed. These observations close the previously unobserved recovery horizon for this case, not its first-request latency failure or any capacity gate.
