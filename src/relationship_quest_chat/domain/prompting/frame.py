"""Immutable DB-backed prompt frame — the shared prose blocks of the r5 split wire.

문장은 여기(콘텐츠), 라벨·메시지 순서·파생표(REASON_AXIS_MATRIX 행)·JSON 스키마는 코드다
(docs/superpowers/specs/2026-08-19-prompt-code-separation-design.md §3.3).
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from relationship_quest_chat.domain.content.locale_field import without_locale
from relationship_quest_chat.domain.prompting.modular_models import PERSONA_V6_SECTIONS
from relationship_quest_chat.domain.prompting.spoken_dialogue import (
    SpeechEditPolicy,
    parse_speech_edit_policy,
)

PROMPT_FRAME_SCHEMA_VERSION = "prompt-frame-v1"
PROMPT_FRAME_SCHEMA_VERSION_V2 = "prompt-frame-v2"
PROMPT_FRAME_SCHEMA_VERSION_V3 = "prompt-frame-v3"
PROMPT_FRAME_SCHEMA_VERSIONS = frozenset(
    {PROMPT_FRAME_SCHEMA_VERSION, PROMPT_FRAME_SCHEMA_VERSION_V2, PROMPT_FRAME_SCHEMA_VERSION_V3}
)

TERMINAL_ACTIONS = ("USER_PROPOSE_ACTIVITY", "USER_CONFIRM_MUTUAL_INTEREST", "USER_CONFESS")

_ROOT_FIELDS = frozenset(
    {
        "schemaVersion",
        "promptFrameRevision",
        "writer",
        "context",
        "assessment",
        "finalDialogue",
        "repair",
        "userFinalMessage",
    }
)
_REPLY_SUGGESTION_FIELDS = frozenset({"instruction", "inputPolicyVersion"})
_WRITER_FIELDS = frozenset(
    {
        "authorFrame",
        "acceptance",
        "spokenRegisterNorm",
        "partnerNameBlock",
        "loopApplicationRules",
        "dialogueOutputContract",
        "normalTurnBlock",
    }
)
_WRITER_FIELDS_V2 = _WRITER_FIELDS | {"openingTurnBlock"}
_WRITER_OPTIONAL_V2 = frozenset(
    {"currentHistoryStatusBlocks", "currentResponsePriority", "speechEdit", "moodTurnBlock"}
)
_CURRENT_HISTORY_STATUS_KEYS = frozenset({"EMPTY", "PRESENT"})
_ACCEPTANCE_FIELDS = frozenset({"author", "service", "output"})
_CONTEXT_FIELDS = frozenset({"pastToCurrentRules"})
_CONTEXT_OPTIONAL = frozenset({"archivedDialogueReference", "characterContext"})
_CHARACTER_CONTEXT_FIELDS = frozenset(
    {
        "personaHeader",
        "personaSections",
        "relationshipProfile",
        "chapterStartRelationship",
        "enabledBehaviorLoops",
        "behaviorLoop",
        "behaviorLoopAdjustments",
        "currentScene",
        "meetingContext",
        "sceneBoundaries",
        "activityCandidates",
        "activityCandidate",
    }
)
_CHARACTER_CONTEXT_OPTIONAL = frozenset({"speechLevelBlocks", "personaSectionsV6"})
# 청자 대우법 블록은 profile의 speechLevel 값별로 정확히 하나씩 존재해야 한다.
SPEECH_LEVEL_BLOCK_KEYS = ("POLITE", "FLEXIBLE", "CASUAL")
LEGACY_SPEECH_LEVEL_BLOCK_KEYS = ("POLITE_KOREAN", "FLEXIBLE", "CASUAL_KOREAN")
# persona 섹션의 순서는 코드(modular_frames.render_fixed_persona_v5)가 정하고, 각 섹션의
# 라벨·문구는 frame이 준다. 키 집합은 정확히 일치해야 한다(섹션 누락·추가는 코드 변경).
PERSONA_SECTION_KEYS = (
    "canonFacts",
    "canonTimeline",
    "canonCompetencies",
    "canonLimitations",
    "corePsycheNeeds",
    "corePsycheFears",
    "corePsycheSelfStories",
    "corePsycheValues",
    "corePsycheBlindSpots",
    "corePsycheNonNegotiables",
    "baseExpressionVoice",
    "baseExpressionPatterns",
    "lifeRoutines",
    "lifeResponsibilities",
    "lifeSocialTies",
    "lifeInterests",
    "lifeConversationMaterial",
)
# v6 persona(일곱 항목 저작 구조)의 섹션 라벨. 이 키가 없는 frame은 v6 persona를 렌더하지
# 못하고 컴파일이 실패한다 — v5 섹션 라벨로 조용히 대신 싣지 않는다.
PERSONA_V6_SECTION_KEYS = tuple(key for key, _ in PERSONA_V6_SECTIONS)
_ASSESSMENT_FIELDS = frozenset({"archiveBoundary", "reasonAxisMatrixIntro", "currentTurnTail"})
_ASSESSMENT_OPTIONAL = frozenset(
    {"reasonSemantics", "contextMode", "sceneContextIntro", "reasonCodeListIntro"}
)
# What the assessor sees before the contract. `character` is the r5 default: the same
# persona → prior transcripts → relationship-context block the writer gets. `scene` drops
# the persona canon, behavior loops, and prior-chapter references and keeps only what a
# behavior classifier needs — who is speaking, where, at which stage, under which scene
# rules (2026-09-14 affinity-score design §10: the assessor observes user behavior;
# character preference lives in the weight table, not in the prompt).
ASSESSMENT_CONTEXT_MODES = frozenset({"character", "scene"})
DEFAULT_ASSESSMENT_CONTEXT_MODE = "character"
DEFAULT_SCENE_CONTEXT_INTRO = (
    "[ASSESSMENT_CONTEXT]\n"
    "아래는 현재 대화의 장면 사실이다. 캐릭터의 성격·취향은 주어지지 않는다. "
    "사용자 발화가 어떤 행동인지는 이 장면과 대화 기록만으로 분류한다.\n"
)
_FINAL_FIELDS = frozenset(
    {"loopPriority", "outputContract", "responseFocusTemplate", "writeFinalTurn"}
)
_REPAIR_FIELDS = frozenset({"oneShotOutputRepair"})
_USER_FINAL_FIELDS = frozenset(
    {"system", "userTemplate", "repair", "actionInstructions", "defaultActivityDisplayName"}
)

_PERSONA_HEADER_PLACEHOLDERS = frozenset(
    {"display_name", "revision", "persona_id", "age", "occupation", "home_base"}
)
_RELATIONSHIP_PROFILE_PLACEHOLDERS = frozenset(
    {
        "revision",
        "profile_id",
        "applies_to_stage",
        "speech_level",
        "entry_posture",
        "disclosure_ceiling",
        "affection_expression_ceiling",
        "initiative_policy",
        "expression_delta",
        "speech_level_block",
        # 관계 설정 v3의 "이 자리에 있는 이유". 매 턴 블록 대신 앞쪽 고정 프롬프트에 둘 때 쓴다.
        "presence_reason",
    }
)
_BEHAVIOR_LOOP_PLACEHOLDERS = frozenset(
    {
        "id",
        "trigger",
        "activated_need_refs",
        "activated_fear_refs",
        "appraisal",
        "approach_impulse",
        "defense_impulse",
        "default_choice",
        "expression_refs",
        "short_term_gain",
        "long_term_cost",
        "flip_conditions",
        "repair",
        "forbidden_shortcut",
    }
)

# 필드 경로 → (필수 플레이스홀더, 허용 플레이스홀더). 표에 없는 필드는 중괄호 금지.
PLACEHOLDERS: dict[str, tuple[frozenset[str], frozenset[str]]] = {
    "writer.authorFrame": (frozenset({"character_name"}), frozenset({"character_name"})),
    "writer.normalTurnBlock": (frozenset({"character_name"}), frozenset({"character_name"})),
    "writer.currentResponsePriority": (
        frozenset(),
        frozenset({"character_name", "character_voice"}),
    ),
    "writer.moodTurnBlock": (
        # v36~v38은 원하는 것·이유·말하는 방식(scene_frame)과 떠올리기 지시를 함께 실었다.
        # v39부터 지금 마음만 싣는다(대사가 무거워져 블라인드에서 졌다). 지금 마음만 필수다.
        frozenset({"current_mood"}),
        frozenset({"character_name", "scene_frame", "current_mood"}),
    ),
    "writer.openingTurnBlock": (frozenset({"character_name"}), frozenset({"character_name"})),
    "writer.partnerNameBlock": (
        frozenset({"user_display_name"}),
        frozenset({"user_display_name"}),
    ),
    "writer.dialogueOutputContract": (
        frozenset({"schema_version"}),
        frozenset({"schema_version"}),
    ),
    "finalDialogue.outputContract": (
        frozenset({"schema_version", "required_act", "character_name"}),
        frozenset({"schema_version", "required_act", "character_name"}),
    ),
    "finalDialogue.responseFocusTemplate": (
        frozenset({"response_focus"}),
        frozenset({"response_focus"}),
    ),
    "repair.oneShotOutputRepair": (
        frozenset({"codes", "violation_details"}),
        frozenset({"codes", "violation_details"}),
    ),
    "userFinalMessage.userTemplate": (
        frozenset({"character_display_name", "action_instruction", "transcript_json"}),
        frozenset({"character_display_name", "action_instruction", "transcript_json"}),
    ),
    "userFinalMessage.actionInstructions.USER_PROPOSE_ACTIVITY": (
        frozenset({"character_display_name"}),
        frozenset({"character_display_name", "activity_display_name"}),
    ),
    "userFinalMessage.actionInstructions.USER_CONFIRM_MUTUAL_INTEREST": (
        frozenset({"character_display_name"}),
        frozenset({"character_display_name"}),
    ),
    "userFinalMessage.actionInstructions.USER_CONFESS": (
        frozenset({"character_display_name"}),
        frozenset({"character_display_name"}),
    ),
    "context.archivedDialogueReference": (
        frozenset({"archive_json"}),
        frozenset({"archive_json"}),
    ),
    "context.characterContext.personaHeader": (
        frozenset({"display_name"}),
        _PERSONA_HEADER_PLACEHOLDERS,
    ),
    **{
        f"context.characterContext.personaSections.{key}": (
            frozenset({"items"}),
            frozenset({"items"}),
        )
        for key in PERSONA_SECTION_KEYS
    },
    **{
        f"context.characterContext.personaSectionsV6.{key}": (
            frozenset({"items"}),
            frozenset({"items"}),
        )
        for key in PERSONA_V6_SECTION_KEYS
    },
    **{
        f"context.characterContext.speechLevelBlocks.{key}": (
            frozenset({"character_name", "addressee_stance"}),
            frozenset({"character_name", "addressee_stance"}),
        )
        for key in (*SPEECH_LEVEL_BLOCK_KEYS, *LEGACY_SPEECH_LEVEL_BLOCK_KEYS)
    },
    "context.characterContext.relationshipProfile": (
        frozenset({"profile_id"}),
        _RELATIONSHIP_PROFILE_PLACEHOLDERS,
    ),
    "context.characterContext.chapterStartRelationship": (
        frozenset({"relationship_stage"}),
        frozenset({"relationship_stage"}),
    ),
    "context.characterContext.enabledBehaviorLoops": (
        frozenset({"loops"}),
        frozenset({"loops"}),
    ),
    "context.characterContext.behaviorLoop": (
        frozenset({"id"}),
        _BEHAVIOR_LOOP_PLACEHOLDERS,
    ),
    "context.characterContext.behaviorLoopAdjustments": (
        frozenset({"adjustments"}),
        frozenset({"adjustments"}),
    ),
    "context.characterContext.currentScene": (
        frozenset({"chapter_id", "scene_key"}),
        frozenset({"chapter_id", "scene_key"}),
    ),
    "context.characterContext.meetingContext": (
        frozenset({"meeting_context", "meeting_fact"}),
        frozenset({"meeting_context", "meeting_fact"}),
    ),
    "context.characterContext.sceneBoundaries": (
        frozenset({"rules"}),
        frozenset({"rules"}),
    ),
    "context.characterContext.activityCandidates": (
        frozenset({"candidates"}),
        frozenset({"candidates"}),
    ),
    "context.characterContext.activityCandidate": (
        frozenset({"title", "canon"}),
        frozenset({"title", "canon"}),
    ),
}

_PLACEHOLDER = re.compile(r"\{([a-z_]+)\}")


class PromptFrameError(ValueError):
    """An authored prompt frame violates its schema."""


@dataclass(frozen=True, slots=True)
class WriterFrame:
    author_frame: str
    author_acceptance: str
    service_acceptance: str
    output_acceptance: str
    spoken_register_norm: str
    partner_name_block: str
    #: None이면 이 frame의 actor(대화·오프닝·최종 대사) wire는 반응 고리를 쓰지 않는다.
    #: 고리 블록과 적용 규칙을 함께 뺀다. 관계 프로파일 자체(말높임·공개 상한)는 남는다.
    loop_application_rules: str | None
    dialogue_output_contract: str
    normal_turn_block: str
    opening_turn_block: str | None
    current_history_status_blocks: Mapping[str, str] | None = None
    current_response_priority: str | None = None
    speech_edit_policy: SpeechEditPolicy | None = None
    #: 있으면 일반 대사 요청의 마지막 사용자 말 바로 앞에 SYSTEM 블록 하나를 넣는다. 관계
    #: 설정 v3의 원하는 것·이유·말하는 방식(scene_frame)과 지금 마음(current_mood)을 싣는다.
    mood_turn_block: str | None = None

    def current_history_status_block(self, *, has_history: bool) -> str | None:
        if self.current_history_status_blocks is None:
            return None
        return self.current_history_status_blocks["PRESENT" if has_history else "EMPTY"]


@dataclass(frozen=True, slots=True)
class CharacterContextFrame:
    """Templates for the persona / relationship-context SYSTEM messages.

    Section order, bullet formatting, and which persona fields exist stay in code
    (modular_frames); the labels and surrounding prose live here so a frame revision
    can reword them without a Python change.
    """

    persona_header: str
    persona_sections: tuple[tuple[str, str], ...]
    relationship_profile: str
    chapter_start_relationship: str
    enabled_behavior_loops: str
    behavior_loop: str
    behavior_loop_adjustments: str
    current_scene: str
    meeting_context: str
    scene_boundaries: str
    activity_candidates: str
    activity_candidate: str
    speech_level_blocks: Mapping[str, str] | None = None
    persona_sections_v6: tuple[tuple[str, str], ...] | None = None

    def persona_section(self, key: str) -> str:
        try:
            return dict(self.persona_sections)[key]
        except KeyError as exc:
            raise PromptFrameError(f"no persona section template: {key}") from exc

    def persona_section_v6(self, key: str) -> str:
        if self.persona_sections_v6 is None:
            raise PromptFrameError("frame has no personaSectionsV6; it cannot render a v6 persona")
        try:
            return dict(self.persona_sections_v6)[key]
        except KeyError as exc:
            raise PromptFrameError(f"no persona v6 section template: {key}") from exc

    def speech_level_block(self, value: str) -> str:
        if self.speech_level_blocks is None:
            raise PromptFrameError("frame has no speechLevelBlocks")
        canonical = value.removesuffix("_KOREAN")
        candidates = (value, canonical, canonical + "_KOREAN")
        try:
            key = next(key for key in candidates if key in self.speech_level_blocks)
            return self.speech_level_blocks[key]
        except StopIteration as exc:
            raise PromptFrameError(f"no speech level block for: {value}") from exc


# 2026-09-02 이전에 modular_frames.py에 하드코딩돼 있던 문구. context.characterContext가
# 없는 frame(v1~v9)은 이 기본값으로 렌더되어 이전 출력과 byte-동일하다.
DEFAULT_CHARACTER_CONTEXT_FRAME = CharacterContextFrame(
    persona_header=(
        "[FIXED_PERSONA_R5: {display_name} / {revision}]\n"
        "persona_id={persona_id}\n"
        "age={age}\n"
        "occupation={occupation}\n"
        "home_base={home_base}"
    ),
    persona_sections=(
        ("canonFacts", "[CANON_FACTS]\n{items}"),
        ("canonTimeline", "[CANON_TIMELINE]\n{items}"),
        ("canonCompetencies", "[CANON_COMPETENCIES]\n{items}"),
        ("canonLimitations", "[CANON_LIMITATIONS]\n{items}"),
        ("corePsycheNeeds", "[CORE_PSYCHE_NEEDS]\n{items}"),
        ("corePsycheFears", "[CORE_PSYCHE_FEARS]\n{items}"),
        ("corePsycheSelfStories", "[CORE_PSYCHE_SELF_STORIES]\n{items}"),
        ("corePsycheValues", "[CORE_PSYCHE_VALUES]\n{items}"),
        ("corePsycheBlindSpots", "[CORE_PSYCHE_BLIND_SPOTS]\n{items}"),
        ("corePsycheNonNegotiables", "[CORE_PSYCHE_NON_NEGOTIABLES]\n{items}"),
        ("baseExpressionVoice", "[BASE_EXPRESSION_VOICE]\n{items}"),
        ("baseExpressionPatterns", "[BASE_EXPRESSION_PATTERNS]\n{items}"),
        ("lifeRoutines", "[LIFE_ROUTINES]\n{items}"),
        ("lifeResponsibilities", "[LIFE_RESPONSIBILITIES]\n{items}"),
        ("lifeSocialTies", "[LIFE_SOCIAL_TIES]\n{items}"),
        ("lifeInterests", "[LIFE_INTERESTS]\n{items}"),
        ("lifeConversationMaterial", "[LIFE_CONVERSATION_MATERIAL]\n{items}"),
    ),
    relationship_profile=(
        "[CURRENT_CHAPTER_RELATIONSHIP_PROFILE: {revision}]\n"
        "profile_id={profile_id}\n"
        "applies_to_stage={applies_to_stage}\n"
        "speech_level={speech_level}\n"
        "[ENTRY_POSTURE]\n"
        "{entry_posture}\n"
        "disclosure_ceiling={disclosure_ceiling}\n"
        "affection_expression_ceiling={affection_expression_ceiling}\n"
        "initiative_policy={initiative_policy}\n"
        "[EXPRESSION_DELTA]\n"
        "{expression_delta}"
    ),
    chapter_start_relationship=(
        "[CHAPTER_START_RELATIONSHIP]\nrelationship_stage={relationship_stage}"
    ),
    enabled_behavior_loops="[ENABLED_BEHAVIOR_LOOPS]\n{loops}",
    behavior_loop=(
        "[BEHAVIOR_LOOP: {id}]\n"
        "trigger={trigger}\n"
        "activated_need_refs={activated_need_refs}\n"
        "activated_fear_refs={activated_fear_refs}\n"
        "appraisal={appraisal}\n"
        "approach_impulse={approach_impulse}\n"
        "defense_impulse={defense_impulse}\n"
        "default_choice={default_choice}\n"
        "expression_refs={expression_refs}\n"
        "short_term_gain={short_term_gain}\n"
        "long_term_cost={long_term_cost}\n"
        "flip_conditions={flip_conditions}\n"
        "repair={repair}\n"
        "forbidden_shortcut={forbidden_shortcut}"
    ),
    behavior_loop_adjustments="profile_adjustments:\n{adjustments}",
    current_scene="[CURRENT_SCENE]\nchapter_id={chapter_id}\nscene_key={scene_key}",
    meeting_context="meeting_context={meeting_context}\n- {meeting_fact}",
    scene_boundaries="[SCENE_BOUNDARIES]\n{rules}",
    activity_candidates="[ACTIVITY_CANDIDATES]\n{candidates}",
    activity_candidate="- {title}: {canon}",
)


@dataclass(frozen=True, slots=True)
class ContextFrame:
    past_to_current_rules: str
    character_context: CharacterContextFrame = DEFAULT_CHARACTER_CONTEXT_FRAME
    archived_dialogue_reference: str | None = None


@dataclass(frozen=True, slots=True)
class AssessmentFrame:
    archive_boundary: str
    reason_axis_matrix_intro: str
    current_turn_tail: str
    reason_semantics: str
    context_mode: str = DEFAULT_ASSESSMENT_CONTEXT_MODE
    scene_context_intro: str = DEFAULT_SCENE_CONTEXT_INTRO
    #: 축 없는 세대가 축 표 대신 쓰는 코드 목록 문구. 그 세대를 저작한 프레임에만 있다 —
    #: 없는 채로 축 없는 어휘를 컴파일하면 `split_assessment`가 거부한다.
    reason_code_list_intro: str = ""

    def __post_init__(self) -> None:
        if self.context_mode not in ASSESSMENT_CONTEXT_MODES:
            raise PromptFrameError(
                f"assessment.contextMode must be one of {sorted(ASSESSMENT_CONTEXT_MODES)}; "
                f"got {self.context_mode!r}"
            )


@dataclass(frozen=True, slots=True)
class FinalFrame:
    loop_priority: str
    output_contract: str
    response_focus_template: str
    write_final_turn: str


@dataclass(frozen=True, slots=True)
class RepairFrame:
    one_shot_output_repair: str


@dataclass(frozen=True, slots=True)
class UserFinalMessageFrame:
    system: str
    user_template: str
    repair: str
    action_instructions: tuple[tuple[str, str], ...]
    default_activity_display_name: str

    def action_instruction_for(self, action: str) -> str:
        try:
            return dict(self.action_instructions)[action]
        except KeyError as exc:
            raise PromptFrameError(f"no action instruction for terminal action: {action}") from exc


@dataclass(frozen=True, slots=True)
class ReplySuggestionFrame:
    """추천 답변 role이 쓰는 공통 지시문과 입력 정책 pin(prompt-frame-v3 이상)."""

    instruction: str
    input_policy_version: str


@dataclass(frozen=True, slots=True)
class PromptFrame:
    schema_version: str
    revision: str
    source_digest: str
    writer: WriterFrame
    context: ContextFrame
    assessment: AssessmentFrame
    final_dialogue: FinalFrame
    repair: RepairFrame
    user_final_message: UserFinalMessageFrame
    #: prompt-frame-v3의 선택 블록. 없는 old payload에서는 None이고 필드 자체가
    #: 만들어지지 않는다 — 구 wire/hash와 dataclass construction을 깨지 않는다.
    reply_suggestions: ReplySuggestionFrame | None = None


def _parse_speech_edit(writer: dict[str, Any]) -> SpeechEditPolicy | None:
    if "speechEdit" not in writer:
        return None
    try:
        return parse_speech_edit_policy(writer["speechEdit"])
    except ValueError as exc:
        raise PromptFrameError(f"writer.speechEdit: {exc}") from exc


def parse_prompt_frame(key: str, payload: dict[str, Any], digest: str) -> PromptFrame:
    payload = without_locale(payload)
    schema_version = _text(payload["schemaVersion"], "schemaVersion")
    if schema_version not in PROMPT_FRAME_SCHEMA_VERSIONS:
        raise PromptFrameError(f"unsupported prompt frame schema: {schema_version}")
    if schema_version == PROMPT_FRAME_SCHEMA_VERSION_V3:
        _exact_with_optional(payload, _ROOT_FIELDS, {"replySuggestions"}, "prompt_frame")
    else:
        _exact(payload, _ROOT_FIELDS, "prompt_frame")
    revision = _text(payload["promptFrameRevision"], "promptFrameRevision")
    if revision != key:
        raise PromptFrameError("file name and promptFrameRevision differ")
    writer = _object(payload["writer"], "writer")
    v2_or_later = schema_version in (
        PROMPT_FRAME_SCHEMA_VERSION_V2,
        PROMPT_FRAME_SCHEMA_VERSION_V3,
    )
    writer_fields = _WRITER_FIELDS_V2 if v2_or_later else _WRITER_FIELDS
    if v2_or_later:
        _exact_with_optional(writer, writer_fields, _WRITER_OPTIONAL_V2, "writer")
    else:
        _exact(writer, writer_fields, "writer")
    acceptance = _object(writer["acceptance"], "writer.acceptance")
    _exact(acceptance, _ACCEPTANCE_FIELDS, "writer.acceptance")
    current_history_status_blocks: dict[str, Any] | None = None
    if "currentHistoryStatusBlocks" in writer:
        current_history_status_blocks = _object(
            writer["currentHistoryStatusBlocks"],
            "writer.currentHistoryStatusBlocks",
        )
        _exact(
            current_history_status_blocks,
            _CURRENT_HISTORY_STATUS_KEYS,
            "writer.currentHistoryStatusBlocks",
        )
    context = _object(payload["context"], "context")
    _exact_with_optional(context, _CONTEXT_FIELDS, _CONTEXT_OPTIONAL, "context")
    assessment = _object(payload["assessment"], "assessment")
    _exact_with_optional(assessment, _ASSESSMENT_FIELDS, _ASSESSMENT_OPTIONAL, "assessment")
    final = _object(payload["finalDialogue"], "finalDialogue")
    _exact(final, _FINAL_FIELDS, "finalDialogue")
    repair = _object(payload["repair"], "repair")
    _exact(repair, _REPAIR_FIELDS, "repair")
    user_final = _object(payload["userFinalMessage"], "userFinalMessage")
    _exact(user_final, _USER_FINAL_FIELDS, "userFinalMessage")
    actions = _object(user_final["actionInstructions"], "userFinalMessage.actionInstructions")
    if set(actions) != set(TERMINAL_ACTIONS):
        raise PromptFrameError(
            "userFinalMessage.actionInstructions must cover exactly "
            f"{sorted(TERMINAL_ACTIONS)}; got {sorted(actions)}"
        )

    def field(container: dict[str, Any], name: str, path: str) -> str:
        return _validated_text(container[name], path)

    reason_axis_matrix_intro = field(
        assessment, "reasonAxisMatrixIntro", "assessment.reasonAxisMatrixIntro"
    )
    if not reason_axis_matrix_intro.endswith("\n"):
        # `reason_axis_matrix` in split.py concatenates `intro + "\n".join(rows)` with no
        # separator of its own — a missing trailing newline glues the intro onto the first row.
        raise PromptFrameError('assessment.reasonAxisMatrixIntro must end with "\\n"')

    reason_code_list_intro = (
        field(assessment, "reasonCodeListIntro", "assessment.reasonCodeListIntro")
        if "reasonCodeListIntro" in assessment
        else ""
    )
    if reason_code_list_intro and not reason_code_list_intro.endswith("\n"):
        # 같은 이유다 — `reason_code_list`도 intro 뒤에 바로 첫 줄을 붙인다.
        raise PromptFrameError('assessment.reasonCodeListIntro must end with "\\n"')

    reply_suggestions: ReplySuggestionFrame | None = None
    if schema_version == PROMPT_FRAME_SCHEMA_VERSION_V3 and "replySuggestions" in payload:
        reply_block = _object(payload["replySuggestions"], "replySuggestions")
        _exact(reply_block, _REPLY_SUGGESTION_FIELDS, "replySuggestions")
        reply_suggestions = ReplySuggestionFrame(
            instruction=_validated_text(reply_block["instruction"], "replySuggestions.instruction"),
            input_policy_version=_validated_text(
                reply_block["inputPolicyVersion"], "replySuggestions.inputPolicyVersion"
            ),
        )

    return PromptFrame(
        schema_version=schema_version,
        revision=revision,
        source_digest=_text(digest, "digest"),
        writer=WriterFrame(
            author_frame=field(writer, "authorFrame", "writer.authorFrame"),
            author_acceptance=field(acceptance, "author", "writer.acceptance.author"),
            service_acceptance=field(acceptance, "service", "writer.acceptance.service"),
            output_acceptance=field(acceptance, "output", "writer.acceptance.output"),
            spoken_register_norm=field(writer, "spokenRegisterNorm", "writer.spokenRegisterNorm"),
            partner_name_block=field(writer, "partnerNameBlock", "writer.partnerNameBlock"),
            loop_application_rules=(
                None
                if writer["loopApplicationRules"] is None
                else field(writer, "loopApplicationRules", "writer.loopApplicationRules")
            ),
            dialogue_output_contract=field(
                writer, "dialogueOutputContract", "writer.dialogueOutputContract"
            ),
            normal_turn_block=field(writer, "normalTurnBlock", "writer.normalTurnBlock"),
            opening_turn_block=(
                field(writer, "openingTurnBlock", "writer.openingTurnBlock")
                if v2_or_later
                else None
            ),
            current_history_status_blocks=(
                {
                    status: field(
                        current_history_status_blocks,
                        status,
                        f"writer.currentHistoryStatusBlocks.{status}",
                    )
                    for status in sorted(_CURRENT_HISTORY_STATUS_KEYS)
                }
                if current_history_status_blocks is not None
                else None
            ),
            current_response_priority=(
                field(writer, "currentResponsePriority", "writer.currentResponsePriority")
                if "currentResponsePriority" in writer
                else None
            ),
            speech_edit_policy=_parse_speech_edit(writer),
            mood_turn_block=(
                field(writer, "moodTurnBlock", "writer.moodTurnBlock")
                if "moodTurnBlock" in writer
                else None
            ),
        ),
        context=ContextFrame(
            past_to_current_rules=field(
                context, "pastToCurrentRules", "context.pastToCurrentRules"
            ),
            character_context=(
                _parse_character_context(context["characterContext"])
                if "characterContext" in context
                else DEFAULT_CHARACTER_CONTEXT_FRAME
            ),
            archived_dialogue_reference=(
                field(
                    context,
                    "archivedDialogueReference",
                    "context.archivedDialogueReference",
                )
                if "archivedDialogueReference" in context
                else None
            ),
        ),
        assessment=AssessmentFrame(
            archive_boundary=field(assessment, "archiveBoundary", "assessment.archiveBoundary"),
            reason_axis_matrix_intro=reason_axis_matrix_intro,
            current_turn_tail=field(assessment, "currentTurnTail", "assessment.currentTurnTail"),
            reason_semantics=field(assessment, "reasonSemantics", "assessment.reasonSemantics")
            if "reasonSemantics" in assessment
            else "",
            context_mode=(
                _text(assessment["contextMode"], "assessment.contextMode")
                if "contextMode" in assessment
                else DEFAULT_ASSESSMENT_CONTEXT_MODE
            ),
            scene_context_intro=(
                field(assessment, "sceneContextIntro", "assessment.sceneContextIntro")
                if "sceneContextIntro" in assessment
                else DEFAULT_SCENE_CONTEXT_INTRO
            ),
            reason_code_list_intro=reason_code_list_intro,
        ),
        final_dialogue=FinalFrame(
            loop_priority=field(final, "loopPriority", "finalDialogue.loopPriority"),
            output_contract=field(final, "outputContract", "finalDialogue.outputContract"),
            response_focus_template=field(
                final, "responseFocusTemplate", "finalDialogue.responseFocusTemplate"
            ),
            write_final_turn=field(final, "writeFinalTurn", "finalDialogue.writeFinalTurn"),
        ),
        repair=RepairFrame(
            one_shot_output_repair=field(
                repair, "oneShotOutputRepair", "repair.oneShotOutputRepair"
            )
        ),
        user_final_message=UserFinalMessageFrame(
            system=field(user_final, "system", "userFinalMessage.system"),
            user_template=field(user_final, "userTemplate", "userFinalMessage.userTemplate"),
            repair=field(user_final, "repair", "userFinalMessage.repair"),
            action_instructions=tuple(
                (
                    action,
                    _validated_text(
                        actions[action], f"userFinalMessage.actionInstructions.{action}"
                    ),
                )
                for action in TERMINAL_ACTIONS
            ),
            default_activity_display_name=field(
                user_final,
                "defaultActivityDisplayName",
                "userFinalMessage.defaultActivityDisplayName",
            ),
        ),
        reply_suggestions=reply_suggestions,
    )


def _parse_character_context(value: object) -> CharacterContextFrame:
    path = "context.characterContext"
    payload = _object(value, path)
    _exact_with_optional(payload, _CHARACTER_CONTEXT_FIELDS, _CHARACTER_CONTEXT_OPTIONAL, path)
    sections = _object(payload["personaSections"], f"{path}.personaSections")
    if set(sections) != set(PERSONA_SECTION_KEYS):
        raise PromptFrameError(
            f"{path}.personaSections must cover exactly {sorted(PERSONA_SECTION_KEYS)}; "
            f"got {sorted(sections)}"
        )

    def field(name: str) -> str:
        return _validated_text(payload[name], f"{path}.{name}")

    speech_level_blocks: dict[str, str] | None = None
    if "speechLevelBlocks" in payload:
        blocks_path = f"{path}.speechLevelBlocks"
        blocks = _object(payload["speechLevelBlocks"], blocks_path)
        if set(blocks) not in (set(SPEECH_LEVEL_BLOCK_KEYS), set(LEGACY_SPEECH_LEVEL_BLOCK_KEYS)):
            raise PromptFrameError(
                f"{blocks_path} must cover exactly {sorted(SPEECH_LEVEL_BLOCK_KEYS)}; "
                f"got {sorted(blocks)}"
            )
        speech_level_blocks = {
            key: _validated_text(blocks[key], f"{blocks_path}.{key}") for key in blocks
        }

    persona_sections_v6: tuple[tuple[str, str], ...] | None = None
    if "personaSectionsV6" in payload:
        v6_path = f"{path}.personaSectionsV6"
        v6_sections = _object(payload["personaSectionsV6"], v6_path)
        if set(v6_sections) != set(PERSONA_V6_SECTION_KEYS):
            raise PromptFrameError(
                f"{v6_path} must cover exactly {sorted(PERSONA_V6_SECTION_KEYS)}; "
                f"got {sorted(v6_sections)}"
            )
        persona_sections_v6 = tuple(
            (key, _validated_text(v6_sections[key], f"{v6_path}.{key}"))
            for key in PERSONA_V6_SECTION_KEYS
        )

    relationship_profile = field("relationshipProfile")
    profile_names = set(_PLACEHOLDER.findall(relationship_profile))
    if speech_level_blocks is not None:
        required_profile_token, forbidden_profile_token = "speech_level_block", "speech_level"
    else:
        required_profile_token, forbidden_profile_token = "speech_level", "speech_level_block"
    if required_profile_token not in profile_names or forbidden_profile_token in profile_names:
        raise PromptFrameError(
            f"{path}.relationshipProfile must use {{{required_profile_token}}} "
            f"(not {{{forbidden_profile_token}}}) when speechLevelBlocks is "
            f"{'present' if speech_level_blocks is not None else 'absent'}"
        )

    return CharacterContextFrame(
        persona_header=field("personaHeader"),
        persona_sections=tuple(
            (key, _validated_text(sections[key], f"{path}.personaSections.{key}"))
            for key in PERSONA_SECTION_KEYS
        ),
        relationship_profile=relationship_profile,
        chapter_start_relationship=field("chapterStartRelationship"),
        enabled_behavior_loops=field("enabledBehaviorLoops"),
        behavior_loop=field("behaviorLoop"),
        behavior_loop_adjustments=field("behaviorLoopAdjustments"),
        current_scene=field("currentScene"),
        meeting_context=field("meetingContext"),
        scene_boundaries=field("sceneBoundaries"),
        activity_candidates=field("activityCandidates"),
        activity_candidate=field("activityCandidate"),
        speech_level_blocks=speech_level_blocks,
        persona_sections_v6=persona_sections_v6,
    )


def render_field(template: str, **values: str) -> str:
    """Substitute exactly the declared `{name}` tokens; braces inside values stay literal."""

    def replace(match: re.Match[str]) -> str:
        name = match.group(1)
        if name not in values:
            raise PromptFrameError(f"unresolved placeholder: {name}")
        return values[name]

    return _PLACEHOLDER.sub(replace, template)


def prompt_scene_label(chapter_id: str, scene_key: str, value: str) -> str:
    """Hide a stale storage label only when this chapter uses the new door scene."""

    if (chapter_id, scene_key) != ("SEO_JIAN_STUDY_LIBRARY", "SEO_JIAN_NEIGHBOR_DOOR"):
        return value
    return value.replace("SEO_JIAN_STUDY_LIBRARY", scene_key).replace(
        "seo-jian-study-library", "seo-jian-neighbor-door"
    )


def _validated_text(value: object, path: str) -> str:
    text = _text(value, path)
    required, allowed = PLACEHOLDERS.get(path, (frozenset(), frozenset()))
    names = set(_PLACEHOLDER.findall(text))
    unknown = names - allowed
    if unknown:
        raise PromptFrameError(f"{path} has unknown placeholder(s): {sorted(unknown)}")
    missing = required - names
    if missing:
        raise PromptFrameError(f"{path} is missing required placeholder(s): {sorted(missing)}")
    stripped = _PLACEHOLDER.sub("", text)
    if "{" in stripped or "}" in stripped:
        raise PromptFrameError(f"{path} contains a stray brace")
    return text


def _object(value: object, path: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise PromptFrameError(f"{path} must be an object")
    return value


def _text(value: object, path: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise PromptFrameError(f"{path} must be non-empty text")
    return value


def _exact(payload: dict[str, Any], expected: frozenset[str], path: str) -> None:
    actual = frozenset(payload)
    if actual != expected:
        raise PromptFrameError(
            f"{path} fields differ; missing={sorted(expected - actual)}, "
            f"unknown={sorted(actual - expected)}"
        )


def _exact_with_optional(
    payload: dict[str, Any], required: frozenset[str], optional: frozenset[str], path: str
) -> None:
    actual = frozenset(payload)
    missing = required - actual
    unknown = actual - required - optional
    if missing or unknown:
        raise PromptFrameError(
            f"{path} fields differ; missing={sorted(missing)}, unknown={sorted(unknown)}"
        )


__all__ = [
    "ASSESSMENT_CONTEXT_MODES",
    "DEFAULT_ASSESSMENT_CONTEXT_MODE",
    "DEFAULT_CHARACTER_CONTEXT_FRAME",
    "DEFAULT_SCENE_CONTEXT_INTRO",
    "PERSONA_SECTION_KEYS",
    "PERSONA_V6_SECTION_KEYS",
    "PLACEHOLDERS",
    "PROMPT_FRAME_SCHEMA_VERSION",
    "PROMPT_FRAME_SCHEMA_VERSION_V2",
    "PROMPT_FRAME_SCHEMA_VERSION_V3",
    "PROMPT_FRAME_SCHEMA_VERSIONS",
    "TERMINAL_ACTIONS",
    "AssessmentFrame",
    "CharacterContextFrame",
    "ContextFrame",
    "FinalFrame",
    "PromptFrame",
    "PromptFrameError",
    "ReplySuggestionFrame",
    "RepairFrame",
    "SPEECH_LEVEL_BLOCK_KEYS",
    "UserFinalMessageFrame",
    "WriterFrame",
    "parse_prompt_frame",
    "prompt_scene_label",
    "render_field",
]
