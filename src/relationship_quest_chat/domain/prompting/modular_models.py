from __future__ import annotations

from dataclasses import dataclass

PERSONA_SCHEMA_VERSION_V5 = "character-persona-v5"
#: 일곱 항목 저작 구조(docs/character-authoring/persona-decision-model-v1.md)를 그대로 칸으로 쓰는
#: persona. 항목 id·행동 loop가 없고, 칸 이름이 곧 저작 항목이다.
PERSONA_SCHEMA_VERSION_V6 = "character-persona-v6"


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


#: v6 persona의 저작 칸. 순서가 곧 고정 persona 메시지의 섹션 순서다.
#: (JSON 키, 저작 항목) — 저작 항목 번호는 저작 구조 문서의 일곱 항목이다.
PERSONA_V6_SECTIONS: tuple[tuple[str, str], ...] = (
    ("facts", "1. 기본 사실"),
    ("lifeAndTastes", "1·3. 생활과 취향"),
    ("disposition", "2. 기본 성향"),
    ("wantsAndFears", "3. 원하는 것과 두려움"),
    ("readingAndTension", "4. 해석 습관과 내적 긴장"),
    ("choices", "5. 상황에 따른 선택"),
    ("voice", "6. 말투와 개인어"),
    ("boundaries", "7. 앎의 경계와 넘지 않는 선"),
)


@dataclass(frozen=True, slots=True)
class PersonaSpecV6:
    """일곱 항목 저작 구조의 persona.

    v5와 달리 항목 id와 행동 loop가 없다. 관계 설정은 v6 persona에 loop를 켤 수 없고
    (``enabledLoopRefs``가 비어 있어야 한다), 대사 wire에는 frame의 ``personaSectionsV6``
    템플릿으로 렌더된다. ``voice``는 v5의 ``expression.voice``처럼 현재 턴 지시에 한 번 더
    실린다.
    """

    schema_version: str
    persona_id: str
    revision: str
    display_name: str
    identity: PersonaIdentity
    facts: tuple[str, ...]
    life_and_tastes: tuple[str, ...]
    disposition: tuple[str, ...]
    wants_and_fears: tuple[str, ...]
    reading_and_tension: tuple[str, ...]
    choices: tuple[str, ...]
    voice: tuple[str, ...]
    boundaries: tuple[str, ...]
    quality_scenario_ids: tuple[str, ...]
    source_digest: str

    def __post_init__(self) -> None:
        if self.schema_version != PERSONA_SCHEMA_VERSION_V6:
            raise ValueError(f"unsupported persona schema: {self.schema_version}")
        for value, label in (
            (self.persona_id, "persona id"),
            (self.revision, "persona revision"),
            (self.display_name, "persona display name"),
            (self.source_digest, "persona source digest"),
        ):
            _require_text(value, label)
        for key, _ in PERSONA_V6_SECTIONS:
            items = self.section(key)
            if not items:
                raise ValueError(f"persona {key} must not be empty")
            _require_text_items(items, f"persona {key}")
        _require_unique_non_empty_refs(self.quality_scenario_ids, "quality scenario ids")

    def section(self, key: str) -> tuple[str, ...]:
        """저작 칸 이름(JSON 키)으로 항목을 꺼낸다."""
        attribute = {
            "facts": self.facts,
            "lifeAndTastes": self.life_and_tastes,
            "disposition": self.disposition,
            "wantsAndFears": self.wants_and_fears,
            "readingAndTension": self.reading_and_tension,
            "choices": self.choices,
            "voice": self.voice,
            "boundaries": self.boundaries,
        }
        try:
            return attribute[key]
        except KeyError as exc:
            raise ValueError(f"unknown persona v6 section: {key}") from exc


#: r5 컴파일 경로(split writer·assessor·opening·final)가 받는 persona. 세대가 다르지만
#: 공통으로 쓰는 것은 식별자·identity·말투·loop 목록뿐이고, 나머지는 렌더러가 나눈다.
R5Persona = PersonaSpecV5 | PersonaSpecV6
R5_PERSONA_TYPES = (PersonaSpecV5, PersonaSpecV6)


def persona_voice(persona: R5Persona) -> tuple[str, ...]:
    """현재 턴 지시·추천 답변이 다시 싣는 말투 목록."""
    if isinstance(persona, PersonaSpecV6):
        return persona.voice
    return persona.expression.voice


def persona_loops(persona: R5Persona) -> tuple[BehaviorLoop, ...]:
    """관계 설정이 켤 수 있는 행동 loop. v6에는 없다."""
    if isinstance(persona, PersonaSpecV6):
        return ()
    return persona.relationship_behavior.loops
