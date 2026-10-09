"""Split runtime prompt inputs, compiled-output records, and shared compile context.

Role-specific compile paths (`split_dialogue`, `split_opening`, `split_assessment`,
`split_final`) all consume these; `split.SplitPromptCompiler` is the facade that
dispatches to them.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any
from uuid import UUID

from relationship_quest_chat.domain.chapter.contract import ChapterContract
from relationship_quest_chat.domain.chapter.models import (
    ChapterOutcome,
    MeetingContext,
)
from relationship_quest_chat.domain.chapter.template_assets import ChapterPromptAssets
from relationship_quest_chat.domain.chapter.transcript import (
    SUCCESSFUL_CHAPTER_TRANSCRIPT_SCHEMA_VERSION,
    ChapterDialogueArchive,
)
from relationship_quest_chat.domain.content.aggregates import DEFAULT_CONTENT_LOCALE
from relationship_quest_chat.domain.objective.models import ObjectiveAct
from relationship_quest_chat.domain.prompting.hashing import hash_messages
from relationship_quest_chat.domain.prompting.models import (
    ChatMessage,
    ChatRole,
)
from relationship_quest_chat.domain.prompting.modular_frames import (
    ResolvedCharacterContext,
    resolve_character_context,
)
from relationship_quest_chat.domain.prompting.modular_models import R5Persona
from relationship_quest_chat.domain.prompting.observation import ObservationItem
from relationship_quest_chat.domain.prompting.relationship_profiles import (
    ChapterRelationshipProfileSpec,
)
from relationship_quest_chat.domain.prompting.spoken_dialogue import SpeechEditPolicy
from relationship_quest_chat.domain.relationship.mood import MoodStep


@dataclass(frozen=True, slots=True)
class DialoguePromptInput:
    chapter_key: str
    scene_key: str
    meeting_context: MeetingContext | None
    history: tuple[ChatMessage, ...]
    current_user_message: str
    prior_chapter_transcripts: tuple[ChapterDialogueArchive, ...] = ()
    # Optional partner display name (writer-spoken-register-username design spec).
    # Only rendered by the r5 writer compile paths when the compiler's
    # `writer_register="v2"` — see `split_writer.r5_author_frame_text`. Defaults to
    # None so every existing constructor call stays valid.
    user_display_name: str | None = None
    #: 지금 마음 단계. None이면 챕터 시작 단계로 렌더한다(평가 전, 게이트 없는 챕터).
    mood: MoodStep | None = None
    #: 이번 턴에만 붙는 카메라 관찰. 비어 있으면 블록을 만들지 않는다(wire 불변).
    #: 메모리에서만 산다 — 대화 기록·평가 입력·정산 어디에도 들어가지 않는다.
    observation: tuple[ObservationItem, ...] = ()
    #: 관찰 블록을 렌더할 언어(run이 pin한 콘텐츠 언어).
    observation_locale: str = DEFAULT_CONTENT_LOCALE

    def __post_init__(self) -> None:
        _validate_common_input(
            chapter_key=self.chapter_key,
            scene_key=self.scene_key,
            history=self.history,
        )
        _validate_prior_chapter_transcripts(self.prior_chapter_transcripts)
        if not self.current_user_message.strip():
            raise ValueError("current user message must not be empty")
        _validate_user_display_name(self.user_display_name)
        if not isinstance(self.observation, tuple) or any(
            not isinstance(item, ObservationItem) for item in self.observation
        ):
            raise ValueError("observation must be an ObservationItem tuple")


@dataclass(frozen=True, slots=True)
class OpeningPromptInput:
    chapter_key: str
    scene_key: str
    meeting_context: MeetingContext | None
    prior_chapter_transcripts: tuple[ChapterDialogueArchive, ...] = ()
    user_display_name: str | None = None

    def __post_init__(self) -> None:
        _validate_common_input(
            chapter_key=self.chapter_key,
            scene_key=self.scene_key,
            history=(),
        )
        _validate_prior_chapter_transcripts(self.prior_chapter_transcripts)
        _validate_user_display_name(self.user_display_name)


@dataclass(frozen=True, slots=True)
class AssessmentPromptInput:
    chapter_key: str
    scene_key: str
    meeting_context: MeetingContext | None
    history: tuple[ChatMessage, ...]
    current_user_message: str
    # 병렬 assessor(SDD 09 §8.2)에서는 이번 턴 캐릭터 대사가 아직 존재하지 않는다.
    # None은 "없다"이고 빈 문자열은 여전히 오류다 — 후자는 대사를 잃어버린 커밋 경로다.
    character_dialogue: str | None = None
    prior_chapter_transcripts: tuple[ChapterDialogueArchive, ...] = ()

    def __post_init__(self) -> None:
        _validate_common_input(
            chapter_key=self.chapter_key,
            scene_key=self.scene_key,
            history=self.history,
        )
        _validate_prior_chapter_transcripts(self.prior_chapter_transcripts)
        if not self.current_user_message.strip():
            raise ValueError("assessment source messages must not be empty")
        if self.character_dialogue is not None and not self.character_dialogue.strip():
            raise ValueError("assessment character dialogue must be nonblank when present")


@dataclass(frozen=True, slots=True)
class FinalDialoguePromptInput:
    chapter_key: str
    scene_key: str
    meeting_context: MeetingContext | None
    history: tuple[ChatMessage, ...]
    user_proposal: str
    outcome: ChapterOutcome
    required_character_act: ObjectiveAct
    response_context: str
    prior_chapter_transcripts: tuple[ChapterDialogueArchive, ...] = ()
    # See DialoguePromptInput.user_display_name — same optional partner-name field,
    # threaded independently through the final writer compile path.
    user_display_name: str | None = None

    def __post_init__(self) -> None:
        _validate_common_input(
            chapter_key=self.chapter_key,
            scene_key=self.scene_key,
            history=self.history,
        )
        _validate_prior_chapter_transcripts(self.prior_chapter_transcripts)
        if not self.user_proposal.strip() or not self.response_context.strip():
            raise ValueError("final proposal and response context must not be empty")
        # A binary outcome does not name the act. PASS takes an accepting act;
        # FAIL is narrated as either a defer or a decline, and which one it is
        # comes from the settlement, not from the outcome.
        allowed = {
            ChapterOutcome.PASS: {ObjectiveAct.ACCEPT, ObjectiveAct.ACCEPT_WITH_CONDITION},
            ChapterOutcome.FAIL: {ObjectiveAct.DEFER, ObjectiveAct.DECLINE},
        }
        if self.required_character_act not in allowed[self.outcome]:
            raise ValueError("outcome and required character act contradict")
        _validate_user_display_name(self.user_display_name)


SplitPromptInput = (
    DialoguePromptInput | OpeningPromptInput | AssessmentPromptInput | FinalDialoguePromptInput
)


@dataclass(frozen=True, slots=True)
class SplitCompiledPrompt:
    messages: tuple[ChatMessage, ...]
    prompt_version: str
    response_schema_version: str
    response_schema: dict[str, Any] | None
    model_config_version: str
    prompt_hash: str
    persona_revision: str | None = None
    persona_digest: str | None = None
    relationship_profile_revision: str | None = None
    relationship_profile_digest: str | None = None
    transcript_policy_version: str | None = None
    prior_chapter_uids: tuple[str, ...] = ()
    prior_archive_digests: tuple[str, ...] = ()
    prior_transcript_message_count: int = 0
    current_history_message_count: int = 0
    prompt_frame_revision: str | None = None
    prompt_frame_digest: str | None = None
    speech_edit_policy: SpeechEditPolicy | None = None


@dataclass(frozen=True, slots=True)
class UserFinalMessagePrompt:
    messages: tuple[ChatMessage, ...]
    repair_message: ChatMessage
    prompt_hash: str


def compiled_prompt(
    *,
    messages: tuple[ChatMessage, ...],
    prompt_version: str,
    response_schema_version: str,
    response_schema: dict[str, Any] | None,
    model_config_version: str,
    persona_revision: str | None = None,
    persona_digest: str | None = None,
    relationship_profile_revision: str | None = None,
    relationship_profile_digest: str | None = None,
    transcript_policy_version: str | None = None,
    prior_chapter_uids: tuple[str, ...] = (),
    prior_archive_digests: tuple[str, ...] = (),
    prior_transcript_message_count: int = 0,
    current_history_message_count: int = 0,
    prompt_frame_revision: str | None = None,
    prompt_frame_digest: str | None = None,
    speech_edit_policy: SpeechEditPolicy | None = None,
) -> SplitCompiledPrompt:
    return SplitCompiledPrompt(
        messages=messages,
        prompt_version=prompt_version,
        response_schema_version=response_schema_version,
        response_schema=response_schema,
        model_config_version=model_config_version,
        prompt_hash=hash_messages(messages),
        persona_revision=persona_revision,
        persona_digest=persona_digest,
        relationship_profile_revision=relationship_profile_revision,
        relationship_profile_digest=relationship_profile_digest,
        transcript_policy_version=transcript_policy_version,
        prior_chapter_uids=prior_chapter_uids,
        prior_archive_digests=prior_archive_digests,
        prior_transcript_message_count=prior_transcript_message_count,
        current_history_message_count=current_history_message_count,
        prompt_frame_revision=prompt_frame_revision,
        prompt_frame_digest=prompt_frame_digest,
        speech_edit_policy=speech_edit_policy,
    )


def resolve_modular_context(
    *,
    persona: R5Persona,
    relationship_profile: ChapterRelationshipProfileSpec,
    contract: ChapterContract,
    assets: ChapterPromptAssets,
    prompt_input: SplitPromptInput,
    carryover_policy: str = SUCCESSFUL_CHAPTER_TRANSCRIPT_SCHEMA_VERSION,
    required_predecessors: tuple[UUID, ...] | None = None,
    chapter_uid: UUID | None = None,
) -> ResolvedCharacterContext:
    """Cross-check the input against the chapter contract, then resolve character context."""
    if prompt_input.chapter_key != contract.chapter_key:
        raise ValueError("prompt input chapter differs from the chapter contract")
    if prompt_input.scene_key != contract.scene_key:
        raise ValueError("prompt input scene differs from the chapter contract")
    return resolve_character_context(
        persona=persona,
        relationship_profile=relationship_profile,
        contract=contract,
        assets=assets,
        prior_chapter_transcripts=prompt_input.prior_chapter_transcripts,
        carryover_policy=carryover_policy,
        required_predecessors=required_predecessors,
        chapter_uid=chapter_uid,
    )


def modular_metadata(
    context: ResolvedCharacterContext,
    *,
    history: tuple[ChatMessage, ...],
) -> dict[str, Any]:
    """Provenance fields every r5 compile path stamps onto its `SplitCompiledPrompt`."""
    return {
        "persona_revision": context.persona.revision,
        "persona_digest": context.persona.source_digest,
        "relationship_profile_revision": context.relationship_profile.revision,
        "relationship_profile_digest": context.relationship_profile.source_digest,
        "transcript_policy_version": context.carryover_policy,
        "prior_chapter_uids": tuple(
            str(archive.chapter_uid) for archive in context.prior_chapter_transcripts
        ),
        "prior_archive_digests": tuple(
            archive.digest for archive in context.prior_chapter_transcripts
        ),
        "prior_transcript_message_count": sum(
            len(archive.messages) for archive in context.prior_chapter_transcripts
        ),
        "current_history_message_count": len(history),
    }


def _validate_common_input(
    *, chapter_key: str, scene_key: str, history: tuple[ChatMessage, ...]
) -> None:
    if not chapter_key.strip() or not scene_key.strip():
        raise ValueError("chapter_key and scene_key must not be empty")
    if any(message.role is ChatRole.SYSTEM for message in history):
        raise ValueError("chapter history cannot contain system messages")


def _validate_prior_chapter_transcripts(
    archives: tuple[ChapterDialogueArchive, ...],
) -> None:
    if not isinstance(archives, tuple) or any(
        not isinstance(archive, ChapterDialogueArchive) for archive in archives
    ):
        raise ValueError("prior_chapter_transcripts must be an archive tuple")


def _validate_user_display_name(user_display_name: str | None) -> None:
    if user_display_name is not None and not user_display_name.strip():
        raise ValueError("user display name must not be blank")


__all__ = [
    "AssessmentPromptInput",
    "DialoguePromptInput",
    "FinalDialoguePromptInput",
    "OpeningPromptInput",
    "SplitCompiledPrompt",
    "SplitPromptInput",
    "UserFinalMessagePrompt",
    "compiled_prompt",
    "modular_metadata",
    "resolve_modular_context",
]
