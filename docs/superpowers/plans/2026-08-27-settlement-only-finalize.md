# Settlement-Only Finalize Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make chat-svc settle three ten-turn chapters without generated terminal dialogue, then make api-server return the tenth reply immediately and trigger settlement in the background.

**Architecture:** Chat-svc owns an exhaustive chapter-limit mapping and a state-driven settlement-only finalize transition. Api-server continues using run polling, detects the tenth committed reply before declaring the run unusable, and schedules a process-local finalize task with `ensure_run()` as the durable recovery driver. Work is sequential: all chat-svc tasks and verification finish before api-server work begins.

**Tech Stack:** Python 3.12, FastAPI, Pydantic, SQLAlchemy, PostgreSQL/in-memory repositories, asyncio, httpx, pytest, Ruff.

**Spec:** `docs/superpowers/specs/2026-08-27-settlement-only-finalize-design.md`

## Global Constraints

- Implement and verify chat-svc Phase A before touching api-server Phase B.
- Api-server Phase B starts only after `/Users/johnhuh619/projects/api-server` has no overlapping worktree changes; never stash, overwrite, or commit another worker's changes.
- `/finalize` waits for assessment and settles only; it must not call user-final, final-dialogue, final-output-safety, or TTS collaborators.
- Product traffic uses ordinary messages plus api-server-owned `/finalize`; do not add webhook, SSE consumption, a durable retry queue, a distributed lock, or new authorization.
- `CHAPTER_TURN_LIMIT = 10` is the serving source of truth for every authored character chapter in the three-slot journey, including character-specific chapter IDs.
- Existing chapter-definition `runtime.turnLimit` remains parseable but cannot control catalog, contract, or run behavior.
- Preserve `clientActionId`; keep legacy `ttsClientId` accepted but ignored by settlement-only finalize.
- No database migration and no replacement content revision are part of this change.
- Preserve unrelated dirty files, including `packages/relationship-quest-eval/src/relationship_quest_eval/golden_conversation.py`.
- Follow strict TDD for every behavior change: add one focused failing test, run it and confirm the expected failure, implement the minimum production change, then rerun focused and neighboring tests.

---

## Phase A: chat-svc

### Task 1: Establish the shared code-owned ten-turn source of truth

**Files:**
- Create: `src/relationship_quest_chat/domain/chapter/limits.py`
- Modify: `src/relationship_quest_chat/domain/chapter/contract.py`
- Modify: `src/relationship_quest_chat/domain/chapter/definitions.py`
- Modify: `src/relationship_quest_chat/domain/chapter/module_registry.py`
- Modify: `src/relationship_quest_chat/domain/chapter/models.py`
- Test: `tests/test_chapter_contract.py`
- Test: `tests/test_chapter_module_registry.py`
- Test: `tests/test_poc_character_catalog.py`
- Test: `tests/test_content_runtime_definitions.py`
- Test: `tests/test_content_parsers.py`

**Interfaces:**
- Produces: `CHAPTER_TURN_LIMIT: Final[int] = 10`.
- Consumes: no chapter ID; every authored chapter receives the same three-slot journey budget.
- Later tasks consume `ChapterContract.turn_limit == 10` and `ChapterDefinition.turn_limit == 10` regardless of the compatibility JSON value.

- [ ] **Step 1: Add a failing shared-limit test**

Add to `tests/test_chapter_contract.py`:

```python
from relationship_quest_chat.domain.chapter.limits import CHAPTER_TURN_LIMIT


def test_serving_turn_limit_is_fixed_at_ten() -> None:
    assert CHAPTER_TURN_LIMIT == 10
```

- [ ] **Step 2: Run the test and confirm RED**

Run: `uv run pytest tests/test_chapter_contract.py::test_serving_turn_limit_is_fixed_at_ten -q`

Expected: collection fails because `relationship_quest_chat.domain.chapter.limits` does not exist.

- [ ] **Step 3: Implement the limit module and replace contract/module literals**

Create `src/relationship_quest_chat/domain/chapter/limits.py`:

```python
from __future__ import annotations

from typing import Final

CHAPTER_TURN_LIMIT: Final[int] = 10

__all__ = ["CHAPTER_TURN_LIMIT"]
```

In each builder in `contract.py`, replace `turn_limit=15` with:

```python
turn_limit=CHAPTER_TURN_LIMIT
```

Use the same constant for all three `ChapterModule.turn_limit` values in `module_registry.py` and for legacy bootstrap/rule objects in `models.py` so no live Python runtime retains an authoritative `15`.

- [ ] **Step 4: Make parsed chapter definitions normalize to the code constant**

In `parse_chapter_definition()` in `definitions.py`, parse the ID before constructing the dataclass, continue validating the legacy field, and assign the serving value:

```python
chapter_id = _text(payload["chapterId"], "chapterId")
legacy_turn_limit = _positive_int(runtime["turnLimit"], "runtime.turnLimit")
del legacy_turn_limit
```

In the existing `ChapterDefinition(...)` construction, replace exactly these two keyword values:

```python
chapter_id=chapter_id,
turn_limit=CHAPTER_TURN_LIMIT,
```

All other constructor expressions remain unchanged. This validates the compatibility field, discards its value, and uses the code-owned limit.

- [ ] **Step 5: Update contract, registry, catalog, and DTO assertions**

Change existing `15` expectations to `10` in the three listed test files. Add this assertion to `test_catalog_chapter_meta_is_the_backend_canon()`:

```python
assert {chapter["chapterId"]: chapter["turnLimit"] for chapter in chapters} == {
    "FIRST_MEETING_CAFE": 10,
    "FIRST_DATE_MUSICAL": 10,
    "SOME_DATE_YAJANG": 10,
}
```

Add `tests/test_content_runtime_definitions.py` to this task. Resolve all active quests and assert every authored chapter definition and contract use ten, including Wang Dagyeong's character-specific IDs:

```python
def test_all_active_character_chapters_use_the_shared_turn_limit() -> None:
    source = FileContentSource(DATA)
    for character_id in ("han-seoyun", "wang-dagyeong", "moon-haewon"):
        quest = quest_for_character(source, character_id)
        for binding in quest.chapters:
            content = resolve_quest_chapter(source, quest, binding.chapter_id)
            assert content.definition.turn_limit == 10
            assert content.contract.turn_limit == 10
```

Also add to `tests/test_content_parsers.py`:

```python
def test_chapter_definition_legacy_turn_limit_does_not_control_serving() -> None:
    payload = chapter_definition_payload_v2()
    payload["runtime"]["turnLimit"] = 999

    parsed = parse_chapter_definition(payload["chapterRevision"], payload, "digest")

    assert parsed.turn_limit == 10
```

This proves compatibility input is not serving authority.

- [ ] **Step 6: Verify GREEN and neighboring contracts**

Run:

```bash
uv run pytest tests/test_chapter_contract.py tests/test_chapter_module_registry.py \
  tests/test_poc_character_catalog.py tests/test_content_runtime_definitions.py \
  tests/test_content_parsers.py tests/test_content_cli_main.py -q
uv run ruff check src/relationship_quest_chat/domain/chapter \
  tests/test_chapter_contract.py tests/test_chapter_module_registry.py \
  tests/test_poc_character_catalog.py tests/test_content_runtime_definitions.py \
  tests/test_content_parsers.py
```

Expected: all selected tests pass and Ruff reports no errors.

- [ ] **Step 7: Commit Task 1**

```bash
git add src/relationship_quest_chat/domain/chapter/limits.py \
  src/relationship_quest_chat/domain/chapter/contract.py \
  src/relationship_quest_chat/domain/chapter/definitions.py \
  src/relationship_quest_chat/domain/chapter/module_registry.py \
  src/relationship_quest_chat/domain/chapter/models.py \
  tests/test_chapter_contract.py tests/test_chapter_module_registry.py \
  tests/test_poc_character_catalog.py tests/test_content_runtime_definitions.py \
  tests/test_content_parsers.py
git commit -m "feat: fix shared chapter limit at ten turns"
```

### Task 2: Add a dialogue-free terminal-command transition

**Files:**
- Modify: `src/relationship_quest_chat/application/chapter_runtime.py`
- Test: `tests/test_split_chapter_runtime.py`

**Interfaces:**
- Produces: `ChapterRuntime.begin_finalization(snapshot: ChapterSnapshot) -> ChapterSnapshot`.
- Produces: `ChapterRuntime.settle(snapshot, *, terminal_action_present: bool | None = None) -> ChapterSnapshot`.
- Produces: `ChapterRuntime.complete_without_dialogue(snapshot: ChapterSnapshot) -> ChapterSnapshot`.
- Preserves: existing `begin_final_proposal()` and `complete(final_character_dialogue=...)` for non-product legacy/evaluation paths.

- [ ] **Step 1: Write the failing runtime test**

Add to `tests/test_split_chapter_runtime.py`:

```python
def test_terminal_command_settles_and_completes_without_dialogue() -> None:
    runtime = ChapterRuntime()
    snapshot = _start(runtime, "settlement-only-finalize")
    for turn_no in range(1, 5):
        snapshot = runtime.commit_dialogue(
            snapshot,
            user_message=f"사용자 발화 {turn_no}",
            character_dialogue=f"캐릭터 응답 {turn_no}",
        )
        snapshot = runtime.submit_assessment(
            snapshot,
            turn_no=turn_no,
            assessment=_positive_assessment(turn_no),
        )

    resolving = runtime.begin_finalization(snapshot)
    settled = runtime.settle(resolving, terminal_action_present=True)
    completed = runtime.complete_without_dialogue(settled)

    assert resolving.status is ChapterStatus.RESOLVING
    assert resolving.settlement_cutoff_turn == 4
    assert resolving.final_proposal is None
    assert settled.settlement is not None
    assert settled.settlement.metrics.proposal_present is True
    assert completed.status is ChapterStatus.COMPLETED
    assert completed.final_character_dialogue is None
```

- [ ] **Step 2: Run the test and confirm RED**

Run: `uv run pytest tests/test_split_chapter_runtime.py::test_terminal_command_settles_and_completes_without_dialogue -q`

Expected: failure because `begin_finalization` does not exist.

- [ ] **Step 3: Implement the state transitions**

Add to `ChapterRuntime`:

```python
def begin_finalization(self, snapshot: ChapterSnapshot) -> ChapterSnapshot:
    if snapshot.status is ChapterStatus.RESOLVING:
        if snapshot.settlement_cutoff_turn is None:
            raise ChapterRuntimeViolation("resolving finalization requires a cutoff turn")
        if snapshot.final_proposal is not None:
            raise ChapterRuntimeViolation("dialogue proposal uses the proposal completion path")
        return snapshot
    if snapshot.status is not ChapterStatus.ACTIVE:
        raise ChapterRuntimeViolation("finalization requires an ACTIVE or RESOLVING chapter")
    return replace(
        snapshot,
        status=ChapterStatus.RESOLVING,
        settlement_cutoff_turn=len(snapshot.dialogue_turns),
    )
```

Change `settle()` to accept `terminal_action_present`. Default it to whether `final_proposal` exists so old callers retain behavior. Pass the resolved boolean into `ChapterSettlementJudge.decide(proposal_present=...)`. Keep a command settlement in `RESOLVING` until the explicit completion transition:

```python
if terminal_action_present is None:
    terminal_action_present = snapshot.final_proposal is not None
if not terminal_action_present and (
    len(snapshot.dialogue_turns) != snapshot.contract.turn_limit
    or snapshot.settlement_cutoff_turn != snapshot.contract.turn_limit
):
    raise ChapterRuntimeViolation(
        "settlement without a terminal action requires exhausted turn budget"
    )

decision = self._settlement_judge.decide(
    contract=snapshot.contract,
    state_before_proposal=snapshot.state,
    evidence_ledger=snapshot.evidence_ledger,
    topic_ledger=snapshot.topic_ledger,
    assessed_through_turn=snapshot.assessed_through_turn,
    settlement_cutoff_turn=snapshot.settlement_cutoff_turn,
    proposal_present=terminal_action_present,
)
return replace(snapshot, status=ChapterStatus.RESOLVING, settlement=decision)
```

Add completion without evidence fabrication:

```python
def complete_without_dialogue(self, snapshot: ChapterSnapshot) -> ChapterSnapshot:
    if snapshot.status is not ChapterStatus.RESOLVING:
        raise ChapterRuntimeViolation("completion requires a RESOLVING chapter")
    if snapshot.settlement is None:
        raise ChapterRuntimeViolation("completion requires a settlement")
    if snapshot.final_proposal is not None or snapshot.final_character_dialogue is not None:
        raise ChapterRuntimeViolation("dialogue completion uses the proposal completion path")
    return replace(
        snapshot,
        status=ChapterStatus.COMPLETED,
        completion_events=snapshot.contract.completion_events,
    )
```

- [ ] **Step 4: Replace automatic exhaustion expectations with finalize ownership**

Rewrite `test_turn_limit_without_user_proposal_resolves_to_fail_after_assessment_barrier` so assessment completion leaves the snapshot `RESOLVING` with `settlement is None`. Add a separate explicit call to `settle(..., terminal_action_present=True)` and assert the command can PASS or FAIL solely from the existing ledgers.

Keep one isolated judge test with `proposal_present=False` to preserve `FAIL_NO_USER_PROPOSAL` domain coverage; ordinary product turn exhaustion must no longer invoke it.

- [ ] **Step 5: Verify runtime tests**

Run:

```bash
uv run pytest tests/test_split_chapter_runtime.py tests/test_chapter_contract.py -q
uv run ruff check src/relationship_quest_chat/application/chapter_runtime.py tests/test_split_chapter_runtime.py
```

Expected: all selected tests pass.

- [ ] **Step 6: Commit Task 2**

```bash
git add src/relationship_quest_chat/application/chapter_runtime.py \
  tests/test_split_chapter_runtime.py
git commit -m "feat: add settlement-only terminal transition"
```

### Task 3: Stop ordinary-turn paths from settling at exhaustion

**Files:**
- Modify: `src/relationship_quest_chat/application/turn_intake.py`
- Modify: `src/relationship_quest_chat/application/run_support.py`
- Test: `tests/test_application_services.py`
- Test: `tests/test_chat_worker.py`
- Test: `tests/test_poc_store_persistence.py`

**Interfaces:**
- Consumes: Task 2's runtime transition behavior.
- Produces: a tenth ordinary turn that returns its committed character dialogue while leaving `status=RESOLVING` and `settlement=None`.
- Preserves: assessment workers may project into `RESOLVING`; they do not own settlement.

- [ ] **Step 1: Write failing inline and enqueue tests**

Add to `tests/test_application_services.py`:

```python
def test_inline_turn_budget_waits_for_finalize() -> None:
    pipeline = ScriptedPipeline(
        dialogue_script=[StubDialogue(f"{turn_no}번째 캐릭터 응답") for turn_no in range(1, 11)],
        assess_script=[
            StubAssessment(
                simple_assessment("RESPECTFUL_CURIOSITY", RelationshipAxis.FAMILIARITY)
            )
            for _ in range(10)
        ],
    )
    services = application_services(pipeline)
    run_id = services.journey.create(
        character_id="han-seoyun",
        chapter_id="FIRST_MEETING_CAFE",
    )["runId"]

    for turn_no in range(1, 10):
        services.turns.send_message(run_id, f"사용자 메시지 {turn_no}")
    dto = services.turns.send_message(run_id, "사용자 메시지 10")

    assert dto["characterDialogue"] == "10번째 캐릭터 응답"
    assert dto["chapter"]["status"] == "RESOLVING"
    assert dto["turn"] == {"used": 10, "remaining": 0, "maximum": 10}
    assert dto["settlement"] is None
    assert services.ctx.repository.load_run(run_id).snapshot.settlement is None
```

Import `RelationshipAxis` from `domain.relationship.models` in that test file.

Rewrite the existing `test_turn_budget_exhaustion_settles_behind_the_same_barrier` in `tests/test_chat_worker.py` as `test_turn_budget_exhaustion_waits_for_finalize_after_assessment`. Use `range(1, 11)`, send ten turns, run the assessment worker, and assert:

```python
snapshot = store.get(run_id)
assert snapshot["chapter"]["status"] == "RESOLVING"
assert snapshot["turn"] == {"used": 10, "remaining": 0, "maximum": 10}
assert snapshot["settlement"] is None
assert snapshot["debug"]["assessedThroughTurn"] == 10
```

- [ ] **Step 2: Run both tests and confirm RED**

Run:

```bash
uv run pytest tests/test_application_services.py::test_inline_turn_budget_waits_for_finalize -q
uv run pytest tests/test_chat_worker.py::test_turn_budget_exhaustion_waits_for_finalize_after_assessment -q
```

Expected: existing code settles at the turn limit, so at least one assertion sees a non-null settlement or completed status.

- [ ] **Step 3: Remove all ordinary-turn settlement calls**

In `turn_intake.py`:

- remove the inline block after assessment that calls `runtime.settle()` and `record_settlement()`;
- make `_enqueued_turn_dto()` project and return the dialogue without calling `resume_settlement()`;
- remove the settlement call at the end of `retry_pending_assessment()`;
- remove the pre-routing `pending_no_proposal_settlement` recovery branch from `send_message()` so an eleventh message reaches the existing non-`ACTIVE` guard instead of judging (the predicate itself is removed too — see the note after this step);
- retain assessment persistence and `prev_axes` updates.

The resulting exhaustion return is the ordinary DTO path:

```python
rec.snapshot = snap
dto = self._query._dto(
    rec,
    character_dialogue=dialogue,
    route="NORMAL_CHAT",
    reaction=reaction,
    prev_axes=prev,
)
rec.prev_axes = _axes(snap.state)
return dto
```

**Superseded by the whole-branch review (ruling D).** This step originally said to keep `RunRecord.pending_no_proposal_settlement` and merely reword its documentation to describe a `RESOLVING` run awaiting api-server-owned finalize. The final reviewed implementation instead **removes** the predicate outright, together with the `ChapterClose.resume_no_proposal_settlement` collaborator and its `ChapterSettlement` protocol entry, after confirming zero remaining callers.

The reason is resurrection risk rather than dead code. `resume_no_proposal_settlement` settles an exhausted, proposal-less chapter on the spot — exactly what an ordinary-turn path would reach for at budget exhaustion — and a predicate named "pending settlement" reads as a state someone still owes recovery for. Left in place, the pair invites a future change to re-wire budget exhaustion to automatic FAIL, which is the behavior this spec removed. An exhausted run waits in `RESOLVING` for the api-server-owned `/finalize` and for nothing else.

`tests/test_application_collaborators.py::test_no_proposal_settlement_recovery_surface_is_gone` pins the removal against both the classes and the module text.

- [ ] **Step 4: Update persistence recovery tests**

Rewrite `test_turn_limit_without_a_settlement_write_recovers_on_the_next_message` as `test_finalize_recovers_exhausted_run_after_settlement_write_failure`. Commit ten turns first, then fail the settlement write during finalize:

```python
for turn_no in range(1, turn_limit + 1):
    store.send_message(run_id, f"메시지 {turn_no}.")

flaky.fail_record_settlement_once = True
with pytest.raises(ChapterRepositoryError):
    store.finalize(run_id, client_action_id="failed-finalize")

with pytest.raises(ChapterNotActive):
    store.send_message(run_id, "11번째 메시지")

settled = store.finalize(run_id, client_action_id="finalize-after-exhaustion")
assert settled["chapter"]["status"] == "COMPLETED"
```

Replace `test_turn_limit_strand_via_the_pending_assessment_retry_recovers_too` with a barrier-timeout retry test: commit ten enqueue-mode turns, call finalize before the assessment worker and assert `AssessmentBarrierTimeout`, drain the worker, then call finalize again and assert completion. This keeps recovery coverage at the owner boundary instead of using an eleventh arbitrary message.

- [ ] **Step 5: Verify GREEN**

Run:

```bash
uv run pytest tests/test_application_services.py tests/test_chat_worker.py \
  tests/test_poc_store_persistence.py -q -k \
  "turn_budget or turn_limit or exhaustion or finalize_recovers"
uv run ruff check src/relationship_quest_chat/application/turn_intake.py \
  src/relationship_quest_chat/application/run_support.py
```

Expected: all selected tests pass.

- [ ] **Step 6: Commit Task 3**

```bash
git add src/relationship_quest_chat/application/turn_intake.py \
  src/relationship_quest_chat/application/run_support.py \
  tests/test_application_services.py tests/test_chat_worker.py \
  tests/test_poc_store_persistence.py
git commit -m "refactor: reserve exhausted runs for finalize"
```

### Task 4: Rewrite `/finalize` as settlement-only and state-idempotent

**Files:**
- Modify: `src/relationship_quest_chat/application/chapter_close.py`
- Modify: `src/relationship_quest_chat/application/collaborators.py`
- Modify: `src/relationship_quest_chat/adapters/http/service.py`
- Modify: `src/relationship_quest_chat/adapters/http/app.py`
- Test: `tests/test_application_services.py`
- Test: `tests/test_async_turn_output_api.py`
- Test: `tests/test_poc_identity_idempotency.py`
- Test: `tests/test_poc_live_generation.py`

**Interfaces:**
- Consumes: `begin_finalization`, `settle(..., terminal_action_present=True)`, and `complete_without_dialogue`.
- Produces: `ChapterClose.finalize(...)` returning a terminal run DTO without `userFinalMessage` or `characterDialogue`.
- Produces: completed-state replay without exact action-key lookup or provider calls.
- Preserves: `409 GENERATION_IN_PROGRESS` before any state transition.

- [ ] **Step 1: Replace the existing provider-based finalize test with a failing no-provider test**

In `tests/test_application_services.py`, replace `test_finalize_replays_the_same_client_action_id` and the obsolete final-safety/TTS tests with:

```python
def test_finalize_settles_without_terminal_generation_or_tts() -> None:
    pipeline = ScriptedPipeline()
    tts = _RecordingTts()
    policy = _FinalOutputSafety("must-not-be-evaluated")
    services = application_services(pipeline, tts=tts, safety_policy=policy)
    run_id = services.journey.create(
        character_id="han-seoyun",
        chapter_id="FIRST_MEETING_CAFE",
    )["runId"]

    first = services.close.finalize(
        run_id,
        client_action_id="action-1",
        tts_client_id="legacy-channel",
    )
    second = services.close.finalize(run_id, client_action_id="action-2")

    assert first["chapter"]["status"] == "COMPLETED"
    assert first["settlement"] is not None
    assert "userFinalMessage" not in first
    assert "characterDialogue" not in first
    assert second["settlement"]["digest"] == first["settlement"]["digest"]
    assert pipeline.user_final_calls == []
    assert pipeline.final_prompt_inputs == []
    assert policy.seen_outputs == []
    assert tts.utterances == []
```

- [ ] **Step 2: Run and confirm RED**

Run: `uv run pytest tests/test_application_services.py::test_finalize_settles_without_terminal_generation_or_tts -q`

Expected: existing finalize calls the user-final and final-dialogue providers or returns terminal dialogue fields.

- [ ] **Step 3: Implement settlement-only finalize orchestration**

Refactor `ChapterClose.finalize()` in this order:

```python
action_id = client_action_id.strip()
if not action_id:
    raise RuntimeUseCaseError("clientActionId must not be empty")
rec = self._handle.require(run_id, user_id=user_id)
job = self._handle._repository.generation_job_for_run(run_id)
if job is not None and job.status in _ACTIVE_GENERATION_STATUSES:
    raise GenerationInProgress(f"generation already active for run: {run_id}")
if rec.snapshot.status is ChapterStatus.COMPLETED:
    return self._finalize_dto(rec, route="FINALIZE_REPLAY")

before = rec.snapshot
resolving = self._handle._runtime.begin_finalization(before)
if resolving is not before:
    rec.state_version = self._handle._repository.begin_final(
        rec.run_id,
        expected_state_version=rec.state_version,
        before=before,
        after=resolving,
    )
    rec.snapshot = resolving

self.resume_settlement(rec, terminal_action_present=True)
return self._complete_without_dialogue(rec)
```

Change `resume_settlement` and its collaborator protocol to accept the keyword:

```python
def resume_settlement(
    self, rec: RunRecord, *, terminal_action_present: bool = False
) -> None:
```

Pass that value into `runtime.settle`. Keep the assessment barrier before judgment.

Implement `_complete_without_dialogue` by calling `runtime.complete_without_dialogue`, persisting with `record_completion(..., client_message_id=None)`, completing the playthrough only for a PASS of the last chapter, rebuilding `pass_archive`, and returning `_finalize_dto`.

Implement `_finalize_dto` with `character_dialogue=None`, `route` set to `FINALIZE` or `FINALIZE_REPLAY`, zero deltas on replay, and the existing settlement reaction metadata. Do not call `_safe_model_output` or `speak_final_dialogue`.

- [ ] **Step 4: Remove finalize provider/TTS plumbing without breaking ordinary turns**

Remove user-final generation and final-dialogue generation from the `/finalize` call path. Keep classes and methods needed by explicit legacy proposal routing until their separate removal.

In `FinalizeRunBody`, retain `ttsClientId` validation. In the route/service layers, it may still be passed to `finalize` for signature compatibility, but `ChapterClose.finalize` must ignore it. Update OpenAPI text to state that the field is deprecated and ignored for settlement-only finalize.

Delete or rewrite tests whose sole contract was final-output safety or finalize TTS dispatch. Ordinary dialogue output-safety and ordinary-turn TTS tests remain untouched.

- [ ] **Step 5: Update HTTP and restart-idempotency tests**

In `tests/test_poc_identity_idempotency.py`, assert all three calls, including a reconstructed app/store, return:

```python
assert response["settlement"]["digest"] == first["settlement"]["digest"]
assert response["chapter"]["status"] == "COMPLETED"
assert response["messages"] == first["messages"]
assert "userFinalMessage" not in response
assert "characterDialogue" not in response
assert pipeline.user_final_calls == []
assert pipeline.final_prompt_inputs == []
```

Keep `test_finalize_is_rejected_until_turn_output_is_ready` and the TEXT_COMMITTED boundary test unchanged. Update the OpenAPI test to assert `ttsClientId` is documented as ignored.

- [ ] **Step 6: Verify GREEN**

Run:

```bash
uv run pytest tests/test_application_services.py tests/test_async_turn_output_api.py \
  tests/test_poc_identity_idempotency.py tests/test_poc_live_generation.py -q \
  -k "finalize or final_dialogue or one_click"
uv run ruff check src/relationship_quest_chat/application/chapter_close.py \
  src/relationship_quest_chat/application/collaborators.py \
  src/relationship_quest_chat/adapters/http/service.py \
  src/relationship_quest_chat/adapters/http/app.py
```

Expected: all selected tests pass; finalize tests show no provider or TTS calls.

- [ ] **Step 7: Commit Task 4**

```bash
git add src/relationship_quest_chat/application/chapter_close.py \
  src/relationship_quest_chat/application/collaborators.py \
  src/relationship_quest_chat/adapters/http/service.py \
  src/relationship_quest_chat/adapters/http/app.py \
  tests/test_application_services.py tests/test_async_turn_output_api.py \
  tests/test_poc_identity_idempotency.py tests/test_poc_live_generation.py
git commit -m "feat: make finalize settlement only"
```

### Task 5: Support ordinary-dialogue-only PASS carryover and persistence recovery

**Files:**
- Modify: `src/relationship_quest_chat/domain/chapter/transcript.py`
- Modify: `src/relationship_quest_chat/application/assessment_input.py`
- Modify: `src/relationship_quest_chat/adapters/storage/postgres/schema.py` (comments only)
- Modify: `src/relationship_quest_chat/adapters/storage/postgres/repository.py` (comments/validation only if tests expose an assumption)
- Modify: `src/relationship_quest_chat/adapters/storage/in_memory.py` (comments/validation only if tests expose an assumption)
- Test: `tests/test_chapter_transcript.py`
- Test: `tests/test_cross_chapter_carryover.py`
- Test: `tests/test_split_run_repository_contract.py`
- Test: `tests/test_split_serde.py`

**Interfaces:**
- Consumes: a completed PASS snapshot with `final_proposal is None` and `final_character_dialogue is None`.
- Produces: `build_successful_chapter_archive(...)` with ordinary user/assistant pairs only.
- Preserves: legacy completed snapshots containing both terminal proposal and final dialogue append that pair to the archive.

- [ ] **Step 1: Add a failing transcript test for settlement-only PASS**

Add to `tests/test_chapter_transcript.py`:

```python
def test_pass_archive_accepts_settlement_only_completion() -> None:
    snapshot = _completed_pass_snapshot(
        first_meeting_contract(),
        run_id="run-settlement-only",
    )
    snapshot = replace(
        snapshot,
        final_proposal=None,
        final_character_dialogue=None,
    )

    archive = build_successful_chapter_archive(snapshot, "playthrough-1")

    assert len(archive.messages) == len(snapshot.dialogue_turns) * 2
    assert archive.messages[-2].content == snapshot.dialogue_turns[-1].user_message
    assert archive.messages[-1].content == snapshot.dialogue_turns[-1].character_dialogue
```

Use the file's existing snapshot factory and replace only the terminal fields; do not add a second test-only production builder.

- [ ] **Step 2: Run and confirm RED**

Run: `uv run pytest tests/test_chapter_transcript.py::test_pass_archive_accepts_settlement_only_completion -q`

Expected: `ChapterTranscriptViolation` says a terminal proposal/dialogue pair is required.

- [ ] **Step 3: Make the terminal pair optional but atomic**

In `build_successful_chapter_archive`:

```python
proposal = snapshot.final_proposal
final_dialogue = snapshot.final_character_dialogue
if (proposal is None) != (final_dialogue is None):
    raise ChapterTranscriptViolation(
        "archive terminal proposal and dialogue must either both exist or both be absent"
    )
if not snapshot.dialogue_turns:
    raise ChapterTranscriptViolation("archive requires ordinary dialogue")

messages = ordinary_messages(snapshot.dialogue_turns)
if proposal is not None and final_dialogue is not None:
    if proposal.turn_no != len(snapshot.dialogue_turns) + 1:
        raise ChapterTranscriptViolation(
            "terminal proposal must follow the committed dialogue turns"
        )
    messages.extend(
        (
            ChatMessage(role=ChatRole.USER, content=proposal.user_message),
            ChatMessage(role=ChatRole.ASSISTANT, content=final_dialogue),
        )
    )
```

Use the existing inline ordinary-message construction if extracting `ordinary_messages` would add an otherwise unused production helper.

- [ ] **Step 4: Add repository restart coverage**

Extend the repository contract test to persist:

1. ten ordinary turns ending in `RESOLVING`;
2. all ten assessments;
3. settlement with `terminal_action_present=True`;
4. completion without dialogue;
5. repository reload.

Assert after reload:

```python
assert persisted.snapshot.status is ChapterStatus.COMPLETED
assert persisted.snapshot.settlement is not None
assert persisted.snapshot.final_proposal is None
assert persisted.snapshot.final_character_dialogue is None
assert persisted.snapshot.settlement.metrics.proposal_present is True
```

Run this contract against in-memory and PostgreSQL fixtures where the existing parametrization supports both. No schema column is added: the existing settlement singleton plus run status is sufficient.

- [ ] **Step 5: Verify carryover and serde suites**

Run:

```bash
uv run pytest tests/test_chapter_transcript.py tests/test_cross_chapter_carryover.py \
  tests/test_split_run_repository_contract.py tests/test_split_serde.py -q
uv run ruff check src/relationship_quest_chat/domain/chapter/transcript.py \
  src/relationship_quest_chat/application/assessment_input.py
```

Expected: all selected tests pass. If PostgreSQL tests are marked and require `RQC_DATABASE_URL`, run the same selected node IDs in the configured integration environment before deployment.

- [ ] **Step 6: Commit Task 5**

```bash
git add src/relationship_quest_chat/domain/chapter/transcript.py \
  src/relationship_quest_chat/application/assessment_input.py \
  src/relationship_quest_chat/adapters/storage/postgres/schema.py \
  src/relationship_quest_chat/adapters/storage/postgres/repository.py \
  src/relationship_quest_chat/adapters/storage/in_memory.py \
  tests/test_chapter_transcript.py tests/test_cross_chapter_carryover.py \
  tests/test_split_run_repository_contract.py tests/test_split_serde.py
git commit -m "feat: archive settlement-only pass transcripts"
```

### Task 6: Align chat-svc documentation, logs, and complete Phase A verification

**Files:**
- Modify: `README.md`
- Modify: `docs/runbooks/chat-svc-deploy-rollback.md`
- Modify: `src/relationship_quest_chat/application/chapter_close.py`
- Modify: stale comments in files found by the exact search below
- Test: existing chat-svc test suite

**Interfaces:**
- Consumes: completed Tasks 1-5.
- Produces: an operationally documented and fully verified chat-svc Phase A.
- Gate: api-server files remain untouched through this task.

- [ ] **Step 1: Add bounded settlement logging**

After durable completion in `ChapterClose`, emit one operational event containing only:

```python
emit_operational_event(
    LOGGER,
    "chapter.finalized",
    runId=rec.run_id,
    outcome=snap.settlement.outcome.value,
    reasonCodes=list(snap.settlement.reason_codes),
    cutoffTurn=snap.settlement.metrics.settlement_cutoff_turn,
)
```

Do not add dialogue, evidence, prompt payloads, or user identifiers.

- [ ] **Step 2: Update docs and stale comments**

Run:

```bash
rg -n '15-turn|15턴|final writer|finalize.*TTS|최종 대사' \
  README.md docs/runbooks src/relationship_quest_chat tests
```

Update only statements that describe serving behavior changed by this spec:

- three chapters have ten ordinary turns;
- turn exhaustion leaves `RESOLVING` until `/finalize`;
- `/finalize` waits for assessment and returns settlement without terminal dialogue or TTS;
- deployment order is chat-svc before api-server;
- no generated-output safety claim applies to a provider call that no longer exists.

Keep historical design/evaluation documents unchanged.

- [ ] **Step 3: Run the full chat-svc verification gate**

Run:

```bash
uv run pytest -q
uv run ruff check src tests packages/relationship-quest-eval/src packages/relationship-quest-eval/tests
git diff --check
```

Expected: pytest exits 0 with no failures; Ruff exits 0; `git diff --check` emits no output.

- [ ] **Step 4: Run configured PostgreSQL integration coverage**

When `RQC_DATABASE_URL` is available, run:

```bash
uv run pytest -q -m pg tests/test_split_run_repository_contract.py \
  tests/test_poc_identity_idempotency.py
```

Expected: all selected PostgreSQL tests pass. If the integration database is unavailable, record this exact missing verification in the handoff; do not describe PostgreSQL verification as passed.

- [ ] **Step 5: Confirm api-server is still untouched**

Run:

```bash
git -C /Users/johnhuh619/projects/api-server status --short
git -C /Users/johnhuh619/projects/relationship-quest-chat status --short
```

Expected: api-server shows only its pre-existing worker changes; no files from Phase B appear. Chat-svc shows only intentional Task 6 changes plus the user's pre-existing unrelated files.

- [ ] **Step 6: Commit Task 6**

```bash
git add README.md docs/runbooks/chat-svc-deploy-rollback.md \
  src/relationship_quest_chat/application/chapter_close.py
git add -u src/relationship_quest_chat tests
git commit -m "docs: align settlement-only finalize operations"
```

Before committing, inspect `git diff --cached --name-only` and unstage any unrelated user file. Do not stage `packages/relationship-quest-eval/src/relationship_quest_eval/golden_conversation.py` unless this task intentionally changed it and the user separately authorized that overlap.

---

## Phase B Gate: wait for the api-server worktree

Do not start Tasks 7-9 immediately after Phase A merely because chat-svc is ready.

- [ ] **Gate 1: Inspect api-server ownership state**

Run:

```bash
git -C /Users/johnhuh619/projects/api-server status --short
git -C /Users/johnhuh619/projects/api-server branch --show-current
```

Expected before proceeding: the user confirms the existing api-server worktree task is complete and the files below are free to edit:

- `backend2/app/services/character/chat_svc.py`
- `backend2/app/services/character_chat/service.py`
- `backend2/tests/test_chat_svc.py`

If any overlap remains, stop Phase B and report the exact paths. Do not stash, reset, overwrite, or create a competing edit.

## Phase B: api-server

### Task 7: Poll the tenth committed reply before checking run usability

**Files:**
- Modify: `/Users/johnhuh619/projects/api-server/backend2/app/services/character/chat_svc.py`
- Test: `/Users/johnhuh619/projects/api-server/backend2/tests/test_chat_svc.py`

**Interfaces:**
- Produces: `_run_body(client, member_id, run_id) -> dict | None`.
- Produces: `_character_lines(body: dict) -> list[str]` as a pure projection.
- Changes: `send_turn(member_id, character_id, run_id, text, *, tts_client_id=None)` so the caller identity needed for background deduplication is available.
- Preserves: current local-chat fallback when chat-svc never commits a reply.

- [ ] **Step 1: Add a failing poll-order regression test**

In `backend2/tests/test_chat_svc.py`, use `pytest.mark.asyncio`, monkeypatch `httpx.AsyncClient`, and return these run snapshots in order:

```python
before = {
    "chapter": {"status": "ACTIVE"},
    "turn": {"used": 9, "remaining": 1, "maximum": 10},
    "messages": [{"turnNo": 9, "role": "character", "text": "아홉 번째"}],
}
last = {
    "chapter": {"status": "RESOLVING"},
    "turn": {"used": 10, "remaining": 0, "maximum": 10},
    "messages": [
        {"turnNo": 9, "role": "character", "text": "아홉 번째"},
        {"turnNo": 10, "role": "character", "text": "열 번째"},
    ],
}
```

Assert `send_turn(...) == ["열 번째"]`. Stub background scheduling in this test so it records the terminal run without awaiting finalize.

- [ ] **Step 2: Run and confirm RED**

Run from `/Users/johnhuh619/projects/api-server/backend2`:

```bash
uv run pytest tests/test_chat_svc.py::test_send_turn_returns_tenth_line_before_closed_run_fallback -q
```

Expected: existing polling calls `_is_usable()` and returns `None` before reading the tenth line.

- [ ] **Step 3: Refactor polling around one run body**

Move run fetching out of the nested `_character_lines` helper:

```python
async def _run_body(client: httpx.AsyncClient, member_id: int, run_id: str) -> dict | None:
    response = await client.get(
        f"{base_or_empty()}/v1/runs/{run_id}",
        headers=_headers(member_id),
    )
    if response.status_code != 200:
        return None
    return response.json()


def _character_lines(body: dict | None) -> list[str]:
    if body is None:
        return []
    return [
        message.get("text", "")
        for message in body.get("messages") or []
        if message.get("role") == "character" and (message.get("turnNo") or 0) > 0
    ]
```

In each poll, fetch once, compare lines first, and inspect closure only if no line appeared:

```python
body = await _run_body(client, member_id, run_id)
lines = _character_lines(body)
if len(lines) > before:
    new_lines = lines[before:]
    if ((body or {}).get("turn") or {}).get("remaining") == 0:
        _schedule_finalize(member_id, character_id, run_id)
    return new_lines
if polls % 5 == 0 and not _body_is_usable(body):
    return None
```

Make `_body_is_usable(body)` pure and have `_is_usable()` call `_run_body()` plus that projection for existing callers.

- [ ] **Step 4: Thread `character_id` from the caller**

Change `send_turn` to accept `character_id`. Update `backend2/app/services/character_chat/service.py`:

```python
delegated = await chat_svc.send_turn(
    member_id,
    character.id,
    run_id,
    message,
    tts_client_id=tts_client_id,
)
```

Update every direct test caller to the same positional order.

- [ ] **Step 5: Verify GREEN**

Run:

```bash
uv run pytest tests/test_chat_svc.py -q
uv run pytest tests -q -k "character_chat or chat_svc"
```

Expected: selected tests pass.

- [ ] **Step 6: Commit Task 7 in api-server**

```bash
git add backend2/app/services/character/chat_svc.py \
  backend2/app/services/character_chat/service.py \
  backend2/tests/test_chat_svc.py
git commit -m "fix: return final chat turn before settlement"
```

### Task 8: Schedule, deduplicate, and recover api-server finalize work

**Files:**
- Modify: `/Users/johnhuh619/projects/api-server/backend2/app/services/character/chat_svc.py`
- Test: `/Users/johnhuh619/projects/api-server/backend2/tests/test_chat_svc.py`
- Test: `/Users/johnhuh619/projects/api-server/backend2/tests/test_character_ledger.py` if its HTTP harness already covers relationship accumulation.

**Interfaces:**
- Produces: `_finalizations: dict[tuple[int, int], asyncio.Task[None]]`.
- Produces: `_schedule_finalize(member_id: int, character_id: int, run_id: str) -> None`.
- Produces: `_finalize_and_accumulate(member_id: int, character_id: int, run_id: str, *, recovered: bool = False) -> None`.
- Consumes: existing `_finalize`, `_accumulate`, and `ensure_run` journey/run lookup.

- [ ] **Step 1: Add failing background and deduplication tests**

Add tests that monkeypatch `_finalize_and_accumulate` with an `asyncio.Event`-controlled coroutine:

```python
@pytest.mark.asyncio
async def test_schedule_finalize_deduplicates_live_member_character_task(monkeypatch) -> None:
    started = 0
    release = asyncio.Event()

    async def fake_finalize(*_args, **_kwargs) -> None:
        nonlocal started
        started += 1
        await release.wait()

    monkeypatch.setattr(chat_svc, "_finalize_and_accumulate", fake_finalize)
    chat_svc._finalizations.clear()

    chat_svc._schedule_finalize(1, 2, "run-10")
    chat_svc._schedule_finalize(1, 2, "run-10")
    await asyncio.sleep(0)

    assert started == 1
    release.set()
    await chat_svc._finalizations[(1, 2)]
```

Add a second test proving `send_turn` returns the tenth line while the fake finalize coroutine is still blocked.

- [ ] **Step 2: Run and confirm RED**

Run:

```bash
uv run pytest tests/test_chat_svc.py -q -k "schedule_finalize or returns_tenth_line_without_waiting"
```

Expected: `_finalizations` or `_schedule_finalize` does not exist.

- [ ] **Step 3: Implement process-local task coordination**

Add near `_resets`:

```python
_finalizations: dict[tuple[int, int], asyncio.Task[None]] = {}


def _schedule_finalize(member_id: int, character_id: int, run_id: str) -> None:
    key = (member_id, character_id)
    running = _finalizations.get(key)
    if running is not None and not running.done():
        return
    logger.info("chat_svc.finalize_scheduled run=%s", run_id)
    _finalizations[key] = asyncio.create_task(
        _finalize_and_accumulate(member_id, character_id, run_id)
    )


async def _finalize_and_accumulate(
    member_id: int,
    character_id: int,
    run_id: str,
    *,
    recovered: bool = False,
) -> None:
    axes = await _finalize(member_id, run_id)
    if axes is None:
        logger.warning("chat_svc.finalize_failed run=%s", run_id)
        return
    await _accumulate(member_id, character_id, axes)
    logger.info(
        "chat_svc.finalize_%s run=%s",
        "recovered" if recovered else "completed",
        run_id,
    )
```

Do not add an internal retry loop.

- [ ] **Step 4: Make `ensure_run()` await or recover settlement**

At the start of `ensure_run`, after existing reset coordination, await a live finalize task for the same key:

```python
pending_finalize = _finalizations.get((member_id, character_id))
if pending_finalize is not None and not pending_finalize.done():
    try:
        await pending_finalize
    except Exception:
        logger.warning("chat_svc.finalize_task_failed", exc_info=True)
```

When journey lookup finds an unusable active/resolving run and no live task completed it, call:

```python
await _finalize_and_accumulate(
    member_id,
    character_id,
    run_id,
    recovered=True,
)
```

Then refresh journey and select the next available/retry chapter as the current code already does.

- [ ] **Step 5: Prove affinity is not double-applied**

Use the existing relationship test fixture to call `relationship.settle_run` twice after one `start_run`. Assert the first call returns totals and the second returns `None`, because `affinity_base` was cleared. Keep this as the api-server correctness boundary for duplicate chat-svc finalize responses.

- [ ] **Step 6: Verify GREEN**

Run:

```bash
uv run pytest tests/test_chat_svc.py tests/test_character_ledger.py -q
```

Expected: all selected tests pass.

- [ ] **Step 7: Commit Task 8 in api-server**

```bash
git add backend2/app/services/character/chat_svc.py \
  backend2/tests/test_chat_svc.py backend2/tests/test_character_ledger.py
git commit -m "feat: finalize exhausted chat runs in background"
```

### Task 9: Complete api-server verification and cross-service handoff

**Files:**
- Modify: `/Users/johnhuh619/projects/api-server/backend2/app/services/character/chat_svc.py` comments/docstrings only if stale
- Modify: `/Users/johnhuh619/projects/api-server/backend2/tests/test_chat_svc.py` only for final integration coverage
- Modify: `docs/runbooks/chat-svc-deploy-rollback.md` in chat-svc if Phase B deployment notes need final command examples

**Interfaces:**
- Consumes: completed chat-svc Phase A and api-server Tasks 7-8.
- Produces: verified deployment order and an evidence-based handoff.

- [ ] **Step 1: Add the end-to-end orchestration test**

Create one api-server service-level test with fake chat-svc responses proving this exact sequence:

```text
POST /messages -> 202
GET run -> ninth line, ACTIVE, remaining 1
GET run -> tenth line, RESOLVING, remaining 0
send_turn returns tenth line
background POST /finalize -> 200 COMPLETED settlement
next ensure_run observes refreshed journey and opens the next chapter
```

Assert finalize is called once and only after the tenth line has been observed.

- [ ] **Step 2: Run api-server's full verification**

From `/Users/johnhuh619/projects/api-server/backend2` run:

```bash
uv run pytest -q
git diff --check
```

Expected: pytest exits 0; `git diff --check` emits no output.

- [ ] **Step 3: Rerun chat-svc contract gates after api-server completion**

From `/Users/johnhuh619/projects/relationship-quest-chat` run:

```bash
uv run pytest -q tests/test_async_turn_output_api.py \
  tests/test_application_services.py tests/test_poc_identity_idempotency.py \
  tests/test_cross_chapter_carryover.py
uv run ruff check src tests
```

Expected: all selected tests pass and Ruff exits 0.

- [ ] **Step 4: Verify worktree separation before the final handoff**

Run:

```bash
git -C /Users/johnhuh619/projects/relationship-quest-chat status --short
git -C /Users/johnhuh619/projects/api-server status --short
git -C /Users/johnhuh619/projects/relationship-quest-chat log -6 --oneline
git -C /Users/johnhuh619/projects/api-server log -4 --oneline
```

Expected: each repository contains only its intentional commits plus explicitly identified pre-existing user changes. No file is silently shared, stashed, or overwritten.

- [ ] **Step 5: Record deployment and rollback order**

The handoff must state:

```text
Deploy: chat-svc first, then api-server.
Rollback: api-server first, then chat-svc.
```

Also report whether PostgreSQL integration tests ran, the exact full-suite pass counts for both repositories, and any intentionally deferred cleanup of legacy `runtime.turnLimit` or `ttsClientId` fields.

- [ ] **Step 6: Commit final comment/test adjustments in their owning repositories**

In api-server:

```bash
git add backend2/app/services/character/chat_svc.py backend2/tests/test_chat_svc.py
git commit -m "test: verify automatic chat settlement handoff"
```

In chat-svc, only if the runbook changed after Phase B:

```bash
git add docs/runbooks/chat-svc-deploy-rollback.md
git commit -m "docs: record finalize deployment order"
```

Skip either commit when its staged diff is empty; do not create empty commits.
