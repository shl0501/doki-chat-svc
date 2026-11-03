from __future__ import annotations

import copy
import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, NoReturn

from relationship_quest_chat.domain.objective.models import ObjectiveAct
from relationship_quest_chat.domain.relationship.rules import RelationshipRuleSet
from relationship_quest_chat.domain.topic.models import (
    TopicActivity,
    TopicActor,
    TopicEventCandidate,
    TopicEventKind,
)
from relationship_quest_chat.domain.turn_proposal_validation import (
    ALLOWED_BLOCKER_CANDIDATES,
    ALLOWED_FLAG_CANDIDATES,
    CORE_TURN_PROPOSAL_JSON_SCHEMA,
    CoreTurnProposalValidator,
    ProposalValidationError,
)

CHARACTER_DIALOGUE_SCHEMA_VERSION = "character-dialogue-v1"
CHARACTER_DIALOGUE_TEXT_SCHEMA_VERSION: str = "character-dialogue-text-v1"
TURN_ASSESSMENT_SCHEMA_VERSION = "turn-assessment-v1"
# 어휘 v3(22종) 세대의 응답 스키마 버전(SDD 09 §4). 병렬 assessor는 같은 턴 캐릭터
# 대사 없이 돌기 때문에 v1과 같은 필드 집합이라도 다른 계약이다 — 한 문자열이 한 wire만
# 가리키도록 새 이름을 쓴다.
TURN_ASSESSMENT_SCHEMA_VERSION_V2 = "turn-assessment-v2"
# 축 없는 세대(어휘 v5). 평가기는 관찰한 이유 코드와 근거만 내고 axis·direction·magnitude를
# 내지 않는다. 필드 집합이 달라지므로 `impacts`를 `reasons`로 바꾼 새 이름을 쓴다 —
# 한 문자열이 한 wire만 가리키게 하는 같은 규율이다.
TURN_ASSESSMENT_SCHEMA_VERSION_V3 = "turn-assessment-v3"
# 파서가 받아들이는 assessment 응답 스키마 버전. v1 번들이 아직 살아 있으므로 둘 다 유효하다.
SUPPORTED_TURN_ASSESSMENT_SCHEMA_VERSIONS = frozenset(
    {
        TURN_ASSESSMENT_SCHEMA_VERSION,
        TURN_ASSESSMENT_SCHEMA_VERSION_V2,
        TURN_ASSESSMENT_SCHEMA_VERSION_V3,
    }
)
FINAL_CHAPTER_DIALOGUE_SCHEMA_VERSION = "final-chapter-dialogue-v1"

_ASSESSMENT_PROPERTIES = CORE_TURN_PROPOSAL_JSON_SCHEMA["properties"]["assessment"]["properties"]

CHARACTER_DIALOGUE_JSON_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["schemaVersion", "dialogue"],
    "properties": {
        "schemaVersion": {"const": CHARACTER_DIALOGUE_SCHEMA_VERSION},
        "dialogue": {"type": "string", "minLength": 1, "maxLength": 500},
    },
}

TURN_ASSESSMENT_JSON_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": [
        "schemaVersion",
        "impacts",
        "flagCandidates",
        "blockerCandidates",
        "topicEventCandidates",
        "meaningful",
    ],
    "properties": {
        "schemaVersion": {"const": TURN_ASSESSMENT_SCHEMA_VERSION},
        "impacts": _ASSESSMENT_PROPERTIES["impacts"],
        "flagCandidates": _ASSESSMENT_PROPERTIES["flagCandidates"],
        "blockerCandidates": _ASSESSMENT_PROPERTIES["blockerCandidates"],
        "topicEventCandidates": {
            "type": "array",
            "maxItems": 3,
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["activity", "kind", "actor", "evidence"],
                "properties": {
                    "activity": {"enum": [activity.value for activity in TopicActivity]},
                    "kind": {"enum": [kind.value for kind in TopicEventKind]},
                    "actor": {"enum": [actor.value for actor in TopicActor]},
                    "evidence": {"type": "string", "minLength": 1, "maxLength": 160},
                },
            },
        },
        "meaningful": _ASSESSMENT_PROPERTIES["meaningful"],
    },
}

# Chapter 2 extends the topic event item with `candidateId` so USER/OPTION_SELECTED can
# name the chosen activity candidate. The field is required-but-nullable (not optional)
# because the provider schema is sent with strict structured output, and ch1's wire stays
# byte-identical by keeping its own schema constant untouched.
FIRST_DATE_TURN_ASSESSMENT_JSON_SCHEMA: dict[str, Any] = {
    **TURN_ASSESSMENT_JSON_SCHEMA,
    "properties": {
        **TURN_ASSESSMENT_JSON_SCHEMA["properties"],
        "topicEventCandidates": {
            "type": "array",
            "maxItems": 3,
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["activity", "kind", "actor", "evidence", "candidateId"],
                "properties": {
                    "activity": {"enum": [activity.value for activity in TopicActivity]},
                    "kind": {"enum": [kind.value for kind in TopicEventKind]},
                    "actor": {"enum": [actor.value for actor in TopicActor]},
                    "evidence": {"type": "string", "minLength": 1, "maxLength": 160},
                    "candidateId": {"type": ["string", "null"], "maxLength": 64},
                },
            },
        },
    },
}


def turn_assessment_json_schema_for(
    rules: RelationshipRuleSet,
    *,
    include_candidate_id: bool = False,
    schema_version: str = TURN_ASSESSMENT_SCHEMA_VERSION,
) -> dict[str, Any]:
    """Assessment response schema whose reasonCode enum is derived from `rules`.

    The v1 constants above stay byte-frozen for the legacy vocabulary; every new
    vocabulary generation builds its schema here so prompt version, rule set, and
    schema can only move together.

    `schema_version` moves with the generation for the same reason: the parser accepts
    both published versions, so the schema the model is handed is the only thing that
    tells it which one to emit.
    """
    base = (
        FIRST_DATE_TURN_ASSESSMENT_JSON_SCHEMA
        if include_candidate_id
        else TURN_ASSESSMENT_JSON_SCHEMA
    )
    schema = copy.deepcopy(base)
    schema["properties"]["impacts"]["items"]["properties"]["reasonCode"]["enum"] = [
        rule.code for rule in rules.reason_rules
    ]
    schema["properties"]["schemaVersion"] = {"const": schema_version}
    return schema


TURN_ASSESSMENT_JSON_SCHEMA_VOCAB_V2: dict[str, Any] = turn_assessment_json_schema_for(
    RelationshipRuleSet.v2()
)
FIRST_DATE_TURN_ASSESSMENT_JSON_SCHEMA_VOCAB_V2: dict[str, Any] = turn_assessment_json_schema_for(
    RelationshipRuleSet.v2(), include_candidate_id=True
)

# 어휘 v3(22종) + `turn-assessment-v2`. `topicEventCandidates`는 필드로는 남기되 빈 배열이
# 유효하다 — 병렬 assessor는 캐릭터 대사를 못 봐서 topic 근거를 만들 수 없는 턴이 있다.
TURN_ASSESSMENT_JSON_SCHEMA_VOCAB_V3: dict[str, Any] = turn_assessment_json_schema_for(
    RelationshipRuleSet.v3(),
    schema_version=TURN_ASSESSMENT_SCHEMA_VERSION_V2,
)
FIRST_DATE_TURN_ASSESSMENT_JSON_SCHEMA_VOCAB_V3: dict[str, Any] = turn_assessment_json_schema_for(
    RelationshipRuleSet.v3(),
    include_candidate_id=True,
    schema_version=TURN_ASSESSMENT_SCHEMA_VERSION_V2,
)


def turn_assessment_reasons_json_schema_for(
    rules: RelationshipRuleSet,
    *,
    include_candidate_id: bool = False,
    schema_version: str = TURN_ASSESSMENT_SCHEMA_VERSION_V3,
) -> dict[str, Any]:
    """Axis-free assessment schema: `reasons` replaces `impacts`.

    Built from the axis-carrying schema of the same generation so the two stay in step
    on everything they still share (flags, blockers, topic events, meaningful). The
    only structural difference is the evidence array — its name and its item shape.
    Renaming the array is deliberate: a reader holding one of these payloads can tell
    which wire produced it from the shape alone, without consulting the version pin.
    """
    schema = turn_assessment_json_schema_for(
        rules,
        include_candidate_id=include_candidate_id,
        schema_version=schema_version,
    )
    properties = schema["properties"]
    reasons_property = {
        "type": "array",
        "maxItems": 3,
        "items": {
            "type": "object",
            "additionalProperties": False,
            "required": ["reasonCode", "evidence"],
            "properties": {
                "reasonCode": {"enum": [rule.code for rule in rules.reason_rules]},
                "evidence": {"type": "string", "minLength": 1, "maxLength": 160},
            },
        },
    }
    # `impacts`가 있던 자리에 그대로 끼워 넣는다 — 두 세대의 스키마를 나란히 놓고 읽을 때
    # 달라진 곳이 이 한 항목뿐임이 눈에 보여야 한다.
    schema["properties"] = {
        ("reasons" if name == "impacts" else name): (
            reasons_property if name == "impacts" else value
        )
        for name, value in properties.items()
    }
    schema["required"] = ["reasons" if name == "impacts" else name for name in schema["required"]]
    return schema


# 어휘 v5(코드는 v3과 같은 22종) + `turn-assessment-v3`. 어휘가 아니라 wire가 줄어든
# 세대라서 규칙표는 `RelationshipRuleSet.v3()` 그대로다.
TURN_ASSESSMENT_JSON_SCHEMA_VOCAB_V4: dict[str, Any] = turn_assessment_reasons_json_schema_for(
    RelationshipRuleSet.v3()
)
FIRST_DATE_TURN_ASSESSMENT_JSON_SCHEMA_VOCAB_V4: dict[str, Any] = (
    turn_assessment_reasons_json_schema_for(
        RelationshipRuleSet.v3(),
        include_candidate_id=True,
    )
)

FINAL_CHAPTER_DIALOGUE_JSON_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["schemaVersion", "requiredCharacterAct", "dialogue"],
    "properties": {
        "schemaVersion": {"const": FINAL_CHAPTER_DIALOGUE_SCHEMA_VERSION},
        "requiredCharacterAct": {
            "enum": [
                ObjectiveAct.ACCEPT.value,
                ObjectiveAct.ACCEPT_WITH_CONDITION.value,
                ObjectiveAct.DEFER.value,
                ObjectiveAct.DECLINE.value,
            ]
        },
        "dialogue": {"type": "string", "minLength": 1, "maxLength": 500},
    },
}

_DIALOGUE_FIELDS = frozenset({"schemaVersion", "dialogue"})
_ASSESSMENT_FIELDS = frozenset(
    {
        "schemaVersion",
        "impacts",
        "flagCandidates",
        "blockerCandidates",
        "topicEventCandidates",
        "meaningful",
    }
)
# 축 없는 세대의 뿌리 필드 — `impacts`가 `reasons`로 바뀐 것 하나만 다르다.
_ASSESSMENT_FIELDS_V3 = (_ASSESSMENT_FIELDS - {"impacts"}) | {"reasons"}
_TOPIC_EVENT_FIELDS = frozenset({"activity", "kind", "actor", "evidence"})
_TOPIC_EVENT_FIELDS_WITH_CANDIDATE = _TOPIC_EVENT_FIELDS | {"candidateId"}
# 커밋 전 평가(SDD 09 §8.2)에서 안쪽 CoreTurnProposal 검증기의 비어 있지 않은 `dialogue`
# 요구를 채우는 자리 표시자다. 모델이 만든 문장이 아니고, 어떤 근거 검사에도 쓰이지 않으며,
# 검증이 끝나면 버려진다 — 대사가 없는 턴의 근거 규칙은 `_topic_events`가 따로 강제한다.
_ABSENT_DIALOGUE_PLACEHOLDER = "(이번 턴 캐릭터 대사 없음)"
_FINAL_DIALOGUE_FIELDS = frozenset({"schemaVersion", "requiredCharacterAct", "dialogue"})
_SENTENCE = re.compile(r"[^.!?…]+[.!?…]?")
# `~` is deliberately NOT a boundary: the spoken-register norm asks for trailing,
# non-final utterances, where `~` marks a lengthened word ending rather than a
# sentence end. Counting it as a boundary punished exactly the style the norm asks for.
_OPENING_SENTENCE_BOUNDARY = re.compile(r"[.!?…।॥。！？\n]+[」』）】”’]*")
# Runaway guard only. The spoken-register norm owns opening length ("turn-constructional
# unit or two, then yield the floor"); this ceiling exists solely to catch a model that
# ignores the norm entirely and monologues. Observed healthy openings run 1-3 sentences.
OPENING_SENTENCE_CEILING = 5
_FUTURE = re.compile(r"(?:다음|나중|언제\s*한번|주말|이번\s*주|다음\s*주)")
_TOGETHER = re.compile(r"(?:같이|함께|저랑|우리\s*둘)")
_DATE_ACTIVITY = re.compile(r"(?:뮤지컬|공연|연극|영화|전시|콘서트|식사|밥|커피|데이트)")
_INVITATION = re.compile(
    r"(?:보러\s*가|가실래|갈래|볼래|보실래|볼까요|봐요|봅시다|"
    r"먹으러\s*가|먹어요|마셔요|만나요|만날까요|어때요|하실래|할까요|가요|갑시다)"
)
_ACCEPTANCE = re.compile(
    r"(?:^|[\s,.!?])(?:네|좋아요|좋죠|그러죠|그럴까요)(?:[\s,.!?]|$)|"
    r"(?:같이|함께).{0,30}(?:봐요|보러\s*가요|골라봐요|정해봐요)"
)
_DEFER = re.compile(
    r"(?:지금(?:은|\s*당장)|아직|조금\s*더|생각해|확인해\s*보|"
    r"바로\s*(?:정하|확정)|나중에\s*말씀)|"
    r"(?:이번\s*주말|이번\s*주|바로\s*(?:같이|함께)).{0,160}"
    r"(?:어려|어렵|곤란|못|않)"
)
_DECLINE = re.compile(
    r"(?:어려울\s*것\s*같|곤란|죄송하지만|함께.{0,20}(?:못|않)|"
    r"가고\s*싶지|보고\s*싶지|거절할게|그만할게|사양하|사양할)"
)
_STRONG_DECLINE = re.compile(r"(?:가고\s*싶지|보고\s*싶지|거절할게|그만할게)")
_PLAIN_TEXT_JSON_ENVELOPE = re.compile(
    r'^\s*[\[{]|"(?:schemaVersion|dialogue|requiredCharacterAct)"\s*:'
)
_PLAIN_TEXT_ASIDE_LABEL = re.compile(
    r"^(?:설명|여담|나레이션|참고|출력|JSON|대사|Aside|Note|"
    r"説明|注|ナレーション|台詞|セリフ|टिप्पणी|नोट|संवाद)\s*[:：]",
    re.IGNORECASE,
)
_PLAIN_TEXT_SPEAKER_LABEL = re.compile(
    r"^(?:[가-힣A-Za-z\u3040-\u30ff\u4e00-\u9fff\u0900-\u097f]"
    r"[가-힣A-Za-z0-9\u3040-\u30ff\u4e00-\u9fff\u0900-\u097f _・-]{0,20})\s*[:：]\s*\S"
)
# CJK corner brackets count as a wrapper only when nothing inside closes them early,
# so 「下次」係幾時先係「下次」 stays valid dialogue.
_PLAIN_TEXT_WRAPPED_QUOTES = re.compile(r'^(?:["\'“‘].+["\'”’]|「[^」]+」|『[^』]+』)$', re.DOTALL)
_PLAIN_TEXT_STAGE_DIRECTION = re.compile(r"\*|^\s*[\[(（【]|[\])）】]+\s*$")


@dataclass(frozen=True, slots=True)
class SplitOutputValidationIssue:
    code: str
    path: str
    message: str


class SplitOutputValidationError(ValueError):
    def __init__(self, issue: SplitOutputValidationIssue) -> None:
        self.issues = (issue,)
        super().__init__(f"{issue.code} at {issue.path}: {issue.message}")

    @property
    def codes(self) -> tuple[str, ...]:
        return tuple(issue.code for issue in self.issues)


class CharacterDialogueValidator:
    """Validates the latency-sensitive normal dialogue response.

    The schema intentionally has no relationship or objective fields. The lexical guard catches
    direct first-meeting invitations; semantic variants remain covered by Golden evaluation.
    """

    def __init__(self, rules: RelationshipRuleSet | None = None) -> None:
        self._legacy_validator = CoreTurnProposalValidator(rules)

    def validate(
        self,
        payload: object,
        *,
        forbid_final_proposal: bool = True,
        future_signal_required: bool = False,
    ) -> str:
        root = _object(payload, "$", "DIALOGUE_ROOT_INVALID")
        _exact_fields(root, _DIALOGUE_FIELDS, "$")
        if root["schemaVersion"] != CHARACTER_DIALOGUE_SCHEMA_VERSION:
            _fail("SCHEMA_VERSION_MISMATCH", "$.schemaVersion", "unexpected schema")
        dialogue = _common_dialogue_validation(
            root["dialogue"],
            validator=self._legacy_validator,
        )
        if forbid_final_proposal and _contains_character_final_proposal(
            dialogue, future_signal_required=future_signal_required
        ):
            _fail(
                "CHARACTER_FINAL_PROPOSAL_FORBIDDEN",
                "$.dialogue",
                (
                    "normal dialogue cannot propose a future date"
                    if future_signal_required
                    else "normal first-meeting dialogue cannot initiate a follow-up date"
                ),
            )
        return dialogue

    def validate_text(
        self,
        dialogue: str,
        *,
        forbid_final_proposal: bool = True,
        future_signal_required: bool = False,
    ) -> str:
        """Plain-text writer output: same content rules, no JSON envelope."""
        validated = _common_dialogue_validation(
            dialogue,
            validator=self._legacy_validator,
        )
        validate_plain_text_dialogue_format(validated)
        if forbid_final_proposal and _contains_character_final_proposal(
            validated, future_signal_required=future_signal_required
        ):
            _fail(
                "CHARACTER_FINAL_PROPOSAL_FORBIDDEN",
                "$.dialogue",
                (
                    "normal dialogue cannot propose a future date"
                    if future_signal_required
                    else "normal first-meeting dialogue cannot initiate a follow-up date"
                ),
            )
        return validated


class OpeningDialogueValidator:
    """Normal dialogue rules plus a runaway-length ceiling for session openings.

    Opening brevity is a prompt-side norm, not a hard gate: the writer frame asks for
    a turn-constructional unit or two before yielding the floor. This validator only
    rejects a monologue that ignores that norm outright, because the length check can
    only run after the whole opening has already streamed to the client as a draft.
    Sentence counting is independent of TTS fragment merge in `segment_dialogue`.
    """

    def __init__(self, inner: CharacterDialogueValidator | None = None) -> None:
        self._inner = inner or CharacterDialogueValidator()

    def validate(
        self,
        payload: object,
        *,
        forbid_final_proposal: bool = True,
        future_signal_required: bool = False,
    ) -> str:
        dialogue = self._inner.validate(
            payload,
            forbid_final_proposal=forbid_final_proposal,
            future_signal_required=future_signal_required,
        )
        _assert_opening_sentence_count(dialogue)
        return dialogue

    def validate_text(
        self,
        dialogue: str,
        *,
        forbid_final_proposal: bool = True,
        future_signal_required: bool = False,
    ) -> str:
        validated = self._inner.validate_text(
            dialogue,
            forbid_final_proposal=forbid_final_proposal,
            future_signal_required=future_signal_required,
        )
        _assert_opening_sentence_count(validated)
        return validated


def count_opening_sentences(text: str) -> int:
    return sum(1 for part in _OPENING_SENTENCE_BOUNDARY.split(text) if part.strip())


def _assert_opening_sentence_count(dialogue: str) -> None:
    count = count_opening_sentences(dialogue)
    if count < 1 or count > OPENING_SENTENCE_CEILING:
        _fail(
            "OPENING_SENTENCE_COUNT_INVALID",
            "$.dialogue",
            f"session opening must be 1 to {OPENING_SENTENCE_CEILING} sentences",
        )


def validate_plain_text_dialogue_format(dialogue: str) -> str:
    """Validate the writer's wire format without applying semantic dialogue rules."""
    stripped = dialogue.strip()
    if _PLAIN_TEXT_JSON_ENVELOPE.search(stripped):
        _fail(
            "DIALOGUE_FORMAT_INVALID",
            "$.dialogue",
            "JSON envelope is not allowed",
        )
    if _PLAIN_TEXT_ASIDE_LABEL.match(stripped):
        _fail(
            "DIALOGUE_FORMAT_INVALID",
            "$.dialogue",
            "aside or explanation is not allowed",
        )
    if _PLAIN_TEXT_SPEAKER_LABEL.match(stripped):
        _fail(
            "DIALOGUE_FORMAT_INVALID",
            "$.dialogue",
            "speaker label is not allowed",
        )
    if _PLAIN_TEXT_WRAPPED_QUOTES.match(stripped):
        _fail(
            "DIALOGUE_FORMAT_INVALID",
            "$.dialogue",
            "must not wrap dialogue in quotes",
        )
    if _PLAIN_TEXT_STAGE_DIRECTION.search(stripped):
        _fail(
            "DIALOGUE_FORMAT_INVALID",
            "$.dialogue",
            "stage directions are not allowed",
        )
    return stripped


class TurnAssessmentValidator:
    """Validates one asynchronous assessment without giving it outcome ownership."""

    def __init__(self, rules: RelationshipRuleSet | None = None) -> None:
        self._relationship_rules = rules or RelationshipRuleSet.bootstrap()
        self._relationship_validator = CoreTurnProposalValidator(self._relationship_rules)

    @property
    def relationship_rule_set_version(self) -> str:
        """Expose the exact immutable vocabulary used at the validation boundary."""

        return self._relationship_rules.version

    @property
    def relationship_rules(self) -> RelationshipRuleSet:
        """The immutable rule set this validator checks impacts against."""

        return self._relationship_rules

    def validate(
        self,
        payload: object,
        *,
        user_message: str,
        character_dialogue: str | None,
    ):
        # 함수 안에 두는 import다: domain/assessment/models.py가 이 모듈을 module scope에서
        # import하므로, 이 줄을 위로 올리면 두 모듈이 서로를 import하는 순환이 된다.
        from relationship_quest_chat.domain.assessment.models import TurnAssessment

        root = _object(payload, "$", "ASSESSMENT_ROOT_INVALID")
        # 필드 집합을 고르려면 버전을 먼저 읽어야 한다. 버전이 없거나 모르는 값이면 옛
        # 집합으로 검사해 UNKNOWN_FIELD가 먼저 나던 순서를 그대로 둔다.
        axis_free = root.get("schemaVersion") == TURN_ASSESSMENT_SCHEMA_VERSION_V3
        _exact_fields(root, _ASSESSMENT_FIELDS_V3 if axis_free else _ASSESSMENT_FIELDS, "$")
        if root["schemaVersion"] not in SUPPORTED_TURN_ASSESSMENT_SCHEMA_VERSIONS:
            _fail("SCHEMA_VERSION_MISMATCH", "$.schemaVersion", "unexpected schema")
        user_source = _bounded_text(user_message, "$input.userMessage", 8_000)
        # `None`은 "이번 턴 캐릭터 대사가 아직 없다" — 커밋 전에 assessor를 부르는 병렬
        # 경로(SDD 09 §8.2)의 정상 상태다. 빈 문자열이나 다른 타입은 여전히 TEXT_INVALID다.
        character_source = (
            None
            if character_dialogue is None
            else _bounded_text(character_dialogue, "$input.characterDialogue", 8_000)
        )
        # 안쪽 CoreTurnProposal 검증기는 스키마상 비어 있지 않은 `dialogue`를 요구하지만
        # 여기서 쓰는 것은 impacts·flagCandidates·blockerCandidates·meaningful뿐이고
        # `relationship.dialogue`는 버린다. 대사가 없을 때 자리만 채우는 상수를 넣는 이유다
        # — 모델이 만든 대사가 아니고 어떤 근거 검사에도 쓰이지 않는다.
        wrapped_dialogue = (
            _ABSENT_DIALOGUE_PLACEHOLDER if character_source is None else character_source
        )
        evidence_key = "reasons" if axis_free else "impacts"
        wrapped = {
            "schemaVersion": "core-turn-proposal-v3" if axis_free else "core-turn-proposal-v1",
            "dialogue": wrapped_dialogue,
            "assessment": {
                evidence_key: root[evidence_key],
                "flagCandidates": root["flagCandidates"],
                "blockerCandidates": root["blockerCandidates"],
                "meaningful": root["meaningful"],
            },
        }
        try:
            relationship = self._relationship_validator.validate(wrapped)
        except ProposalValidationError as error:
            issue = error.issues[0]
            _fail(issue.code, issue.path.replace("$.assessment.", "$.", 1), issue.message)
        for index, reason in enumerate(relationship.reasons):
            if reason.evidence not in user_source:
                _fail(
                    "REASON_EVIDENCE_NOT_GROUNDED",
                    f"$.reasons[{index}].evidence",
                    "reason evidence must be an exact substring of the user message",
                )
        for index, impact in enumerate(relationship.impacts):
            if impact.evidence not in user_source:
                _fail(
                    "IMPACT_EVIDENCE_NOT_GROUNDED",
                    f"$.impacts[{index}].evidence",
                    "impact evidence must be an exact substring of the user message",
                )
        topic_events = self._topic_events(
            root["topicEventCandidates"],
            character_dialogue=character_source,
            user_message=user_source,
        )
        return TurnAssessment(
            impacts=relationship.impacts,
            reasons=relationship.reasons,
            flag_candidates=relationship.flag_candidates,
            blocker_candidates=relationship.blocker_candidates,
            topic_event_candidates=topic_events,
            meaningful=relationship.meaningful,
            schema_version=root["schemaVersion"],
        )

    def _topic_events(
        self, value: object, *, character_dialogue: str | None, user_message: str
    ) -> tuple[TopicEventCandidate, ...]:
        values = _list(value, "$.topicEventCandidates")
        if character_dialogue is None and values:
            # topic 이벤트는 정의상 캐릭터가 대사로 공개한 것을 적는 원장이다. 이번 턴 대사가
            # 없으면 어떤 이벤트도 근거를 댈 수 없으므로, 목록은 비어 있어야 한다(SDD 09 §8.2).
            # OPTION_SELECTED도 예외가 아니다 — 커밋 전 평가는 topic 원장에 아무것도 넣지 않는다.
            _fail(
                "TOPIC_EVIDENCE_NOT_GROUNDED",
                "$.topicEventCandidates",
                "there is no character dialogue for this turn yet, so no topic event can be "
                "grounded; topicEventCandidates must be empty",
            )
        if len(values) > 3:
            _fail(
                "TOPIC_EVENT_COUNT_EXCEEDED",
                "$.topicEventCandidates",
                "at most three topic events are allowed",
            )
        parsed: list[TopicEventCandidate] = []
        for index, raw in enumerate(values):
            path = f"$.topicEventCandidates[{index}]"
            candidate = _object(raw, path, "TOPIC_EVENT_INVALID")
            fields = frozenset(candidate)
            if fields not in (_TOPIC_EVENT_FIELDS, _TOPIC_EVENT_FIELDS_WITH_CANDIDATE):
                _fail(
                    "UNKNOWN_FIELD",
                    path,
                    f"missing={sorted(_TOPIC_EVENT_FIELDS - fields)}, "
                    f"unknown={sorted(fields - _TOPIC_EVENT_FIELDS_WITH_CANDIDATE)}",
                )
            try:
                activity = TopicActivity(candidate["activity"])
                kind = TopicEventKind(candidate["kind"])
                actor = TopicActor(candidate["actor"])
            except (TypeError, ValueError):
                _fail("TOPIC_EVENT_INVALID", path, "activity, kind, or actor is invalid")
            raw_candidate_id = candidate.get("candidateId")
            evidence = _bounded_text(candidate["evidence"], f"{path}.evidence", 160)
            if kind is TopicEventKind.OPTION_SELECTED:
                # The one USER-authored topic event: the user names a chapter activity
                # candidate, so the evidence lives in the user message and candidateId
                # must carry the chosen id. Catalog membership stays with the topic
                # engine (an out-of-catalog id is a non-event, not a wire violation).
                if actor is not TopicActor.USER:
                    _fail(
                        "TOPIC_EVENT_INVALID",
                        f"{path}.actor",
                        "OPTION_SELECTED actor must be USER",
                    )
                if (
                    not isinstance(raw_candidate_id, str)
                    or not raw_candidate_id.strip()
                    or len(raw_candidate_id.strip()) > 64
                ):
                    _fail(
                        "TOPIC_EVENT_INVALID",
                        f"{path}.candidateId",
                        "OPTION_SELECTED requires candidateId as a 1..64 character string",
                    )
                candidate_id: str | None = raw_candidate_id.strip()
                if evidence not in user_message:
                    _fail(
                        "TOPIC_EVIDENCE_NOT_GROUNDED",
                        f"{path}.evidence",
                        "topic evidence must be an exact substring of the user message",
                    )
            else:
                if actor is not TopicActor.CHARACTER:
                    # Never say "set actor to CHARACTER" here. This ledger records only
                    # what the character disclosed, and the evidence rule then demands a
                    # substring of characterDialogue — so relabelling the actor is either
                    # unsatisfiable or forces the model to invent a line she never said.
                    # Dropping the event is the only honest repair, and the user's own
                    # disclosure is already carried by impacts.
                    _fail(
                        "TOPIC_EVENT_INVALID",
                        f"{path}.actor",
                        "this topic event records a character disclosure only; "
                        "the user disclosing something is not one, so do not create "
                        "the event at all — record it as an impact instead",
                    )
                if raw_candidate_id is not None:
                    _fail(
                        "TOPIC_EVENT_INVALID",
                        f"{path}.candidateId",
                        "candidateId must be null unless kind is OPTION_SELECTED",
                    )
                candidate_id = None
                if evidence not in character_dialogue:
                    _fail(
                        "TOPIC_EVIDENCE_NOT_GROUNDED",
                        f"{path}.evidence",
                        "topic evidence must be an exact substring of character dialogue",
                    )
            parsed.append(
                TopicEventCandidate(
                    activity=activity,
                    kind=kind,
                    actor=actor,
                    evidence=evidence,
                    candidate_id=candidate_id,
                )
            )
        return tuple(parsed)


class FinalChapterDialogueValidator:
    """Ensures the final writer verbalizes, but cannot replace, the engine decision."""

    def __init__(self, rules: RelationshipRuleSet | None = None) -> None:
        self._dialogue_validator = CharacterDialogueValidator(rules)

    def validate(
        self,
        payload: object,
        *,
        expected_act: ObjectiveAct,
    ) -> str:
        root = _object(payload, "$", "FINAL_DIALOGUE_ROOT_INVALID")
        _exact_fields(root, _FINAL_DIALOGUE_FIELDS, "$")
        if root["schemaVersion"] != FINAL_CHAPTER_DIALOGUE_SCHEMA_VERSION:
            _fail("SCHEMA_VERSION_MISMATCH", "$.schemaVersion", "unexpected schema")
        try:
            returned_act = ObjectiveAct(root["requiredCharacterAct"])
        except (TypeError, ValueError):
            _fail("FINAL_ACT_INVALID", "$.requiredCharacterAct", "invalid character act")
        if returned_act is not expected_act:
            _fail(
                "FINAL_ACT_MISMATCH",
                "$.requiredCharacterAct",
                "the final writer cannot change the deterministic settlement act",
            )
        dialogue = self._dialogue_validator.validate(
            {
                "schemaVersion": CHARACTER_DIALOGUE_SCHEMA_VERSION,
                "dialogue": root["dialogue"],
            },
            forbid_final_proposal=False,
        )
        if _contradicts_act(dialogue, expected_act):
            _fail(
                "FINAL_DIALOGUE_ACT_CONTRADICTION",
                "$.dialogue",
                "dialogue contradicts the deterministic settlement act",
            )
        return dialogue


def _common_dialogue_validation(
    value: object,
    *,
    validator: CoreTurnProposalValidator,
) -> str:
    payload = {
        "schemaVersion": "core-turn-proposal-v1",
        "dialogue": value,
        "assessment": {
            "impacts": [],
            "flagCandidates": [],
            "blockerCandidates": [],
            "meaningful": False,
        },
    }
    try:
        return validator.validate(payload).dialogue
    except ProposalValidationError as error:
        issue = error.issues[0]
        _fail(issue.code, issue.path, issue.message)


def _contains_character_final_proposal(
    dialogue: str, *, future_signal_required: bool = False
) -> bool:
    for raw_sentence in _SENTENCE.findall(dialogue):
        sentence = raw_sentence.strip()
        if not sentence or not _INVITATION.search(sentence):
            continue
        future = bool(_FUTURE.search(sentence))
        together = bool(_TOGETHER.search(sentence))
        activity = bool(_DATE_ACTIVITY.search(sentence))
        if future_signal_required:
            # Chapters that ARE a date (ch2+): only a future-dated invitation is a
            # proposal. "오늘 같이 보는 공연" is the scene itself, and live fail_11
            # showed "받아들였나 봐요" tripping the ch1 together+activity branch.
            if future and (together or activity):
                return True
        elif (future and (together or activity)) or (together and activity):
            return True
    return False


def _contradicts_act(dialogue: str, expected_act: ObjectiveAct) -> bool:
    accepts = bool(_ACCEPTANCE.search(dialogue))
    defers = bool(_DEFER.search(dialogue))
    declines = bool(_DECLINE.search(dialogue))
    strongly_declines = bool(_STRONG_DECLINE.search(dialogue))
    if expected_act in {ObjectiveAct.ACCEPT, ObjectiveAct.ACCEPT_WITH_CONDITION}:
        return declines or defers
    if expected_act is ObjectiveAct.DEFER:
        # A bounded deferral can naturally contain rejection-shaped wording such as
        # "이번 주말에는 함께 가기 어려워요". Temporal language takes precedence over
        # the generic decline pattern, while an explicit refusal remains contradictory.
        return strongly_declines or ((declines or accepts) and not defers)
    if expected_act is ObjectiveAct.DECLINE:
        # Polite Korean refusals routinely carry defer-shaped tokens ("아직 서로를
        # 잘 모르는", "이번 주말은 어려울 것 같아요") as the stated reason. An explicit
        # refusal expression takes precedence over those tokens; only a deferral
        # without any refusal signal contradicts the DECLINE act.
        return accepts or (defers and not declines)
    return True


def _exact_fields(value: Mapping[str, object], expected: frozenset[str], path: str) -> None:
    actual = frozenset(value)
    if actual != expected:
        _fail(
            "UNKNOWN_FIELD",
            path,
            f"missing={sorted(expected - actual)}, unknown={sorted(actual - expected)}",
        )


def _object(value: object, path: str, code: str) -> Mapping[str, object]:
    if not isinstance(value, Mapping):
        _fail(code, path, "must be an object")
    return value


def _list(value: object, path: str) -> list[object]:
    if not isinstance(value, list):
        _fail("ASSESSMENT_ROOT_INVALID", path, "must be an array")
    return value


def _bounded_text(value: object, path: str, maximum: int) -> str:
    if not isinstance(value, str):
        _fail("TEXT_INVALID", path, "must be a string")
    stripped = value.strip()
    if not stripped or len(stripped) > maximum:
        _fail("TEXT_INVALID", path, f"must contain 1..{maximum} characters")
    return stripped


def _fail(code: str, path: str, message: str) -> NoReturn:
    raise SplitOutputValidationError(SplitOutputValidationIssue(code, path, message))


__all__ = [
    "ALLOWED_BLOCKER_CANDIDATES",
    "ALLOWED_FLAG_CANDIDATES",
    "CHARACTER_DIALOGUE_JSON_SCHEMA",
    "CHARACTER_DIALOGUE_SCHEMA_VERSION",
    "CHARACTER_DIALOGUE_TEXT_SCHEMA_VERSION",
    "FINAL_CHAPTER_DIALOGUE_JSON_SCHEMA",
    "FINAL_CHAPTER_DIALOGUE_SCHEMA_VERSION",
    "FIRST_DATE_TURN_ASSESSMENT_JSON_SCHEMA",
    "FIRST_DATE_TURN_ASSESSMENT_JSON_SCHEMA_VOCAB_V2",
    "FIRST_DATE_TURN_ASSESSMENT_JSON_SCHEMA_VOCAB_V3",
    "FIRST_DATE_TURN_ASSESSMENT_JSON_SCHEMA_VOCAB_V4",
    "SUPPORTED_TURN_ASSESSMENT_SCHEMA_VERSIONS",
    "TURN_ASSESSMENT_JSON_SCHEMA",
    "TURN_ASSESSMENT_JSON_SCHEMA_VOCAB_V2",
    "TURN_ASSESSMENT_JSON_SCHEMA_VOCAB_V3",
    "TURN_ASSESSMENT_JSON_SCHEMA_VOCAB_V4",
    "TURN_ASSESSMENT_SCHEMA_VERSION",
    "TURN_ASSESSMENT_SCHEMA_VERSION_V2",
    "TURN_ASSESSMENT_SCHEMA_VERSION_V3",
    "CharacterDialogueValidator",
    "OpeningDialogueValidator",
    "count_opening_sentences",
    "OPENING_SENTENCE_CEILING",
    "FinalChapterDialogueValidator",
    "SplitOutputValidationError",
    "SplitOutputValidationIssue",
    "TurnAssessmentValidator",
    "turn_assessment_json_schema_for",
    "turn_assessment_reasons_json_schema_for",
    "validate_plain_text_dialogue_format",
]
