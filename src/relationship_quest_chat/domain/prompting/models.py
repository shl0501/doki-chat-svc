from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from relationship_quest_chat.domain.chapter.models import MeetingContext, ObjectiveOfferDirective
from relationship_quest_chat.domain.relationship.models import RelationshipState


class ChatRole(StrEnum):
    SYSTEM = "system"
    USER = "user"
    ASSISTANT = "assistant"


class SpeechLevel(StrEnum):
    POLITE_KOREAN = "POLITE_KOREAN"
    CASUAL_KOREAN = "CASUAL_KOREAN"
    FLEXIBLE = "FLEXIBLE"


@dataclass(frozen=True, slots=True)
class ChatMessage:
    role: ChatRole
    content: str

    def __post_init__(self) -> None:
        if not self.content.strip():
            raise ValueError("chat message content must not be empty")

    def as_dict(self) -> dict[str, str]:
        return {"role": self.role.value, "content": self.content}


@dataclass(frozen=True, slots=True)
class ReactionRule:
    trigger: str
    appraisal: str
    impulse: str
    expression: str
    softening_conditions: tuple[str, ...]
    forbidden_shortcut: str

    def __post_init__(self) -> None:
        required = (
            self.trigger,
            self.appraisal,
            self.impulse,
            self.expression,
            self.forbidden_shortcut,
        )
        if any(not value.strip() for value in required):
            raise ValueError("reaction rule text must not be empty")


@dataclass(frozen=True, slots=True)
class PersonaSpec:
    persona_id: str
    revision: str
    display_name: str
    identity_and_background: str
    profile_details: tuple[str, ...]
    speech_level_by_stage: tuple[tuple[str, SpeechLevel], ...]
    values_and_preferences: tuple[str, ...]
    voice_spec: tuple[str, ...]
    relationship_expression_common: tuple[str, ...]
    relationship_expression_by_stage: tuple[tuple[str, tuple[str, ...]], ...]
    latent_conflicts: tuple[str, ...]
    conversation_drivers: tuple[str, ...]
    reaction_rules: tuple[ReactionRule, ...]
    reaction_rules_by_stage: tuple[tuple[str, tuple[ReactionRule, ...]], ...]
    forbidden_shortcuts: tuple[str, ...]
    quality_scenario_ids: tuple[str, ...]
    source_digest: str

    def __post_init__(self) -> None:
        if not all(
            value.strip()
            for value in (
                self.persona_id,
                self.revision,
                self.display_name,
                self.identity_and_background,
            )
        ):
            raise ValueError("persona identity fields must not be empty")
        if not 3 <= len(self.reaction_rules) <= 5:
            raise ValueError("PersonaSpec requires 3 to 5 reaction rules")

    def speech_level_for(self, stage: str) -> SpeechLevel | None:
        return dict(self.speech_level_by_stage).get(stage)

    def relationship_expression_for(self, stage: str) -> tuple[str, ...] | None:
        return dict(self.relationship_expression_by_stage).get(stage)

    def reaction_rules_for(self, stage: str) -> tuple[ReactionRule, ...] | None:
        return dict(self.reaction_rules_by_stage).get(stage)


@dataclass(frozen=True, slots=True)
class PromptBundle:
    bundle_version: str
    author_frame_version: str
    service_contract_version: str
    persona_revision: str
    relationship_policy_version: str
    response_schema_version: str
    compiler_version: str
    model_config_version: str
    rule_set_version: str
    source_digest: str


@dataclass(frozen=True, slots=True)
class PromptBuildInput:
    chapter_id: str
    scene_key: str
    relationship_state: RelationshipState
    recent_history: tuple[ChatMessage, ...]
    current_user_message: str
    turn_no: int
    turn_limit: int = 15
    objective_offer_directive: ObjectiveOfferDirective = ObjectiveOfferDirective.NONE
    meeting_context: MeetingContext | None = None

    def __post_init__(self) -> None:
        if not self.chapter_id.strip() or not self.scene_key.strip():
            raise ValueError("chapter_id and scene_key must not be empty")
        if not self.current_user_message.strip():
            raise ValueError("current user message must not be empty")
        if not 1 <= self.turn_no <= self.turn_limit:
            raise ValueError("turn_no is outside the chapter turn limit")
        if any(message.role is ChatRole.SYSTEM for message in self.recent_history):
            raise ValueError("recent chat history cannot contain system messages")


@dataclass(frozen=True, slots=True)
class PromptIR:
    author_frame: str
    character_instruction: str
    canonical_facts: str
    service_contract: str
    output_contract: str
    history: tuple[ChatMessage, ...]
    turn_instruction: str
    current_user_message: str


@dataclass(frozen=True, slots=True)
class CompiledPrompt:
    messages: tuple[ChatMessage, ...]
    component_hashes: tuple[tuple[str, str], ...]
    full_prompt_hash: str
    bundle_version: str
    author_frame_version: str
    service_contract_version: str
    relationship_policy_version: str
    response_schema_version: str
    compiler_version: str
    model_config_version: str
    rule_set_version: str

    def component_hash_map(self) -> dict[str, str]:
        return dict(self.component_hashes)


JsonObject = dict[str, Any]
