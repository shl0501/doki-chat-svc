from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum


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
