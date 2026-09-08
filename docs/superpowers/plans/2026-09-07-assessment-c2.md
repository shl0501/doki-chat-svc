# C2 — Durable assessment results and ordered projection

The user approved continuing C2 with `go`, following C1. This implements the C2 slice of `2026-09-07-chat-capacity-100-to-1000.md`; C3/C4 and production capacity gates remain separate. Use the existing linked worktree and preserve its C1 changes. No deployment, commit, or push is part of this task.

## Contract and concurrency decisions

1. Add immutable `runtime.assessment_results`, keyed by run, turn and assessor version. Store the validated assessment, exact input fingerprint, immutable content reference, rule set pin, accepted claim version and timestamp. The fingerprint hashes the actual assessment prompt input and immutable pins, never accumulated relationship state. Trusted internal storage checks the pins, committed turn and fingerprint format; it does not rebuild lineage under a write lock.
2. Add one `runtime.assessment_projection_jobs` row per run with requested/processed versions and a retry timestamp. A fenced result transaction stores the raw result, marks its inference job DONE and increments requested version atomically. An identical replay by the same accepted claim is a no-op. Different payload/provenance conflicts; other claims cannot replay completion.
3. Keep canonical `turn_assessments` and existing snapshot readers unchanged. A pure projector uses explicitly pinned relationship rules and only applies contiguous results. The storage transaction locks projection job → aggregate → public run cursor, rehydrates current state, invokes the pure callback, and atomically appends results/events and advances both cursor copies. No provider or external I/O runs in this transaction.
4. Result storage locks inference job → projection job and never locks aggregate. Projection never locks inference jobs. A concurrent result store increments requested version after a locked projection, so dirty work cannot be lost.
5. A raw-result gap leaves the projection row dirty with a bounded retry delay. Callback failure rolls back all projection writes and postpones the durable job. This permits sweep recovery without in-memory notifications and also detects a gap subsequently filled by a legacy writer. Old inference binaries must nevertheless drain before the result-first role is enabled because old API admission counts DONE differently.
6. Backlog admission counts inference jobs beyond the public assessed cursor, including DONE results awaiting projection and FAILED gaps. The existing threshold of three remains; replacement belongs to C4. Finalization continues to use the assessed cursor and cutoff.
7. Each worker has one additional bounded projection executor independent of its K inference slots, renewal threads and control executor. It polls durable projection work even with no inference jobs. `run_once` drains the current finite inference batch and performs a final bounded projection sweep. Worker restart does not regenerate already stored results.

## Shared interfaces

The existing `ports/chapter_run_repository.py` defines `StoredAssessmentResult(turn_no, assessment, assessor_version, relationship_rule_set_version, input_fingerprint, content_ref)` and `AssessmentProjectionOutcome(run_id, assessed_through_turn, projected_turns, pending_gap)`. Consolidation preserves this repository's rule that ports may import only domain and standard-library modules.

Repository methods:

- `store_claimed_assessment_result(run_id, *, result, claim_version) -> bool`: True on new commit, False on an exact accepted replay.
- `pending_assessment_projection_runs(*, batch: int) -> tuple[str, ...]`: bounded, oldest due dirty work.
- `project_assessment_results(run_id, *, projector, retry_delay_seconds: float = 1.0) -> AssessmentProjectionOutcome | None`: skip locked/not-due/clean; callback `(PersistedRun, tuple[StoredAssessmentResult, ...]) -> ChapterSnapshot`; transaction owns retries and gap delay. Callback exceptions remain visible to the worker after durable retry scheduling.

## Implementation and verification sequence

1. Write failing contracts for raw durability, immutable provenance, stale claim rejection, same accepted replay, reverse arrival, missing/FAILED gaps, backlog and projection rollback. Add pure projector/fingerprint tests.
2. Implement port types, immutable input fingerprint and pure pinned-rule projector; implement matching in-memory and PostgreSQL APIs and additive migration. The original C2 branch called it `0008_assessment_projection` after `0007_authoring_workspace`; after reintegration with the voice-ID rename, the delivered chain is `0008_run_voice_id` followed by `0009_assessment_projection`.
3. Replace worker inline projection with raw result storage. Add a bounded independent projection loop, typed operational events and recovery tests proving zero provider calls after a stored result survives worker failure.
4. Verify PostgreSQL cross-process ownership, result-commit/crash/restart, projection serialization, fresh snapshots, concurrent result arrival and legacy gap completion in an isolated temporary database. Update existing orchestration spies to the new boundary, retaining legacy repository contracts.
5. Run serving lint, full non-PG tests and full isolated PostgreSQL migration/test gate. Have an independent agent review concurrency, compatibility and scope. Fix actionable findings and document evidence, rollout/drain and rollback limits.

## Acceptance

No LLM call is needed to recover a committed raw result; a failed projection cannot change inference DONE or lose dirty work. Turn 3 cannot advance the cursor past a missing turn 1/2. Projection and finalization retain their existing public state/cutoff semantics. The migration matches runtime metadata on a fresh database. Local deterministic evidence is not a claim of 100/1,000 real voice calls.

Review refinement: explicit `ABANDONED` cancels state application. The projector acknowledges its durable request without changing relationship state or cursor, retaining raw results for audit. A worker that loads an already abandoned run terminates the claimed inference job before calling the model, using the existing terminal-failure classification. A call already in flight may store its immutable result; the cancellation disposition prevents an endless projection retry. Unexpected completed-run gaps are not treated as cancellation.
