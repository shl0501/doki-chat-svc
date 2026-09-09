# Durable Call Lifecycle

Status: implementation design, pending integration verification.

## Ownership and compatibility

API owns the business call, durable session/end intent, identity, authorization and result application. Chat owns accepted generation, assessment projection, run admission and deterministic completion. A persisted explicit API command authorizes lifecycle execution. A naturally exhausted run alone does not authorize settlement. Public create201, openingSSE and completed end200 remain unchanged.

The existing API policy may explicitly authorize FINALIZE after observing natural turn exhaustion. Authorization is not restricted to USER_END. Chat must not infer that authorization from its own exhaustion state without receiving the API command.

Existing session creation already persists its immutable request and idempotency key before delivery. Reuse it. No additional session queue is introduced.

## Command acceptance

Add an internal endpoint accepting an immutable operation identity, exact run/character/chapter identity and finite lifecycle action. A command is durably stored before acceptance. Replaying the identical command returns its identity/state; changed identity or action under the same key conflicts. New input admission and command acceptance use the same run lock. Accepted generation retains its right to finish; the command closes *new admission* without prematurely rejecting commits by an already admitted attempt.

Do not freeze a cutoff until all accepted generation attempts are terminal or durably fenced expired. Then freeze once, persist waiting state and return all execution resources. Settlement readiness means the projected contiguous cursor reaches that cutoff. Out-of-order raw assessment completion cannot satisfy it.

## Finite Chat execution

Use existing database pool and bounded synchronous execution. An indexed durable work query owns progress after restart. Command acceptance and assessment projection both make ready work visible; a bounded sweep recovers missed signals. A worker invocation performs a finite state transition, never sleeps inside an assessment barrier and never calls an LLM/voice provider.

The terminal run state and typed completion record commit atomically. Recovery after a rolled-back transition repeats the same deterministic work; recovery after commit finds the same completion. Lock order must agree with current aggregate/run/generation writers and cannot hold a run lock while acquiring a generation-job lock.

## Completion transport

Use a small authenticated HTTP completion feed over the current private service connection, without a broker or new callback address. Consumers claim a bounded number of events with expiring leases and acknowledge exact event/lease identities only after their local transaction succeeds. No global numeric high-water cursor is used: an older transaction committing after a later event cannot be skipped.

Each event carries bounded operational identity and result fields only, never dialogue/history. The API verifies registered owner/run/character/chapter and command identity. Unknown/stale/mismatched events cannot mutate business state. Duplicate delivery after a lost acknowledgement reuses durable local deduplication. Local deduplication and business effects commit together. Reconciliation of already accepted generation references must complete before public call completion.

A consumer that crashes before local commit leaves the event available after lease expiry. A crash after commit but before acknowledgement repeats no effects. Expired acknowledgements cannot retire a newly claimed event.

## Retention and resource bounds

There is at most one canonical terminal completion per run, and command identities are finite per run. Acknowledged operational payloads are compacted; replay identity remains tied to the canonical run/result lifecycle so a late retry cannot create a second run or settlement. Unacknowledged results are retained for recovery rather than silently aged away; their oldest age/count is observable and bounds admission when necessary. Python task/future registries remove completed entries and release memory after actual operation completion, including canceled HTTP observers.

## Rollout

New internal command/result usage is explicitly enabled after both migrations and the Chat endpoint/runner are ready. Legacy synchronous endpoints remain compatible. Once a command is accepted, its durable processing and API result consumer must remain active through rollback until all accepted work is drained. Switching a flag off must not discard or strand accepted work. Before admitting the first command, all API replicas must run the compatible version that understands dispatched operations and drains completions even while its feature flag is off. Complete the compatibility rollout before enabling new commands; do not run an older API worker against accepted new commands. Remote final deployment requires the user's final confirmation.

## Required evidence

Real PostgreSQL tests cover acceptance/generation races, immutable cutoff, assessment gaps and last-wakeup race, transaction rollback, lost response, concurrent claimers, expired leases, stale acknowledgements, duplicate application, end/bind races, FREE close and retention. Same-budget load testing separately evaluates user-visible errors and latency. Existing failures remain historical evidence, and unverified remote/provider/iOS behavior is explicitly out of scope for local qualification.

## Pinned wire contract

- Thin status: `GET /v1/runs/{run_id}/lifecycle-status` requires internal token and member identity, including local auth mode. It returns exactly `runId/characterUid/chapterUid/status/turnLimit/usedTurns/remainingTurns`, with no dialogue hydration; FREE remainingTurns is null, finite remainingTurns is max(turnLimit-usedTurns, 0). Available even with new command admission disabled; response <=16KiB on the bounded lifecycle runner.
- Command: `POST /v1/runs/{run_id}/lifecycle` with `operationId`, `clientActionId`, `commandKind` (`FINALIZE` or `CLOSE_WITHOUT_SETTLEMENT`), `characterUid`, `chapterUid`. Explicit trusted member header and internal token are required. `202` returns exactly `operationId/runId/commandKind/state`; the state is PENDING, WAITING_ASSESSMENT, SUCCEEDED or FAILED. API freezes the request before first dispatch and uses a stable UUID5 operation identity per run.
- Claim: `POST /internal/lifecycle-completions:claim` with integer `limit` from 1 through 20. Require the internal token even in local auth mode, without impersonating a member. Lease is 120 seconds; no global cursor.
- Claim response: `completions` contains operationId, UUID claimToken, integer resultVersion=1, SHA256 resultDigest, userId, runId, UUID characterUid/chapterUid, commandKind and result.
- Result: kind SETTLED or CLOSED; status COMPLETED or ABANDONED; nullable turnLimit; cutoffTurn; assessedThroughTurn; nullable settlement containing outcome PASS/FAIL and reasonCodes; nullable axes. No dialogue/history. For SETTLED, the contiguous cursor must equal the frozen cutoff and the status must be COMPLETED. CLOSED is only ABANDONED finite or COMPLETED gate-less FREE.
- Digest: SHA256 of UTF-8 compact JSON of result, with sorted keys and ensure_ascii=False. Result <=16KiB, total response <=384KiB, bounded request <=64KiB.
- ACK: `POST /internal/lifecycle-completions:ack` receives up to 20 `acks`, each operationId/claimToken/resultVersion/resultDigest. Returns `acked` operation IDs. A stale lease cannot acknowledge an active newly claimed result. Replaying an already committed identical ACK confirms it again, including after result payload compaction.
- API stores pending ACK identity with business effects, retries ACK independently, and compacts the immutable request after application. Lost ACK responses cannot strand the remote completion or repeat business effects.

## Locking decision

A work claim acquires its command-row lease and commits before execution. Finite execution acquires aggregate, run and command locks in that order and revalidates the lease. Never keep a command lock while waiting for an aggregate/run lock. Never acquire a generation-job lock while holding a run lock; existing generation writers use their own job-first order. Readiness can be selected from the durable cursor and command cutoff without introducing a reverse projector-to-command lock edge.

API result application follows member/character pair → call → call intent → run. New Chat command admission serializes the global unacknowledged cap of 10,000 with an advisory transaction lock; exact accepted replay bypasses new-admission rejection. Transient execution failures back off durably, retain admission closure and cannot be converted to acknowledged success.

## Verified deferral release (live backlog correction)

The first reconciliation-backlog run exposed a healthy-retry liveness defect: API committed GENERATION_PENDING with a near-term retry, but the only Chat completion stayed claimed for 120 seconds. A healthy partial reconciliation must not wait for the crash lease to expire. Preserve that lease for actual process loss or unknown failure.

Add `POST /internal/lifecycle-completions:release` under the existing service token and bounded lifecycle executor. Its request is `{releases: [{operationId, claimToken, resultVersion, resultDigest}]}` (1–20 exact ACK-shaped references); its response is `{released: [operationId]}`. No public iOS contract changes. Only an unacknowledged SUCCEEDED command with the exact current, unexpired token/version/digest can be released. In one transaction, clear the completion claim token/deadline and set the existing durable `available_at` to database-now + 1 second. Completion claims filter by `available_at` and order by available time, completion time, and operation identity, so deferred work moves behind already-ready results. No new schema column or in-memory retry timer is required.

Release does not acknowledge or compact a result. An old ACK or release cannot affect a newly claimed token. Repeating a release after its commit may return no match; a lost release response is safe because the database still schedules redelivery. A crash between the API defer commit and release uses the original 120-second recovery lease.

API calls release only after a verified local completion claim has durably deferred for GENERATION_PENDING and released its local lease, including the final transactional pending-reference guard. Unknown identities, active competing claims, already-applied results, cancellation and unclassified exceptions retain the original lease/retry behavior. The API does not sleep or retain a result object until retry. Required regression evidence: real-PG release/reclaim/old-token fencing and fairness; API defer-commit-before-release, no premature business effects/ACK, lost release response, and the live 64-reference backlog scenario.

## Bounded completion receiver parallelism

The first 1,000-call probe also measured a single completion receiver serializing otherwise independent calls (completion apply p95 99ms, claim p95 30ms, plus ACK/DB work). The 300-actor turnover wave reaches roughly 15 ends/second, although its long-term average is lower. One receiver is an artificial throughput limit even when the configured shared execution capacity is four.

Run a fixed number of completion consumer tasks equal to the configured lifecycle execution concurrency. Each still takes one permit from the SAME existing global execution budget before claiming exactly one remote result. Ordinary work and all completion consumers together remain bounded by that budget; no additional database connection/provider/HTTP capacity is allocated. There is no retained completion queue, per-result spawned task, or weighted scheduler. Exact per-operation leases and atomic API deduplication continue to fence concurrent consumers. Shutdown cancels and drains the fixed task group. Validate independent progress, combined concurrency, duplicate delivery, and shutdown before the next same-budget live probe. This removes the serial receiver cap; it does not by itself prove that ordinary End/Session/Check queueing or total service demand fits the 1,000-call target.

All receiver database scans and ACK HTTP work are inside the same shared execution permit. Exactly one designated receiver flushes the durable ACK batch (at the beginning of its iteration and after its own successful apply); other receivers leave committed ACK intents for that receiver. This avoids multiplying duplicate ACK batch traffic. ACK delay is still durable and bounded by polling/available execution, and a process restart rediscovers the intents. Each loop clears both the returned tuple and its last event variable after the finite attempt so completed result objects do not survive into idle polling.

## Healthy Chat drain cadence

The high-100 probe measured Chat completion cadence near 290ms, capped at four completions/second, and acceptance-to-completion p95 14.35s. API application after Chat completion was under one second p95. The background loop's unconditional 250ms sleep after each successful command imposed avoidable delay on already-ready work. In the 1,000-call probe Chat acceptance-to-completion p95 was only 80ms, so this finding does not explain that probe's API queueing and generation admission failures.

Keep one `run_ready(limit=1)` call per iteration and the existing two-thread bounded runner, eight waiters and database pool. After successful completion, yield to the event loop with `sleep(0)` and continue without the positive polling delay. Empty, waiting, failed and exception iterations retain the configured polling brake. Do not drain immediately merely because a command was claimed: transient retry currently makes it immediately eligible, so that would create a hot retry loop. No additional tasks, parallel claims, scheduler or budget are introduced. Regression covers a healthy burst, no-progress/error braking and cancellation with retained synchronous work; repeat the real high-100 and 1,000-call probes with all existing gates.
