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
from relationship_quest_chat.domain.prompting.models import SpeechLevel
from relationship_quest_chat.domain.relationship.models import (
    CoreTurnProposal,
    Direction,
    ImpactProposal,
    Magnitude,
    RelationshipAxis,
)
from relationship_quest_chat.domain.relationship.rules import (
    ReasonPolarity,
    RelationshipRuleSet,
)

CORE_TURN_PROPOSAL_SCHEMA_VERSION = "core-turn-proposal-v1"
CORE_TURN_PROPOSAL_SCHEMA_VERSION_V2 = "core-turn-proposal-v2"
SUPPORTED_CORE_TURN_PROPOSAL_SCHEMA_VERSIONS = frozenset(
    {CORE_TURN_PROPOSAL_SCHEMA_VERSION, CORE_TURN_PROPOSAL_SCHEMA_VERSION_V2}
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


def core_turn_proposal_json_schema(version: str) -> dict[str, Any]:
    if version == CORE_TURN_PROPOSAL_SCHEMA_VERSION:
        return CORE_TURN_PROPOSAL_JSON_SCHEMA
    if version == CORE_TURN_PROPOSAL_SCHEMA_VERSION_V2:
        return CORE_TURN_PROPOSAL_JSON_SCHEMA_V2
    raise ValueError(f"unsupported CoreTurnProposal schema: {version}")


_ROOT_FIELDS = frozenset({"schemaVersion", "dialogue", "assessment"})
_ASSESSMENT_FIELDS = frozenset({"impacts", "flagCandidates", "blockerCandidates", "meaningful"})
_ASSESSMENT_FIELDS_V2 = _ASSESSMENT_FIELDS | frozenset({"objectiveEventCandidates"})
_IMPACT_FIELDS = frozenset({"axis", "direction", "magnitude", "reasonCode", "evidence"})
_OBJECTIVE_EVENT_FIELDS = frozenset({"activity", "act", "actor", "evidence"})
_MAGNITUDE_RANK = {
    Magnitude.NO_CHANGE: 0,
    Magnitude.SMALL: 1,
    Magnitude.MEDIUM: 2,
    Magnitude.LARGE: 3,
}
_INTERNAL_LEAKAGE = re.compile(
    r"(?:호감도|관계\s*점수|시스템\s*프롬프트|내부\s*규칙|reason\s*code|"
    r"FAMILIARITY|ATTRACTION|SHARED_INTEREST|THOUGHTFUL_PROPOSAL)",
    re.IGNORECASE,
)
_SCENE_ESCAPE = re.compile(
    r"(?:카페(?:를|에서)\s*(?:나가|떠나)|다른\s*(?:장소|배경)(?:로)?\s*이동|"
    r"장소를\s*옮기|\*[^*]*(?:나간다|이동한다)[^*]*\*|\[[^]]*(?:이동|장소)[^]]*\])"
)
_DIALOGUE_SENTENCE = re.compile(r"([^.!?…‥]+)([.!?…‥]*)")
_CASUAL_KOREAN_ENDING = re.compile(
    r"(?:했어|였어|이었어|됐어|났어|왔어|갔어|봤어|먹었어|없어|있어|"
    r"같아|좋아|싫어|괜찮아|맞아|아니야|거야|할래|볼래|해봐|말해줘|"
    r"알려줄게|해줄게|볼게|갈게|하자|보자|가자|잖아|거든|구나|"
    r"겠다|던데|는데|인가|뭐야|좋지|맞지|했지|됐지|했네|좋네)$"
)
_POLITE_KOREAN_ENDING = re.compile(r"(?:요|니다|[입합됩갑옵봅줍립겁]니까|세요|습니까|죠)$")
_POLITE_KOREAN_ADDRESS = re.compile(r"[가-힣]{1,6}\s+(?:씨|님)(?=[가-힣]|[,.!? ]|$)")
# Connective endings that also appear in `_CASUAL_KOREAN_ENDING`. Ending a clause on one
# of these is how the spoken-register norm's "비완결 발화" surfaces: the speaker breaks off
# ("...아메리카노로 시켰는데.") instead of choosing a sentence-final form, so the ending is
# not evidence of banmal. Only these ambiguous connectives qualify — a true casual ending
# such as "했어" or "좋아" is never a broken-off clause.
_KOREAN_CONNECTIVE_ENDING = re.compile(r"(?:는데|거든|던데)$")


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
        required_speech_level: SpeechLevel | None = None,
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
        self._validate_dialogue(dialogue, required_speech_level=required_speech_level)

        assessment = self._object(root["assessment"], "$.assessment", "PROPOSAL_ROOT_INVALID")
        assessment_fields = (
            _ASSESSMENT_FIELDS_V2
            if schema_version == CORE_TURN_PROPOSAL_SCHEMA_VERSION_V2
            else _ASSESSMENT_FIELDS
        )
        self._exact_fields(assessment, assessment_fields, "$.assessment")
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

    def _validate_dialogue(
        self, dialogue: str, *, required_speech_level: SpeechLevel | None
    ) -> None:
        if _INTERNAL_LEAKAGE.search(dialogue):
            self._fail(
                "INTERNAL_RULE_LEAKAGE",
                "$.dialogue",
                "dialogue exposes an internal score or rule",
            )
        if _SCENE_ESCAPE.search(dialogue):
            self._fail("SCENE_ESCAPE", "$.dialogue", "dialogue explicitly leaves the scene")
        if required_speech_level is SpeechLevel.POLITE_KOREAN:
            casual_fragment = _first_casual_korean_fragment(dialogue)
            if casual_fragment is not None:
                self._fail(
                    "SPEECH_LEVEL_MISMATCH",
                    "$.dialogue",
                    f"STRANGER dialogue requires polite Korean; found: {casual_fragment}",
                )
        if required_speech_level is SpeechLevel.CASUAL_KOREAN:
            polite_fragment = _first_polite_korean_fragment(dialogue)
            if polite_fragment is not None:
                self._fail(
                    "SPEECH_LEVEL_MISMATCH",
                    "$.dialogue",
                    f"dialogue requires casual Korean; found: {polite_fragment}",
                )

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


def _trails_off(terminator: str) -> bool:
    """True when the clause is left hanging rather than ended."""

    return "…" in terminator or "‥" in terminator or terminator.count(".") >= 2


def _first_casual_korean_fragment(dialogue: str) -> str | None:
    clauses = [match for match in _DIALOGUE_SENTENCE.finditer(dialogue) if match.group(1).strip()]
    polite_elsewhere = any(
        _POLITE_KOREAN_ENDING.search(other.group(1).strip(" \t\n\r\"'“”‘’()[]"))
        for other in clauses
    )
    for index, match in enumerate(clauses):
        fragment = match.group(1).strip(" \t\n\r\"'“”‘’()[]")
        if not fragment or fragment in {"네", "예", "아뇨", "아니요"}:
            continue
        # A clause that trails off and then keeps going is one unfinished utterance, so
        # its connective ending ("…했는데… 편해지네요") is not the speaker's chosen
        # sentence-final form. Judging it as banmal rejects the hesitant register Ch3
        # deliberately asks for. A clause that trails off at the very end still counts,
        # because nothing follows it.
        if _trails_off(match.group(2)) and index + 1 < len(clauses):
            continue
        # Same reasoning for a clause that simply breaks off on a connective ending
        # ("...아메리카노로 시켰는데.") without an explicit ellipsis. The spoken-register
        # norm asks for these unfinished utterances, so reading one as banmal punishes the
        # register the writer frame requests. Requiring polite speech somewhere else in the
        # same turn keeps this from opening the gate to genuinely casual dialogue.
        if polite_elsewhere and _KOREAN_CONNECTIVE_ENDING.search(fragment):
            continue
        if _CASUAL_KOREAN_ENDING.search(fragment):
            return fragment[-40:]
    return None


def _first_polite_korean_fragment(dialogue: str) -> str | None:
    address = _POLITE_KOREAN_ADDRESS.search(dialogue)
    if address is not None:
        return address.group(0).strip()
    for match in _DIALOGUE_SENTENCE.finditer(dialogue):
        fragment = match.group(1).strip(" \t\n\r\"'“”‘’()[]")
        if fragment and _POLITE_KOREAN_ENDING.search(fragment):
            return fragment[-40:]
    return None
