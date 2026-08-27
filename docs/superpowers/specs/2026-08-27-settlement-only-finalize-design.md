# Settlement-Only Finalize and Ten-Turn Chapters Design

**Date:** 2026-08-27  
**Status:** Approved design  
**Services:** `relationship-quest-chat` (chat-svc), `api-server`

## 1. Goal

Make `POST /v1/runs/{runId}/finalize` a settlement-only internal operation:

- it waits for all assessments through the frozen cutoff;
- it deterministically decides `PASS` or `FAIL`;
- it does not generate or persist a synthetic user terminal utterance;
- it does not generate, persist, or dispatch a final character utterance;
- it is called by `api-server` after the tenth ordinary turn becomes visible;
- every authored chapter in the three-slot journey uses a code-owned limit of ten.

This is a two-service change, but implementation is deliberately phased. Chat-svc is implemented and verified first. Api-server work starts only after its currently active worktree is available.

## 2. Scope

### 2.1 In scope

- A code-owned ten-turn limit shared by every authored character chapter in the
  three-slot journey.
- Settlement-only `/finalize` behavior in chat-svc.
- Removal of turn-limit-triggered automatic settlement from ordinary-turn paths.
- State-based finalize retry and recovery without a new queue or webhook.
- Successful-chapter carryover made solely from committed ordinary dialogue when settlement has no terminal dialogue pair.
- Api-server detection of the last ordinary output through its existing polling path.
- Background finalize scheduling, in-process deduplication, and next-request recovery in api-server.
- Tests, logs, deployment ordering, and rollback ordering for both services.

### 2.2 Out of scope

- New webhook or SSE consumption from chat-svc to api-server.
- A distributed finalize lock or durable api-server retry queue.
- New service-to-service authentication dedicated to `/finalize`.
- A content revision release solely to change turn limits.
- Removal of the legacy `ttsClientId` request field in this release.
- Broad removal of evaluation-only or legacy explicit terminal-routing facilities. Product traffic continues to use ordinary messages plus api-server-owned `/finalize`.

## 3. Ownership and source of truth

### 3.1 Finalize caller

`/finalize` is an api-server-owned internal operation by convention. Mobile, web, and other ordinary clients do not call it. The existing internal-token boundary remains unchanged for this minimal implementation; no new caller-specific authorization is introduced.

### 3.2 Turn-limit source of truth

Chat-svc owns one limit because all three journey slots use the same budget even when
characters author different chapter IDs:

```python
CHAPTER_TURN_LIMIT = 10
```

Runtime contracts, parsed chapter definitions, catalog projections, and run DTOs use
this constant. This is intentionally not keyed by chapter ID: character packs such as
Wang Dagyeong use authored IDs including `WANG_FIRST_MEETING_NIGHT_STORE`, while still
occupying the same three journey slots.

The existing chapter-definition `runtime.turnLimit` field remains readable for schema compatibility but is not authoritative and does not determine serving behavior. This release does not publish replacement content revisions. A later schema cleanup may remove the compatibility field after all producers stop writing it.

## 4. End-to-end flow

The production message path remains asynchronous:

1. Api-server calls chat-svc `POST /messages` for an ordinary user message.
2. The generation worker authors and commits the character reply.
3. Chat-svc exposes the committed reply through its existing run/event surfaces and eventually marks output ready.
4. Api-server's existing polling loop observes the new character reply.
5. When the run projection reports `remaining == 0`, api-server returns the tenth reply to the user immediately and schedules finalize in the background.
6. Chat-svc `/finalize` freezes or reuses the settlement cutoff and waits until assessment projection reaches it.
7. The deterministic settlement judge returns `PASS` or `FAIL` from the accumulated ledgers.
8. Chat-svc marks the run `COMPLETED` without adding a terminal user or character message.
9. Api-server mirrors the resulting axes through its existing affinity accumulation path.

There is no new event push. The existing run polling result is the last-turn signal.

## 5. Chat-svc state machine

### 5.1 Ordinary turn-limit transition

The tenth ordinary dialogue turn is committed normally. The run changes from `ACTIVE` to `RESOLVING` and freezes `settlement_cutoff_turn = 10`.

Ordinary-turn code must not call the settlement judge at this point. In both inline and enqueue assessment modes, reaching the turn limit means "input closed, waiting for finalize," not "automatic no-proposal failure."

The tenth reply remains visible even though the run is no longer usable for another message.

### 5.2 Finalize from `ACTIVE`

Api-server may also finalize a partially used run when closing a prior call. For an `ACTIVE` run, `/finalize`:

1. freezes the current ordinary-turn count as the cutoff;
2. transitions the run to `RESOLVING` before waiting;
3. treats the API command itself as the chapter's terminal action;
4. waits for assessment through that cutoff;
5. settles and completes without dialogue generation.

Zero-turn runs continue to be avoided by api-server's existing reset guard. If called directly, the deterministic readiness rules decide the result; no synthetic evidence is introduced.

### 5.3 Finalize from `RESOLVING`

A `RESOLVING` run reuses its durable cutoff. This covers:

- a ten-turn run awaiting its first finalize;
- a prior finalize that timed out at the assessment barrier;
- a process crash after the transition but before settlement persistence;
- an api-server process restart that lost its in-memory task registry.

The retry waits again and persists exactly one deterministic settlement.

### 5.4 Finalize from `COMPLETED`

Finalize is state-idempotent. A completed run returns its current run DTO and stored settlement without rerunning the judge or invoking providers. Exact `clientActionId` replay storage is no longer tied to a terminal dialogue row; completion state and settlement digest are the replay authority.

Different action IDs presented after completion also observe the same stored result. They cannot create another transition.

## 6. Settlement semantics without terminal dialogue

The `/finalize` command represents the user's terminal action for gate evaluation even though no natural-language utterance is authored. The judge continues to evaluate, in order:

1. terminal blockers;
2. presence of the terminal command;
3. any configured phase gate;
4. the chapter-specific topic-ledger prerequisite;
5. positive meaningful-turn and reason-diversity readiness;
6. pass when every gate clears.

`requiredCharacterAct` remains a machine decision (`ACCEPT`, `ACCEPT_WITH_CONDITION`, `DEFER`, or `DECLINE`). It is returned for compatibility and diagnostics but is not verbalized.

No terminal message is inserted into the dialogue transcript. No objective evidence is fabricated from an API command or an unspoken character act. Contract completion metadata may describe the machine resolution, but evidence ledgers remain grounded only in committed dialogue and assessment output.

## 7. Successful carryover

A completed PASS run still produces a carryover archive. For settlement-only completion, the archive contains only contiguous ordinary user/assistant message pairs.

The archive rules remain:

- the run must be `COMPLETED`;
- settlement must be `PASS`;
- settlement target stage must match the contract;
- ordinary turn numbers must be contiguous;
- the archive must contain at least one complete pair.

Legacy explicit-proposal completions may continue to include their terminal proposal/dialogue pair until that separate path is retired. The archive projector supports both shapes without inventing missing messages.

## 8. HTTP contract

### 8.1 Request

`POST /v1/runs/{runId}/finalize`

```json
{
  "clientActionId": "stable-retry-key"
}
```

`clientActionId` remains required and bounded. The legacy optional `ttsClientId` field remains accepted for compatibility but is deprecated and ignored by settlement-only finalize.

### 8.2 Success response

The existing run DTO shape remains, with these terminal values:

- `chapter.status = "COMPLETED"`;
- `evaluation.phase = "TERMINAL"`;
- `settlement.outcome` is `PASS` or `FAIL`;
- settlement reason codes, metrics, digest, required act, target stage, and next chapter remain available;
- `unlockedChapterId` is populated only for PASS when a successor exists;
- `messages` contains committed ordinary dialogue only for settlement-only completion;
- `userFinalMessage` is absent;
- `characterDialogue` is absent;
- `reaction` may remain as non-dialogue settlement metadata.

### 8.3 Errors

- `409 GENERATION_IN_PROGRESS` while ordinary generation is still active.
- `503 FINAL_BARRIER_TIMEOUT` when assessment does not reach the cutoff in time. The run remains resumable and `turnUnchanged` reflects that the resolving transition may already be durable.
- Existing ownership-hiding 404 behavior remains unchanged.
- `USER_FINAL_MESSAGE` and `FINAL_DIALOGUE` generation failures disappear from the settlement-only finalize path because those providers are not invoked.

## 9. Api-server orchestration

### 9.1 Poll ordering

Api-server must inspect newly committed dialogue before classifying the run as unusable. Each polling iteration follows this order:

1. fetch the current run DTO and derive character lines;
2. if the character-line count increased, retain the new lines and inspect `remaining`;
3. only when no new line appeared, use run status and remaining turns to decide whether to stop waiting and fall back.

This prevents the tenth committed reply from being discarded merely because the same projection is already `RESOLVING`.

### 9.2 Background task registry

Api-server keeps a process-local registry:

```text
(member_id, character_id) -> active finalize task
```

When the tenth reply is observed, api-server schedules one task if no live task exists. It then returns the reply without awaiting settlement.

The task calls chat-svc finalize and then the existing affinity accumulation path. The existing `affinity_base` is cleared on first settlement, making duplicate successful callbacks harmless.

### 9.3 Recovery

`ensure_run()` first awaits any live finalize task for the user-character pair. It then reads journey/run state.

If no live task exists but a run is `RESOLVING` or otherwise unusable with no completed settlement, `ensure_run()` calls finalize synchronously, mirrors affinity, refreshes journey state, and opens or resumes the appropriate next run.

Background failure only emits a log. There is no immediate retry loop. The next `ensure_run()` is the recovery driver.

Process-local deduplication is an optimization, not the correctness boundary. Concurrent api-server instances may call finalize simultaneously; chat-svc settlement idempotency is authoritative.

## 10. Observability

Api-server records:

- finalize scheduled;
- finalize completed;
- finalize failed;
- finalize recovered by `ensure_run()`.

Chat-svc records settlement completion with run ID, outcome, bounded reason codes, cutoff turn, and barrier wait duration. Neither service logs user dialogue, assessment evidence, provider payloads, or secrets in these events.

Existing alerting for assessment backlog and `FINAL_BARRIER_TIMEOUT` remains applicable.

## 11. Failure and race analysis

| Situation | Required result |
|---|---|
| Tenth output is committed before assessment | Api-server returns the output; finalize waits at the barrier. |
| Api-server checks run usability after turn ten | It reads the new line first and does not discard it. |
| Two requests schedule finalize in one process | The task registry starts one live task. |
| Two api-server instances call finalize | One durable settlement wins; both observe the same completed result. |
| Finalize times out | Run remains `RESOLVING`; next `ensure_run()` retries. |
| Api-server restarts after returning turn ten | Task registry is lost; next `ensure_run()` discovers and finalizes the run. |
| Chat-svc restarts while waiting | Durable cutoff and resolving state allow retry. |
| Finalize response is replayed | No providers or duplicate settlement run. |
| Affinity accumulation is repeated | Cleared `affinity_base` makes the second accumulation a no-op. |
| A client sends an eleventh message | Chat-svc rejects it because the run is not `ACTIVE`. |

## 12. Test strategy

### 12.1 Chat-svc

Tests must cover:

- all authored chapters for Han Seoyun, Wang Dagyeong, and Moon Haewon resolve to the
  shared ten-turn code constant;
- contracts, catalog DTOs, and run DTOs ignore authored compatibility values for serving;
- the tenth ordinary turn commits dialogue and enters `RESOLVING` without settlement;
- no-proposal automatic settlement is absent in inline and enqueue paths;
- finalize from `ACTIVE` and `RESOLVING` waits through the exact cutoff;
- deterministic PASS and each relevant FAIL gate remain intact;
- user-final, final-dialogue, output-safety-for-final, and TTS collaborators receive no finalize calls;
- settlement-only responses omit both final dialogue fields;
- PASS archive uses ordinary pairs only;
- barrier timeout followed by retry uses the same cutoff;
- completed finalize replay returns the same digest;
- in-memory and PostgreSQL persistence can rehydrate and resume `RESOLVING` runs;
- active generation still blocks finalize.

### 12.2 Api-server

Tests must cover:

- polling reads a newly committed tenth line before checking usability;
- the tenth line is returned without waiting for finalize completion;
- only one live task is scheduled per member-character pair;
- `ensure_run()` waits for a live task;
- `ensure_run()` recovers a stranded `RESOLVING` run after task loss or failure;
- successful finalize still calls affinity accumulation;
- repeated accumulation is a no-op after `affinity_base` is cleared;
- non-terminal turns do not schedule finalize;
- chat-svc failures continue to fall back according to the existing product behavior.

## 13. Implementation phases

### Phase A: chat-svc first

Implement and verify the source-of-truth limit, state transition, settlement-only finalize, response projection, carryover, persistence recovery, and chat-svc tests. Do not modify api-server in this phase.

Phase A is independently safe with the current api-server: its existing `ensure_run()` already discovers unusable runs and calls finalize, although the tenth-turn response timing improvement waits for Phase B.

### Phase B: api-server later

Start only after the api-server worktree currently in use is available. Implement poll ordering, background scheduling, recovery coordination, logs, and api-server tests.

The implementation plan must preserve this phase boundary. Api-server tasks remain explicitly deferred rather than being executed in parallel with Phase A.

## 14. Deployment and rollback

Deploy chat-svc first, verify settlement-only finalize and ten-turn projections, then deploy api-server. Deploying api-server first could cause it to call the old finalize implementation, which would still generate terminal dialogue.

Rollback in reverse dependency order:

1. rollback api-server;
2. rollback chat-svc.

No database migration or new infrastructure is required by this design.

### Accepted ambiguity from having no migration

A settlement-only completion is stored as a `COMPLETED` run with a settlement row and
no `final_proposals` row and no FINAL dialogue row. The pre-existing representation of
a turn-exhausted no-proposal FAIL is the same shape, and no column distinguishes the
two. Nothing durable therefore records *which* command completed a run; only what the
run contains.

This is accepted rather than fixed, for two reasons. Adding a discriminator column would
be a migration whose only consumer is a historical question the product does not ask,
and it would still need a backfill that guesses the answer for every run already stored.
Reading the settlement is sufficient for every decision the code actually makes: the
outcome drives progression, and the archive projection reads the dialogue rows that
exist rather than inferring which path wrote them.

The cost is real and bounded. A legacy record missing both terminal fields cannot be
told apart from a settlement-only completion, so any future analysis that wants to
count "chapters closed by the finalize command" cannot answer it from storage alone and
must use the `chapter.finalized` operational event, which is retained on log terms
rather than durably. If that question ever becomes a product requirement, it needs its
own migration and an explicit decision about unresolvable historical rows — not an
inference layered on this shape.

## 15. Acceptance criteria

The change is complete when:

1. new runs expose a maximum of ten ordinary turns for every authored chapter in the
   three-slot journey;
2. the tenth character reply reaches the user;
3. no automatic turn-limit settlement occurs before `/finalize`;
4. `/finalize` waits for assessment and returns a deterministic settlement without any generated terminal dialogue;
5. PASS progression and ordinary-dialogue carryover still work;
6. retries and restarts recover from durable `RESOLVING` state;
7. api-server returns the tenth reply immediately and finalizes in the background;
8. all required chat-svc tests pass before api-server implementation begins;
9. api-server implementation starts only after its active worktree is released.
