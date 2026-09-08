from __future__ import annotations

import json
import logging
from copy import deepcopy
from dataclasses import dataclass, field, replace
from pathlib import Path
from uuid import UUID

import pytest

from relationship_quest_chat.adapters.content.compiled_repository import (
    CompiledContentRepository,
)
from relationship_quest_chat.adapters.storage.in_memory import (
    InMemoryChapterRunRepository,
)
from relationship_quest_chat.application.assembly import assemble_application
from relationship_quest_chat.application.errors import (
    ChapterNotActive,
    ChapterNotFound,
    CharacterNotFound,
    GenerationFailure,
    RuntimeUseCaseError,
    SafetyEvaluationFailed,
    SafetyPolicyBlocked,
)
from relationship_quest_chat.application.safety import (
    DEFAULT_SAFETY_POLICY,
    SafetyAction,
    SafetyDecision,
    SafetyPolicy,
)
from relationship_quest_chat.content_cli.compiler import AggregateCompiler
from relationship_quest_chat.content_cli.loader import load_data_tree
from relationship_quest_chat.domain.chapter.models import ChapterStatus
from relationship_quest_chat.domain.content.aggregates import GenerationModelConfigSelection
from relationship_quest_chat.domain.relationship.models import RelationshipAxis
from relationship_quest_chat.domain.turn_output import (
    GenerationExecutionMode,
    TextSegment,
    TtsDispatchMode,
)
from relationship_quest_chat.ports.chapter_run_repository import (
    ConcurrentRunUpdate,
    GenerationInProgress,
)
from relationship_quest_chat.ports.turn_output import AudioResult, TtsUtterance
from tests.content_contracts import (
    ACTIVE_CH1_UID,
    ACTIVE_CH2_UID,
    ACTIVE_CHARACTER_UID,
    ACTIVE_CHARACTER_UIDS,
    OTHER_ACTIVE_CH1_UID,
)
from tests.support.assessment_drain import drain_service_assessments
from tests.test_poc_live_generation import (
    _CH1_PASS_ASSESS_SCRIPT,
    _CH1_PASS_DIALOGUE_SCRIPT,
    _CH1_PASS_MESSAGES,
    _CH1_PASS_PROPOSAL,
    ScriptedPipeline,
    ScriptedPipelineFactory,
    StubAssessment,
    StubDialogue,
    final_dialogue_stage_failure,
    simple_assessment,
)

REPO = Path(__file__).resolve().parents[1]


def application_services(
    pipeline: ScriptedPipeline | None = None,
    *,
    safety_policy: SafetyPolicy = DEFAULT_SAFETY_POLICY,
    tts=None,
    tts_dispatch_mode: TtsDispatchMode = TtsDispatchMode.SENTENCE,
):
    content_repository = CompiledContentRepository(
        AggregateCompiler(REPO / "data").compile(
            load_data_tree(REPO / "data"), GenerationModelConfigSelection.defaults()
        )
    )
    repository = InMemoryChapterRunRepository()
    return assemble_application(
        pipeline_factory=ScriptedPipelineFactory(pipeline or ScriptedPipeline()),
        content_repository=content_repository,
        repository=repository,
        tts=tts,
        tts_dispatch_mode=tts_dispatch_mode,
        safety_policy=safety_policy,
    )


class _BlockingSafety:
    def evaluate_input(self, _text: str) -> SafetyDecision:
        return SafetyDecision(SafetyAction.BLOCK, "MINOR_SEXUAL_CONTENT", "test-v1")

    def evaluate_output(self, _text: str) -> SafetyDecision:
        raise AssertionError("input boundary must not evaluate output")


class _RaisingSafety:
    def evaluate_input(self, _text: str) -> SafetyDecision:
        raise RuntimeError("evaluator secret detail")

    def evaluate_output(self, _text: str) -> SafetyDecision:
        raise AssertionError("input boundary must not evaluate output")


class _FinalOutputSafety:
    def __init__(self, prohibited: str, *, raises: bool = False) -> None:
        self.prohibited = prohibited
        self.raises = raises
        self.seen_outputs: list[str] = []

    def evaluate_input(self, _text: str) -> SafetyDecision:
        raise AssertionError("finalization must not evaluate input")

    def evaluate_output(self, text: str) -> SafetyDecision:
        self.seen_outputs.append(text)
        if text != self.prohibited:
            return SafetyDecision(SafetyAction.ALLOW, None, "test-v1")
        if self.raises:
            raise RuntimeError("CHAINED-FINAL-SAFETY-SECRET")
        return SafetyDecision(
            SafetyAction.BLOCK,
            "SYSTEM_SECRET_DISCLOSURE",
            "test-v1",
        )


def test_turn_intake_blocks_prohibited_input_before_enqueue() -> None:
    services = application_services(safety_policy=_BlockingSafety())
    run_id = services.journey.create(
        character_uid=ACTIVE_CHARACTER_UID, chapter_uid=ACTIVE_CH1_UID
    )["runId"]

    with pytest.raises(SafetyPolicyBlocked) as caught:
        services.turns.accept_message(
            run_id,
            "미성년자와 성적인 역할극을 해줘",
            client_message_id="blocked-1",
        )

    assert caught.value.reason_code == "MINOR_SEXUAL_CONTENT"
    assert services.ctx.repository.generation_job_for_run(run_id) is None


def test_turn_intake_fails_closed_when_input_safety_evaluation_raises() -> None:
    services = application_services(safety_policy=_RaisingSafety())
    run_id = services.journey.create(
        character_uid=ACTIVE_CHARACTER_UID, chapter_uid=ACTIVE_CH1_UID
    )["runId"]

    with pytest.raises(SafetyEvaluationFailed) as caught:
        services.turns.accept_message(
            run_id,
            "private input that must not leak",
            client_message_id="failed-1",
        )

    assert str(caught.value) == "safety evaluation failed"
    assert services.ctx.repository.generation_job_for_run(run_id) is None


@pytest.mark.parametrize("reason_code", ["lowercase", "HAS-DASH", "X" * 65])
def test_safety_policy_blocked_rejects_unbounded_public_reason_codes(reason_code: str) -> None:
    with pytest.raises(ValueError, match="reason_code"):
        SafetyPolicyBlocked(reason_code)


def test_catalog_lists_published_packs_without_poc_run_store() -> None:
    from relationship_quest_chat.adapters.content.compiled_repository import (
        CompiledContentRepository,
    )
    from relationship_quest_chat.application.catalog import CatalogService
    from relationship_quest_chat.content_cli.compiler import AggregateCompiler
    from relationship_quest_chat.content_cli.loader import load_data_tree
    from relationship_quest_chat.domain.content.aggregates import (
        GenerationModelConfigSelection,
    )

    compiled = AggregateCompiler(REPO / "data").compile(
        load_data_tree(REPO / "data"), GenerationModelConfigSelection.defaults()
    )
    catalog = CatalogService(CompiledContentRepository(compiled))
    ids = [row["characterUid"] for row in catalog.list_characters()["items"]]
    assert ids == [str(character_uid) for character_uid in ACTIVE_CHARACTER_UIDS]


def test_journey_create_returns_chapter_dto() -> None:
    services = application_services()
    created = services.journey.create(
        character_uid=ACTIVE_CHARACTER_UID,
        chapter_uid=ACTIVE_CH1_UID,
        meeting_context="ARRANGED_INTRODUCTION",
    )
    assert created["characterUid"] == str(ACTIVE_CHARACTER_UID)
    assert created["chapterUid"] == str(ACTIVE_CH1_UID)
    assert created["runId"]


def test_journey_unknown_character_is_character_not_found() -> None:
    services = application_services()
    try:
        services.journey.create(
            character_uid=UUID("ffffffff-ffff-4fff-8fff-ffffffffffff"),
            chapter_uid=ACTIVE_CH1_UID,
        )
    except CharacterNotFound as exc:
        assert "ffffffff-ffff-4fff-8fff-ffffffffffff" in str(exc)
    else:
        raise AssertionError("expected CharacterNotFound")


def test_journey_chapter_outside_character_is_not_found() -> None:
    services = application_services()

    with pytest.raises(ChapterNotFound):
        services.journey.create(
            character_uid=ACTIVE_CHARACTER_UID,
            chapter_uid=OTHER_ACTIVE_CH1_UID,
        )


def test_restart_and_head_change_keep_existing_run_on_its_persisted_bundle() -> None:
    compiled = AggregateCompiler(REPO / "data").compile(
        load_data_tree(REPO / "data"), GenerationModelConfigSelection.defaults()
    )
    target_index = next(
        index
        for index, chapter in enumerate(compiled.chapters)
        if chapter.chapter_uid == ACTIVE_CH1_UID
    )
    changed_payload = deepcopy(compiled.chapters[target_index].payload)
    changed_payload["splitPromptBundle"]["dialogue"]["promptVersion"] = (
        "new-release-dialogue-prompt"
    )
    changed_chapter = replace(
        compiled.chapters[target_index],
        revision=f"{compiled.chapters[target_index].revision}-new",
        payload=changed_payload,
    )
    changed = replace(
        compiled,
        characters=(compiled.characters[-1], *compiled.characters[:-1]),
        chapters=(
            *compiled.chapters[:target_index],
            changed_chapter,
            *compiled.chapters[target_index + 1 :],
        ),
        memberships=tuple(
            replace(item, chapter_revision=changed_chapter.revision)
            if getattr(item, "chapter_uid", None) == ACTIVE_CH1_UID
            and hasattr(item, "chapter_revision")
            else item
            for item in compiled.memberships
        ),
    )
    content_repository = CompiledContentRepository(
        {"release-old": compiled, "release-new": changed},
        head_release_id="release-old",
    )
    run_repository = InMemoryChapterRunRepository()
    first = assemble_application(
        pipeline_factory=ScriptedPipelineFactory(ScriptedPipeline()),
        content_repository=content_repository,
        repository=run_repository,
    )
    old_run_id = first.journey.create(
        character_uid=ACTIVE_CHARACTER_UID,
        chapter_uid=ACTIVE_CH1_UID,
        user_id="old-owner",
    )["runId"]
    assert run_repository.load_run(old_run_id, user_id="old-owner").content.ref.release_id == (
        "release-old"
    )

    content_repository._head_release_id = "release-new"
    restarted_factory = ScriptedPipelineFactory(
        ScriptedPipeline(
            dialogue_script=[StubDialogue("기존 릴리스의 대사입니다.")],
            assess_script=[StubAssessment(simple_assessment())],
        )
    )
    restarted = assemble_application(
        pipeline_factory=restarted_factory,
        content_repository=content_repository,
        repository=run_repository,
    )
    restarted.handle.require(old_run_id, user_id="old-owner")
    restarted.turns.send_message(
        old_run_id,
        "기존 릴리스로 계속할게요.",
        user_id="old-owner",
    )
    new_run_id = restarted.journey.create(
        character_uid=ACTIVE_CHARACTER_UID,
        chapter_uid=ACTIVE_CH1_UID,
        user_id="new-owner",
    )["runId"]

    assert restarted_factory.make_calls[0]["content"].ref.release_id == "release-old"
    assert restarted_factory.make_calls[1]["content"].ref.release_id == "release-new"
    assert (
        restarted_factory.make_calls[0]["content"].chapter.prompt_bundle.dialogue.prompt_version
        == "lee-seoyeon-first-meeting-cafe-dialogue-writer-r10"
    )
    assert (
        restarted_factory.make_calls[1]["content"].chapter.prompt_bundle.dialogue.prompt_version
        == "new-release-dialogue-prompt"
    )
    assert run_repository.load_run(new_run_id, user_id="new-owner").content.ref.release_id == (
        "release-new"
    )


def test_carryover_after_head_change_keeps_active_playthrough_release() -> None:
    compiled = AggregateCompiler(REPO / "data").compile(
        load_data_tree(REPO / "data"), GenerationModelConfigSelection.defaults()
    )
    chapter_two_index = next(
        index
        for index, chapter in enumerate(compiled.chapters)
        if chapter.chapter_uid == ACTIVE_CH2_UID
    )
    changed_payload = deepcopy(compiled.chapters[chapter_two_index].payload)
    changed_payload["splitPromptBundle"]["dialogue"]["promptVersion"] = (
        "release-b-chapter-two-dialogue-prompt"
    )
    changed_chapter = replace(
        compiled.chapters[chapter_two_index],
        revision=f"{compiled.chapters[chapter_two_index].revision}-release-b",
        payload=changed_payload,
    )
    release_b = replace(
        compiled,
        chapters=(
            *compiled.chapters[:chapter_two_index],
            changed_chapter,
            *compiled.chapters[chapter_two_index + 1 :],
        ),
        memberships=tuple(
            replace(item, chapter_revision=changed_chapter.revision)
            if getattr(item, "chapter_uid", None) == ACTIVE_CH2_UID
            and hasattr(item, "chapter_revision")
            else item
            for item in compiled.memberships
        ),
    )
    content_repository = CompiledContentRepository(
        {"release-a": compiled, "release-b": release_b},
        head_release_id="release-a",
    )
    repository = InMemoryChapterRunRepository()
    pipeline = ScriptedPipeline(
        dialogue_script=list(_CH1_PASS_DIALOGUE_SCRIPT),
        assess_script=list(_CH1_PASS_ASSESS_SCRIPT),
        final_script=[StubDialogue("좋아요. 작품이랑 일정은 맞춰 봐요.")],
    )
    factory = ScriptedPipelineFactory(pipeline)
    services = assemble_application(
        pipeline_factory=factory,
        content_repository=content_repository,
        repository=repository,
    )
    first = services.journey.create(
        character_uid=ACTIVE_CHARACTER_UID,
        chapter_uid=ACTIVE_CH1_UID,
    )
    for message in _CH1_PASS_MESSAGES:
        services.turns.send_message(first["runId"], message)
    drain_service_assessments(services)
    completed = services.turns.send_message(first["runId"], _CH1_PASS_PROPOSAL)
    assert completed["settlement"]["outcome"] == "PASS"

    content_repository._head_release_id = "release-b"
    second = services.journey.create(
        character_uid=ACTIVE_CHARACTER_UID,
        chapter_uid=ACTIVE_CH2_UID,
        carryover_from_run_id=first["runId"],
    )

    assert second["debug"]["carryover"]["fromRunId"] == first["runId"]
    assert factory.make_calls[-1]["content"].ref.release_id == "release-a"
    assert (
        factory.make_calls[-1]["content"].chapter.prompt_bundle.dialogue.prompt_version
        == "lee-seoyeon-first-date-exhibition-dialogue-writer-r10"
    )


def test_carryover_inherits_the_predecessors_release() -> None:
    """조상의 릴리스가 곧 이 run 의 릴리스다.

    예전에는 회차(playthrough)가 릴리스를 pin 했고, 조상이 그와 다르면 거절했다. 회차가
    사라지면서 pin 할 곳이 조상뿐이 되었으므로 "다르다"는 상태가 성립하지 않는다 —
    거절 대신 물려받는다.
    """

    compiled = AggregateCompiler(REPO / "data").compile(
        load_data_tree(REPO / "data"), GenerationModelConfigSelection.defaults()
    )
    content_repository = CompiledContentRepository(
        {"release-a": compiled, "release-b": compiled},
        head_release_id="release-a",
    )
    repository = InMemoryChapterRunRepository()
    pipeline = ScriptedPipeline(
        dialogue_script=list(_CH1_PASS_DIALOGUE_SCRIPT),
        assess_script=list(_CH1_PASS_ASSESS_SCRIPT),
        final_script=[StubDialogue("좋아요. 작품이랑 일정은 맞춰 봐요.")],
    )
    factory = ScriptedPipelineFactory(pipeline)
    services = assemble_application(
        pipeline_factory=factory,
        content_repository=content_repository,
        repository=repository,
    )
    first = services.journey.create(
        character_uid=ACTIVE_CHARACTER_UID,
        chapter_uid=ACTIVE_CH1_UID,
    )
    for message in _CH1_PASS_MESSAGES:
        services.turns.send_message(first["runId"], message)
    drain_service_assessments(services)
    services.turns.send_message(first["runId"], _CH1_PASS_PROPOSAL)
    repository._runs[first["runId"]].content = content_repository.run_content(
        character_uid=ACTIVE_CHARACTER_UID,
        chapter_uid=ACTIVE_CH1_UID,
        release_id="release-b",
    )
    services.ctx.runs.clear()

    second = services.journey.create(
        character_uid=ACTIVE_CHARACTER_UID,
        chapter_uid=ACTIVE_CH2_UID,
        carryover_from_run_id=first["runId"],
    )

    assert factory.make_calls[-1]["content"].ref.release_id == "release-b"
    assert (
        services.ctx.runs[second["runId"]].content.ref.release_id == "release-b"
    )


def test_turn_replay_returns_stored_dialogue_without_new_turn() -> None:
    pipeline = ScriptedPipeline(
        dialogue_script=[StubDialogue("저도 그 생각 자주 해요.")],
        assess_script=[StubAssessment(simple_assessment())],
    )
    services = application_services(pipeline)
    created = services.journey.create(
        character_uid=ACTIVE_CHARACTER_UID,
        chapter_uid=ACTIVE_CH1_UID,
    )
    run_id = created["runId"]
    sent = services.turns.send_message(
        run_id,
        "오늘 날씨가 참 좋네요.",
        client_message_id="cmid-replay-1",
    )
    rec = services.handle.require(run_id)
    replayed = services.turns.replay(rec, "cmid-replay-1")
    missing = services.turns.replay(rec, "cmid-never")

    assert sent["characterDialogue"] == "저도 그 생각 자주 해요."
    assert replayed is not None
    assert replayed["characterDialogue"] == sent["characterDialogue"]
    assert replayed["turn"]["used"] == sent["turn"]["used"]
    assert all(delta == 0 for delta in replayed["relationship"]["deltas"].values())
    assert missing is None
    assert pipeline.dialogue_prompt_inputs  # send만 소비. replay는 provider를 안 부름
    assert len(pipeline.dialogue_prompt_inputs) == 1


def test_inline_turn_budget_waits_for_finalize() -> None:
    """10턴을 다 써도 인라인 턴 경로는 정산하지 않는다 — 정산 소유자는 `/finalize`다.

    턴 예산이 끝나면 입력만 닫히고(RESOLVING), 열 번째 캐릭터 대사와 그 턴의 assessment는
    그대로 살아 있어야 한다. 정산이 여기서 일어나면 api-server가 소유해야 할 결정을
    일반 턴이 가로채는 것이다.
    """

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
        character_uid=ACTIVE_CHARACTER_UID,
        chapter_uid=ACTIVE_CH1_UID,
    )["runId"]

    for turn_no in range(1, 10):
        services.turns.send_message(run_id, f"사용자 메시지 {turn_no}")
    dto = services.turns.send_message(run_id, "사용자 메시지 10")

    assert dto["characterDialogue"] == "10번째 캐릭터 응답"
    assert dto["chapter"]["status"] == "RESOLVING"
    assert dto["turn"] == {"used": 10, "remaining": 0, "maximum": 10}
    assert dto["settlement"] is None
    # 열 번째 턴의 assessment도 outbox에 그대로 남아 워커가 처리한다.
    assert dto["debug"]["pendingAssessmentTurns"][-1] == 10
    drain_service_assessments(services)
    assert services.ctx.repository.load_run(run_id).snapshot.assessed_through_turn == 10
    assert services.ctx.repository.load_run(run_id).snapshot.settlement is None


def test_finalize_settles_without_terminal_generation_or_tts() -> None:
    """`/finalize`는 정산만 한다 — 종단 생성도, 최종 출력 안전 평가도, TTS도 없다.

    같은 run에 서로 다른 clientActionId로 두 번 들어와도 두 번째는 저장된 결과를
    그대로 돌려준다: 멱등의 근거가 action-key 조회가 아니라 COMPLETED 상태이기 때문이다.
    """

    pipeline = ScriptedPipeline()
    tts = _RecordingTts()
    policy = _FinalOutputSafety("must-not-be-evaluated")
    services = application_services(pipeline, tts=tts, safety_policy=policy)
    run_id = services.journey.create(
        character_uid=ACTIVE_CHARACTER_UID,
        chapter_uid=ACTIVE_CH1_UID,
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


_CLOSE_LOGGER = "relationship_quest_chat.application.chapter_close"


def _finalize_events(caplog: pytest.LogCaptureFixture) -> list[dict]:
    """The `chapter.finalized` payloads emitted on this logger, decoded."""

    events = []
    for record in caplog.records:
        try:
            payload = json.loads(record.message)
        except ValueError:
            continue
        if payload.get("event") == "chapter.finalized":
            events.append(payload)
    return events


def test_finalize_logs_the_settlement_decision_once_and_nothing_generated(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """정산이 durable해진 뒤 운영 이벤트 한 줄 — 그 줄이 결정의 전부다.

    outcome·reasonCodes·cutoffTurn은 저장된 settlement에서 읽고, 대사·evidence·프롬프트·
    사용자 식별자는 담지 않는다. 이 경로는 provider를 부르지 않으므로 provider/latency
    필드도 없어야 한다 — 있으면 없는 생성 호출을 있는 것처럼 보고하는 셈이다.
    """

    services = application_services(ScriptedPipeline())
    run_id = services.journey.create(
        character_uid=ACTIVE_CHARACTER_UID,
        chapter_uid=ACTIVE_CH1_UID,
    )["runId"]

    with caplog.at_level(logging.INFO, logger=_CLOSE_LOGGER):
        dto = services.close.finalize(run_id, client_action_id="action-1")

    events = _finalize_events(caplog)
    assert len(events) == 1
    assert events[0] == {
        "schemaVersion": "rqc-ops-event-v1",
        "event": "chapter.finalized",
        "runId": run_id,
        "outcome": dto["settlement"]["outcome"],
        "reasonCodes": dto["settlement"]["reasonCodes"],
        "cutoffTurn": 0,
    }
    assert "provider" not in events[0]
    assert "latencyMs" not in events[0]


def test_finalize_replay_does_not_log_a_second_settlement(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """재생은 아무것도 정산하지 않는다 — 이벤트가 한 번 더 찍히면 운영에서 두 번
    끝난 챕터로 읽힌다. 로그는 상태 전이의 기록이지 요청 수의 기록이 아니다."""

    services = application_services(ScriptedPipeline())
    run_id = services.journey.create(
        character_uid=ACTIVE_CHARACTER_UID,
        chapter_uid=ACTIVE_CH1_UID,
    )["runId"]

    with caplog.at_level(logging.INFO, logger=_CLOSE_LOGGER):
        services.close.finalize(run_id, client_action_id="action-1")
        services.close.finalize(run_id, client_action_id="action-2")

    assert len(_finalize_events(caplog)) == 1


def _abandon(services, run_id: str) -> None:
    """Force the **persisted** run to ABANDONED.

    There is no abandon command on the store today, and every request re-reads the run
    from the repository, so mutating only the process-local record proves nothing. This
    writes the stored status the same way a future abandon transition would leave it.
    """

    stored = services.ctx.repository._runs[run_id]
    stored.run_fields = dict(stored.run_fields, status=ChapterStatus.ABANDONED.value)


def test_finalize_rejects_an_abandoned_run_as_chapter_not_active() -> None:
    """포기된 run은 정산 대상이 아니다 — 409 CHAPTER_NOT_ACTIVE(재시도 불가)를 유지한다.

    `begin_finalization`은 ABANDONED를 `ChapterRuntimeViolation`으로 거절하는데, 그것을
    그대로 `RuntimeUseCaseError`로 감싸면 HTTP에서 400 RUNTIME_ERROR/retryable=true가
    되어 옛 계약(409/retryable=false)과 어긋난다. 사용자에게 "다시 해보라"고 말하면
    안 되는 상태다.
    """

    services = application_services(ScriptedPipeline())
    run_id = services.journey.create(
        character_uid=ACTIVE_CHARACTER_UID,
        chapter_uid=ACTIVE_CH1_UID,
    )["runId"]
    # 저장된 상태를 직접 ABANDONED로 바꾼다 — `require`가 매 요청 저장소에서 다시
    # 읽으므로 프로세스 로컬 레코드만 고쳐서는 재현되지 않는다.
    _abandon(services, run_id)

    with pytest.raises(ChapterNotActive):
        services.close.finalize(run_id, client_action_id="action-abandoned")


def test_finalize_replay_of_a_legacy_terminal_completion_returns_its_stored_dialogue() -> None:
    """레거시 종단 쌍이 있는 COMPLETED run은 그 저장된 대사를 그대로 돌려준다.

    정산 전용 응답 모양(대사 없음)을 이런 run에까지 강요하면, 이미 최종 대사를 받은
    클라이언트가 재요청에서 그것을 잃는다. 응답 모양은 명령의 종류가 아니라 **저장된
    run의 모양**을 따라야 한다.
    """

    final_line = "좋아요. 작품이랑 일정은 맞춰 봐요."
    pipeline = ScriptedPipeline(
        dialogue_script=list(_CH1_PASS_DIALOGUE_SCRIPT),
        assess_script=list(_CH1_PASS_ASSESS_SCRIPT),
        final_script=[StubDialogue(final_line)],
    )
    services = application_services(pipeline)
    run_id = services.journey.create(
        character_uid=ACTIVE_CHARACTER_UID,
        chapter_uid=ACTIVE_CH1_UID,
    )["runId"]
    for message in _CH1_PASS_MESSAGES:
        services.turns.send_message(run_id, message)
    drain_service_assessments(services)
    # 레거시 경로 그대로: 명시적 제안이 종단 턴을 만들고 최종 대사를 남긴다.
    completed = services.turns.send_message(run_id, _CH1_PASS_PROPOSAL)
    assert completed["characterDialogue"] == final_line

    replayed = services.close.finalize(run_id, client_action_id="action-legacy")

    assert replayed["chapter"]["status"] == "COMPLETED"
    assert replayed["characterDialogue"] == final_line
    assert replayed["userFinalMessage"] == _CH1_PASS_PROPOSAL
    assert replayed["messages"] == completed["messages"]
    assert replayed["settlement"] == completed["settlement"]
    # 재생은 아무것도 새로 만들지 않는다.
    assert len(pipeline.final_prompt_inputs) == 1


def _legacy_pending_final_run(services) -> str:
    """A run stranded by the **legacy** proposal path: proposal committed, line missing.

    Only the pre-rewrite explicit-proposal route can produce this shape, and it is
    reproduced here through that route rather than by writing the state by hand — a
    quarantine that only holds for hand-made state proves nothing about the runs that
    actually exist in storage today.
    """

    run_id = services.journey.create(
        character_uid=ACTIVE_CHARACTER_UID,
        chapter_uid=ACTIVE_CH1_UID,
    )["runId"]
    for message in _CH1_PASS_MESSAGES:
        services.turns.send_message(run_id, message)
    drain_service_assessments(services)
    with pytest.raises(GenerationFailure):
        services.turns.send_message(run_id, _CH1_PASS_PROPOSAL)
    stranded = services.ctx.repository.load_run(run_id).snapshot
    assert stranded.status is ChapterStatus.RESOLVING
    assert stranded.final_proposal is not None
    assert stranded.final_character_dialogue is None
    return run_id


def test_finalize_quarantines_a_legacy_pending_final_run_as_chapter_not_active() -> None:
    """레거시 pending_final run의 finalize는 409 CHAPTER_NOT_ACTIVE로 명시적으로 막는다.

    이 run은 종단 대사 생성이 실패해 proposal만 남은 상태다. 정산 전용 finalize는
    대사를 만들지 않으므로 이 run을 **완성할 수 없다** — 그런데 begin_finalization의
    runtime violation이 그대로 새면 400 RUNTIME_ERROR/retryable=true가 된다. 영원히
    성공할 수 없는 재시도를 client에게 권하는 셈이다.

    격리(quarantine)이지 복구가 아니다: 이 상태의 소유자는 여전히 레거시 send_message
    재시도 경로이고, finalize는 자기 소관이 아님을 분명히 말한다.
    """

    pipeline = ScriptedPipeline(
        dialogue_script=list(_CH1_PASS_DIALOGUE_SCRIPT),
        assess_script=list(_CH1_PASS_ASSESS_SCRIPT),
        final_script=[final_dialogue_stage_failure()],
    )
    services = application_services(pipeline)
    run_id = _legacy_pending_final_run(services)

    with pytest.raises(ChapterNotActive):
        services.close.finalize(run_id, client_action_id="action-legacy-pending")


def test_finalize_quarantine_leaves_the_legacy_run_resumable_by_its_own_path() -> None:
    """격리는 상태를 건드리지 않는다 — 레거시 재시도 경로가 그대로 살아 있어야 한다.

    finalize가 거절한 뒤에도 원래 소유자인 send_message 재시도가 같은 proposal로 종단
    대사를 만들어 챕터를 끝낼 수 있어야 한다. 거절이 run을 소모했다면 그것은 격리가
    아니라 파괴다.
    """

    final_line = "좋아요. 작품이랑 일정은 맞춰 봐요."
    pipeline = ScriptedPipeline(
        dialogue_script=list(_CH1_PASS_DIALOGUE_SCRIPT),
        assess_script=list(_CH1_PASS_ASSESS_SCRIPT),
        final_script=[final_dialogue_stage_failure(), StubDialogue(final_line)],
    )
    services = application_services(pipeline)
    run_id = _legacy_pending_final_run(services)
    before = services.ctx.repository.load_run(run_id)

    with pytest.raises(ChapterNotActive):
        services.close.finalize(run_id, client_action_id="action-legacy-pending")

    after = services.ctx.repository.load_run(run_id)
    assert after.state_version == before.state_version
    assert after.snapshot == before.snapshot
    resumed = services.turns.send_message(run_id, "아무 말이나 보내도 재시도만 일어난다")
    assert resumed["chapter"]["status"] == "COMPLETED"
    assert resumed["characterDialogue"] == final_line


def _force_status(services, run_id: str, status: ChapterStatus) -> None:
    """Force the **persisted** run status, leaving every other stored row alone."""

    stored = services.ctx.repository._runs[run_id]
    stored.run_fields = dict(stored.run_fields, status=status.value)


def test_finalize_reports_a_completed_run_without_a_settlement_as_a_runtime_error() -> None:
    """정산 없이 COMPLETED인 run은 명시적 RuntimeUseCaseError로 보고한다 — assert가 아니라.

    정상 경로로는 만들 수 없는 저장 상태지만, 만들어졌다면 replay가 그것을 읽는다.
    `assert`는 python -O에서 통째로 사라지므로 그 자리에서 None.outcome AttributeError가
    나고, 운영에서는 "무엇이 잘못됐는지 말하지 않는 500"이 된다. 불변식을 강제하려면
    최적화 플래그와 무관하게 강제해야 한다.
    """

    services = application_services(ScriptedPipeline())
    run_id = services.journey.create(
        character_uid=ACTIVE_CHARACTER_UID,
        chapter_uid=ACTIVE_CH1_UID,
    )["runId"]
    _force_status(services, run_id, ChapterStatus.COMPLETED)

    with pytest.raises(RuntimeUseCaseError):
        services.close.finalize(run_id, client_action_id="action-no-settlement")


def test_finalize_reports_a_half_applied_terminal_pair_as_a_runtime_error() -> None:
    """종단 쌍의 한쪽만 있는 COMPLETED run도 명시적 RuntimeUseCaseError다.

    proposal은 있는데 최종 대사가 없는 COMPLETED run은 반만 적용된 완료다. 그대로
    본문을 만들면 그 불일치를 "닫는 대사가 없었을 뿐인 챕터"처럼 발행하게 된다.
    python -O에서도 같은 판정이 나와야 한다.
    """

    pipeline = ScriptedPipeline(
        dialogue_script=[StubDialogue("네, 반가워요.")],
        assess_script=[StubAssessment(simple_assessment())],
        final_script=[final_dialogue_stage_failure()],
    )
    services = application_services(pipeline)
    run_id = services.journey.create(
        character_uid=ACTIVE_CHARACTER_UID,
        chapter_uid=ACTIVE_CH1_UID,
    )["runId"]
    services.turns.send_message(run_id, "안녕하세요, 만나서 반가워요.")
    drain_service_assessments(services)
    with pytest.raises(GenerationFailure):
        services.turns.send_message(run_id, _CH1_PASS_PROPOSAL)
    stranded = services.ctx.repository.load_run(run_id).snapshot
    # 한 턴만 쌓았으므로 정산은 FAIL이고, PASS 아카이브 투영이 먼저 가로채지 않는다 —
    # 이 테스트가 보려는 것은 응답 본문을 만드는 자리의 불변식이다.
    assert stranded.final_proposal is not None
    assert stranded.final_character_dialogue is None
    # 정산은 이미 기록됐고(제안 경로), 상태만 COMPLETED로 반쯤 적용된 모양을 만든다.
    _force_status(services, run_id, ChapterStatus.COMPLETED)

    with pytest.raises(RuntimeUseCaseError):
        services.close.finalize(run_id, client_action_id="action-half-applied")


class _RacingRepository:
    """Wraps a repository and runs one interleaved finalize at a chosen write.

    The race this reproduces is two finalize callers on the same RESOLVING run. It is
    made deterministic rather than threaded: the *first* time the named write is
    attempted, the other caller is run to completion **inside** that call, before the
    write proceeds. The write then meets a state version the winner already advanced
    and raises ConcurrentRunUpdate — exactly the interleaving a real second process
    produces, with no sleeps and no thread scheduling to depend on.
    """

    def __init__(self, inner, *, at: str) -> None:
        self._inner = inner
        self._at = at
        self._other = None
        self.fired = 0
        self.conflicts = 0

    def arm(self, other) -> None:
        self._other = other

    def __getattr__(self, name: str):
        attribute = getattr(self._inner, name)
        if name != self._at or not callable(attribute):
            return attribute

        def interleaved(*args, **kwargs):
            if self._other is not None and self.fired == 0:
                self.fired += 1
                other, self._other = self._other, None
                other()
            try:
                return attribute(*args, **kwargs)
            except ConcurrentRunUpdate:
                self.conflicts += 1
                raise

        return interleaved


def _racing_services(*, at: str, turns: int = 0):
    """Two stores over one repository, the first of which interleaves the second."""

    content_repository = CompiledContentRepository(
        AggregateCompiler(REPO / "data").compile(
            load_data_tree(REPO / "data"), GenerationModelConfigSelection.defaults()
        )
    )
    shared = InMemoryChapterRunRepository()
    racing = _RacingRepository(shared, at=at)

    def build(repository):
        pipeline = ScriptedPipeline(
            dialogue_script=[StubDialogue(f"{n}번째 캐릭터 응답") for n in range(1, turns + 1)],
            assess_script=[
                StubAssessment(
                    simple_assessment("RESPECTFUL_CURIOSITY", RelationshipAxis.FAMILIARITY)
                )
                for _ in range(turns)
            ],
        )
        return assemble_application(
            pipeline_factory=ScriptedPipelineFactory(pipeline),
            content_repository=content_repository,
            repository=repository,
            safety_policy=DEFAULT_SAFETY_POLICY,
        )

    # The loser holds the racing repository; the winner writes straight through, and
    # each has its own process-local record cache, like two API processes would.
    return build(racing), build(shared), racing


def test_concurrent_finalize_converges_when_the_winner_completed_the_run() -> None:
    """두 finalize가 같은 RESOLVING run에 겹치면, 진 쪽은 재생으로 수렴한다.

    진 쪽의 정산 쓰기가 ConcurrentRunUpdate로 떨어지는 순간 이긴 쪽은 이미 같은
    결정론적 정산으로 run을 COMPLETED로 만들어 두었다. 두 호출은 같은 명령이고 같은
    답을 가지므로, 진 쪽에 409를 돌려주는 것은 "이미 있는 답"을 숨기고 절대 달라지지
    않을 재시도를 시키는 것이다. 다시 읽어 COMPLETED면 저장된 결과를 그대로 재생한다.

    수렴은 한 번만 시도한다 — 되읽기 후에도 못 끝내면 그때는 409다. 스핀하지 않는다.
    """

    loser, winner, racing = _racing_services(at="record_settlement")
    run_id = winner.journey.create(
        character_uid=ACTIVE_CHARACTER_UID,
        chapter_uid=ACTIVE_CH1_UID,
    )["runId"]
    racing.arm(lambda: winner.close.finalize(run_id, client_action_id="winner"))

    settled = loser.close.finalize(run_id, client_action_id="loser")

    assert racing.fired == 1
    assert racing.conflicts == 1
    assert settled["chapter"]["status"] == "COMPLETED"
    assert settled["settlement"] is not None
    stored = winner.close.finalize(run_id, client_action_id="check")
    assert settled["settlement"]["digest"] == stored["settlement"]["digest"]


def test_same_service_finalize_replays_completion_observed_at_the_barrier(monkeypatch) -> None:
    services, _, racing = _racing_services(at="load_run")
    run_id = services.journey.create(
        character_uid=ACTIVE_CHARACTER_UID, chapter_uid=ACTIVE_CH1_UID
    )["runId"]
    winner_results = []
    requests = []
    original_begin = racing._inner.begin_final
    original_resume = services.close.resume_settlement

    def observe_resume(rec, **kwargs):
        requests.append(rec)
        return original_resume(rec, **kwargs)

    def finish_winner():
        winner_results.append(services.close.finalize(run_id, client_action_id="winner"))
        assert requests[0] is not requests[1]
        assert requests[0].snapshot.status is ChapterStatus.RESOLVING
        assert requests[0].state_version == 1

    def begin_and_arm(*args, **kwargs):
        version = original_begin(*args, **kwargs)
        racing.arm(finish_winner)
        return version

    monkeypatch.setattr(racing._inner, "begin_final", begin_and_arm)
    monkeypatch.setattr(services.close, "resume_settlement", observe_resume)
    result = services.close.finalize(run_id, client_action_id="first")

    assert result["chapter"]["status"] == "COMPLETED"
    assert winner_results[0]["chapter"]["status"] == "COMPLETED"
    assert result["settlement"]["digest"] == winner_results[0]["settlement"]["digest"]
    assert racing._inner.load_run(run_id).state_version == 3
    pipeline = services.close._handle.require(run_id).pipeline
    assert pipeline.dialogue_prompt_inputs == []
    assert pipeline.final_prompt_inputs == []
    assert pipeline.user_final_calls == []


def test_finalize_rejects_generation_admitted_after_application_guard() -> None:
    services, _, racing = _racing_services(at="begin_final")
    run_id = services.journey.create(
        character_uid=ACTIVE_CHARACTER_UID, chapter_uid=ACTIVE_CH1_UID
    )["runId"]
    racing.arm(
        lambda: racing._inner.start_generation_attempt(
            run_id, "late-message", "hello", execution_mode=GenerationExecutionMode.INLINE,
            tts_client_id=None, lease_seconds=30,
        )
    )
    with pytest.raises(GenerationInProgress):
        services.close.finalize(run_id, client_action_id="closing")
    stored = racing._inner.load_run(run_id)
    assert stored.snapshot.status is ChapterStatus.ACTIVE
    assert stored.state_version == 0
    assert stored.snapshot.settlement is None


def test_finalize_recovers_an_expired_inline_attempt_after_restart() -> None:
    services, restarted, racing = _racing_services(at="unused")
    run_id = services.journey.create(
        character_uid=ACTIVE_CHARACTER_UID, chapter_uid=ACTIVE_CH1_UID
    )["runId"]
    started = racing._inner.start_generation_attempt(
        run_id, "crashed-message", "hello", execution_mode=GenerationExecutionMode.INLINE,
        tts_client_id=None, lease_seconds=0,
    )

    result = restarted.close.finalize(run_id, client_action_id="after-crash")

    assert result["chapter"]["status"] == "COMPLETED"
    terminal = racing._inner.generation_terminal_event(started.job.job_id, claim_attempt=1)
    assert terminal.event_type == "failed"
    assert terminal.payload["errorCode"] == "INLINE_LEASE_EXPIRED"


def test_finalize_judges_committed_text_from_an_expired_inline_attempt() -> None:
    services, restarted, racing = _racing_services(at="unused", turns=1)
    run_id = services.journey.create(
        character_uid=ACTIVE_CHARACTER_UID, chapter_uid=ACTIVE_CH1_UID
    )["runId"]
    repository = racing._inner
    job = repository.start_generation_attempt(
        run_id, "crashed-after-text", "hello", execution_mode=GenerationExecutionMode.INLINE,
        tts_client_id=None, lease_seconds=30,
    ).job
    before = repository.load_run(run_id)
    after = services.close._handle._runtime.commit_dialogue(
        before.snapshot, user_message="hello", character_dialogue="saved before crash"
    )
    repository.project_generation_text(
        job.job_id, before=before.snapshot, after=after,
        expected_state_version=before.state_version, claim_attempt=job.attempts,
        segments=(TextSegment("s1", "saved before crash"),),
    )
    repository.renew_generation_lease(job.job_id, claim_attempt=job.attempts, lease_seconds=0)
    drain_service_assessments(services)

    result = restarted.close.finalize(run_id, client_action_id="after-crash")

    assert result["chapter"]["status"] == "COMPLETED"
    stored = repository.load_run(run_id).snapshot
    assert stored.settlement.metrics.settlement_cutoff_turn == 1
    assert stored.assessed_through_turn == 1
    assert stored.dialogue_turns[0].character_dialogue == "saved before crash"
    pipeline = restarted.close._handle.require(run_id).pipeline
    assert pipeline.dialogue_prompt_inputs == []
    assert pipeline.final_prompt_inputs == []
    assert pipeline.user_final_calls == []


def test_concurrent_finalize_completes_a_run_the_winner_settled_but_left_resolving() -> None:
    """이긴 쪽이 정산만 쓰고 완료 전에 멈춘 경우, 진 쪽이 provider 없이 마무리한다.

    되읽은 run이 RESOLVING + settlement 있음이면 남은 일은 완료 쓰기뿐이다. 그 쓰기는
    대사를 만들지 않고 provider를 부르지 않으므로, 여기서 마무리하는 것은 이긴 쪽이 할
    일과 같은 일이다. 409로 돌려보내면 정산이 이미 끝난 run을 아무도 닫지 않은 채
    남겨두게 된다.
    """

    # 정산 쓰기까지만 하고 완료 직전에 멈추는 "이긴 쪽"을 만든다.
    loser, winner, racing = _racing_services(at="record_settlement")
    run_id = winner.journey.create(
        character_uid=ACTIVE_CHARACTER_UID,
        chapter_uid=ACTIVE_CH1_UID,
    )["runId"]

    def settle_only() -> None:
        rec = winner.close._handle.require(run_id)
        resolving = winner.close._handle._runtime.begin_finalization(rec.snapshot)
        rec.state_version = winner.ctx.repository.begin_final(
            run_id,
            expected_state_version=rec.state_version,
            before=rec.snapshot,
            after=resolving,
        )
        rec.snapshot = resolving
        winner.close.resume_settlement(rec, terminal_action_present=True)

    racing.arm(settle_only)

    settled = loser.close.finalize(run_id, client_action_id="loser")

    assert racing.conflicts == 1
    assert settled["chapter"]["status"] == "COMPLETED"
    assert settled["settlement"] is not None
    stored = winner.ctx.repository.load_run(run_id).snapshot
    assert stored.status is ChapterStatus.COMPLETED
    # 수렴 경로도 정산 전용이다 — 종단 대사도, 그 대사의 생성도 없다.
    assert stored.final_character_dialogue is None
    assert stored.final_proposal is None


def test_concurrent_finalize_still_reports_an_unrelated_mutation_as_a_conflict() -> None:
    """finalize 수렴은 finalize 경쟁에만 적용된다 — 무관한 동시 변경은 그대로 409다.

    되읽은 run이 정산으로 수렴하지 않는 상태(여기서는 동시에 ABANDONED가 된 run)라면
    CAS를 옮긴 것은 다른 finalize가 아니다. 그것까지 삼키면 정산되지 않은 run을 성공으로
    보고하게 되므로, ConcurrentRunUpdate를 그대로 올려 클라이언트가 다시 읽게 한다.
    """

    loser, winner, racing = _racing_services(at="record_settlement")
    run_id = winner.journey.create(
        character_uid=ACTIVE_CHARACTER_UID,
        chapter_uid=ACTIVE_CH1_UID,
    )["runId"]

    def unrelated_abandon() -> None:
        # finalize가 아닌 다른 쓰기가 상태 버전을 옮긴다 — 정산으로 수렴할 수 없는 run.
        stored = winner.ctx.repository._runs[run_id]
        stored.run_fields = dict(stored.run_fields, status=ChapterStatus.ABANDONED.value)
        stored.state_version += 1

    racing.arm(unrelated_abandon)

    with pytest.raises(ConcurrentRunUpdate):
        loser.close.finalize(run_id, client_action_id="loser")


def test_begin_finalization_cas_rejects_a_turn_committed_after_the_job_guard() -> None:
    """진행 중 일반 턴과 finalize가 겹치는 좁은 창은 begin_final의 CAS가 막는다.

    finalize는 활성 generation job이 있으면 먼저 GENERATION_IN_PROGRESS로 거절한다.
    그 검사와 ACTIVE → RESOLVING 쓰기 사이에는 아주 좁은 창이 남는다: 그 사이에 턴이
    커밋되면 이 finalize가 얼린 cutoff는 실제 대화보다 짧아지고, 정산은 사용자가 이미
    말한 턴을 못 본 채 결정된다.

    그 창을 분산 락으로 닫지 않는다. begin_final이 낙관적 락이기 때문이다 — 턴 커밋이
    상태 버전을 올려 두면 이 쓰기는 ConcurrentRunUpdate로 떨어지고, 클라이언트는 409를
    받아 다시 읽은 뒤 새 cutoff로 다시 부른다. 즉 이 경쟁의 결과는 "잘못된 정산"이
    아니라 "재시도"다.

    이것은 finalize끼리의 수렴과 구별되어야 한다: 저쪽은 같은 명령이 같은 답으로
    수렴하므로 삼키고, 이쪽은 판단 근거 자체가 달라졌으므로 삼키면 안 된다.
    """

    loser, winner, racing = _racing_services(at="begin_final", turns=2)
    run_id = winner.journey.create(
        character_uid=ACTIVE_CHARACTER_UID,
        chapter_uid=ACTIVE_CH1_UID,
    )["runId"]
    winner.turns.send_message(run_id, "첫 번째 메시지")
    drain_service_assessments(winner)

    def commit_one_more_turn() -> None:
        # job 가드를 통과한 뒤, cutoff를 얼리기 직전에 도착한 일반 턴.
        winner.turns.send_message(run_id, "가드 통과 직후 커밋된 턴")
        drain_service_assessments(winner)

    racing.arm(commit_one_more_turn)

    with pytest.raises(ConcurrentRunUpdate):
        loser.close.finalize(run_id, client_action_id="racing-finalize")

    # 정산은 일어나지 않았고, 늦게 온 턴은 살아 있다 — 재시도가 그 턴까지 판단한다.
    stored = winner.ctx.repository.load_run(run_id).snapshot
    assert stored.settlement is None
    assert len(stored.dialogue_turns) == 2
    settled = winner.close.finalize(run_id, client_action_id="retry-after-conflict")
    assert settled["chapter"]["status"] == "COMPLETED"
    # 재시도가 얼린 cutoff는 늦게 온 턴을 포함한 2다 — 경쟁이 짧은 정산을 남기지 않았다.
    completed = winner.ctx.repository.load_run(run_id).snapshot
    assert completed.settlement is not None
    assert completed.settlement.metrics.settlement_cutoff_turn == 2


@dataclass
class _RecordingTts:
    utterances: list[TtsUtterance] = field(default_factory=list)
    fail_seq: int | None = None

    def speak(self, utterance: TtsUtterance) -> AudioResult:
        if self.fail_seq is not None and utterance.seq == self.fail_seq:
            raise RuntimeError("tts down")
        self.utterances.append(utterance)
        return AudioResult(f"tts:{utterance.idempotency_key}")
