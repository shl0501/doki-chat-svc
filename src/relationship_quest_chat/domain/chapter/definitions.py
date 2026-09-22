"""DB-backed authored chapter definition (`chapter-definition-v2`).

The parser owns data shape and safe enum conversion. Runtime algorithms remain in
code; `to_contract()` turns the immutable definition into the existing kernel contract.

v2 is the binary-outcome wire contract: it names the three failure reason fields
directly (`failureReasonCode`, `readinessFailureCode`, `noProposalFailureCode`)
and accepts no `hold*` predecessor. Exact-field validation means a v1 document
fails on its schema version and a stray `hold*` key fails on the field set,
rather than being silently translated.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from relationship_quest_chat.domain.chapter.contract import (
    ChapterContract,
    ChapterMode,  # re-export
    GateTable,
    PhaseGate,
    TerminalActionType,
)
from relationship_quest_chat.domain.chapter.limits import CHAPTER_TURN_LIMIT
from relationship_quest_chat.domain.chapter.reason_codes import (
    MAX_REASON_CODES,
    is_reason_code,
)
from relationship_quest_chat.domain.content.locale_field import without_locale
from relationship_quest_chat.domain.objective.models import ObjectiveAct, ObjectiveActivity
from relationship_quest_chat.domain.relationship.affinity import (
    AffinityCategory,
    AffinityGate,
    AffinityRules,
)
from relationship_quest_chat.domain.relationship.errors import RelationshipRuleViolation
from relationship_quest_chat.domain.relationship.models import RelationshipState, Stage
from relationship_quest_chat.domain.topic.models import TopicActivity, TopicEventKind

CHAPTER_DEFINITION_SCHEMA_VERSION = "chapter-definition-v2"

_ROOT_FIELDS = frozenset(
    {
        "schemaVersion",
        "chapterRevision",
        "chapterId",
        "display",
        "scene",
        "runtime",
        "splitPromptBundleRevision",
    }
)
#: 저작된 첫 마디(turn 0). 없으면 오프닝은 프롬프트 블록으로 생성한다.
_ROOT_OPTIONAL = frozenset({"opening"})
# 정본 모양은 `{"text"}` 다. 소리는 콘텐츠가 참조하지 않는다 — 첫 마디도 다른 턴처럼
# voice-svc 발화 발행으로 나가고, voice-svc 가 (voice_id, 문장) 으로 발행본을 찾는다
# (2026-09-17). 옛 리비전(`openingAssetId`, 그 전의 `audioRef`)은 run 이 pin 한 스냅샷과
# 과거 정의 파일 때문에 계속 읽되 **값은 버린다**.
# 새 저작은 `bump --opening` 이 정본 모양만 받는다.
_OPENING_FIELDS = frozenset({"text"})
_OPENING_FIELDS_LEGACY = frozenset({"openingAssetId", "audioRef"})
_DISPLAY_FIELDS = frozenset({"title", "goalSummary", "inputHint", "kernelReady"})
_SCENE_FIELDS = frozenset(
    {"sceneKey", "chapterAssetRevision", "activityRevision", "meetingContexts"}
)
#: FREE_CHAT only. CHAPTER definitions must not declare it.
_SCENE_OPTIONAL = frozenset({"backgrounds"})
_RUNTIME_FIELDS = frozenset(
    {
        "entryStage",
        "targetStage",
        "initialState",
        "dialoguePolicyId",
        "terminalAction",
        "gate",
        "completionEvents",
        "settlementRuleSetVersion",
        "metricCatalogVersion",
    }
)
#: Optional across both modes. Absent means `ChapterMode.CHAPTER`.
_RUNTIME_OPTIONAL = frozenset({"mode"})
#: 아카이브 정의만 싣는 옛 네 축. 상태에서 사라져 파서가 값을 읽지 않지만, 그 정의들을
#: 바이트 동일하게 두어야 하므로 키가 있어도 거부하지 않는다. 새 정의는 이 객체를 비운다.
#: 부분 집합은 받지 않는다 — 넷 다 있거나 하나도 없거나다.
_STATE_LEGACY_AXES = frozenset({"familiarity", "trust", "comfort", "attraction"})
_TERMINAL_FIELDS = frozenset({"type", "routerStrategy", "routerVersion", "activityRevision"})
_GATE_FIELDS = frozenset(
    {
        "terminalBlockers",
        "failBlockerCode",
        "phaseGate",
        "prerequisiteKind",
        "prerequisiteActivityRevision",
        "failPrerequisiteCode",
        "minPositiveMeaningful",
        "minDistinctReasons",
        "requiredReasonCode",
        "readinessFailureCode",
        "noProposalFailureCode",
        "passCodes",
        "passAct",
    }
)
#: 선택 필드. 없으면 readiness는 minPositiveMeaningful/minDistinctReasons로 판정한다(SDD 09 §5).
_GATE_OPTIONAL = frozenset({"affinity"})
_AFFINITY_FIELDS = frozenset({"target", "categoryWeights", "rulesVersion"})
_AFFINITY_CATEGORY_FIELDS = frozenset(category.value for category in AffinityCategory)
_PHASE_GATE_FIELDS = frozenset({"maxProposalTurn", "failureReasonCode"})
_ROUTER_STRATEGIES = frozenset(
    {"ACTIVITY_INVITATION", "MUTUAL_INTEREST_CONFIRMATION", "CONFESSION"}
)


class ChapterDefinitionError(ValueError):
    """An authored chapter definition violates its schema."""


@dataclass(frozen=True, slots=True)
class ChapterDisplay:
    title: str
    goal_summary: str
    input_hint: str
    kernel_ready: bool


@dataclass(frozen=True, slots=True)
class ChapterScene:
    scene_key: str
    chapter_asset_revision: str
    activity_revision: str | None
    meeting_contexts: tuple[tuple[str, str], ...]
    #: FREE_CHAT only. Background key → chapter asset revision. `()` in CHAPTER mode.
    backgrounds: tuple[tuple[str, str], ...] = ()

    def meeting_context_fact(self, context: str) -> str:
        try:
            return dict(self.meeting_contexts)[context]
        except KeyError as exc:
            raise ChapterDefinitionError(f"unsupported meeting context: {context}") from exc

    def background_asset_revision(self, key: str) -> str:
        try:
            return dict(self.backgrounds)[key]
        except KeyError as exc:
            raise ChapterDefinitionError(f"unsupported background: {key}") from exc


@dataclass(frozen=True, slots=True)
class AuthoredOpening:
    """캐릭터가 세션을 여는 저작된 첫 마디(문장).

    소리는 여기 없다. 첫 마디는 다른 턴과 똑같이 voice-svc 발화 발행으로 나가고, voice-svc 가 run 의
    `voice_id` 와 이 문장으로 발행된 오프닝 자산을 찾아 합성 대신 흘린다 — 그래서 문장이 곧 소리의
    키다. 발행본의 문장과 글자가 같아야 저장본이 쓰인다(다르면 합성된다).
    """

    text: str


@dataclass(frozen=True, slots=True)
class TerminalDefinition:
    action_type: TerminalActionType
    router_strategy: str
    router_version: str
    activity_revision: str | None


@dataclass(frozen=True, slots=True)
class GateDefinition:
    terminal_blockers: frozenset[str]
    fail_blocker_code: str
    phase_gate: PhaseGate | None
    prerequisite_kind: TopicEventKind | None
    prerequisite_activity_revision: str | None
    fail_prerequisite_code: str
    min_positive_meaningful: int
    min_distinct_reasons: int
    required_reason_code: str | None
    readiness_failure_code: str
    no_proposal_failure_code: str
    pass_codes: tuple[str, ...]
    pass_act: ObjectiveAct
    #: `runtime.gate.affinity`. 없으면 `None` — 아직 공략도를 저작하지 않은 정의다.
    affinity: AffinityGate | None = None


@dataclass(frozen=True, slots=True)
class ChapterDefinition:
    schema_version: str
    chapter_revision: str
    chapter_key: str
    display: ChapterDisplay
    scene: ChapterScene
    entry_stage: Stage
    target_stage: Stage | None
    turn_limit: int | None
    initial_state: RelationshipState
    dialogue_policy_id: str
    terminal: TerminalDefinition | None
    gate: GateDefinition | None
    completion_events: tuple[str, ...]
    settlement_rule_set_version: str | None
    metric_catalog_version: str | None
    split_prompt_bundle_revision: str
    source_digest: str
    mode: ChapterMode = ChapterMode.CHAPTER
    #: 저작된 첫 마디. None이면 turn 0은 오프닝 프롬프트 블록으로 생성한다.
    opening: AuthoredOpening | None = None

    def to_contract(
        self,
        *,
        starting_relationship_canon: tuple[str, ...],
        next_chapter_id: str | None = None,
    ) -> ChapterContract:
        topic_activity = (
            _topic_activity(self.gate.prerequisite_activity_revision)
            if self.gate is not None and self.gate.prerequisite_activity_revision is not None
            else None
        )
        objective_activity = (
            _objective_activity(self.terminal.activity_revision)
            if self.terminal is not None and self.terminal.activity_revision is not None
            else None
        )
        gate_table = None
        if self.gate is not None:
            gate_table = GateTable(
                terminal_blockers=self.gate.terminal_blockers,
                fail_blocker_code=self.gate.fail_blocker_code,
                phase_gate=self.gate.phase_gate,
                prerequisite_kind=self.gate.prerequisite_kind,
                prerequisite_activity=topic_activity,
                fail_prerequisite_code=self.gate.fail_prerequisite_code,
                min_positive_meaningful=self.gate.min_positive_meaningful,
                min_distinct_reasons=self.gate.min_distinct_reasons,
                required_reason_code=self.gate.required_reason_code,
                readiness_failure_code=self.gate.readiness_failure_code,
                no_proposal_failure_code=self.gate.no_proposal_failure_code,
                pass_codes=self.gate.pass_codes,
                pass_act=self.gate.pass_act,
                affinity=self.gate.affinity,
            )
        return ChapterContract(
            chapter_key=self.chapter_key,
            scene_key=self.scene.scene_key,
            entry_stage=self.entry_stage,
            turn_limit=self.turn_limit,
            starting_relationship_canon=starting_relationship_canon,
            dialogue_policy_id=self.dialogue_policy_id,
            terminal_action=self.terminal.action_type if self.terminal is not None else None,
            gate_table=gate_table,
            target_stage=self.target_stage,
            next_chapter_id=next_chapter_id,
            completion_events=self.completion_events,
            settlement_rule_set_version=self.settlement_rule_set_version,
            metric_catalog_version=self.metric_catalog_version,
            objective_activity=objective_activity,
            mode=self.mode,
        )


def parse_chapter_definition(key: str, payload: dict[str, Any], digest: str) -> ChapterDefinition:
    payload = without_locale(payload)
    _exact(
        payload,
        _ROOT_FIELDS | {name for name in _ROOT_OPTIONAL if name in payload},
        "chapter_definition",
    )
    if payload["schemaVersion"] != CHAPTER_DEFINITION_SCHEMA_VERSION:
        raise ChapterDefinitionError(
            f"unsupported chapter definition schema: {payload['schemaVersion']}"
        )
    revision = _text(payload["chapterRevision"], "chapterRevision")
    if revision != key:
        raise ChapterDefinitionError("file name and chapterRevision differ")
    display = _object(payload["display"], "display")
    scene = _object(payload["scene"], "scene")
    runtime = _object(payload["runtime"], "runtime")
    _exact(display, _DISPLAY_FIELDS, "display")
    _exact(scene, _SCENE_FIELDS | {name for name in _SCENE_OPTIONAL if name in scene}, "scene")
    # Migration compatibility only: fixed beats and the retired turn budget are
    # accepted from already-published content documents but are intentionally
    # never parsed into the domain. No authored document declares either field
    # anymore, so these names exist solely so that revisions published before
    # their removal keep resolving.
    legacy_runtime_fields = {
        name for name in ("beats", "turnLimit") if name in runtime
    }
    _exact(
        runtime,
        _RUNTIME_FIELDS
        | legacy_runtime_fields
        | {name for name in _RUNTIME_OPTIONAL if name in runtime},
        "runtime",
    )

    mode = (
        _enum(ChapterMode, runtime["mode"], "runtime.mode")
        if "mode" in runtime
        else ChapterMode.CHAPTER
    )
    backgrounds = (
        _text_map(scene["backgrounds"], "scene.backgrounds") if "backgrounds" in scene else ()
    )
    entry_stage = _enum(Stage, runtime["entryStage"], "runtime.entryStage")
    target_stage = _optional_enum(Stage, runtime["targetStage"], "runtime.targetStage")
    chapter_asset_revision = _text(scene["chapterAssetRevision"], "scene.chapterAssetRevision")

    if mode is ChapterMode.FREE_CHAT:
        for name in (
            "initialState",
            "terminalAction",
            "gate",
            "settlementRuleSetVersion",
            "metricCatalogVersion",
        ):
            if runtime[name] is not None:
                raise ChapterDefinitionError(f"FREE_CHAT requires runtime.{name} to be null")
        if runtime["completionEvents"] != []:
            raise ChapterDefinitionError("FREE_CHAT requires runtime.completionEvents to be empty")
        if not backgrounds:
            raise ChapterDefinitionError("FREE_CHAT requires scene.backgrounds")
        if chapter_asset_revision not in dict(backgrounds).values():
            raise ChapterDefinitionError(
                "scene.chapterAssetRevision must be one of scene.backgrounds"
            )
        terminal_def: TerminalDefinition | None = None
        gate_def: GateDefinition | None = None
        initial_state = RelationshipState(stage=entry_stage)
        turn_limit: int | None = None
        settlement_rule_set_version: str | None = None
        metric_catalog_version: str | None = None
        completion_events: tuple[str, ...] = ()
    else:
        if "backgrounds" in scene:
            raise ChapterDefinitionError("scene.backgrounds is FREE_CHAT only")
        state = _object(runtime["initialState"], "runtime.initialState")
        terminal = _object(runtime["terminalAction"], "runtime.terminalAction")
        gate = _object(runtime["gate"], "runtime.gate")
        present_axes = frozenset(state)
        if present_axes and present_axes != _STATE_LEGACY_AXES:
            raise ChapterDefinitionError(
                "runtime.initialState carries either no field or all four legacy axes; "
                f"unknown={sorted(present_axes - _STATE_LEGACY_AXES)}, "
                f"missing={sorted(_STATE_LEGACY_AXES - present_axes)}"
            )
        _exact(terminal, _TERMINAL_FIELDS, "runtime.terminalAction")
        _exact(
            gate,
            _GATE_FIELDS | {name for name in _GATE_OPTIONAL if name in gate},
            "runtime.gate",
        )

        strategy = _text(terminal["routerStrategy"], "runtime.terminalAction.routerStrategy")
        if strategy not in _ROUTER_STRATEGIES:
            raise ChapterDefinitionError(f"unsupported routerStrategy: {strategy}")
        prerequisite_kind = _optional_enum(
            TopicEventKind, gate["prerequisiteKind"], "runtime.gate.prerequisiteKind"
        )
        prerequisite_activity_revision = _optional_text(
            gate["prerequisiteActivityRevision"],
            "runtime.gate.prerequisiteActivityRevision",
        )
        if prerequisite_kind is None and prerequisite_activity_revision is not None:
            raise ChapterDefinitionError("prerequisiteActivityRevision requires prerequisiteKind")

        # 축 값은 읽지 않는다. 아카이브 정의가 아직 싣고 있어도 상태에 들어갈 자리가 없다.
        initial_state = RelationshipState(stage=entry_stage)
        turn_limit = CHAPTER_TURN_LIMIT
        terminal_def = TerminalDefinition(
            action_type=_enum(TerminalActionType, terminal["type"], "runtime.terminalAction.type"),
            router_strategy=strategy,
            router_version=_text(terminal["routerVersion"], "runtime.terminalAction.routerVersion"),
            activity_revision=_optional_text(
                terminal["activityRevision"], "runtime.terminalAction.activityRevision"
            ),
        )
        required_reason_code = _optional_reason_code(
            gate["requiredReasonCode"], "runtime.gate.requiredReasonCode"
        )
        gate_def = GateDefinition(
            terminal_blockers=frozenset(
                _text_tuple(gate["terminalBlockers"], "runtime.gate.terminalBlockers")
            ),
            fail_blocker_code=_reason_code(
                gate["failBlockerCode"], "runtime.gate.failBlockerCode"
            ),
            phase_gate=_phase_gate(gate["phaseGate"]),
            prerequisite_kind=prerequisite_kind,
            prerequisite_activity_revision=prerequisite_activity_revision,
            fail_prerequisite_code=_reason_code(
                gate["failPrerequisiteCode"], "runtime.gate.failPrerequisiteCode"
            ),
            min_positive_meaningful=_non_negative_int(
                gate["minPositiveMeaningful"], "runtime.gate.minPositiveMeaningful"
            ),
            min_distinct_reasons=_non_negative_int(
                gate["minDistinctReasons"], "runtime.gate.minDistinctReasons"
            ),
            required_reason_code=required_reason_code,
            readiness_failure_code=_reason_code(
                gate["readinessFailureCode"], "runtime.gate.readinessFailureCode"
            ),
            no_proposal_failure_code=_reason_code(
                gate["noProposalFailureCode"], "runtime.gate.noProposalFailureCode"
            ),
            pass_codes=_reason_code_tuple(gate["passCodes"], "runtime.gate.passCodes"),
            pass_act=_enum(ObjectiveAct, gate["passAct"], "runtime.gate.passAct"),
            affinity=_affinity_gate(
                gate.get("affinity"), required_reason_code=required_reason_code
            ),
        )
        settlement_rule_set_version = _text(
            runtime["settlementRuleSetVersion"], "runtime.settlementRuleSetVersion"
        )
        metric_catalog_version = _text(
            runtime["metricCatalogVersion"], "runtime.metricCatalogVersion"
        )
        completion_events = _text_tuple(runtime["completionEvents"], "runtime.completionEvents")

    chapter_key = _text(payload["chapterId"], "chapterId")
    opening = _authored_opening(payload["opening"]) if "opening" in payload else None
    # 턴 예산은 코드가 소유하는 `CHAPTER_TURN_LIMIT`이다. 새 문서는
    # `runtime.turnLimit`을 선언하지 않으며, 이미 발행된 옛 문서가 남긴 값은
    # 읽지 않고 무시한다 — 발행본이 서빙 예산을 바꾸지 못한다.
    return ChapterDefinition(
        schema_version=CHAPTER_DEFINITION_SCHEMA_VERSION,
        chapter_revision=revision,
        chapter_key=chapter_key,
        display=ChapterDisplay(
            title=_text(display["title"], "display.title"),
            goal_summary=_text(display["goalSummary"], "display.goalSummary"),
            input_hint=_text(display["inputHint"], "display.inputHint"),
            kernel_ready=_boolean(display["kernelReady"], "display.kernelReady"),
        ),
        scene=ChapterScene(
            scene_key=_text(scene["sceneKey"], "scene.sceneKey"),
            chapter_asset_revision=chapter_asset_revision,
            activity_revision=_optional_text(scene["activityRevision"], "scene.activityRevision"),
            meeting_contexts=_text_map(scene["meetingContexts"], "scene.meetingContexts"),
            backgrounds=backgrounds,
        ),
        entry_stage=entry_stage,
        target_stage=target_stage,
        turn_limit=turn_limit,
        initial_state=initial_state,
        dialogue_policy_id=_text(runtime["dialoguePolicyId"], "runtime.dialoguePolicyId"),
        terminal=terminal_def,
        gate=gate_def,
        completion_events=completion_events,
        settlement_rule_set_version=settlement_rule_set_version,
        metric_catalog_version=metric_catalog_version,
        split_prompt_bundle_revision=_text(
            payload["splitPromptBundleRevision"], "splitPromptBundleRevision"
        ),
        source_digest=_text(digest, "digest"),
        mode=mode,
        opening=opening,
    )


def _authored_opening(value: object) -> AuthoredOpening:
    payload = _object(value, "opening")
    # 정본은 `{"text"}`. 옛 리비전의 음성 참조 키(`openingAssetId`, 그 전의 `audioRef`)는 한 개까지
    # 허용하되 값은 읽지 않는다 — `apply_bump` 가 과거 정의 전부를 검증하고 run 복원이
    # `chapter_versions.payload` 를 매번 재파싱하므로, 키를 거부하면 둘 다 깨진다.
    legacy = frozenset(payload) & _OPENING_FIELDS_LEGACY
    if len(legacy) > 1:
        raise ChapterDefinitionError(
            f"opening fields differ; unknown={sorted(legacy - {min(legacy)})}"
        )
    _exact(frozenset(payload) - legacy, _OPENING_FIELDS, "opening")
    return AuthoredOpening(text=_text(payload["text"], "opening.text"))


def _phase_gate(value: object) -> PhaseGate | None:
    if value is None:
        return None
    payload = _object(value, "runtime.gate.phaseGate")
    _exact(payload, _PHASE_GATE_FIELDS, "runtime.gate.phaseGate")
    return PhaseGate(
        max_proposal_turn=_positive_int(
            payload["maxProposalTurn"], "runtime.gate.phaseGate.maxProposalTurn"
        ),
        failure_reason_code=_reason_code(
            payload["failureReasonCode"], "runtime.gate.phaseGate.failureReasonCode"
        ),
    )


def _affinity_gate(value: object, *, required_reason_code: str | None) -> AffinityGate | None:
    """`runtime.gate.affinity` — 이 챕터의 공략도 목표와 카테고리 계수(SDD 09 §5).

    선택 필드다. 없거나 null이면 readiness는 레거시 4/2 판정으로 남는다. 값의 범위(목표
    1~100, 가중치 5_000~15_000 basis points)는 `AffinityGate.__post_init__`이 소유하고,
    여기서는 모양만 맞춘 뒤 그 ValueError를 저작 오류로 옮긴다 — 같은 규칙을 두 군데에
    적어두지 않는다. rulesVersion은 코드가 아는 표여야 하므로 해석까지 해본다.

    공략도 점수가 흡수하는 것은 `minPositiveMeaningful`·`minDistinctReasons` 둘뿐이다(§5).
    `requiredReasonCode`는 점수에 들어갈 자리가 없어서, 함께 저작하면 필수 코드가 정산에서
    조용히 사라진다. 정산이 무시하게 두는 대신 저작 시점에 그 조합을 거절한다 — 덫은 여기서
    끝나야 한다.
    """
    if value is None:
        return None
    if required_reason_code is not None:
        raise ChapterDefinitionError(
            "runtime.gate.affinity cannot be combined with runtime.gate.requiredReasonCode "
            f"({required_reason_code}): the affinity score replaces minPositiveMeaningful "
            "and minDistinctReasons only"
        )
    payload = _object(value, "runtime.gate.affinity")
    _exact(payload, _AFFINITY_FIELDS, "runtime.gate.affinity")
    weights_payload = _object(payload["categoryWeights"], "runtime.gate.affinity.categoryWeights")
    _exact(weights_payload, _AFFINITY_CATEGORY_FIELDS, "runtime.gate.affinity.categoryWeights")
    weights = {
        category: _non_negative_int(
            weights_payload[category.value],
            f"runtime.gate.affinity.categoryWeights.{category.value}",
        )
        for category in AffinityCategory
    }
    target = _non_negative_int(payload["target"], "runtime.gate.affinity.target")
    rules_version = _text(payload["rulesVersion"], "runtime.gate.affinity.rulesVersion")
    try:
        AffinityRules.for_version(rules_version)
    except RelationshipRuleViolation as exc:
        raise ChapterDefinitionError(
            f"unsupported runtime.gate.affinity.rulesVersion: {rules_version}"
        ) from exc
    try:
        return AffinityGate(target=target, category_weights=weights, rules_version=rules_version)
    except ValueError as exc:
        raise ChapterDefinitionError(f"runtime.gate.affinity is invalid: {exc}") from exc


def _topic_activity(revision: str) -> TopicActivity:
    activity_id = revision.split("-", 1)[0].upper()
    try:
        return TopicActivity(activity_id)
    except ValueError as exc:
        raise ChapterDefinitionError(f"unsupported topic activity revision: {revision}") from exc


def _objective_activity(revision: str) -> ObjectiveActivity:
    activity_id = revision.split("-", 1)[0].upper()
    try:
        return ObjectiveActivity(activity_id)
    except ValueError as exc:
        raise ChapterDefinitionError(
            f"unsupported objective activity revision: {revision}"
        ) from exc


def _enum(enum_type, value: object, path: str):
    text = _text(value, path)
    try:
        return enum_type(text)
    except ValueError as exc:
        raise ChapterDefinitionError(f"unsupported {path}: {text}") from exc


def _optional_enum(enum_type, value: object, path: str):
    return None if value is None else _enum(enum_type, value, path)


def _object(value: object, path: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ChapterDefinitionError(f"{path} must be an object")
    return value


def _list(value: object, path: str) -> list[object]:
    if not isinstance(value, list):
        raise ChapterDefinitionError(f"{path} must be a list")
    return value


def _text_tuple(value: object, path: str, *, allow_empty: bool = False) -> tuple[str, ...]:
    values = _list(value, path)
    if not values and not allow_empty:
        raise ChapterDefinitionError(f"{path} must not be empty")
    result = tuple(_text(item, f"{path}[{index}]") for index, item in enumerate(values))
    if len(result) != len(set(result)):
        raise ChapterDefinitionError(f"{path} must not contain duplicates")
    return result


def _text_map(value: object, path: str) -> tuple[tuple[str, str], ...]:
    payload = _object(value, path)
    return tuple(
        (
            _text(key, f"{path} key"),
            _text(item, f"{path}.{key}"),
        )
        for key, item in sorted(payload.items())
    )


def _text(value: object, path: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ChapterDefinitionError(f"{path} must be non-empty text")
    return value


def _optional_text(value: object, path: str) -> str | None:
    return None if value is None else _text(value, path)


def _reason_code(value: object, path: str) -> str:
    """An authored settlement reason code, held to the operational-event rule.

    Validated here rather than only at emit time: this code reaches the
    `chapter.finalized` event *after* the completion write, so a code the event cannot
    carry would fail an already-settled finalize instead of failing the content that
    introduced it.
    """

    text = _text(value, path)
    if not is_reason_code(text):
        raise ChapterDefinitionError(
            f"{path} must be an uppercase settlement reason code "
            "([A-Z][A-Z0-9_]{0,63})"
        )
    return text


def _optional_reason_code(value: object, path: str) -> str | None:
    return None if value is None else _reason_code(value, path)


def _reason_code_tuple(value: object, path: str) -> tuple[str, ...]:
    codes = _text_tuple(value, path)
    if len(codes) > MAX_REASON_CODES:
        raise ChapterDefinitionError(
            f"{path} must not name more than {MAX_REASON_CODES} settlement reason codes"
        )
    for index, code in enumerate(codes):
        _reason_code(code, f"{path}[{index}]")
    return codes


def _boolean(value: object, path: str) -> bool:
    if type(value) is not bool:
        raise ChapterDefinitionError(f"{path} must be a boolean")
    return value


def _positive_int(value: object, path: str) -> int:
    if type(value) is not int or value <= 0:
        raise ChapterDefinitionError(f"{path} must be a positive integer")
    return value


def _non_negative_int(value: object, path: str) -> int:
    if type(value) is not int or value < 0:
        raise ChapterDefinitionError(f"{path} must be a non-negative integer")
    return value


def _exact(payload: dict[str, Any], expected: frozenset[str], path: str) -> None:
    actual = frozenset(payload)
    if actual != expected:
        raise ChapterDefinitionError(
            f"{path} fields differ; missing={sorted(expected - actual)}, "
            f"unknown={sorted(actual - expected)}"
        )


__all__ = [
    "CHAPTER_DEFINITION_SCHEMA_VERSION",
    "AuthoredOpening",
    "ChapterDefinition",
    "ChapterDefinitionError",
    "ChapterDisplay",
    "ChapterMode",
    "ChapterScene",
    "GateDefinition",
    "TerminalDefinition",
    "parse_chapter_definition",
]
