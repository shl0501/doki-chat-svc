# Binary Chapter Outcome Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace `PASS | HOLD | FAIL` with a reset-only `PASS | FAIL` chapter contract where every failed attempt is retryable and dialogue response remains independently typed.

**Architecture:** Make outcome binary in the domain, keep narrative response in `requiredCharacterAct` and reason codes, reissue content as `chapter-definition-v2`, reset persistence to a two-value schema, and rewrite executable evaluation data. No compatibility reader or user-data migration remains.

**Tech Stack:** Python 3.12, StrEnum/dataclasses, pytest, SQLAlchemy 2, Alembic, PostgreSQL JSONB, FastAPI, JSON/JSONL, Ruff, uv workspace.

**Spec:** `docs/superpowers/specs/2026-08-21-binary-chapter-outcome-design.md`

## Global Constraints

- `ChapterOutcome` is exactly `PASS | FAIL`.
- `ChapterCompletionAction` is exactly `ADVANCE_TO_NEXT_CHAPTER | RETRY_CHAPTER`.
- Every PASS advances; every FAIL retries and never changes stage or unlocks a chapter.
- Former HOLD branches retain `DEFER` or no act and their diagnostic meaning.
- Rename the three active reason codes to `FAIL_BEFORE_SHOW`, `FAIL_RELATIONSHIP_READINESS_UNMET`, and `FAIL_NO_USER_PROPOSAL`.
- Preserve no runs, settlements, pins, or published content rows; deployment starts with an empty database.
- Add no alias for old outcome, reason-code, action, or chapter-definition values.
- Frozen migrations and historical prose may retain old vocabulary; executable `src`, `packages`, `tests`, `data`, and current product contracts may not.
- Follow TDD and commit after every focused task.

## File Map

- Domain: `src/relationship_quest_chat/domain/chapter/{models,contract,settlement,judge,definitions}.py`
- Content: `data/chapter_definitions`, `data/quests`, `data/pointers/content-pointers-v1.json`
- Persistence: `migrations/versions/0013_binary_chapter_outcome.py`, `adapters/storage/chapter_serde.py`, PostgreSQL schema/repository
- Application: `application/journey.py`, close/transcript/prompt projections
- Evaluation: `packages/relationship-quest-eval/src/relationship_quest_eval`, `data/evaluation`
- Contracts: `README.md`, `docs/product`, `docs/specs`

---

### Task 1: Make the domain outcome binary

**Files:**
- Modify: `src/relationship_quest_chat/domain/chapter/models.py`
- Modify: `src/relationship_quest_chat/domain/chapter/contract.py`
- Modify: `src/relationship_quest_chat/domain/chapter/settlement.py`
- Modify: `src/relationship_quest_chat/domain/chapter/judge.py`
- Test: `tests/test_chapter_contract.py`
- Test: `packages/relationship-quest-eval/tests/test_chapter_judge.py`
- Test: `packages/relationship-quest-eval/tests/test_response_context_parity.py`

**Interfaces:**
- Consumes: existing gate thresholds, ledgers, and pass acts.
- Produces: binary enums; `PhaseGate.failure_reason_code`; `GateTable.readiness_failure_code`; `GateTable.no_proposal_failure_code`.

- [ ] **Step 1: Write failing binary settlement tests**

Add the enum-shape test and change phase/readiness/no-proposal expectations:

```python
def test_chapter_result_enums_are_binary_and_retryable() -> None:
    assert tuple(ChapterOutcome) == (ChapterOutcome.PASS, ChapterOutcome.FAIL)
    assert tuple(ChapterCompletionAction) == (
        ChapterCompletionAction.ADVANCE_TO_NEXT_CHAPTER,
        ChapterCompletionAction.RETRY_CHAPTER,
    )


def test_phase_failure_defers_and_retries() -> None:
    decision = first_date_phase_failure_decision()
    assert decision.outcome is ChapterOutcome.FAIL
    assert decision.required_character_act is ObjectiveAct.DEFER
    assert decision.reason_codes == ("FAIL_BEFORE_SHOW",)
    assert decision.completion_action is ChapterCompletionAction.RETRY_CHAPTER
```

Define the helper in the same test module:

```python
def first_date_phase_failure_decision() -> FinalSettlementDecision:
    return ChapterSettlementJudge().decide(
        contract=first_date_contract(assets=load_chapter_assets("FIRST_DATE_MUSICAL")),
        state_before_proposal=RelationshipState(stage=Stage.ACQUAINTANCE, version=0),
        evidence_ledger=EvidenceLedger(run_id="phase-failure"),
        topic_ledger=TopicEventLedger(run_id="phase-failure", processed_turns=0),
        assessed_through_turn=0,
        settlement_cutoff_turn=0,
        proposal_present=True,
    )
```

Update blocker and prerequisite cases to `FAIL + DECLINE + RETRY_CHAPTER`; update no-proposal to `FAIL + None + RETRY_CHAPTER`.

- [ ] **Step 2: Verify the focused tests fail**

```bash
uv run pytest -q tests/test_chapter_contract.py packages/relationship-quest-eval/tests/test_chapter_judge.py packages/relationship-quest-eval/tests/test_response_context_parity.py
```

Expected: failures mention stale HOLD/END_RUN values or missing renamed gate fields.

- [ ] **Step 3: Implement exact enum and gate shapes**

```python
class ChapterOutcome(StrEnum):
    PASS = "PASS"
    FAIL = "FAIL"


class ChapterCompletionAction(StrEnum):
    ADVANCE_TO_NEXT_CHAPTER = "ADVANCE_TO_NEXT_CHAPTER"
    RETRY_CHAPTER = "RETRY_CHAPTER"


@dataclass(frozen=True, slots=True)
class PhaseGate:
    max_proposal_turn: int
    failure_reason_code: str
```

Rename the two GateTable fields to `readiness_failure_code` and `no_proposal_failure_code`. Update all contract factories to the three new FAIL reason codes without changing thresholds or ordering.

- [ ] **Step 4: Collapse both judges while preserving acts**

All non-pass branches return `ChapterOutcome.FAIL`. Keep branch-specific `DEFER`, `DECLINE`, or null act. Use one completion branch:

```python
if outcome is ChapterOutcome.PASS:
    completion_action = ChapterCompletionAction.ADVANCE_TO_NEXT_CHAPTER
    target_stage = contract.target_stage
    next_chapter_id = contract.next_chapter_id
else:
    completion_action = ChapterCompletionAction.RETRY_CHAPTER
    target_stage = None
    next_chapter_id = None
```

Apply the same invariant in the legacy/evaluation `ChapterJudge`; rename its hold-qualification helper to failure/readiness language.

- [ ] **Step 5: Make response-context cases outcome/act independent**

Parameterize explicit pairs: PASS+ACCEPT, PASS+ACCEPT_WITH_CONDITION, FAIL+DEFER, FAIL+DECLINE, and FAIL+null. Retain each test's existing context construction and assert both fields independently.

- [ ] **Step 6: Run focused tests and commit**

```bash
uv run pytest -q tests/test_chapter_contract.py packages/relationship-quest-eval/tests/test_chapter_judge.py packages/relationship-quest-eval/tests/test_response_context_parity.py
git add src/relationship_quest_chat/domain/chapter tests/test_chapter_contract.py packages/relationship-quest-eval/tests/test_chapter_judge.py packages/relationship-quest-eval/tests/test_response_context_parity.py
git commit -m "refactor(domain): make chapter outcomes binary"
```

### Task 2: Reissue strict v2 content and reset the content graph

**Files:**
- Modify: `src/relationship_quest_chat/domain/chapter/definitions.py`
- Delete: all existing `data/chapter_definitions/*.json`
- Create: six `*-v5.json` chapter definitions for the current Han and Wang chapters
- Delete: all existing `data/quests/*.json`
- Create: `data/quests/han-seoyun-quest-v6.json`
- Create: `data/quests/wang-dagyeong-quest-v7.json`
- Modify: `data/pointers/content-pointers-v1.json`
- Test: `tests/test_content_parsers.py`
- Test: `tests/test_content_loader.py`
- Test: `tests/test_content_runtime_definitions.py`
- Test: `tests/test_content_registry_contract.py`
- Test: `tests/test_poc_quest_wiring.py`
- Test: `tests/test_wang_pack_assets.py`
- Test helper: `tests/content_fixtures.py`

**Interfaces:**
- Consumes: Task 1 gate fields and reasons.
- Produces: strict `chapter-definition-v2` parser and two active quests pinning only six v2 definitions.

- [ ] **Step 1: Add failing strict-v2 parser tests**

```python
def test_chapter_definition_v2_rejects_v1() -> None:
    payload = chapter_definition_payload_v2()
    payload["schemaVersion"] = "chapter-definition-v1"
    with pytest.raises(ChapterDefinitionError, match="unsupported chapter definition schema"):
        parse_chapter_definition(payload["chapterRevision"], payload, "digest")


def test_chapter_definition_v2_rejects_hold_fields() -> None:
    payload = chapter_definition_payload_v2()
    gate = payload["runtime"]["gate"]
    gate["holdReadinessCode"] = gate.pop("readinessFailureCode")
    with pytest.raises(ChapterDefinitionError, match="fields differ"):
        parse_chapter_definition(payload["chapterRevision"], payload, "digest")
```

Define the fixture loader in the same test module:

```python
V2_CHAPTER = DATA / "chapter_definitions" / "first-date-musical-v5.json"


def chapter_definition_payload_v2() -> dict:
    return json.loads(V2_CHAPTER.read_text(encoding="utf-8"))
```

Create `data/chapter_definitions/first-date-musical-v5.json` before running this
test by copying the v4 document and applying the v2 field/value mapping from
Step 4. `chapter_definition_payload_v2()` loads that v5 file with `json.loads`.
The old parser then fails specifically on schema v2, which is the intended red
state.

- [ ] **Step 2: Verify the strict-v2 tests fail**

```bash
uv run pytest -q tests/test_content_parsers.py tests/test_content_runtime_definitions.py
```

Expected: the v1 parser rejects the v2 fixture and lacks the renamed fields.

- [ ] **Step 3: Implement the exact v2 parser wire**

```python
CHAPTER_DEFINITION_SCHEMA_VERSION = "chapter-definition-v2"
_PHASE_GATE_FIELDS = frozenset({"maxProposalTurn", "failureReasonCode"})
```

Replace gate keys with `readinessFailureCode` and `noProposalFailureCode`, rename `GateDefinition` attributes, and perform exact-field validation with no fallback to v1 keys.

- [ ] **Step 4: Reissue the six active chapter definitions**

Create:

```text
first-meeting-cafe-han-musical-v5.json
first-date-musical-v5.json
some-date-yajang-v5.json
wang-first-meeting-night-store-v5.json
wang-first-date-photo-booth-v5.json
wang-some-date-pojang-v5.json
```

Copy the corresponding v4 narrative/runtime data, set schema v2 and the v5 `chapterRevision`, rename all three gate fields, and use the new FAIL reason values. Delete every older chapter-definition document.

- [ ] **Step 5: Reissue quests and pointers**

Create Han v6 from v5 and Wang v7 from v6. Pin the matching v5 chapter definitions, delete older quests, and update only the two quest pointers to Han v6 and Wang v7.

- [ ] **Step 6: Update content revision assertions and run tests**

```bash
uv run pytest -q tests/test_content_parsers.py tests/test_content_loader.py tests/test_content_runtime_definitions.py tests/test_content_registry_contract.py tests/test_poc_quest_wiring.py tests/test_wang_pack_assets.py tests/test_content_publish.py tests/test_content_bump.py
```

Expected: all pass and the loader resolves both active quests from the reset tree.

- [ ] **Step 7: Commit content reset**

```bash
git add src/relationship_quest_chat/domain/chapter/definitions.py data/chapter_definitions data/quests data/pointers/content-pointers-v1.json tests/content_fixtures.py tests/test_content_parsers.py tests/test_content_loader.py tests/test_content_runtime_definitions.py tests/test_content_registry_contract.py tests/test_poc_quest_wiring.py tests/test_wang_pack_assets.py tests/test_content_publish.py tests/test_content_bump.py
git commit -m "refactor(content): reset chapter definitions to binary v2"
```

### Task 3: Reset persistence to the binary head schema

**Files:**
- Create: `migrations/versions/0013_binary_chapter_outcome.py`
- Modify: `src/relationship_quest_chat/adapters/storage/postgres/schema.py`
- Modify: `src/relationship_quest_chat/adapters/storage/postgres/repository.py`
- Modify: `src/relationship_quest_chat/adapters/storage/chapter_serde.py`
- Test: `tests/test_chat_schema_migration.py`
- Test: `tests/test_binary_outcome_migration.py`
- Test: `tests/test_split_serde.py`
- Test: `tests/test_poc_store_persistence.py`

**Interfaces:**
- Consumes: Task 1 binary enums and the empty-database deployment decision.
- Produces: `settlements.failure_reason`, a PASS/FAIL check constraint, and strict binary rehydration.

- [ ] **Step 1: Write failing schema and serializer tests**

```python
def test_settlements_schema_is_binary(pg_engine) -> None:
    inspector = sa.inspect(pg_engine)
    columns = {c["name"] for c in inspector.get_columns("settlements", schema="runtime")}
    assert "failure_reason" in columns
    assert "hold_reason" not in columns
    with pg_engine.connect() as conn:
        definition = conn.execute(sa.text(
            "SELECT pg_get_constraintdef(oid) FROM pg_constraint "
            "WHERE conrelid = 'runtime.settlements'::regclass "
            "AND conname = 'ck_settlements_outcome'"
        )).scalar_one()
    assert "PASS" in definition
    assert "FAIL" in definition
    assert "HOLD" not in definition
```

Change the no-proposal serializer case to expect outcome FAIL, act `NO_ACT`, `failure_reason == "FAIL_NO_USER_PROPOSAL"`, and payload action `RETRY_CHAPTER`.

Create `tests/test_binary_outcome_migration.py`, load the revision with
`importlib.util.spec_from_file_location`, and patch `module.op.get_bind` with a
fake bind whose `execute` method returns a fake result whose `scalar_one()`
returns `1`. Assert
`module._require_empty_settlements()` raises `RuntimeError`; add the zero-row
case and assert it returns normally. This tests the reset guard without
PostgreSQL.

```python
def _load_migration():
    path = Path(__file__).parents[1] / "migrations/versions/0013_binary_chapter_outcome.py"
    spec = importlib.util.spec_from_file_location("binary_outcome_migration", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class _Result:
    def __init__(self, count: int) -> None:
        self.count = count

    def scalar_one(self) -> int:
        return self.count


class _Bind:
    def __init__(self, count: int) -> None:
        self.count = count

    def execute(self, statement) -> _Result:
        return _Result(self.count)


@pytest.mark.parametrize("count", [0, 1])
def test_binary_migration_requires_empty_settlements(monkeypatch, count: int) -> None:
    module = _load_migration()
    monkeypatch.setattr(module.op, "get_bind", lambda: _Bind(count))
    if count:
        with pytest.raises(RuntimeError, match="requires an empty"):
            module._require_empty_settlements()
    else:
        module._require_empty_settlements()
```

- [ ] **Step 2: Verify persistence tests fail**

```bash
uv run pytest -q tests/test_binary_outcome_migration.py tests/test_split_serde.py tests/test_poc_store_persistence.py
```

When PostgreSQL is available:

```bash
uv run pytest -q -m pg tests/test_chat_schema_migration.py
```

Expected: failures show the old column, constraint, and serialized values.

- [ ] **Step 3: Add empty-database-only migration 0013**

Set `revision = "0013_binary_chapter_outcome"` and `down_revision = "0012_prompt_frame_kind"`. Guard upgrade and downgrade with:

```python
def _require_empty_settlements() -> None:
    count = op.get_bind().execute(
        sa.text("SELECT count(*) FROM runtime.settlements")
    ).scalar_one()
    if count:
        raise RuntimeError(
            "binary chapter outcome migration requires an empty runtime.settlements table"
        )
```

Upgrade drops `ck_settlements_outcome`, renames `hold_reason` to `failure_reason`, and adds `outcome IN ('PASS','FAIL')`. Downgrade runs the same guard, restores the old column name, and restores the frozen three-value constraint. Import no application code and transform no data.

- [ ] **Step 4: Update live metadata, repository projections, and serde**

Change `_SETTLEMENT_COLUMNS` and every row projection to `failure_reason`. Use:

```python
"failure_reason": (
    decision.reason_codes[0]
    if decision.outcome is ChapterOutcome.FAIL and decision.reason_codes
    else None
),
```

Set live metadata's check to PASS/FAIL. Keep strict enum constructors in rehydration so old outcome/action values raise instead of translating.

- [ ] **Step 5: Run persistence tests and commit**

```bash
uv run pytest -q tests/test_binary_outcome_migration.py tests/test_split_serde.py tests/test_poc_store_persistence.py tests/test_split_run_repository_contract.py
uv run pytest -q -m pg tests/test_chat_schema_migration.py tests/test_turn_output_repository_postgres.py
git add migrations/versions/0013_binary_chapter_outcome.py src/relationship_quest_chat/adapters/storage/chapter_serde.py src/relationship_quest_chat/adapters/storage/postgres/schema.py src/relationship_quest_chat/adapters/storage/postgres/repository.py tests/test_binary_outcome_migration.py tests/test_chat_schema_migration.py tests/test_split_serde.py tests/test_poc_store_persistence.py
git commit -m "refactor(storage): reset settlements to binary outcomes"
```

If PostgreSQL is unavailable, record that fact and defer only the `-m pg` command to Task 8; do not claim it passed.

### Task 4: Project binary results through application and API flows

**Files:**
- Modify: `src/relationship_quest_chat/application/journey.py`
- Modify: `src/relationship_quest_chat/application/chapter_close.py`
- Modify: `src/relationship_quest_chat/domain/chapter/transcript.py`
- Modify: `src/relationship_quest_chat/domain/prompting/split.py`
- Test: `tests/test_poc_journey.py`
- Test: `tests/test_poc_api_service.py`
- Test: `tests/test_cross_chapter_carryover.py`
- Test: `tests/test_chapter_transcript.py`
- Test: `tests/test_split_chapter_runtime.py`
- Test: `tests/test_chat_worker.py`

**Interfaces:**
- Consumes: binary decisions and strict serde from Tasks 1 and 3.
- Produces: `evaluation.outcome`, `settlement.outcome`, and `latestOutcome` limited to PASS/FAIL; retry remains available after every FAIL.

- [ ] **Step 1: Add failed-defer and failed-decline API assertions**

For a completed readiness failure assert:

```python
assert run_dto["evaluation"] == {
    "phase": "TERMINAL",
    "outcome": "FAIL",
    "completionAction": "RETRY_CHAPTER",
    "summary": "FAIL_RELATIONSHIP_READINESS_UNMET",
}
assert chapter_card["status"] == "FAILED"
assert chapter_card["latestOutcome"] == "FAIL"
```

Retain the existing session-start call after completion and assert it creates a new run for both DEFER and DECLINE failures.

- [ ] **Step 2: Run focused application tests and confirm stale references fail**

```bash
uv run pytest -q tests/test_poc_journey.py tests/test_poc_api_service.py tests/test_cross_chapter_carryover.py tests/test_chapter_transcript.py tests/test_split_chapter_runtime.py tests/test_chat_worker.py
```

Expected: collection or assertions fail at stale HOLD helpers and enum references.

- [ ] **Step 3: Remove three-state projections**

Use one completed-failure card branch:

```python
elif latest_outcome == ChapterOutcome.FAIL.value:
    status = "FAILED"
```

Rename `*_hold` fixture/helper names to `*_fail`. Remove HOLD-only comments and branches from close, transcript, and split response context. Do not change authorization: only LOCKED and PASSED prevent a new chapter attempt.

- [ ] **Step 4: Run application tests and commit**

```bash
uv run pytest -q tests/test_poc_journey.py tests/test_poc_api_service.py tests/test_cross_chapter_carryover.py tests/test_chapter_transcript.py tests/test_split_chapter_runtime.py tests/test_chat_worker.py
git add src/relationship_quest_chat/application/journey.py src/relationship_quest_chat/application/chapter_close.py src/relationship_quest_chat/domain/chapter/transcript.py src/relationship_quest_chat/domain/prompting/split.py tests/test_poc_journey.py tests/test_poc_api_service.py tests/test_cross_chapter_carryover.py tests/test_chapter_transcript.py tests/test_split_chapter_runtime.py tests/test_chat_worker.py
git commit -m "refactor(api): expose only pass and fail outcomes"
```

### Task 5: Decouple evaluation outcomes from character acts

**Files:**
- Modify: `packages/relationship-quest-eval/src/relationship_quest_eval/chapter_loader.py`
- Modify: `packages/relationship-quest-eval/src/relationship_quest_eval/split_golden_loader.py`
- Modify: `packages/relationship-quest-eval/src/relationship_quest_eval/first_date_golden_loader.py`
- Modify: `packages/relationship-quest-eval/src/relationship_quest_eval/some_date_golden_loader.py`
- Modify: `packages/relationship-quest-eval/src/relationship_quest_eval/causal_challenge_loader.py`
- Modify: `packages/relationship-quest-eval/src/relationship_quest_eval/chapter_draft.py`
- Modify: `packages/relationship-quest-eval/src/relationship_quest_eval/character_eval_release.py`
- Modify: `packages/relationship-quest-eval/src/relationship_quest_eval/local_prompt_blueprint.py`
- Modify: `packages/relationship-quest-eval/src/relationship_quest_eval/testing/journey_runtime.py`
- Test: `packages/relationship-quest-eval/tests/test_split_golden_dataset.py`
- Test: `packages/relationship-quest-eval/tests/test_causal_challenge_loader.py`
- Test: `packages/relationship-quest-eval/tests/test_roundtrip_golden_datasets.py`
- Test: `packages/relationship-quest-eval/tests/test_expanded_golden_datasets.py`

**Interfaces:**
- Consumes: binary enum plus explicit expected act/reason fields.
- Produces: PASS/FAIL count validation independent from DEFER/DECLINE/null validation.

- [ ] **Step 1: Add a two-acts-under-FAIL loader test**

```python
def test_fail_scenarios_may_defer_or_decline(snapshot) -> None:
    failed = [
        scenario for scenario in snapshot.scenarios
        if scenario.expectation.outcome is ChapterOutcome.FAIL
    ]
    acts = {scenario.expectation.expected_character_act for scenario in failed}
    assert ObjectiveAct.DEFER in acts
    assert ObjectiveAct.DECLINE in acts
```

Change outcome catalogs in the listed tests to exactly PASS and FAIL.

- [ ] **Step 2: Verify loader tests expose three-state assumptions**

```bash
uv run pytest -q packages/relationship-quest-eval/tests/test_split_golden_dataset.py packages/relationship-quest-eval/tests/test_causal_challenge_loader.py packages/relationship-quest-eval/tests/test_roundtrip_golden_datasets.py packages/relationship-quest-eval/tests/test_expanded_golden_datasets.py
```

Expected: failures mention HOLD enum values, three-entry mappings, or manifest keys.

- [ ] **Step 3: Delete outcome-to-act maps and validate explicit acts**

Replace PASS/HOLD/FAIL act lookup tables with:

```python
if expectation.outcome is ChapterOutcome.PASS:
    if expectation.expected_character_act is not contract.gate_table.pass_act:
        self._fail("PASS scenario must use the chapter pass act")
elif expectation.expected_character_act not in {
    ObjectiveAct.DEFER,
    ObjectiveAct.DECLINE,
    None,
}:
    self._fail("FAIL scenario requires DEFER, DECLINE, or null character act")
```

Retain stronger schema rules: proposal-present failures require DEFER or DECLINE; only no-proposal failures permit null.

- [ ] **Step 4: Convert mutation blueprints and journey helpers**

Change former hold mutations to outcome FAIL, preserve act DEFER, rename reason codes, and let outcome counters iterate the binary enum.

- [ ] **Step 5: Run loader tests and commit**

```bash
uv run pytest -q packages/relationship-quest-eval/tests/test_split_golden_dataset.py packages/relationship-quest-eval/tests/test_causal_challenge_loader.py packages/relationship-quest-eval/tests/test_roundtrip_golden_datasets.py packages/relationship-quest-eval/tests/test_expanded_golden_datasets.py packages/relationship-quest-eval/tests/test_langfuse_modular_prompt_gateway.py
git add packages/relationship-quest-eval/src/relationship_quest_eval/chapter_loader.py packages/relationship-quest-eval/src/relationship_quest_eval/split_golden_loader.py packages/relationship-quest-eval/src/relationship_quest_eval/first_date_golden_loader.py packages/relationship-quest-eval/src/relationship_quest_eval/some_date_golden_loader.py packages/relationship-quest-eval/src/relationship_quest_eval/causal_challenge_loader.py packages/relationship-quest-eval/src/relationship_quest_eval/chapter_draft.py packages/relationship-quest-eval/src/relationship_quest_eval/character_eval_release.py packages/relationship-quest-eval/src/relationship_quest_eval/local_prompt_blueprint.py packages/relationship-quest-eval/src/relationship_quest_eval/testing/journey_runtime.py packages/relationship-quest-eval/tests/test_split_golden_dataset.py packages/relationship-quest-eval/tests/test_causal_challenge_loader.py packages/relationship-quest-eval/tests/test_roundtrip_golden_datasets.py packages/relationship-quest-eval/tests/test_expanded_golden_datasets.py packages/relationship-quest-eval/tests/test_langfuse_modular_prompt_gateway.py
git commit -m "refactor(eval): validate fail acts independently"
```

Data-backed failures are allowed to remain only when they point at fixtures converted in Task 6; code-level collection and unit cases must pass.

### Task 6: Rewrite executable Golden and evaluation data

**Files:**
- Modify/Rename: every JSON/JSONL path returned by `rg -l 'HOLD|hold' data/evaluation`
- Modify: `scripts/gate_evaluation.sh` if a referenced dataset path changes
- Test: `packages/relationship-quest-eval/tests/`

**Interfaces:**
- Consumes: Task 5 binary loaders.
- Produces: evaluation data with no HOLD outcome, code, manifest key, scenario ID, filename, or rubric label.

- [ ] **Step 1: Capture the exact residual inventory**

```bash
rg -l 'HOLD|hold' data/evaluation --glob '*.json' --glob '*.jsonl' | sort > /tmp/hold-eval-files.before
test -s /tmp/hold-eval-files.before
```

Expected: split, first-date, some-date, causal, cross-chapter, seed, and legacy chapter Golden files appear.

- [ ] **Step 2: Apply the complete mechanical mapping**

Apply all mappings to the inventoried executable data, including IDs and rubric prose:

```text
"outcome":"HOLD"                -> "outcome":"FAIL"
HOLD_BEFORE_SHOW                  -> FAIL_BEFORE_SHOW
HOLD_RELATIONSHIP_READINESS_UNMET -> FAIL_RELATIONSHIP_READINESS_UNMET
HOLD_NO_USER_PROPOSAL             -> FAIL_NO_USER_PROPOSAL
_hold_ / hold- / HOLD prose       -> _fail_ / fail- / failure prose
```

For every `expectedOutcomes`, set new FAIL count to old FAIL plus old HOLD, preserve PASS, and delete the HOLD key. Preserve `expectedCharacterAct` as DEFER or null on converted scenarios. Rename `core-chapter-golden-v2.0.0/hold-scenarios.jsonl` to `fail-defer-scenarios.jsonl` and update manifest references.

- [ ] **Step 3: Recompute cross-dataset source hashes**

Use the existing loader manifest-hash algorithm to calculate the rewritten source manifests. Update `data/evaluation/core-cross-chapter-journey-v1/manifest.json` `sourceDatasets[].manifestHash` values. Do not weaken or bypass hash validation.

- [ ] **Step 4: Update distribution assertions**

Replace three-key constants with exact two-key counts. For a former `PASS: 15, HOLD: 10, FAIL: 5` family use:

```python
EXPECTED_COUNTS = {
    ChapterOutcome.PASS: 15,
    ChapterOutcome.FAIL: 15,
}
```

Compute and use the actual combined count for every other family. Update hard-coded converted scenario IDs in tests.

- [ ] **Step 5: Prove executable evaluation data has no residue**

```bash
if rg -n 'HOLD|hold' data/evaluation --glob '*.json' --glob '*.jsonl'; then
  echo 'removed outcome vocabulary remains in executable evaluation data' >&2
  exit 1
fi
```

Expected: no matches.

- [ ] **Step 6: Run the evaluation lane and commit**

```bash
scripts/gate_evaluation.sh
git add data/evaluation scripts/gate_evaluation.sh packages/relationship-quest-eval/tests
git commit -m "data(eval): reset golden outcomes to pass and fail"
```

Expected: evaluation pytest and both offline validators pass.

### Task 7: Update current contracts and remove active vocabulary residue

**Files:**
- Modify: `README.md`
- Modify: `docs/product/relationship-quest-character-chat-prd.md`
- Modify: `docs/product/poc-frontend-pipeline-prd.md`
- Modify: `docs/product/poc-frontend-implementation-spec.md`
- Modify: `docs/specs/01-core-first-meeting-chapter-and-judge-sdd-v1.md`
- Modify: `docs/specs/06-split-dialogue-async-assessment-final-settlement-sdd-v1.md`
- Modify: `docs/specs/07-chapter-contract-generalization-first-date-runtime-sdd-v1.md`
- Test: `tests/test_chat_svc_contract_docs.py`
- Test: `tests/test_chapter_draft_golden_datasets.py`
- Test: `tests/test_legacy_path_retired.py`

**Interfaces:**
- Consumes: final names and behavior from Tasks 1-6.
- Produces: current product and technical contracts that describe only binary outcomes.

- [ ] **Step 1: Add a current-contract residue test**

```python
CURRENT_CONTRACTS = (
    Path("README.md"),
    *Path("docs/product").glob("*.md"),
    *Path("docs/specs").glob("*.md"),
)


def test_current_contracts_do_not_describe_hold_outcomes() -> None:
    offenders = [
        str(path) for path in CURRENT_CONTRACTS
        if "HOLD" in path.read_text(encoding="utf-8")
    ]
    assert offenders == []
```

- [ ] **Step 2: Verify current contract tests fail**

```bash
uv run pytest -q tests/test_chat_svc_contract_docs.py tests/test_chapter_draft_golden_datasets.py tests/test_legacy_path_retired.py
```

Expected: stale PRD/SDD outcome text and reason-code assertions fail.

- [ ] **Step 3: Rewrite current product contracts**

Use this canonical statement in tables, diagrams, examples, and API types:

```text
ChapterOutcome = PASS | FAIL.
PASS advances to the next chapter. FAIL ends only the current attempt and permits RETRY_CHAPTER.
Character response is independently DEFER, DECLINE, or absent and is explained by FAIL_* reason codes.
```

Remove END_RUN and all HOLD examples. Leave `docs/superpowers/plans`, older `docs/superpowers/specs`, `docs/evaluations`, and frozen migration prose unchanged.

- [ ] **Step 4: Scan active code, data, and contracts**

```bash
rg -n 'ChapterOutcome\.HOLD|HOLD_|holdReasonCode|holdReadinessCode|holdNoProposalCode|hold_reason|END_RUN' \
  src packages tests data README.md docs/product docs/specs \
  --glob '!**/__pycache__/**'
```

Expected: no matches. `migrations/versions/0001_chat_schema.py` is outside this scan as frozen history; migration 0013 may name the old column only in downgrade logic.

- [ ] **Step 5: Run contract tests and commit**

```bash
uv run pytest -q tests/test_chat_svc_contract_docs.py tests/test_chapter_draft_golden_datasets.py tests/test_legacy_path_retired.py
git add README.md docs/product docs/specs tests/test_chat_svc_contract_docs.py tests/test_chapter_draft_golden_datasets.py tests/test_legacy_path_retired.py
git commit -m "docs: define binary chapter outcomes"
```

### Task 8: Full verification and reset deployment handoff

**Files:**
- Modify only files already in scope if verification exposes a binary-outcome defect.
- Verify: entire repository.

**Interfaces:**
- Consumes: Tasks 1-7.
- Produces: green serving/evaluation gates, green PostgreSQL checks when available, focused commits, and destructive deployment instructions.

- [ ] **Step 1: Run static and diff checks**

```bash
uv run ruff check .
git diff --check
```

Expected: both succeed.

- [ ] **Step 2: Run the full network-free gate**

```bash
scripts/gate_all.sh
```

Expected: serving pytest, evaluation pytest, split dataset validation, and causal dataset validation pass.

- [ ] **Step 3: Run PostgreSQL verification**

```bash
uv run pytest -q -m pg tests/test_chat_schema_migration.py tests/test_content_schema_migration.py tests/test_content_publish.py tests/test_turn_output_repository_postgres.py
```

Expected: fresh DB reaches migration 0013, publishes v2 content, and accepts only binary settlements. If PostgreSQL is unavailable, report the skipped verification explicitly.

- [ ] **Step 4: Repeat the final residual scan**

```bash
rg -n 'ChapterOutcome\.HOLD|HOLD_|holdReasonCode|holdReadinessCode|holdNoProposalCode|hold_reason|END_RUN' \
  src packages tests data README.md docs/product docs/specs \
  --glob '!**/__pycache__/**'
```

Expected: no active-contract matches. Fix matches rather than broadening exclusions.

- [ ] **Step 5: Verify worktree scope and commits**

```bash
git status --short
git log --oneline --decorate -10
```

Expected: only the user's pre-existing unrelated untracked files remain.

- [ ] **Step 6: Include the exact deployment sequence in the handoff**

```text
1. Stop API and workers.
2. Back up and discard the existing product database.
3. Create an empty database and run `alembic upgrade head`.
4. Run `uv run relationship-quest-content publish` against the empty database.
5. Deploy/start API and workers.
6. Smoke PASS, FAIL+DEFER, FAIL+DECLINE, and FAIL+null paths.
```

If verification requires a correction, return to the task that owns that file,
repeat its focused test, and add a scoped
`fix: close binary outcome verification gaps` commit containing only the
explicitly reviewed corrected paths. If no correction is needed, create no
empty commit.
