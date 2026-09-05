from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol
from uuid import UUID

from relationship_quest_chat.domain.chapter.models import ChapterOutcome, ChapterStatus
from relationship_quest_chat.domain.prompting.models import ChatMessage, ChatRole
from relationship_quest_chat.domain.relationship.models import Stage


class _ArchiveDialogueTurn(Protocol):
    turn_no: int
    user_message: str
    character_dialogue: str


class _ArchiveProposal(Protocol):
    turn_no: int
    user_message: str


class _ArchiveSettlement(Protocol):
    outcome: ChapterOutcome
    target_stage: Stage | None


class _ArchiveContract(Protocol):
    chapter_key: str
    entry_stage: Stage
    target_stage: Stage | None
    gate_table: object | None


class ChapterArchiveSource(Protocol):
    """Snapshot surface needed to project a PASS archive.

    Application `ChapterSnapshot` matches this structurally. Domain must not
    import application types — even under `TYPE_CHECKING`.
    """

    run_id: str
    status: ChapterStatus
    dialogue_turns: Sequence[_ArchiveDialogueTurn]
    final_proposal: _ArchiveProposal | None
    settlement: _ArchiveSettlement | None
    final_character_dialogue: str | None
    contract: _ArchiveContract


SUCCESSFUL_CHAPTER_TRANSCRIPT_SCHEMA_VERSION = "successful-chapter-transcript-v1"

# Evaluation-only carryover policy. It does not loosen the product contract: it
# swaps one hard requirement for another, demanding that memory be *absent* so a
# controlled per-chapter arm cannot silently receive a prior transcript.
NO_CARRYOVER_EVALUATION_POLICY = "no-carryover-evaluation-v1"
CARRYOVER_POLICIES = (
    SUCCESSFUL_CHAPTER_TRANSCRIPT_SCHEMA_VERSION,
    NO_CARRYOVER_EVALUATION_POLICY,
)


def carryover_policy_for(
    prior_chapter_transcripts: tuple[ChapterDialogueArchive, ...],
) -> str:
    """정책은 이 호출이 실제로 받은 기억에서 나온다 — 없으면 pinned off, 있으면 carryover.

    평가만 이 파생을 무시하고 정책을 명시로 고정한다. 서빙은 챕터 하나가 회차·사용자마다
    다른 기억을 받으므로 파이프라인을 만들 때가 아니라 호출할 때 정해야 한다.
    """

    return (
        NO_CARRYOVER_EVALUATION_POLICY
        if not prior_chapter_transcripts
        else SUCCESSFUL_CHAPTER_TRANSCRIPT_SCHEMA_VERSION
    )

_REQUIRED_PREDECESSOR_CHAPTER_IDS: dict[str, tuple[str, ...]] = {
    "FIRST_MEETING_CAFE": (),
    "FIRST_DATE_MUSICAL": ("FIRST_MEETING_CAFE",),
    "SOME_DATE_YAJANG": ("FIRST_MEETING_CAFE", "FIRST_DATE_MUSICAL"),
}


class ChapterTranscriptViolation(ValueError):
    """Raised when a runtime snapshot cannot become canonical chapter memory."""


@dataclass(frozen=True, slots=True)
class ChapterDialogueArchive:
    """Immutable, user-visible dialogue from one successfully completed chapter.

    The archive deliberately has no assessment, score, prompt, prefill, or ledger
    fields. Its messages preserve only committed user/character speech, in their
    original roles and order.
    """

    schema_version: str
    quest_session_id: str
    run_id: str
    chapter_uid: UUID
    resulting_stage: Stage
    messages: tuple[ChatMessage, ...]

    def __post_init__(self) -> None:
        if self.schema_version != SUCCESSFUL_CHAPTER_TRANSCRIPT_SCHEMA_VERSION:
            raise ChapterTranscriptViolation("unsupported chapter transcript schema")
        if any(
            not value.strip()
            for value in (self.quest_session_id, self.run_id)
        ):
            raise ChapterTranscriptViolation("archive identity fields must not be empty")
        if not isinstance(self.chapter_uid, UUID):
            raise TypeError("chapter_uid must be a UUID")
        if not isinstance(self.resulting_stage, Stage):
            raise ChapterTranscriptViolation("archive resulting stage must be a Stage")
        if len(self.messages) < 2 or len(self.messages) % 2:
            raise ChapterTranscriptViolation(
                "archive messages must contain complete user/assistant pairs"
            )
        for index, message in enumerate(self.messages):
            if not isinstance(message, ChatMessage):
                raise ChapterTranscriptViolation("archive messages must be ChatMessage values")
            if message.role not in {ChatRole.USER, ChatRole.ASSISTANT}:
                raise ChapterTranscriptViolation(
                    "archive messages may contain only user/assistant roles"
                )
            expected_role = ChatRole.USER if index % 2 == 0 else ChatRole.ASSISTANT
            if message.role is not expected_role:
                raise ChapterTranscriptViolation(
                    "archive messages must alternate user then assistant"
                )

    def as_dict(self) -> dict[str, object]:
        return {
            "schemaVersion": self.schema_version,
            "questSessionId": self.quest_session_id,
            "runId": self.run_id,
            "chapterUid": str(self.chapter_uid),
            "resultingStage": self.resulting_stage.value,
            "messages": [message.as_dict() for message in self.messages],
        }

    @property
    def digest(self) -> str:
        encoded = json.dumps(
            self.as_dict(),
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
        return hashlib.sha256(encoded.encode()).hexdigest()


def required_predecessor_chapter_ids(chapter_id: str) -> tuple[str, ...]:
    """Return the canonical completed chapters required before ``chapter_id``.

    **Deprecated for serving.** 선행 시퀀스의 정본은 캐릭터별 quest 자산의
    `chapters` 배열이며(`QuestSpec.predecessors`), 서빙 경로는 그쪽만 읽는다. 이
    글로벌 테이블은 평가 러너·레거시 결합형 경로 호환을 위해 남아 있다 — 새 호출
    사이트를 만들지 않는다. 두 정본의 일치는
    `tests/test_quest_assets.py::test_quest_sequences_agree_with_the_legacy_predecessor_table`
    이 고정한다.
    """

    try:
        return _REQUIRED_PREDECESSOR_CHAPTER_IDS[chapter_id]
    except KeyError as exc:
        raise ChapterTranscriptViolation(
            f"unsupported chapter transcript progression target: {chapter_id}"
        ) from exc


def build_successful_chapter_archive(
    snapshot: ChapterArchiveSource,
    quest_session_id: str,
    *,
    chapter_uid: UUID,
) -> ChapterDialogueArchive:
    """Build canonical raw dialogue from a completed PASS snapshot.

    This is a pure projection. Persisting the returned archive belongs to the
    application-level progression store, not to settlement or runtime completion.

    Two completed shapes are canonical. A legacy run closes through the terminal
    proposal path and carries a final user proposal plus the character's reply to
    it; a settlement-only run is closed by the finalize command, which writes no
    terminal pair at all. The archive keeps whatever the run actually said, so the
    settlement-only shape projects its ordinary turns and nothing more.

    The pair remains *atomic*: one half without the other means a completion write
    landed halfway, which is corruption rather than a supported shape.
    """

    if snapshot.status is not ChapterStatus.COMPLETED:
        raise ChapterTranscriptViolation("archive requires a COMPLETED chapter")
    settlement = snapshot.settlement
    if settlement is None or settlement.outcome is not ChapterOutcome.PASS:
        raise ChapterTranscriptViolation("archive requires a PASS settlement")
    proposal = snapshot.final_proposal
    final_dialogue = snapshot.final_character_dialogue
    if (proposal is None) != (final_dialogue is None):
        raise ChapterTranscriptViolation(
            "archive terminal proposal and dialogue must either both exist or both be absent"
        )
    if final_dialogue is not None and not final_dialogue.strip():
        raise ChapterTranscriptViolation(
            "archive requires a complete terminal proposal/dialogue pair"
        )
    if not snapshot.dialogue_turns:
        raise ChapterTranscriptViolation("archive requires ordinary dialogue")
    target_stage = snapshot.contract.target_stage
    if target_stage is None or settlement.target_stage is not target_stage:
        raise ChapterTranscriptViolation(
            "settlement target stage must match the chapter contract"
        )

    expected_turn_numbers = tuple(range(1, len(snapshot.dialogue_turns) + 1))
    actual_turn_numbers = tuple(turn.turn_no for turn in snapshot.dialogue_turns)
    if actual_turn_numbers != expected_turn_numbers:
        raise ChapterTranscriptViolation("committed dialogue turns are not contiguous")

    messages: list[ChatMessage] = []
    for turn in snapshot.dialogue_turns:
        messages.extend(
            (
                ChatMessage(role=ChatRole.USER, content=turn.user_message),
                ChatMessage(role=ChatRole.ASSISTANT, content=turn.character_dialogue),
            )
        )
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
    return ChapterDialogueArchive(
        schema_version=SUCCESSFUL_CHAPTER_TRANSCRIPT_SCHEMA_VERSION,
        quest_session_id=quest_session_id,
        run_id=snapshot.run_id,
        chapter_uid=chapter_uid,
        resulting_stage=target_stage,
        messages=tuple(messages),
    )


def build_free_chat_archive(
    snapshot: ChapterArchiveSource,
    quest_session_id: str,
    *,
    chapter_uid: UUID,
) -> ChapterDialogueArchive:
    """A gate-less (free chat) run's transcript as lineage memory: ordinary turns only.

    A call has no gate table, so it has no settlement, no terminal proposal and no
    final line — nothing that could carry a *target* stage. What it contributes to
    the lineage is the dialogue that actually happened, at the stage the run was
    already in (`contract.entry_stage`): the call does not advance the relationship,
    it is remembered inside it.

    The projection branches on the absent gate table, never on a chapter mode: a run
    that owns a gate archives through its PASS settlement
    (`build_successful_chapter_archive`) and is rejected here.

    `ChapterTranscriptViolation` marks corruption rather than an expected shape —
    an open call, a call with no turns at all, or non-contiguous turn numbers.
    """

    if snapshot.status is not ChapterStatus.COMPLETED:
        raise ChapterTranscriptViolation("archive requires a COMPLETED chapter")
    if snapshot.contract.gate_table is not None:
        raise ChapterTranscriptViolation("gated chapters archive through their PASS settlement")
    if not snapshot.dialogue_turns:
        raise ChapterTranscriptViolation("archive requires ordinary dialogue")
    expected_turn_numbers = tuple(range(1, len(snapshot.dialogue_turns) + 1))
    actual_turn_numbers = tuple(turn.turn_no for turn in snapshot.dialogue_turns)
    if actual_turn_numbers != expected_turn_numbers:
        raise ChapterTranscriptViolation("committed dialogue turns are not contiguous")

    messages: list[ChatMessage] = []
    for turn in snapshot.dialogue_turns:
        messages.extend(
            (
                ChatMessage(role=ChatRole.USER, content=turn.user_message),
                ChatMessage(role=ChatRole.ASSISTANT, content=turn.character_dialogue),
            )
        )
    return ChapterDialogueArchive(
        schema_version=SUCCESSFUL_CHAPTER_TRANSCRIPT_SCHEMA_VERSION,
        quest_session_id=quest_session_id,
        run_id=snapshot.run_id,
        chapter_uid=chapter_uid,
        resulting_stage=snapshot.contract.entry_stage,
        messages=tuple(messages),
    )


__all__ = [
    "SUCCESSFUL_CHAPTER_TRANSCRIPT_SCHEMA_VERSION",
    "ChapterArchiveSource",
    "ChapterDialogueArchive",
    "ChapterTranscriptViolation",
    "build_free_chat_archive",
    "build_successful_chapter_archive",
    "CARRYOVER_POLICIES",
    "carryover_policy_for",
    "NO_CARRYOVER_EVALUATION_POLICY",
    "required_predecessor_chapter_ids",
]
