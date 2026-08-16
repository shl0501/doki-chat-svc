from __future__ import annotations

from dataclasses import FrozenInstanceError, replace

import pytest

from relationship_quest_chat.adapters.content.chapter_files import load_chapter_assets
from relationship_quest_chat.application.split_runtime import (
    SplitChapterRuntime,
    SplitChapterSnapshot,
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


def _completed_pass_snapshot(
    contract: ChapterContract,
    *,
    run_id: str,
) -> SplitChapterSnapshot:
    runtime = SplitChapterRuntime()
    initial_state = RelationshipState(stage=contract.entry_stage)
    snapshot = runtime.start(
        run_id,
        contract=contract,
        assets=load_chapter_assets(contract.chapter_id),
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

    terminal_user_message = f"{contract.chapter_id} 마지막 사용자 제안"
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
        final_character_dialogue=f"{contract.chapter_id} 마지막 캐릭터 응답",
    )


def test_successful_archive_preserves_committed_turns_and_terminal_pair_exactly() -> None:
    snapshot = _completed_pass_snapshot(first_meeting_contract(), run_id="run-ch1")

    archive = build_successful_chapter_archive(snapshot, "quest-1")

    assert archive == ChapterDialogueArchive(
        schema_version=SUCCESSFUL_CHAPTER_TRANSCRIPT_SCHEMA_VERSION,
        quest_session_id="quest-1",
        run_id="run-ch1",
        chapter_id="FIRST_MEETING_CAFE",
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
        "chapterId": "FIRST_MEETING_CAFE",
        "resultingStage": "ACQUAINTANCE",
        "messages": [message.as_dict() for message in archive.messages],
    }
    assert len(archive.digest) == 64
    with pytest.raises(FrozenInstanceError):
        archive.run_id = "mutated"  # type: ignore[misc]


def test_successful_archive_contains_no_assessment_or_runtime_internals() -> None:
    snapshot = _completed_pass_snapshot(first_meeting_contract(), run_id="run-clean")

    archive = build_successful_chapter_archive(snapshot, "quest-clean")

    assert tuple(message.role for message in archive.messages) == (
        ChatRole.USER,
        ChatRole.ASSISTANT,
    ) * 5
    serialized = archive.as_dict()
    assert set(serialized) == {
        "schemaVersion",
        "questSessionId",
        "runId",
        "chapterId",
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
        build_successful_chapter_archive(replace(snapshot, status=status), "quest-1")


@pytest.mark.parametrize("outcome", [ChapterOutcome.HOLD, ChapterOutcome.FAIL])
def test_archive_builder_rejects_non_pass_settlement(outcome: ChapterOutcome) -> None:
    snapshot = _completed_pass_snapshot(first_meeting_contract(), run_id=f"run-{outcome}")
    assert snapshot.settlement is not None
    snapshot = replace(
        snapshot,
        settlement=replace(snapshot.settlement, outcome=outcome),
    )

    with pytest.raises(ChapterTranscriptViolation, match="PASS"):
        build_successful_chapter_archive(snapshot, "quest-1")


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
        build_successful_chapter_archive(snapshot, "quest-1")


def test_archive_builder_rejects_settlement_target_stage_mismatch() -> None:
    snapshot = _completed_pass_snapshot(first_meeting_contract(), run_id="run-stage")
    assert snapshot.settlement is not None
    snapshot = replace(
        snapshot,
        settlement=replace(snapshot.settlement, target_stage=Stage.FLIRTING),
    )

    with pytest.raises(ChapterTranscriptViolation, match="target stage"):
        build_successful_chapter_archive(snapshot, "quest-1")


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
        "chapter_id": "FIRST_MEETING_CAFE",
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
