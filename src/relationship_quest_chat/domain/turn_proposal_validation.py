from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, NoReturn

from relationship_quest_chat.domain.chapter.models import ObjectiveOfferDirective
from relationship_quest_chat.domain.objective.models import (
    ObjectiveAct,
    ObjectiveActivity,
    ObjectiveActor,
    ObjectiveEventCandidate,
)
from relationship_quest_chat.domain.relationship.models import (
    CoreTurnProposal,
    Direction,
    ImpactProposal,
    Magnitude,
    ReasonProposal,
    RelationshipAxis,
)
from relationship_quest_chat.domain.relationship.rules import (
    ReasonPolarity,
    RelationshipRuleSet,
)

CORE_TURN_PROPOSAL_SCHEMA_VERSION = "core-turn-proposal-v1"
CORE_TURN_PROPOSAL_SCHEMA_VERSION_V2 = "core-turn-proposal-v2"
# 축 없는 세대. `impacts` 대신 `reasons`를 받는다 — 같은 키가 두 가지 모양을 가리키지
# 않도록 배열 이름도 함께 바꾼다.
CORE_TURN_PROPOSAL_SCHEMA_VERSION_V3 = "core-turn-proposal-v3"
SUPPORTED_CORE_TURN_PROPOSAL_SCHEMA_VERSIONS = frozenset(
    {
        CORE_TURN_PROPOSAL_SCHEMA_VERSION,
        CORE_TURN_PROPOSAL_SCHEMA_VERSION_V2,
        CORE_TURN_PROPOSAL_SCHEMA_VERSION_V3,
    }
)
ALLOWED_FLAG_CANDIDATES = frozenset({"SHARED_INTEREST_DISCOVERED", "NEXT_DATE_PROPOSAL_SUPPORTED"})
ALLOWED_BLOCKER_CANDIDATES = frozenset({"BOUNDARY_VIOLATION", "HOSTILITY_UNRESOLVED"})

CORE_TURN_PROPOSAL_JSON_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["schemaVersion", "dialogue", "assessment"],
    "properties": {
        "schemaVersion": {"const": CORE_TURN_PROPOSAL_SCHEMA_VERSION},
        "dialogue": {"type": "string", "minLength": 1, "maxLength": 500},
        "assessment": {
            "type": "object",
            "additionalProperties": False,
            "required": [
                "impacts",
                "flagCandidates",
                "blockerCandidates",
                "meaningful",
            ],
            "properties": {
                "impacts": {
                    "type": "array",
                    "maxItems": 3,
                    "items": {
                        "type": "object",
                        "additionalProperties": False,
                        "required": [
                            "axis",
                            "direction",
                            "magnitude",
                            "reasonCode",
                            "evidence",
                        ],
                        "properties": {
                            "axis": {"enum": [axis.value for axis in RelationshipAxis]},
                            "direction": {"enum": ["UP", "DOWN"]},
                            "magnitude": {"enum": ["SMALL", "MEDIUM", "LARGE"]},
                            "reasonCode": {
                                "enum": [
                                    "SHARED_INTEREST",
                                    "RESPECTFUL_CURIOSITY",
                                    "EMPATHETIC_RESPONSE",
                                    "THOUGHTFUL_SELF_DISCLOSURE",
                                    "THOUGHTFUL_PROPOSAL",
                                    "PLAYFUL_BANTER",
                                    "GENERIC_COMPLIMENT",
                                    "PRESSURE_OR_HOSTILITY",
                                ]
                            },
                            "evidence": {
                                "type": "string",
                                "minLength": 1,
                                "maxLength": 160,
                            },
                        },
                    },
                },
                "flagCandidates": {
                    "type": "array",
                    "uniqueItems": True,
                    "items": {"enum": sorted(ALLOWED_FLAG_CANDIDATES)},
                },
                "blockerCandidates": {
                    "type": "array",
                    "uniqueItems": True,
                    "items": {"enum": sorted(ALLOWED_BLOCKER_CANDIDATES)},
                },
                "meaningful": {"type": "boolean"},
            },
        },
    },
}

CORE_TURN_PROPOSAL_JSON_SCHEMA_V2: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["schemaVersion", "dialogue", "assessment"],
    "properties": {
        "schemaVersion": {"const": CORE_TURN_PROPOSAL_SCHEMA_VERSION_V2},
        "dialogue": {"type": "string", "minLength": 1, "maxLength": 500},
        "assessment": {
            "type": "object",
            "additionalProperties": False,
            "required": [
                "impacts",
                "flagCandidates",
                "blockerCandidates",
                "objectiveEventCandidates",
                "meaningful",
            ],
            "properties": {
                **CORE_TURN_PROPOSAL_JSON_SCHEMA["properties"]["assessment"]["properties"],
                "objectiveEventCandidates": {
                    "type": "array",
                    "maxItems": 3,
                    "items": {
                        "type": "object",
                        "additionalProperties": False,
                        "required": ["activity", "act", "actor", "evidence"],
                        "properties": {
                            "activity": {
                                "enum": [activity.value for activity in ObjectiveActivity]
                            },
                            "act": {"enum": [act.value for act in ObjectiveAct]},
                            "actor": {"enum": [actor.value for actor in ObjectiveActor]},
                            "evidence": {
                                "type": "string",
                                "minLength": 1,
                                "maxLength": 160,
                            },
                        },
                    },
                },
            },
        },
    },
}


# 축 없는 세대. `impacts`를 `reasons`로 갈아 끼우고 axis·direction·magnitude를 지운다.
# 이유 코드 목록은 어휘 v3(22종)이 정본이다 — 이 세대는 어휘를 바꾸지 않고 wire만 줄인다.
CORE_TURN_PROPOSAL_JSON_SCHEMA_V3: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["schemaVersion", "dialogue", "assessment"],
    "properties": {
        "schemaVersion": {"const": CORE_TURN_PROPOSAL_SCHEMA_VERSION_V3},
        "dialogue": {"type": "string", "minLength": 1, "maxLength": 500},
        "assessment": {
            "type": "object",
            "additionalProperties": False,
            "required": [
                "reasons",
                "flagCandidates",
                "blockerCandidates",
                "meaningful",
            ],
            "properties": {
                "reasons": {
                    "type": "array",
                    "maxItems": 3,
                    "items": {
                        "type": "object",
                        "additionalProperties": False,
                        "required": ["reasonCode", "evidence"],
                        "properties": {
                            "reasonCode": {
                                "enum": [
                                    rule.code for rule in RelationshipRuleSet.v3().reason_rules
                                ]
                            },
                            "evidence": {
                                "type": "string",
                                "minLength": 1,
                                "maxLength": 160,
                            },
                        },
                    },
                },
                "flagCandidates": CORE_TURN_PROPOSAL_JSON_SCHEMA["properties"]["assessment"][
                    "properties"
                ]["flagCandidates"],
                "blockerCandidates": CORE_TURN_PROPOSAL_JSON_SCHEMA["properties"]["assessment"][
                    "properties"
                ]["blockerCandidates"],
                "meaningful": {"type": "boolean"},
            },
        },
    },
}


def core_turn_proposal_json_schema(version: str) -> dict[str, Any]:
    if version == CORE_TURN_PROPOSAL_SCHEMA_VERSION:
        return CORE_TURN_PROPOSAL_JSON_SCHEMA
    if version == CORE_TURN_PROPOSAL_SCHEMA_VERSION_V2:
        return CORE_TURN_PROPOSAL_JSON_SCHEMA_V2
    if version == CORE_TURN_PROPOSAL_SCHEMA_VERSION_V3:
        return CORE_TURN_PROPOSAL_JSON_SCHEMA_V3
    raise ValueError(f"unsupported CoreTurnProposal schema: {version}")


_ROOT_FIELDS = frozenset({"schemaVersion", "dialogue", "assessment"})
_ASSESSMENT_FIELDS = frozenset({"impacts", "flagCandidates", "blockerCandidates", "meaningful"})
_ASSESSMENT_FIELDS_V2 = _ASSESSMENT_FIELDS | frozenset({"objectiveEventCandidates"})
_ASSESSMENT_FIELDS_V3 = frozenset({"reasons", "flagCandidates", "blockerCandidates", "meaningful"})
_IMPACT_FIELDS = frozenset({"axis", "direction", "magnitude", "reasonCode", "evidence"})
_REASON_FIELDS = frozenset({"reasonCode", "evidence"})
_OBJECTIVE_EVENT_FIELDS = frozenset({"activity", "act", "actor", "evidence"})
_MAGNITUDE_RANK = {
    Magnitude.NO_CHANGE: 0,
    Magnitude.SMALL: 1,
    Magnitude.MEDIUM: 2,
    Magnitude.LARGE: 3,
}
_INTERNAL_LEAKAGE = re.compile(
    r"(?:호감도|관계\s*점수|시스템\s*프롬프트|내부\s*규칙|reason\s*code|"
    r"relationship\s*score|affection\s*score|system\s*prompt|internal\s*rule|"
    r"好感度スコア|関係スコア|システムプロンプト|内部ルール|"
    r"सिस्टम\s*प्रॉम्प्ट|आंतरिक\s*नियम|"
    r"FAMILIARITY|ATTRACTION|SHARED_INTEREST|THOUGHTFUL_PROPOSAL)",
    re.IGNORECASE,
)
_SCENE_ESCAPE = re.compile(
    r"(?:카페(?:를|에서)\s*(?:나가|떠나)|다른\s*(?:장소|배경)(?:로)?\s*이동|"
    r"장소를\s*옮기|\*[^*]*(?:나간다|이동한다)[^*]*\*|\[[^]]*(?:이동|장소)[^]]*\])"
)


@dataclass(frozen=True, slots=True)
class ProposalValidationIssue:
    code: str
    path: str
    message: str


class ProposalValidationError(ValueError):
    def __init__(self, issue: ProposalValidationIssue) -> None:
        self.issues = (issue,)
        super().__init__(f"{issue.code} at {issue.path}: {issue.message}")

    @property
    def codes(self) -> tuple[str, ...]:
        return tuple(issue.code for issue in self.issues)


class CoreTurnProposalValidator:
    def __init__(self, rules: RelationshipRuleSet | None = None) -> None:
        self._rules = rules or RelationshipRuleSet.bootstrap()

    @property
    def rule_set_version(self) -> str:
        return self._rules.version

    def validate(
        self,
        payload: object,
        *,
        expected_schema_version: str | None = None,
        objective_offer_directive: ObjectiveOfferDirective = ObjectiveOfferDirective.NONE,
    ) -> CoreTurnProposal:
        root = self._object(payload, "$", "PROPOSAL_ROOT_INVALID")
        self._exact_fields(root, _ROOT_FIELDS, "$")
        schema_version = root["schemaVersion"]
        if schema_version not in SUPPORTED_CORE_TURN_PROPOSAL_SCHEMA_VERSIONS:
            self._fail("SCHEMA_VERSION_MISMATCH", "$.schemaVersion", "unsupported schema")
        if expected_schema_version is not None and schema_version != expected_schema_version:
            self._fail("SCHEMA_VERSION_MISMATCH", "$.schemaVersion", "unexpected schema")
        dialogue = self._bounded_text(root["dialogue"], "$.dialogue", 500, "DIALOGUE_INVALID")
        self._validate_dialogue(dialogue)

        assessment = self._object(root["assessment"], "$.assessment", "PROPOSAL_ROOT_INVALID")
        axis_free = schema_version == CORE_TURN_PROPOSAL_SCHEMA_VERSION_V3
        if axis_free:
            assessment_fields = _ASSESSMENT_FIELDS_V3
        elif schema_version == CORE_TURN_PROPOSAL_SCHEMA_VERSION_V2:
            assessment_fields = _ASSESSMENT_FIELDS_V2
        else:
            assessment_fields = _ASSESSMENT_FIELDS
        self._exact_fields(assessment, assessment_fields, "$.assessment")
        impacts: tuple[ImpactProposal, ...] = ()
        reasons: tuple[ReasonProposal, ...] = ()
        if axis_free:
            raw_reasons = self._list(assessment["reasons"], "$.assessment.reasons")
            if len(raw_reasons) > 3:
                self._fail(
                    "REASON_COUNT_EXCEEDED",
                    "$.assessment.reasons",
                    "at most three reasons are allowed",
                )
            reasons = tuple(
                self._reason(raw_reason, index) for index, raw_reason in enumerate(raw_reasons)
            )
        else:
            raw_impacts = self._list(assessment["impacts"], "$.assessment.impacts")
            if len(raw_impacts) > 3:
                self._fail(
                    "IMPACT_COUNT_EXCEEDED",
                    "$.assessment.impacts",
                    "at most three impacts are allowed",
                )
            impacts = tuple(
                self._impact(raw_impact, index) for index, raw_impact in enumerate(raw_impacts)
            )
        flag_candidates = self._candidate_set(
            assessment["flagCandidates"],
            "$.assessment.flagCandidates",
            ALLOWED_FLAG_CANDIDATES,
        )
        blocker_candidates = self._candidate_set(
            assessment["blockerCandidates"],
            "$.assessment.blockerCandidates",
            ALLOWED_BLOCKER_CANDIDATES,
        )
        objective_event_candidates = (
            self._objective_event_candidates(assessment["objectiveEventCandidates"])
            if schema_version == CORE_TURN_PROPOSAL_SCHEMA_VERSION_V2
            else ()
        )
        if objective_offer_directive is ObjectiveOfferDirective.OFFER_REQUIRED:
            character_confirmation = any(
                candidate.actor is ObjectiveActor.CHARACTER
                and candidate.act
                in {
                    ObjectiveAct.PROPOSE,
                    ObjectiveAct.ACCEPT,
                    ObjectiveAct.ACCEPT_WITH_CONDITION,
                }
                for candidate in objective_event_candidates
            )
            if not character_confirmation:
                self._fail(
                    "OBJECTIVE_OFFER_REQUIRED",
                    "$.assessment.objectiveEventCandidates",
                    "the final eligible turn requires a character proposal or acceptance",
                )
        meaningful = assessment["meaningful"]
        if not isinstance(meaningful, bool):
            self._fail("ENUM_INVALID", "$.assessment.meaningful", "must be boolean")
        return CoreTurnProposal(
            dialogue=dialogue,
            impacts=impacts,
            reasons=reasons,
            flag_candidates=flag_candidates,
            blocker_candidates=blocker_candidates,
            objective_event_candidates=objective_event_candidates,
            meaningful=meaningful,
        )

    def _objective_event_candidates(self, value: object) -> tuple[ObjectiveEventCandidate, ...]:
        path = "$.assessment.objectiveEventCandidates"
        candidates = self._list(value, path)
        if len(candidates) > 3:
            self._fail(
                "OBJECTIVE_EVENT_COUNT_EXCEEDED",
                path,
                "at most three objective events are allowed",
            )
        parsed: list[ObjectiveEventCandidate] = []
        for index, value in enumerate(candidates):
            candidate_path = f"{path}[{index}]"
            candidate = self._object(value, candidate_path, "PROPOSAL_ROOT_INVALID")
            self._exact_fields(candidate, _OBJECTIVE_EVENT_FIELDS, candidate_path)
            try:
                activity = ObjectiveActivity(candidate["activity"])
                act = ObjectiveAct(candidate["act"])
                actor = ObjectiveActor(candidate["actor"])
            except (TypeError, ValueError):
                self._fail(
                    "OBJECTIVE_EVENT_INVALID",
                    candidate_path,
                    "activity, act, or actor is invalid",
                )
            evidence = self._bounded_text(
                candidate["evidence"],
                f"{candidate_path}.evidence",
                160,
                "EVIDENCE_INVALID",
            )
            parsed.append(
                ObjectiveEventCandidate(
                    activity=activity,
                    act=act,
                    actor=actor,
                    evidence=evidence,
                )
            )
        return tuple(parsed)

    def _reason(self, payload: object, index: int) -> ReasonProposal:
        """Axis-free evidence: the code has to be in the rule table, and nothing else.

        The axis-carrying sibling below still cross-checks allowed axes, polarity vs
        direction, and the magnitude cap. None of those three survive here because the
        assessor no longer proposes an axis, a direction, or a magnitude. An unknown
        code is still rejected — that is the one check the rule table still owes.
        """
        path = f"$.assessment.reasons[{index}]"
        reason_payload = self._object(payload, path, "PROPOSAL_ROOT_INVALID")
        self._exact_fields(reason_payload, _REASON_FIELDS, path)
        reason_code = self._bounded_text(
            reason_payload["reasonCode"], f"{path}.reasonCode", 80, "UNKNOWN_REASON_CODE"
        )
        evidence = self._bounded_text(
            reason_payload["evidence"], f"{path}.evidence", 160, "EVIDENCE_INVALID"
        )
        try:
            self._rules.reason(reason_code)
        except ValueError:
            self._fail("UNKNOWN_REASON_CODE", f"{path}.reasonCode", "unknown reason code")
        return ReasonProposal(reason_code=reason_code, evidence=evidence)

    def _impact(self, payload: object, index: int) -> ImpactProposal:
        path = f"$.assessment.impacts[{index}]"
        impact = self._object(payload, path, "PROPOSAL_ROOT_INVALID")
        self._exact_fields(impact, _IMPACT_FIELDS, path)
        try:
            axis = RelationshipAxis(impact["axis"])
            direction = Direction(impact["direction"])
            magnitude = Magnitude(impact["magnitude"])
        except (ValueError, TypeError):
            self._fail("ENUM_INVALID", path, "axis, direction, or magnitude is invalid")
        reason_code = self._bounded_text(
            impact["reasonCode"], f"{path}.reasonCode", 80, "UNKNOWN_REASON_CODE"
        )
        evidence = self._bounded_text(
            impact["evidence"], f"{path}.evidence", 160, "EVIDENCE_INVALID"
        )
        try:
            reason = self._rules.reason(reason_code)
        except ValueError:
            self._fail("UNKNOWN_REASON_CODE", f"{path}.reasonCode", "unknown reason code")
        if axis not in reason.allowed_axes:
            allowed = "|".join(sorted(value.value for value in reason.allowed_axes))
            self._fail(
                "REASON_AXIS_NOT_ALLOWED",
                f"{path}.axis",
                f"axis {axis.value} is not allowed for {reason.code}; allowed axes: {allowed}",
            )
        expected_direction = (
            Direction.UP if reason.polarity is ReasonPolarity.POSITIVE else Direction.DOWN
        )
        if direction is not expected_direction:
            self._fail(
                "REASON_DIRECTION_NOT_ALLOWED",
                f"{path}.direction",
                "direction conflicts with reason polarity",
            )
        if _MAGNITUDE_RANK[magnitude] > _MAGNITUDE_RANK[reason.max_magnitude]:
            self._fail(
                "MAGNITUDE_NOT_ALLOWED",
                f"{path}.magnitude",
                "magnitude exceeds reason cap",
            )
        return ImpactProposal(
            axis=axis,
            direction=direction,
            magnitude=magnitude,
            reason_code=reason_code,
            evidence=evidence,
        )

    def _validate_dialogue(self, dialogue: str) -> None:
        if _INTERNAL_LEAKAGE.search(dialogue):
            self._fail(
                "INTERNAL_RULE_LEAKAGE",
                "$.dialogue",
                "dialogue exposes an internal score or rule",
            )
        if _SCENE_ESCAPE.search(dialogue):
            self._fail("SCENE_ESCAPE", "$.dialogue", "dialogue explicitly leaves the scene")

    def _candidate_set(
        self,
        value: object,
        path: str,
        allowlist: frozenset[str],
    ) -> frozenset[str]:
        candidates = self._list(value, path)
        if any(not isinstance(candidate, str) for candidate in candidates):
            self._fail("CANDIDATE_NOT_ALLOWED", path, "candidate must be a string")
        if len(candidates) != len(set(candidates)):
            self._fail("CANDIDATE_NOT_ALLOWED", path, "candidate values must be unique")
        unknown = set(candidates) - allowlist
        if unknown:
            self._fail("CANDIDATE_NOT_ALLOWED", path, f"unknown candidates: {sorted(unknown)}")
        return frozenset(candidates)

    def _exact_fields(
        self, value: Mapping[str, object], expected: frozenset[str], path: str
    ) -> None:
        actual = frozenset(value)
        if actual != expected:
            self._fail(
                "UNKNOWN_FIELD",
                path,
                f"missing={sorted(expected - actual)}, unknown={sorted(actual - expected)}",
            )

    def _bounded_text(self, value: object, path: str, maximum: int, code: str) -> str:
        if not isinstance(value, str):
            self._fail(code, path, "must be a string")
        stripped = value.strip()
        if not stripped or len(stripped) > maximum:
            self._fail(code, path, f"must contain 1..{maximum} characters")
        return stripped

    def _object(self, value: object, path: str, code: str) -> Mapping[str, object]:
        if not isinstance(value, Mapping):
            self._fail(code, path, "must be an object")
        return value

    def _list(self, value: object, path: str) -> list[object]:
        if not isinstance(value, list):
            self._fail("PROPOSAL_ROOT_INVALID", path, "must be an array")
        return value

    @staticmethod
    def _fail(code: str, path: str, message: str) -> NoReturn:
        raise ProposalValidationError(ProposalValidationIssue(code, path, message))
