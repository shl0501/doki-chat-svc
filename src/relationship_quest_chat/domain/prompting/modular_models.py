from __future__ import annotations

from dataclasses import dataclass

PERSONA_SCHEMA_VERSION_V5 = "character-persona-v5"


def _require_text(value: str, label: str) -> None:
    if not value.strip():
        raise ValueError(f"{label} must not be empty")


def _require_text_items(values: tuple[str, ...], label: str) -> None:
    if any(not value.strip() for value in values):
        raise ValueError(f"{label} entries must not be empty")


def _require_unique_non_empty_refs(values: tuple[str, ...], label: str) -> None:
    _require_text_items(values, label)
    if len(values) != len(set(values)):
        raise ValueError(f"{label} must not contain duplicates")


@dataclass(frozen=True, slots=True)
class ReferencedPersonaText:
    id: str
    text: str

    def __post_init__(self) -> None:
        _require_text(self.id, "persona item id")
        _require_text(self.text, "persona item text")


@dataclass(frozen=True, slots=True)
class PersonaIdentity:
    age: int
    occupation: str
    home_base: str

    def __post_init__(self) -> None:
        if self.age <= 0:
            raise ValueError("persona age must be positive")
        _require_text(self.occupation, "persona occupation")
        _require_text(self.home_base, "persona home base")


@dataclass(frozen=True, slots=True)
class PersonaCanon:
    facts: tuple[str, ...]
    timeline: tuple[str, ...]
    competencies: tuple[str, ...]
    limitations: tuple[str, ...]

    def __post_init__(self) -> None:
        _require_text_items(self.facts, "canon facts")
        _require_text_items(self.timeline, "canon timeline")
        _require_text_items(self.competencies, "canon competencies")
        _require_text_items(self.limitations, "canon limitations")


@dataclass(frozen=True, slots=True)
class CorePsyche:
    needs: tuple[ReferencedPersonaText, ...]
    fears: tuple[ReferencedPersonaText, ...]
    self_stories: tuple[str, ...]
    values: tuple[str, ...]
    blind_spots: tuple[str, ...]
    non_negotiables: tuple[str, ...]

    def __post_init__(self) -> None:
        _require_text_items(self.self_stories, "core psyche self stories")
        _require_text_items(self.values, "core psyche values")
        _require_text_items(self.blind_spots, "core psyche blind spots")
        _require_text_items(self.non_negotiables, "core psyche non-negotiables")


@dataclass(frozen=True, slots=True)
class BehaviorLoop:
    id: str
    trigger: str
    activated_need_refs: tuple[str, ...]
    activated_fear_refs: tuple[str, ...]
    appraisal: str
    approach_impulse: str
    defense_impulse: str
    default_choice: str
    expression_refs: tuple[str, ...]
    short_term_gain: str
    long_term_cost: str
    flip_conditions: str
    repair: str
    forbidden_shortcut: str

    def __post_init__(self) -> None:
        _require_text(self.id, "behavior loop id")
        required_text = (
            self.trigger,
            self.appraisal,
            self.approach_impulse,
            self.defense_impulse,
            self.default_choice,
            self.short_term_gain,
            self.long_term_cost,
            self.flip_conditions,
            self.repair,
            self.forbidden_shortcut,
        )
        if any(not value.strip() for value in required_text):
            raise ValueError("behavior loop text must not be empty")
        _require_unique_non_empty_refs(self.activated_need_refs, "activated need refs")
        _require_unique_non_empty_refs(self.activated_fear_refs, "activated fear refs")
        _require_unique_non_empty_refs(self.expression_refs, "expression refs")


@dataclass(frozen=True, slots=True)
class RelationshipBehavior:
    loops: tuple[BehaviorLoop, ...]

    def __post_init__(self) -> None:
        if not self.loops:
            raise ValueError("relationship behavior must contain at least one loop")


@dataclass(frozen=True, slots=True)
class ExpressionPattern:
    id: str
    description: str

    def __post_init__(self) -> None:
        _require_text(self.id, "expression pattern id")
        _require_text(self.description, "expression pattern description")


@dataclass(frozen=True, slots=True)
class PersonaExpression:
    voice: tuple[str, ...]
    patterns: tuple[ExpressionPattern, ...]

    def __post_init__(self) -> None:
        _require_text_items(self.voice, "expression voice")


@dataclass(frozen=True, slots=True)
class LifeMaterial:
    routines: tuple[str, ...]
    responsibilities: tuple[str, ...]
    social_ties: tuple[str, ...]
    interests: tuple[str, ...]
    conversation_material: tuple[str, ...]

    def __post_init__(self) -> None:
        _require_text_items(self.routines, "life material routines")
        _require_text_items(self.responsibilities, "life material responsibilities")
        _require_text_items(self.social_ties, "life material social ties")
        _require_text_items(self.interests, "life material interests")
        _require_text_items(self.conversation_material, "life material conversation material")


@dataclass(frozen=True, slots=True)
class PersonaSpecV5:
    schema_version: str
    persona_id: str
    revision: str
    display_name: str
    identity: PersonaIdentity
    canon: PersonaCanon
    core_psyche: CorePsyche
    relationship_behavior: RelationshipBehavior
    expression: PersonaExpression
    life_material: LifeMaterial
    quality_scenario_ids: tuple[str, ...]
    source_digest: str

    def __post_init__(self) -> None:
        if self.schema_version != PERSONA_SCHEMA_VERSION_V5:
            raise ValueError(f"unsupported persona schema: {self.schema_version}")
        for value, label in (
            (self.persona_id, "persona id"),
            (self.revision, "persona revision"),
            (self.display_name, "persona display name"),
            (self.source_digest, "persona source digest"),
        ):
            _require_text(value, label)
        _require_unique_non_empty_refs(self.quality_scenario_ids, "quality scenario ids")
        self._validate_ids_and_references()

    def _validate_ids_and_references(self) -> None:
        needs = {item.id for item in self.core_psyche.needs}
        fears = {item.id for item in self.core_psyche.fears}
        expressions = {item.id for item in self.expression.patterns}
        loops = {item.id for item in self.relationship_behavior.loops}
        all_ids = (
            tuple(item.id for item in self.core_psyche.needs)
            + tuple(item.id for item in self.core_psyche.fears)
            + tuple(item.id for item in self.expression.patterns)
            + tuple(item.id for item in self.relationship_behavior.loops)
        )
        if len(all_ids) != len(set(all_ids)):
            raise ValueError("duplicate persona item id")

        for loop in self.relationship_behavior.loops:
            self._require_known_refs(loop.activated_need_refs, needs, "need", loop.id)
            self._require_known_refs(loop.activated_fear_refs, fears, "fear", loop.id)
            self._require_known_refs(loop.expression_refs, expressions, "expression", loop.id)

        if len(loops) != len(self.relationship_behavior.loops):
            raise ValueError("duplicate persona item id")

    @staticmethod
    def _require_known_refs(
        references: tuple[str, ...],
        known: set[str],
        kind: str,
        loop_id: str,
    ) -> None:
        unknown = sorted(set(references) - known)
        if unknown:
            raise ValueError(
                f"behavior loop {loop_id} has unknown {kind} reference(s): {unknown}"
            )
