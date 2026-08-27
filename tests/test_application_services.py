from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from pathlib import Path

import pytest

from relationship_quest_chat.adapters.content.file_source import FileContentSource
from relationship_quest_chat.adapters.storage.in_memory import (
    InMemoryChapterRunRepository,
)
from relationship_quest_chat.application.assembly import assemble_application
from relationship_quest_chat.application.errors import (
    ChapterNotActive,
    CharacterNotFound,
    SafetyEvaluationFailed,
    SafetyPolicyBlocked,
)
from relationship_quest_chat.application.safety import (
    DEFAULT_SAFETY_POLICY,
    SafetyAction,
    SafetyDecision,
    SafetyPolicy,
)
from relationship_quest_chat.domain.chapter.models import ChapterStatus
from relationship_quest_chat.domain.relationship.models import RelationshipAxis
from relationship_quest_chat.domain.turn_output import TtsDispatchMode
from relationship_quest_chat.ports.turn_output import AudioResult, TtsUtterance
from tests.test_poc_live_generation import (
    _CH1_PASS_ASSESS_SCRIPT,
    _CH1_PASS_DIALOGUE_SCRIPT,
    _CH1_PASS_MESSAGES,
    _CH1_PASS_PROPOSAL,
    ScriptedPipeline,
    ScriptedPipelineFactory,
    StubAssessment,
    StubDialogue,
    simple_assessment,
)

REPO = Path(__file__).resolve().parents[1]


def application_services(
    pipeline: ScriptedPipeline | None = None,
    *,
    assessment_mode: str = "inline",
    safety_policy: SafetyPolicy = DEFAULT_SAFETY_POLICY,
    tts=None,
    tts_dispatch_mode: TtsDispatchMode = TtsDispatchMode.SENTENCE,
):
    source = FileContentSource(REPO / "data")
    repository = InMemoryChapterRunRepository(content_source=source)
    return assemble_application(
        pipeline_factory=ScriptedPipelineFactory(pipeline or ScriptedPipeline()),
        content_source=source,
        repository=repository,
        assessment_mode=assessment_mode,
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
        character_id="han-seoyun", chapter_id="FIRST_MEETING_CAFE"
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
        character_id="han-seoyun", chapter_id="FIRST_MEETING_CAFE"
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
    services = application_services()
    ids = [row["characterId"] for row in services.catalog.list_characters()]
    assert ids == ["han-seoyun", "wang-dagyeong", "moon-haewon"]


def test_journey_create_returns_chapter_dto() -> None:
    services = application_services()
    created = services.journey.create(
        character_id="han-seoyun",
        chapter_id="FIRST_MEETING_CAFE",
        meeting_context="ARRANGED_INTRODUCTION",
    )
    assert created["characterId"] == "han-seoyun"
    assert created["chapterId"] == "FIRST_MEETING_CAFE"
    assert created["runId"]


def test_journey_unknown_character_is_character_not_found() -> None:
    services = application_services()
    try:
        services.journey.create(
            character_id="no-such-character",
            chapter_id="FIRST_MEETING_CAFE",
        )
    except CharacterNotFound as exc:
        assert "no-such-character" in str(exc)
    else:
        raise AssertionError("expected CharacterNotFound")


def test_turn_replay_returns_stored_dialogue_without_new_turn() -> None:
    pipeline = ScriptedPipeline(
        dialogue_script=[StubDialogue("저도 그 생각 자주 해요.")],
        assess_script=[StubAssessment(simple_assessment())],
    )
    services = application_services(pipeline)
    created = services.journey.create(
        character_id="han-seoyun",
        chapter_id="FIRST_MEETING_CAFE",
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
    assert dto["debug"]["assessedThroughTurn"] == 10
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
        character_id="han-seoyun",
        chapter_id="FIRST_MEETING_CAFE",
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
        character_id="han-seoyun",
        chapter_id="FIRST_MEETING_CAFE",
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
        character_id="han-seoyun",
        chapter_id="FIRST_MEETING_CAFE",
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
        character_id="han-seoyun",
        chapter_id="FIRST_MEETING_CAFE",
    )["runId"]
    for message in _CH1_PASS_MESSAGES:
        services.turns.send_message(run_id, message)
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


@dataclass
class _RecordingTts:
    utterances: list[TtsUtterance] = field(default_factory=list)
    fail_seq: int | None = None

    def speak(self, utterance: TtsUtterance) -> AudioResult:
        if self.fail_seq is not None and utterance.seq == self.fail_seq:
            raise RuntimeError("tts down")
        self.utterances.append(utterance)
        return AudioResult(f"tts:{utterance.idempotency_key}")
