from __future__ import annotations

from dataclasses import FrozenInstanceError, replace
from uuid import UUID

import pytest

from relationship_quest_chat.adapters.content.chapter_files import load_chapter_assets
from relationship_quest_chat.application.chapter_runtime import (
    ChapterRuntime,
    ChapterSnapshot,
)
from relationship_quest_chat.domain.assessment.models import TurnAssessment
from relationship_quest_chat.domain.chapter.contract import (
    ChapterContract,
    first_meeting_contract,
)
from relationship_quest_chat.domain.chapter.models import ChapterOutcome, ChapterStatus
from relationship_quest_chat.domain.chapter.transcript import (
    SUCCESSFUL_CHAPTER_TRANSCRIPT_SCHEMA_VERSION,
    ChapterDialogueArchive,
    ChapterTranscriptViolation,
    build_successful_chapter_archive,
    required_predecessor_chapter_ids,
)
from relationship_quest_chat.domain.prompting.models import ChatMessage, ChatRole
from relationship_quest_chat.domain.relationship.models import (
    Direction,
    ImpactProposal,
    Magnitude,
    RelationshipAxis,
    RelationshipState,
    Stage,
)
from relationship_quest_chat.domain.topic.models import (
    TopicActivity,
    TopicActor,
    TopicEventCandidate,
    TopicEventKind,
)

_POSITIVE_IMPACTS = (
    ("RESPECTFUL_CURIOSITY", RelationshipAxis.FAMILIARITY),
    ("THOUGHTFUL_SELF_DISCLOSURE", RelationshipAxis.TRUST),
    ("EMPATHETIC_RESPONSE", RelationshipAxis.COMFORT),
    ("PLAYFUL_BANTER", RelationshipAxis.ATTRACTION),
    ("RESPECTFUL_CURIOSITY", RelationshipAxis.TRUST),
)

CHAPTER_UIDS = {
    "FIRST_MEETING_CAFE": UUID("21111111-1111-4111-8111-111111111111"),
    "FIRST_DATE_MUSICAL": UUID("21111111-1111-4111-8111-222222222222"),
    "SOME_DATE_YAJANG": UUID("21111111-1111-4111-8111-333333333333"),
}


def _archive(snapshot: ChapterSnapshot, quest_session_id: str) -> ChapterDialogueArchive:
    return build_successful_chapter_archive(
        snapshot,
        quest_session_id,
        chapter_uid=CHAPTER_UIDS[snapshot.contract.chapter_key],
    )


def _completed_pass_snapshot(
    contract: ChapterContract,
    *,
    run_id: str,
) -> ChapterSnapshot:
    runtime = ChapterRuntime()
    initial_state = RelationshipState(stage=contract.entry_stage)
    snapshot = runtime.start(
        run_id,
        contract=contract,
        assets=load_chapter_assets(contract.chapter_key),
        initial_state=initial_state,
    )
    turn_count = max(
        contract.gate_table.min_positive_meaningful,
        (
            contract.gate_table.phase_gate.max_proposal_turn
            if contract.gate_table.phase_gate is not None
            else 0
        ),
    )
    topic_kind = contract.gate_table.prerequisite_kind
    for turn_no in range(1, turn_count + 1):
        character_dialogue = (
            "저는 뮤지컬을 좋아해요."
            if topic_kind is TopicEventKind.PREFERENCE_DISCLOSED
            else "당신과 있으면 마음이 편해요."
            if topic_kind is TopicEventKind.AFFECTION_DISCLOSED
            else "요즘 무너지는 날이 많아요."
            if topic_kind is TopicEventKind.VULNERABILITY_DISCLOSED
            else f"캐릭터 응답 {turn_no}"
        )
        if turn_no != 1:
            character_dialogue = f"캐릭터 응답 {turn_no}"
        snapshot = runtime.commit_dialogue(
            snapshot,
            user_message=f"사용자 발화 {turn_no}",
            character_dialogue=character_dialogue,
        )
        reason_code, axis = _POSITIVE_IMPACTS[turn_no - 1]
        topic_candidates = (
            (
                TopicEventCandidate(
                    activity=TopicActivity.MUSICAL,
                    kind=topic_kind,
                    actor=TopicActor.CHARACTER,
                    evidence=character_dialogue,
                ),
            )
            if turn_no == 1
            else ()
        )
        snapshot = runtime.submit_assessment(
            snapshot,
            turn_no=turn_no,
            assessment=TurnAssessment(
                impacts=(
                    ImpactProposal(
                        axis=axis,
                        direction=Direction.UP,
                        magnitude=Magnitude.SMALL,
                        reason_code=reason_code,
                        evidence=f"내부 assessment evidence {turn_no}",
                    ),
                ),
                topic_event_candidates=topic_candidates,
            ),
        )

    terminal_user_message = f"{contract.chapter_key} 마지막 사용자 제안"
    snapshot = runtime.begin_final_proposal(
        snapshot,
        user_message=terminal_user_message,
        evidence=terminal_user_message,
    )
    snapshot = runtime.settle(snapshot)
    assert snapshot.settlement is not None
    assert snapshot.settlement.outcome is ChapterOutcome.PASS
    return runtime.complete(
        snapshot,
        final_character_dialogue=f"{contract.chapter_key} 마지막 캐릭터 응답",
    )


def test_successful_archive_preserves_committed_turns_and_terminal_pair_exactly() -> None:
    snapshot = _completed_pass_snapshot(first_meeting_contract(), run_id="run-ch1")

    archive = _archive(snapshot, "quest-1")

    assert archive == ChapterDialogueArchive(
        schema_version=SUCCESSFUL_CHAPTER_TRANSCRIPT_SCHEMA_VERSION,
        quest_session_id="quest-1",
        run_id="run-ch1",
        chapter_uid=CHAPTER_UIDS["FIRST_MEETING_CAFE"],
        resulting_stage=Stage.ACQUAINTANCE,
        messages=(
            ChatMessage(ChatRole.USER, "사용자 발화 1"),
            ChatMessage(ChatRole.ASSISTANT, "저는 뮤지컬을 좋아해요."),
            ChatMessage(ChatRole.USER, "사용자 발화 2"),
            ChatMessage(ChatRole.ASSISTANT, "캐릭터 응답 2"),
            ChatMessage(ChatRole.USER, "사용자 발화 3"),
            ChatMessage(ChatRole.ASSISTANT, "캐릭터 응답 3"),
            ChatMessage(ChatRole.USER, "사용자 발화 4"),
            ChatMessage(ChatRole.ASSISTANT, "캐릭터 응답 4"),
            ChatMessage(ChatRole.USER, "FIRST_MEETING_CAFE 마지막 사용자 제안"),
            ChatMessage(
                ChatRole.ASSISTANT,
                "FIRST_MEETING_CAFE 마지막 캐릭터 응답",
            ),
        ),
    )
    assert archive.as_dict() == {
        "schemaVersion": "successful-chapter-transcript-v1",
        "questSessionId": "quest-1",
        "runId": "run-ch1",
        "chapterUid": str(CHAPTER_UIDS["FIRST_MEETING_CAFE"]),
        "resultingStage": "ACQUAINTANCE",
        "messages": [message.as_dict() for message in archive.messages],
    }
    assert len(archive.digest) == 64
    with pytest.raises(FrozenInstanceError):
        archive.run_id = "mutated"  # type: ignore[misc]


def test_successful_archive_contains_no_assessment_or_runtime_internals() -> None:
    snapshot = _completed_pass_snapshot(first_meeting_contract(), run_id="run-clean")

    archive = _archive(snapshot, "quest-clean")

    assert tuple(message.role for message in archive.messages) == (
        ChatRole.USER,
        ChatRole.ASSISTANT,
    ) * 5
    serialized = archive.as_dict()
    assert set(serialized) == {
        "schemaVersion",
        "questSessionId",
        "runId",
        "chapterUid",
        "resultingStage",
        "messages",
    }
    wire = repr(serialized)
    for forbidden in (
        "assessment",
        "score",
        "reasonCode",
        "blocker",
        "ledger",
        "prefill",
        "system",
        "내부 assessment evidence",
    ):
        assert forbidden not in wire


@pytest.mark.parametrize("status", [ChapterStatus.ACTIVE, ChapterStatus.ABANDONED])
def test_archive_builder_rejects_non_completed_snapshot(status: ChapterStatus) -> None:
    snapshot = _completed_pass_snapshot(first_meeting_contract(), run_id=f"run-{status}")

    with pytest.raises(ChapterTranscriptViolation, match="COMPLETED"):
        _archive(replace(snapshot, status=status), "quest-1")


def test_archive_builder_rejects_a_failed_settlement() -> None:
    """FAIL is the only non-PASS outcome, and it never produces an archive."""

    outcome = ChapterOutcome.FAIL
    snapshot = _completed_pass_snapshot(first_meeting_contract(), run_id=f"run-{outcome}")
    assert snapshot.settlement is not None
    snapshot = replace(
        snapshot,
        settlement=replace(snapshot.settlement, outcome=outcome),
    )

    with pytest.raises(ChapterTranscriptViolation, match="PASS"):
        _archive(snapshot, "quest-1")


@pytest.mark.parametrize("missing", ["proposal", "dialogue"])
def test_archive_builder_rejects_incomplete_terminal_pair(missing: str) -> None:
    snapshot = _completed_pass_snapshot(first_meeting_contract(), run_id=f"run-{missing}")
    snapshot = replace(
        snapshot,
        final_proposal=None if missing == "proposal" else snapshot.final_proposal,
        final_character_dialogue=(
            None if missing == "dialogue" else snapshot.final_character_dialogue
        ),
    )

    with pytest.raises(ChapterTranscriptViolation, match="terminal"):
        _archive(snapshot, "quest-1")


def test_archive_builder_rejects_settlement_target_stage_mismatch() -> None:
    snapshot = _completed_pass_snapshot(first_meeting_contract(), run_id="run-stage")
    assert snapshot.settlement is not None
    snapshot = replace(
        snapshot,
        settlement=replace(snapshot.settlement, target_stage=Stage.FLIRTING),
    )

    with pytest.raises(ChapterTranscriptViolation, match="target stage"):
        _archive(snapshot, "quest-1")


def test_pass_archive_accepts_settlement_only_completion() -> None:
    """정산 전용 PASS는 종단 쌍 없이 평범한 턴만으로 아카이브가 된다.

    finalize 커맨드는 사용자 제안도 최종 캐릭터 대사도 쓰지 않는다. 그런 완료는
    손상이 아니라 정상 종결이므로, 아카이브는 실제로 오간 턴만 그대로 보존한다.
    """

    snapshot = _completed_pass_snapshot(
        first_meeting_contract(),
        run_id="run-settlement-only",
    )
    snapshot = replace(
        snapshot,
        final_proposal=None,
        final_character_dialogue=None,
    )

    archive = _archive(snapshot, "playthrough-1")

    assert len(archive.messages) == len(snapshot.dialogue_turns) * 2
    assert archive.messages[-2].content == snapshot.dialogue_turns[-1].user_message
    assert archive.messages[-1].content == snapshot.dialogue_turns[-1].character_dialogue
    assert archive.run_id == "run-settlement-only"
    assert archive.quest_session_id == "playthrough-1"
    assert archive.resulting_stage is Stage.ACQUAINTANCE


def test_archive_builder_rejects_a_settlement_only_snapshot_without_dialogue() -> None:
    """종단 쌍도 평범한 턴도 없으면 남길 대화가 하나도 없다 — 손상이다."""

    snapshot = _completed_pass_snapshot(first_meeting_contract(), run_id="run-empty")
    snapshot = replace(
        snapshot,
        dialogue_turns=(),
        final_proposal=None,
        final_character_dialogue=None,
    )

    with pytest.raises(ChapterTranscriptViolation, match="ordinary dialogue"):
        _archive(snapshot, "quest-1")


def test_settlement_only_archive_still_rejects_non_contiguous_turns() -> None:
    """종단 쌍이 없어도 턴 번호 불연속은 여전히 손상이다."""

    snapshot = _completed_pass_snapshot(first_meeting_contract(), run_id="run-gap")
    snapshot = replace(
        snapshot,
        dialogue_turns=snapshot.dialogue_turns[1:],
        final_proposal=None,
        final_character_dialogue=None,
    )

    with pytest.raises(ChapterTranscriptViolation, match="contiguous"):
        _archive(snapshot, "quest-1")


def test_settlement_only_archive_still_rejects_target_stage_mismatch() -> None:
    """계약과 어긋난 정산 target stage는 종단 쌍 유무와 무관하게 손상이다."""

    snapshot = _completed_pass_snapshot(first_meeting_contract(), run_id="run-so-stage")
    assert snapshot.settlement is not None
    snapshot = replace(
        snapshot,
        settlement=replace(snapshot.settlement, target_stage=Stage.FLIRTING),
        final_proposal=None,
        final_character_dialogue=None,
    )

    with pytest.raises(ChapterTranscriptViolation, match="target stage"):
        _archive(snapshot, "quest-1")


def test_required_predecessor_ids_are_the_shared_canonical_chapter_order() -> None:
    assert required_predecessor_chapter_ids("FIRST_MEETING_CAFE") == ()
    assert required_predecessor_chapter_ids("FIRST_DATE_MUSICAL") == (
        "FIRST_MEETING_CAFE",
    )
    assert required_predecessor_chapter_ids("SOME_DATE_YAJANG") == (
        "FIRST_MEETING_CAFE",
        "FIRST_DATE_MUSICAL",
    )
    with pytest.raises(ChapterTranscriptViolation, match="unsupported"):
        required_predecessor_chapter_ids("UNKNOWN_CHAPTER")


def test_archive_model_rejects_non_alternating_or_internal_roles() -> None:
    common = {
        "schema_version": SUCCESSFUL_CHAPTER_TRANSCRIPT_SCHEMA_VERSION,
        "quest_session_id": "quest-invalid",
        "run_id": "run-invalid",
        "chapter_uid": CHAPTER_UIDS["FIRST_MEETING_CAFE"],
        "resulting_stage": Stage.ACQUAINTANCE,
    }

    with pytest.raises(ChapterTranscriptViolation, match="alternate"):
        ChapterDialogueArchive(
            **common,
            messages=(
                ChatMessage(ChatRole.USER, "사용자 1"),
                ChatMessage(ChatRole.USER, "사용자 2"),
            ),
        )
    with pytest.raises(ChapterTranscriptViolation, match="user/assistant"):
        ChapterDialogueArchive(
            **common,
            messages=(
                ChatMessage(ChatRole.SYSTEM, "내부 지시"),
                ChatMessage(ChatRole.ASSISTANT, "응답"),
            ),
        )


def test_archive_model_rejects_chapter_slug_as_identity() -> None:
    with pytest.raises(TypeError, match="chapter_uid"):
        ChapterDialogueArchive(
            schema_version=SUCCESSFUL_CHAPTER_TRANSCRIPT_SCHEMA_VERSION,
            quest_session_id="quest-invalid",
            run_id="run-invalid",
            chapter_uid="FIRST_MEETING_CAFE",  # type: ignore[arg-type]
            resulting_stage=Stage.ACQUAINTANCE,
            messages=(
                ChatMessage(ChatRole.USER, "사용자"),
                ChatMessage(ChatRole.ASSISTANT, "캐릭터"),
            ),
        )
