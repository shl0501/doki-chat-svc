from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import pytest

from relationship_quest_chat.adapters.content.file_source import FileContentSource
from relationship_quest_chat.adapters.storage.in_memory import (
    InMemoryChapterRunRepository,
)
from relationship_quest_chat.application.assembly import assemble_application
from relationship_quest_chat.application.errors import (
    CharacterNotFound,
    SafetyEvaluationFailed,
    SafetyPolicyBlocked,
)
from relationship_quest_chat.application.run_support import DEFAULT_LOCAL_USER_ID
from relationship_quest_chat.application.safety import (
    DEFAULT_SAFETY_POLICY,
    SAFE_BOUNDARY_RESPONSE,
    SAFE_USER_FINAL_MESSAGES,
    SafetyAction,
    SafetyDecision,
    SafetyPolicy,
)
from relationship_quest_chat.domain.chapter.contract import TerminalActionType
from relationship_quest_chat.domain.relationship.models import RelationshipAxis
from relationship_quest_chat.domain.turn_output import TtsDispatchMode, tts_idempotency_key
from relationship_quest_chat.ports.turn_output import AudioResult, TtsUtterance, VoiceChannel
from tests.test_poc_live_generation import (
    ScriptedPipeline,
    ScriptedPipelineFactory,
    StubAssessment,
    StubDialogue,
    StubUserFinalMessage,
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


def test_finalize_replays_the_same_client_action_id() -> None:
    pipeline = ScriptedPipeline(
        user_final_script=[StubUserFinalMessage("다음에 같이 뮤지컬 보러 가실래요?")],
        final_script=[StubDialogue("좋아요. 작품이랑 일정은 맞춰 봐요.")],
    )
    services = application_services(pipeline)
    created = services.journey.create(
        character_id="han-seoyun",
        chapter_id="FIRST_MEETING_CAFE",
    )
    run_id = created["runId"]
    first = services.close.finalize(run_id, client_action_id="action-1")
    second = services.close.finalize(run_id, client_action_id="action-1")

    assert first["characterDialogue"] == "좋아요. 작품이랑 일정은 맞춰 봐요."
    assert second["characterDialogue"] == first["characterDialogue"]
    assert first["settlement"] is not None
    assert second["settlement"]["digest"] == first["settlement"]["digest"]
    assert len(pipeline.user_final_calls) == 1
    assert len(pipeline.final_prompt_inputs) == 1


@pytest.mark.parametrize("raises", [False, True], ids=["block", "evaluator-failure"])
def test_finalize_replaces_unsafe_generated_user_final_before_persistence_and_logs(
    raises: bool,
    caplog: pytest.LogCaptureFixture,
) -> None:
    prohibited = "PROHIBITED-USER-FINAL-TEXT"
    safe_user_final = SAFE_USER_FINAL_MESSAGES[TerminalActionType.USER_PROPOSE_ACTIVITY]
    pipeline = ScriptedPipeline(
        user_final_script=[StubUserFinalMessage(prohibited)],
        final_script=[StubDialogue("그 제안은 정중히 거절할게요.")],
    )
    policy = _FinalOutputSafety(prohibited, raises=raises)
    services = application_services(pipeline, safety_policy=policy)
    run_id = services.journey.create(
        character_id="han-seoyun",
        chapter_id="FIRST_MEETING_CAFE",
    )["runId"]

    with caplog.at_level("INFO"):
        result = services.close.finalize(run_id, client_action_id="safe-final-action")
        replay = services.close.finalize(run_id, client_action_id="safe-final-action")

    persisted = services.ctx.repository.load_run(run_id).snapshot
    serialized = repr(result)
    assert result["userFinalMessage"] == safe_user_final
    assert replay["userFinalMessage"] == safe_user_final
    assert persisted.final_proposal is not None
    assert persisted.final_proposal.user_message == safe_user_final
    assert pipeline.final_prompt_inputs[0].user_proposal == safe_user_final
    assert prohibited not in serialized
    assert prohibited not in caplog.text
    assert "CHAINED-FINAL-SAFETY-SECRET" not in caplog.text
    assert policy.seen_outputs == [prohibited, "그 제안은 정중히 거절할게요."]
    assert len(pipeline.user_final_calls) == 1
    assert len(pipeline.final_prompt_inputs) == 1


@pytest.mark.parametrize("raises", [False, True], ids=["block", "evaluator-failure"])
def test_finalize_replaces_unsafe_generated_character_final_before_persistence_and_logs(
    raises: bool,
    caplog: pytest.LogCaptureFixture,
) -> None:
    prohibited = "PROHIBITED-CHARACTER-FINAL-TEXT"
    pipeline = ScriptedPipeline(
        user_final_script=[StubUserFinalMessage("다음에 우리 같이 시간 보낼래요?")],
        final_script=[StubDialogue(prohibited)],
    )
    policy = _FinalOutputSafety(prohibited, raises=raises)
    services = application_services(pipeline, safety_policy=policy)
    run_id = services.journey.create(
        character_id="han-seoyun",
        chapter_id="FIRST_MEETING_CAFE",
    )["runId"]

    with caplog.at_level("INFO"):
        result = services.close.finalize(run_id, client_action_id="safe-final-action")
        replay = services.close.finalize(run_id, client_action_id="safe-final-action")

    persisted = services.ctx.repository.load_run(run_id).snapshot
    serialized = repr(result)
    assert result["characterDialogue"] == SAFE_BOUNDARY_RESPONSE
    assert replay["characterDialogue"] == SAFE_BOUNDARY_RESPONSE
    assert persisted.final_character_dialogue == SAFE_BOUNDARY_RESPONSE
    assert prohibited not in serialized
    assert prohibited not in caplog.text
    assert "CHAINED-FINAL-SAFETY-SECRET" not in caplog.text
    assert policy.seen_outputs == ["다음에 우리 같이 시간 보낼래요?", prohibited]
    assert len(pipeline.user_final_calls) == 1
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


def _final_pipeline() -> ScriptedPipeline:
    return ScriptedPipeline(
        user_final_script=[StubUserFinalMessage("다음에 같이 뮤지컬 보러 가실래요?")],
        final_script=[StubDialogue("좋아요. 작품이랑 일정은 맞춰 봐요. 연락 주세요.")],
    )


def test_finalize_speaks_the_final_line_sentence_by_sentence_on_the_channel() -> None:
    tts = _RecordingTts()
    services = application_services(_final_pipeline(), tts=tts)
    run_id = services.journey.create(character_id="han-seoyun", chapter_id="FIRST_MEETING_CAFE")[
        "runId"
    ]

    result = services.close.finalize(run_id, client_action_id="action-1", tts_client_id="cl_1")

    assert result["characterDialogue"] == "좋아요. 작품이랑 일정은 맞춰 봐요. 연락 주세요."
    assert [(u.run_id, u.turn_ref, u.seq, u.text) for u in tts.utterances] == [
        (run_id, "final", 0, "좋아요."),
        (run_id, "final", 1, "작품이랑 일정은 맞춰 봐요."),
        (run_id, "final", 2, "연락 주세요."),
    ]
    assert [u.segment_id for u in tts.utterances] == ["final-0", "final-1", "final-2"]
    # tts-svc picks the voice from the run's character (+ user override), so the
    # channel carries the run identity, not just the app's channel id.
    assert {u.channel for u in tts.utterances} == {
        VoiceChannel(client_id="cl_1", character_id="han-seoyun", user_id=DEFAULT_LOCAL_USER_ID)
    }


def test_finalize_in_utterance_mode_speaks_the_whole_final_line_once() -> None:
    """RQC_TTS_DISPATCH_MODE=utterance applies to the chapter's last line too: one
    request after the completion write, text = the committed final dialogue."""
    tts = _RecordingTts()
    services = application_services(
        _final_pipeline(), tts=tts, tts_dispatch_mode=TtsDispatchMode.UTTERANCE
    )
    run_id = services.journey.create(character_id="han-seoyun", chapter_id="FIRST_MEETING_CAFE")[
        "runId"
    ]

    result = services.close.finalize(run_id, client_action_id="action-1", tts_client_id="cl_1")

    line = "좋아요. 작품이랑 일정은 맞춰 봐요. 연락 주세요."
    assert result["characterDialogue"] == line
    assert [(u.run_id, u.turn_ref, u.seq, u.segment_id, u.text) for u in tts.utterances] == [
        (run_id, "final", 0, "final", line)
    ]
    assert tts.utterances[0].idempotency_key == tts_idempotency_key(run_id, "final", 0, line)
    assert tts.utterances[0].channel == VoiceChannel(
        client_id="cl_1", character_id="han-seoyun", user_id=DEFAULT_LOCAL_USER_ID
    )


def test_finalize_without_channel_id_does_not_call_tts() -> None:
    tts = _RecordingTts()
    services = application_services(_final_pipeline(), tts=tts)
    run_id = services.journey.create(character_id="han-seoyun", chapter_id="FIRST_MEETING_CAFE")[
        "runId"
    ]

    services.close.finalize(run_id, client_action_id="action-1")

    assert tts.utterances == []


def test_finalize_replay_does_not_speak_again_and_tts_failure_does_not_fail_finalize() -> None:
    """Catch a resent clientActionId re-speaking the line, and a tts outage turning
    a settled chapter into an error."""
    tts = _RecordingTts(fail_seq=1)
    services = application_services(_final_pipeline(), tts=tts)
    run_id = services.journey.create(character_id="han-seoyun", chapter_id="FIRST_MEETING_CAFE")[
        "runId"
    ]

    first = services.close.finalize(run_id, client_action_id="action-1", tts_client_id="cl_1")
    second = services.close.finalize(run_id, client_action_id="action-1", tts_client_id="cl_1")

    assert first["settlement"] is not None
    assert second["characterDialogue"] == first["characterDialogue"]
    # seq 1 failed and was skipped; seq 0 and 2 went out exactly once.
    assert [u.seq for u in tts.utterances] == [0, 2]
