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

import uuid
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
from relationship_quest_chat.domain.objective.models import ObjectiveAct, ObjectiveActivity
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
# 정본 모양. 음성 참조의 이름은 `openingAssetId` — voice-svc 오프닝 발행 기록(opening_assets)의
# UUID 라는 뜻이 이름에 드러난다. 옛 이름 `audioRef`(2026-09-07 이전 리비전)는 같은 값이고, 옛
# 정의 파일과 run 이 pin 한 옛 스냅샷 때문에 파서가 계속 읽는다(`_OPENING_FIELDS_LEGACY`).
# 새 저작은 `bump --opening` 이 정본 모양만 받는다.
_OPENING_FIELDS = frozenset({"text", "openingAssetId"})
_OPENING_FIELDS_LEGACY = frozenset({"text", "audioRef"})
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
_STATE_FIELDS = frozenset({"familiarity", "trust", "comfort", "attraction"})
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
    """캐릭터가 세션을 여는 저작된 첫 마디와, 사람이 연출해 미리 만든 그 음성.

    문장과 음성은 한 단위다 — 같은 정의 리비전으로 함께 버전되므로 문장만 바뀌고
    소리가 낡는 일이 없다. `opening_asset_id`는 voice-svc 오프닝 발행 기록(`opening_assets`)의
    UUID 이고(객체·행·합성 자산은 voice-svc 소유), 그것을 CDN 주소로 푸는 것은 플랫폼(api-svc)이
    voice-svc 에 물어서 한다. 음성 없이 문장만 저작할 수도 있다. 옛 배치의 객체 키 모양은 음성
    없음으로 읽는다(`_opening_asset_id`). 콘텐츠 필드 이름은 `openingAssetId`(옛 리비전은
    `audioRef`).
    """

    text: str
    opening_asset_id: str | None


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
        _exact(state, _STATE_FIELDS, "runtime.initialState")
        _exact(terminal, _TERMINAL_FIELDS, "runtime.terminalAction")
        _exact(gate, _GATE_FIELDS, "runtime.gate")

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

        initial_state = RelationshipState(
            stage=entry_stage,
            familiarity=_non_negative_int(state["familiarity"], "initialState.familiarity"),
            trust=_non_negative_int(state["trust"], "initialState.trust"),
            comfort=_non_negative_int(state["comfort"], "initialState.comfort"),
            attraction=_non_negative_int(state["attraction"], "initialState.attraction"),
        )
        turn_limit = CHAPTER_TURN_LIMIT
        terminal_def = TerminalDefinition(
            action_type=_enum(TerminalActionType, terminal["type"], "runtime.terminalAction.type"),
            router_strategy=strategy,
            router_version=_text(terminal["routerVersion"], "runtime.terminalAction.routerVersion"),
            activity_revision=_optional_text(
                terminal["activityRevision"], "runtime.terminalAction.activityRevision"
            ),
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
            required_reason_code=_optional_reason_code(
                gate["requiredReasonCode"], "runtime.gate.requiredReasonCode"
            ),
            readiness_failure_code=_reason_code(
                gate["readinessFailureCode"], "runtime.gate.readinessFailureCode"
            ),
            no_proposal_failure_code=_reason_code(
                gate["noProposalFailureCode"], "runtime.gate.noProposalFailureCode"
            ),
            pass_codes=_reason_code_tuple(gate["passCodes"], "runtime.gate.passCodes"),
            pass_act=_enum(ObjectiveAct, gate["passAct"], "runtime.gate.passAct"),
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
    # 정본은 `openingAssetId`. 옛 리비전(2026-09-07 이전)의 `audioRef` 는 같은 값이라 그대로
    # 읽는다 — 둘 다 있거나 둘 다 없으면 `_exact` 가 정본 모양 기준으로 거절한다.
    legacy = "audioRef" in payload and "openingAssetId" not in payload
    key = "audioRef" if legacy else "openingAssetId"
    _exact(payload, _OPENING_FIELDS_LEGACY if key == "audioRef" else _OPENING_FIELDS, "opening")
    text = _text(payload["text"], "opening.text")
    opening_asset_id = _optional_text(payload[key], f"opening.{key}")
    if opening_asset_id is not None:
        opening_asset_id = _opening_asset_id(opening_asset_id, f"opening.{key}")
    return AuthoredOpening(text=text, opening_asset_id=opening_asset_id)


def is_opening_asset_id(value: str) -> bool:
    """voice-svc 오프닝 자산 UUID 인가 — 소문자 canonical 형식만(voice-svc·플랫폼과 같은 규칙)."""
    try:
        return str(uuid.UUID(value)) == value
    except ValueError:
        return False


def _opening_asset_id(value: str, path: str) -> str | None:
    """저작 첫 마디의 음성 참조. 정본 모양은 voice-svc 오프닝 발행 기록(opening_assets) UUID 다.

    chat-svc 는 해석하지 않고 실어 나를 뿐이다 — 플랫폼(api-svc)이 voice-svc 에 물어 CDN 주소로
    푼다. 새 저작은 `bump --opening` 이 UUID 만 받는다(`content_cli/bump.py`).

    **옛 배치(2026-09-07 D2 이전)의 상대 객체 키(`api-svc/characters/<id>/openings/stage-<n>.mp3`)는
    "음성 없음"(None)으로 읽는다.** 그 객체는 삭제됐고 옛 run 은 폐기 대상이라, 읽기를 거부하면
    과거 리비전 파일 전부를 검증하는 `apply_bump` 와 옛 run 의 재수화가 함께 깨진다. 자막만 남기는
    편이 맞다. URL·절대 경로·경로 탈출은 여전히 저작 오류다.
    """
    if is_opening_asset_id(value):
        return value
    if value != value.strip() or "://" in value or value.startswith("/") or "\\" in value:
        raise ChapterDefinitionError(f"{path} must be a voice-svc opening asset UUID")
    if any(part in ("", ".", "..") for part in value.split("/")):
        raise ChapterDefinitionError(f"{path} contains an invalid path segment")
    return None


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
