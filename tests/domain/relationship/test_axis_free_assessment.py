"""축 없는 평가 wire(어휘 v5 / \x60turn-assessment-v3\x60).

평가기가 축·방향·크기를 제안하지 않고 이유 코드와 근거만 낸다. 이 파일이 지키는 것은
세 가지다. 이유 코드가 원장까지 닿는가, 같은 코드 집합의 공략도가 옛 wire와 같은가,
그리고 옛 wire가 조금도 움직이지 않았는가.
"""

from __future__ import annotations

import json

import pytest

from relationship_quest_chat.domain.chapter_output_contracts import (
    SplitOutputValidationError,
    TurnAssessmentValidator,
)
from relationship_quest_chat.domain.prompting.frame import parse_prompt_frame
from relationship_quest_chat.domain.prompting.split_assessment import (
    assessment_current_turn_text,
)
from relationship_quest_chat.domain.relationship.affinity import (
    AFFINITY_RULES_V1,
    AffinityCategory,
    AffinityGate,
    AffinityLedger,
    AffinityRules,
)
from relationship_quest_chat.domain.relationship.engine import RelationshipEngine
from relationship_quest_chat.domain.relationship.evidence import EvidenceLedger
from relationship_quest_chat.domain.relationship.models import (
    CoreTurnProposal,
    Direction,
    ImpactProposal,
    Magnitude,
    ReasonProposal,
    RelationshipAxis,
    RelationshipState,
)
from relationship_quest_chat.domain.relationship.rules import RelationshipRuleSet
from tests.support.paths import REPO_ROOT

RULES = RelationshipRuleSet.v3()

#: 카테고리 계수 1.0으로 고정한 게이트. 점수표를 그대로 읽으려는 것이지 판정이 목적이 아니다.
GATE = AffinityGate(
    target=50,
    category_weights=dict.fromkeys(AffinityCategory, 10_000),
    rules_version=AFFINITY_RULES_V1,
)

#: 옛 wire와 새 wire를 같은 대본으로 돌리기 위한 턴 목록. 축·방향·크기는 옛 wire만 쓴다.
SCRIPT: tuple[tuple[str, RelationshipAxis, Direction, Magnitude], ...] = (
    ("RESPECTFUL_CURIOSITY", RelationshipAxis.FAMILIARITY, Direction.UP, Magnitude.MEDIUM),
    ("EMPATHETIC_RESPONSE", RelationshipAxis.COMFORT, Direction.UP, Magnitude.MEDIUM),
    ("RESPECTFUL_CURIOSITY", RelationshipAxis.FAMILIARITY, Direction.UP, Magnitude.MEDIUM),
    ("PRESSURE_OR_HOSTILITY", RelationshipAxis.TRUST, Direction.DOWN, Magnitude.SMALL),
)


def _legacy_proposal(code, axis, direction, magnitude) -> CoreTurnProposal:
    return CoreTurnProposal(
        dialogue="옛 wire 한 턴.",
        impacts=(
            ImpactProposal(
                axis=axis,
                direction=direction,
                magnitude=magnitude,
                reason_code=code,
                evidence="검증 가능한 대화 근거",
            ),
        ),
        meaningful=True,
    )


def _axis_free_proposal(code) -> CoreTurnProposal:
    return CoreTurnProposal(
        dialogue="축 없는 wire 한 턴.",
        reasons=(ReasonProposal(reason_code=code, evidence="검증 가능한 대화 근거"),),
        meaningful=True,
    )


def _run(proposals, *, run_id: str) -> tuple[EvidenceLedger, RelationshipState]:
    engine = RelationshipEngine(RULES)
    state = RelationshipState()
    ledger = EvidenceLedger(run_id=run_id)
    for turn_no, proposal in enumerate(proposals, start=1):
        transition = engine.apply(run_id=run_id, turn_no=turn_no, state=state, proposal=proposal)
        state = transition.after
        ledger = ledger.append(transition.evidence)
    return ledger, state


def test_reason_codes_reach_the_evidence_ledger_without_any_axis() -> None:
    """이 단언이 깨지면 공략도가 항상 0이 된다 — 코드가 원장에 닿는 길은 여기 하나뿐이다."""
    ledger, state = _run([_axis_free_proposal(code) for code, *_ in SCRIPT], run_id="axis-free-run")

    assert [sorted(record.reason_codes) for record in ledger.records] == [
        ["RESPECTFUL_CURIOSITY"],
        ["EMPATHETIC_RESPONSE"],
        ["RESPECTFUL_CURIOSITY"],
        ["PRESSURE_OR_HOSTILITY"],
    ]
    assert all(record.applied_impacts == () for record in ledger.records)
    # 축은 상태에서 사라졌다. 남은 것은 이유 코드와 그 코드가 굴리는 것들뿐이다.
    assert state.flags == frozenset()
    assert state.blockers == frozenset()


def test_affinity_score_is_unchanged_for_the_same_reason_codes() -> None:
    """이 태스크의 핵심 단언. 공략도는 코드만 보므로 wire가 바뀌어도 점수가 같아야 한다."""
    legacy_ledger, _ = _run([_legacy_proposal(*turn) for turn in SCRIPT], run_id="legacy-run")
    axis_free_ledger, _ = _run(
        [_axis_free_proposal(code) for code, *_ in SCRIPT], run_id="legacy-run"
    )

    rules = AffinityRules.v1()
    legacy = AffinityLedger.from_evidence(legacy_ledger, gate=GATE, rules=rules)
    axis_free = AffinityLedger.from_evidence(axis_free_ledger, gate=GATE, rules=rules)

    assert axis_free.score == legacy.score
    assert axis_free.category_totals == legacy.category_totals
    assert [turn.score_after for turn in axis_free.turns] == [
        turn.score_after for turn in legacy.turns
    ]
    # 값이 실제로 움직이는 대본이어야 "같다"가 의미를 갖는다.
    assert legacy.score > 0


def test_meaningful_and_positive_agree_with_the_old_definition_on_an_ordinary_turn() -> None:
    legacy, _ = _run([_legacy_proposal(*SCRIPT[0])], run_id="run")
    axis_free, _ = _run([_axis_free_proposal(SCRIPT[0][0])], run_id="run")

    assert (legacy.records[0].meaningful, legacy.records[0].positive) == (True, True)
    assert (axis_free.records[0].meaningful, axis_free.records[0].positive) == (True, True)


def test_the_two_definitions_part_ways_once_novelty_damping_zeroes_the_delta() -> None:
    """네 번째 반복은 옛 정의로는 무변화(delta 0)라 의미가 없고, 새 정의로는 관찰이 있다.

    실측 120턴에서 적용된 impact 130건 중 41건이 delta 0이었다. 그 41건이 원장에 남기던
    것과 남기지 않던 것의 차이가 바로 이 턴이다.
    """
    repeated = ("SHARED_INTEREST",) * 4
    legacy, _ = _run(
        [
            _legacy_proposal(code, RelationshipAxis.FAMILIARITY, Direction.UP, Magnitude.MEDIUM)
            for code in repeated
        ],
        run_id="run",
    )
    axis_free, _ = _run([_axis_free_proposal(code) for code in repeated], run_id="run")

    assert legacy.records[-1].applied_impacts[0].delta == 0
    assert (legacy.records[-1].meaningful, legacy.records[-1].positive) == (False, False)
    assert (axis_free.records[-1].meaningful, axis_free.records[-1].positive) == (True, True)


def test_a_blocker_turn_is_meaningful_but_not_positive() -> None:
    proposal = CoreTurnProposal(
        dialogue="압박이 섞인 한 턴.",
        reasons=(
            ReasonProposal(reason_code="PRESSURE_OR_HOSTILITY", evidence="근거"),
            ReasonProposal(reason_code="SHARED_INTEREST", evidence="근거"),
        ),
        blocker_candidates=frozenset({"BOUNDARY_VIOLATION"}),
        meaningful=True,
    )
    ledger, _ = _run([proposal], run_id="run")

    record = ledger.records[0]
    assert record.blockers_added == frozenset({"BOUNDARY_VIOLATION"})
    assert record.meaningful is True
    assert record.positive is False


def test_flags_still_need_their_positive_reason_without_an_axis() -> None:
    accepted, _ = _run(
        [
            CoreTurnProposal(
                dialogue="공통 관심사를 찾은 턴.",
                reasons=(ReasonProposal(reason_code="SHARED_INTEREST", evidence="근거"),),
                flag_candidates=frozenset({"SHARED_INTEREST_DISCOVERED"}),
                meaningful=True,
            )
        ],
        run_id="run",
    )
    rejected, _ = _run(
        [
            CoreTurnProposal(
                dialogue="근거가 다른 턴.",
                reasons=(ReasonProposal(reason_code="PLAYFUL_BANTER", evidence="근거"),),
                flag_candidates=frozenset({"SHARED_INTEREST_DISCOVERED"}),
                meaningful=True,
            )
        ],
        run_id="run",
    )

    assert accepted.records[0].flags_added == frozenset({"SHARED_INTEREST_DISCOVERED"})
    assert rejected.records[0].flags_added == frozenset()


def test_a_proposal_cannot_carry_both_wires() -> None:
    with pytest.raises(ValueError, match="either axis impacts or axis-free reasons"):
        CoreTurnProposal(
            dialogue="두 wire를 섞은 제안.",
            impacts=(
                ImpactProposal(
                    axis=RelationshipAxis.TRUST,
                    direction=Direction.UP,
                    magnitude=Magnitude.SMALL,
                    reason_code="BOUNDARY_RESPECT",
                    evidence="근거",
                ),
            ),
            reasons=(ReasonProposal(reason_code="BOUNDARY_RESPECT", evidence="근거"),),
        )


# --- 옛 wire가 움직이지 않았다는 증거 -------------------------------------------------

#: 이 작업 직전 HEAD(80a9f8ad)를 체크아웃한 워크트리에서 같은 대본으로 뽑은 값이다.
#: 축 impact는 evidence digest의 재료가 아니지만 \x60proposal_digest\x60는 재료이므로,
#: 옛 wire의 제안 payload가 한 바이트도 바뀌지 않았음을 이 상수들이 지킨다.
LEGACY_LEDGER_DIGEST = "3a41de9a5f3047deba6089042f1cc550afa3c410ba994e5271167a457e681f64"
LEGACY_PROPOSAL_DIGESTS = (
    "19caf76c76b13bdffdb901ffdf7038e32e924c243d932865d44fcfa0099142c4",
    "29393b419214cc76e6023d384b54cf041ebffaa09006efb6604becae2bb2d7b6",
    "19caf76c76b13bdffdb901ffdf7038e32e924c243d932865d44fcfa0099142c4",
    "e37670bad4b707ee9700e6d8ad1cfb930271117bec07179df22d17ed0cd689aa",
)


def test_the_legacy_wire_digest_is_byte_identical() -> None:
    """축을 상태에서 걷어내도 옛 wire의 digest는 한 바이트도 움직이지 않아야 한다.

    digest의 재료는 `reason_codes`·`flags_added`·`blockers_added`·`meaningful`·
    `positive`·`proposal_digest`·`rule_set_version`과 두 state version, turn_no다.
    축 값도 `applied_impacts`도 재료가 아니다. 그리고 `_apply_impact`는 delta를 낼 때
    현재 축 값을 읽지 않는다(크기 × 가중치 × 감쇠). 그래서 누적을 멈춰도 `positive`가
    읽는 delta 합의 부호까지 그대로다. 아래 상수는 축이 상태에 있던 HEAD에서 뽑은 값이다.
    """

    ledger, state = _run([_legacy_proposal(*turn) for turn in SCRIPT], run_id="legacy-run")

    assert tuple(record.proposal_digest for record in ledger.records) == (LEGACY_PROPOSAL_DIGESTS)
    assert ledger.digest == LEGACY_LEDGER_DIGEST
    # 축 최종값(18/8/15/5)을 세던 자리. 축이 사라졌으므로 대신 그 값을 만들던 delta를
    # 원장에서 직접 센다 — digest 재료는 아니지만 옛 경로가 여전히 같은 delta를 낸다는
    # 증거다. 10/10/10/5에서 시작해 이 합을 더하면 그대로 18/8/15/5다.
    deltas: dict[str, int] = {}
    for record in ledger.records:
        for impact in record.applied_impacts:
            deltas[impact.axis.value] = deltas.get(impact.axis.value, 0) + impact.delta
    assert deltas == {"FAMILIARITY": 8, "TRUST": -2, "COMFORT": 5}
    assert state.version == len(SCRIPT)


# --- wire 파싱 -----------------------------------------------------------------------

_USER_MESSAGE = "나도 그 영화 정말 좋아해서 세 번이나 봤어."
_CHARACTER_LINE = "진짜? 그 영화 얘기 나오면 나 밤새울 수 있는데."


def _axis_free_payload() -> dict:
    return {
        "schemaVersion": "turn-assessment-v3",
        "reasons": [{"reasonCode": "SHARED_INTEREST", "evidence": "그 영화 정말 좋아해서"}],
        "flagCandidates": ["SHARED_INTEREST_DISCOVERED"],
        "blockerCandidates": [],
        "topicEventCandidates": [],
        "meaningful": True,
    }


def test_the_validator_accepts_an_assessment_with_no_axis() -> None:
    assessment = TurnAssessmentValidator(RULES).validate(
        _axis_free_payload(),
        user_message=_USER_MESSAGE,
        character_dialogue=_CHARACTER_LINE,
    )

    assert assessment.impacts == ()
    assert [reason.reason_code for reason in assessment.reasons] == ["SHARED_INTEREST"]
    assert assessment.schema_version == "turn-assessment-v3"


def test_the_validator_still_rejects_a_reason_code_outside_the_rule_table() -> None:
    payload = _axis_free_payload()
    payload["reasons"][0]["reasonCode"] = "MADE_UP_CODE"

    with pytest.raises(SplitOutputValidationError) as captured:
        TurnAssessmentValidator(RULES).validate(
            payload, user_message=_USER_MESSAGE, character_dialogue=_CHARACTER_LINE
        )

    assert captured.value.codes == ("UNKNOWN_REASON_CODE",)


def test_the_validator_rejects_an_axis_smuggled_into_the_new_wire() -> None:
    payload = _axis_free_payload()
    payload["reasons"][0]["axis"] = "TRUST"

    with pytest.raises(SplitOutputValidationError) as captured:
        TurnAssessmentValidator(RULES).validate(
            payload, user_message=_USER_MESSAGE, character_dialogue=_CHARACTER_LINE
        )

    assert captured.value.codes == ("UNKNOWN_FIELD",)


def test_reason_evidence_must_still_be_grounded_in_the_user_message() -> None:
    payload = _axis_free_payload()
    payload["reasons"][0]["evidence"] = "사용자가 하지 않은 말"

    with pytest.raises(SplitOutputValidationError) as captured:
        TurnAssessmentValidator(RULES).validate(
            payload, user_message=_USER_MESSAGE, character_dialogue=_CHARACTER_LINE
        )

    assert captured.value.codes == ("REASON_EVIDENCE_NOT_GROUNDED",)


# --- 근접 출력 렌더 ------------------------------------------------------------------


def _frame(revision: str):
    payload = json.loads(
        (REPO_ROOT / "data/prompt_frames" / f"{revision}.json").read_text(encoding="utf-8")
    )
    return parse_prompt_frame(revision, payload, "digest")


def test_the_axis_free_near_output_prints_codes_and_polarity_only() -> None:
    rendered = assessment_current_turn_text(
        '{"userMessage": "안녕"}',
        frame=_frame("split-frame-r5-v31"),
        rules=RULES,
        vocabulary="v5",
    )

    assert "[REASON_CODE_LIST]" in rendered
    assert "[REASON_AXIS_MATRIX]" not in rendered
    assert "- SHARED_INTEREST: 긍정" in rendered
    assert "- PRESSURE_OR_HOSTILITY: 부정" in rendered
    # 22종이 모두 실리고, 축 이름은 한 글자도 실리지 않는다.
    assert all(f"- {rule.code}: " in rendered for rule in RULES.reason_rules)
    assert not {axis.value for axis in RelationshipAxis} & set(rendered.split())


def test_compiling_the_axis_free_vocabulary_without_its_intro_fails_loudly() -> None:
    """조용히 축 표로 되돌아가면 평가기가 다시 축을 배운다 — 그래서 거절한다."""
    with pytest.raises(ValueError, match="reasonCodeListIntro is required"):
        assessment_current_turn_text(
            '{"userMessage": "안녕"}',
            frame=_frame("split-frame-r5-v30"),
            rules=RULES,
            vocabulary="v5",
        )
