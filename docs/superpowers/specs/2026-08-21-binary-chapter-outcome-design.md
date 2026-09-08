# Binary Chapter Outcome Design

Date: 2026-08-21
Status: implemented, current (`ChapterOutcome = PASS | FAIL`). Index audit 2026-09-07.


## Purpose

Relationship Quest currently models a completed chapter as `PASS`, `HOLD`, or
`FAIL`. The product only needs to know whether the player cleared the chapter.
The narrative distinction previously carried by `HOLD` already belongs to the
character act (`DEFER`, `DECLINE`, or no act) and the settlement reason codes.

This change makes chapter outcome binary throughout the active product:

```text
ChapterOutcome = PASS | FAIL
```

Every `FAIL` ends the current attempt and allows the player to retry the same
chapter. No chapter outcome permanently ends the playthrough.

## Goals

- Make chapter clearance a binary `PASS | FAIL` decision.
- Convert every existing `HOLD` result to `FAIL` without losing its narrative
  response or diagnostic reason.
- Make every failed attempt retryable.
- Remove `HOLD` vocabulary from executable code, authored chapter definitions,
  API contracts, persistence, Golden datasets, and evaluation logic.
- Preserve the semantic distinction between defer, decline, and no response act.
- Reinitialize storage and published content under the binary contract.

## Non-goals

- Changing any pass threshold, prerequisite, blocker, proposal route, or turn
  limit.
- Changing character dialogue policy or the prose shown for defer and decline.
- Adding permanent game-over behavior or a non-retryable failure mode.
- Rewriting historical design plans, completed evaluation reports, or archived
  run artifacts. They remain historical records of the contract in effect when
  they were produced.
- Preserving existing user runs, settlements, content pins, or published content
  rows. The product has no user data that must survive this change.
- Providing a rolling-deployment or deserialize-time compatibility layer for
  `HOLD`.

## Product Semantics

`ChapterOutcome` answers only one question: did this attempt clear the chapter?

| Outcome | Meaning | Completion action |
|---|---|---|
| `PASS` | The chapter objective and every gate were satisfied. | `ADVANCE_TO_NEXT_CHAPTER` |
| `FAIL` | At least one gate was not satisfied in this attempt. | `RETRY_CHAPTER` |

The final character response remains independent of outcome:

| Situation | Outcome | Character act |
|---|---|---|
| Proposal is too early | `FAIL` | `DEFER` |
| Relationship readiness is insufficient | `FAIL` | `DEFER` |
| Required disclosure is absent | `FAIL` | `DECLINE` |
| Terminal blocker exists | `FAIL` | `DECLINE` when a proposal exists, otherwise no act |
| Turn limit is reached without a proposal | `FAIL` | no act |
| Every gate passes | `PASS` | Chapter contract's pass act |

This separation prevents an outcome enum from carrying dialogue semantics. The
UI may render a `FAIL + DEFER` result more gently than `FAIL + DECLINE`, but the
wire outcome remains `FAIL` in both cases.

## Domain Model

### Outcome and completion action

Remove `ChapterOutcome.HOLD` and `ChapterCompletionAction.END_RUN`.

```text
ChapterOutcome = PASS | FAIL
ChapterCompletionAction = ADVANCE_TO_NEXT_CHAPTER | RETRY_CHAPTER
```

Both the serving `ChapterSettlementJudge` and the legacy/evaluation
`ChapterJudge` must enforce these invariants:

- `PASS` always has `ADVANCE_TO_NEXT_CHAPTER`.
- `FAIL` always has `RETRY_CHAPTER`.
- Only `PASS` can set a target stage, next chapter, or unlocked objective.
- A character act is not inferred from a binary outcome.

### Gate contract vocabulary

Rename fields that encode the removed outcome in their names:

| Current Python field | New Python field |
|---|---|
| `PhaseGate.hold_reason_code` | `PhaseGate.failure_reason_code` |
| `GateTable.hold_readiness_code` | `GateTable.readiness_failure_code` |
| `GateTable.hold_no_proposal_code` | `GateTable.no_proposal_failure_code` |

The gate ordering and thresholds do not change. Only the outcome and vocabulary
of previously held branches change.

### Reason codes

Rename the active reason-code catalog as follows:

| Current code | New code |
|---|---|
| `HOLD_BEFORE_SHOW` | `FAIL_BEFORE_SHOW` |
| `HOLD_RELATIONSHIP_READINESS_UNMET` | `FAIL_RELATIONSHIP_READINESS_UNMET` |
| `HOLD_NO_USER_PROPOSAL` | `FAIL_NO_USER_PROPOSAL` |

Existing `PASS_*` and `FAIL_*` codes are unchanged. No generic compatibility
alias accepts the removed codes after migration.

## Authored Chapter Definitions

Increment the authored definition wire contract from `chapter-definition-v1`
to `chapter-definition-v2`. Replace the executable chapter-definition catalog
with newly issued v2 revisions and issue new quest revisions that pin them.

| v1 JSON field | v2 JSON field |
|---|---|
| `phaseGate.holdReasonCode` | `phaseGate.failureReasonCode` |
| `gate.holdReadinessCode` | `gate.readinessFailureCode` |
| `gate.holdNoProposalCode` | `gate.noProposalFailureCode` |

The v2 parser accepts only the new exact field set. It rejects v1 documents and
`hold*` fields instead of silently translating them. Old v1 chapter-definition
documents are removed from the publishable content tree; historical prose and
captured reports may retain them as records. Narrative content and unrelated
content documents remain unchanged.

## Persistence Reset and Head Schema

Add a new Alembic revision after the current head. Do not edit the frozen
initial migration.

The product database is discarded and recreated because no user data must be
preserved. The new revision brings a database that passes through the frozen
historical migrations to the binary head schema:

1. Drop `ck_settlements_outcome`.
2. Rename `settlements.hold_reason` to `failure_reason`.
3. Add `ck_settlements_outcome` as `outcome IN ('PASS','FAIL')`.

The revision asserts that `settlements` is empty before altering the schema.
It performs no outcome, reason-code, completion-action, payload, or digest data
translation. This makes accidental use against a database containing old runs a
hard failure rather than a partial migration.

The downgrade is schema-only and also requires an empty `settlements` table. It
restores the old column name and three-value check constraint for local tooling;
production rollback restores the pre-deployment database backup instead of
translating newly written binary settlements.

The application metadata, repository row shape, serializer, and round-trip
rehydration use `failure_reason` and reject removed enum values.

## API and Journey Contract

The following response fields expose only `PASS | FAIL`:

- `evaluation.outcome`
- `settlement.outcome`
- journey chapter `latestOutcome`

`completionAction` exposes only `ADVANCE_TO_NEXT_CHAPTER | RETRY_CHAPTER`.
Journey card status remains `PASSED`, `FAILED`, `IN_PROGRESS`, `AVAILABLE`, or
`LOCKED`; this is already binary for completed attempts. Starting a new session
after any failed attempt remains allowed.

The settlement continues to expose `requiredCharacterAct` and `reasonCodes`, so
clients retain everything required for tailored result copy and effects.

## Golden and Evaluation Contracts

Executable Golden datasets replace every expected `HOLD` with `FAIL` and rename
the affected reason codes. Manifest outcome distributions contain only `PASS`
and `FAIL`; former HOLD counts are added to FAIL counts.

Evaluation code must not derive a character act from outcome. Expected act is
validated independently:

```text
outcome = FAIL
expectedCharacterAct = DEFER | DECLINE | null
expectedSettlementReasonCodes = [...]
```

Remove mapping tables such as `HOLD -> DEFER` and `FAIL -> DECLINE`. Dataset
loaders continue to enforce that PASS has the chapter's pass act, while failed
scenarios validate their explicitly authored act and reason codes. Replay,
causal-challenge, local-prompt blueprint, cross-chapter, and live-report paths
all consume the binary enum.

## Error Handling

- A runtime or authored definition containing `HOLD` fails validation.
- A settlement containing a removed `HOLD_*` code fails active-contract
  validation.
- No deserialize-time alias or fallback silently repairs old values.
- Schema migration refuses to run if old settlement rows exist.
- Migration failure aborts the deployment before the new application starts.
- Dialogue and assessment generation errors retain their current behavior and
  are not chapter outcomes.

## Verification

### Domain tests

- PASS branch returns the pass act and `ADVANCE_TO_NEXT_CHAPTER`.
- Too-early and readiness branches return `FAIL + DEFER + RETRY_CHAPTER`.
- Missing-prerequisite and blocker branches return
  `FAIL + DECLINE + RETRY_CHAPTER` when a proposal is present.
- No-proposal branch returns `FAIL + null + RETRY_CHAPTER`.
- Legacy/evaluation judge returns only PASS or FAIL.

### Definition and persistence tests

- Every executable chapter definition parses as v2.
- No executable v1 chapter definition remains in the publishable content tree.
- v2 rejects every removed `hold*` field.
- Settlement serializer round trips all act variants under FAIL.
- PostgreSQL schema metadata permits only PASS and FAIL.
- Migration tests verify the empty-table precondition, final column name, and
  two-value check constraint.

### API and evaluation tests

- Run and journey API fixtures expose no HOLD outcome.
- Retry is available after all failed branches.
- All Golden loaders accept two-value outcome distributions.
- Replay and live suites preserve the former HOLD scenarios as FAIL with DEFER
  or no act.
- Cross-chapter progression still advances only on PASS.

### Residual vocabulary check

A final repository search checks executable paths (`src`, `packages`, `tests`,
`data`, migrations after the new revision, and current product specifications)
for removed outcome and reason-code vocabulary. Frozen migrations, historical
plans, archived evaluation reports, and captured run artifacts are excluded
because they document the old contract.

## Deployment and Rollback

This is a destructive clean break and requires a maintenance deployment:

1. Stop API and worker processes.
2. Back up the database only as an operational rollback artifact, then discard
   the current product database.
3. Create an empty database and apply all migrations through the binary head.
4. Publish only the new v2 content tree and initialize content pointers.
5. Deploy the application.
6. Run schema/content integrity checks, a serving smoke test, and representative
   PASS, FAIL+DEFER, FAIL+DECLINE, and FAIL+null replays.
7. Resume workers and API traffic.

Rollback stops traffic, restores the complete pre-deployment database backup,
deploys the prior application and content tree, verifies the restored service,
and then resumes traffic. It does not translate data between contracts.

## Acceptance Criteria

- Active runtime code cannot construct `ChapterOutcome.HOLD`.
- Every completed attempt has outcome PASS or FAIL.
- Every FAIL is retryable and never advances relationship stage or chapter.
- Former HOLD paths retain their DEFER/null act and diagnostic meaning.
- No active API response, authored definition, Golden fixture, or current
  product contract emits `HOLD` or `HOLD_*`.
- A fresh database reaches the binary head schema, while a non-empty legacy
  settlements table is rejected by the migration.
- The complete automated test suite passes.
