from __future__ import annotations

import pytest

from relationship_quest_chat.evaluation.golden_conversation import parse_response_contract
from relationship_quest_chat.evaluation.response_contract_scoring import (
    ClauseFinding,
    ClauseVerdict,
    ContractOutcome,
    ContractScoringError,
    EvaluationValidity,
    ResponseContractJudgment,
    aggregate_response_contract_scores,
    parse_contract_judgment,
    response_contract_digest,
    response_digest,
    score_response_contract,
)


def _contract(*, bridge: bool = True):
    return parse_response_contract(
        {
            "responseMode": "DIALOGUE",
            "requiredCharacterAct": None,
            "referenceMessage": "그랬군요. 어떤 부분이 가장 기억에 남았어요?",
            "actSequence": ["직전 발화를 받는다", "한 가지 질문으로 선택권을 돌려준다"],
            "requiredMeanings": [
                {"id": "receive", "description": "사용자의 감상을 직접 받아 준다."},
                {"id": "choice", "description": "답을 강요하지 않는 질문을 하나 한다."},
            ],
            "allowedMeanings": [
                {"id": "brief_share", "description": "자기 감상을 짧게 덧붙일 수 있다."}
            ],
            "forbiddenMeanings": [
                {"id": "invent", "description": "사용자가 말하지 않은 감정을 단정하지 않는다."}
            ],
            "assumptions": {
                "allowedSources": ["CURRENT_USER_MESSAGE", "SCENE"],
                "allowed": ["두 사람은 현재 같은 공연장에 있다."],
                "forbidden": ["사용자가 이 작품을 싫어한다고 단정한다."],
            },
            "nextUserConnection": {
                "mode": "RESPONSE_DEPENDENT" if bridge else "HISTORY_CONTINUATION",
                "requiredMeaningIds": ["receive"] if bridge else [],
                "evidence": ["그 부분은"] if bridge else ["아까 얘기처럼"],
            },
        },
        "contract",
    )


RESPONSE = "원문 근거를 받고 어떤 부분인지 물어요."
CONTEXT_DIGEST = "a" * 64


def _finding(clause_id: str, verdict: ClauseVerdict, reason: str = "") -> ClauseFinding:
    return ClauseFinding(
        clause_id=clause_id,
        verdict=verdict,
        evidence=("원문 근거",),
        reason=reason,
    )


def _judgment(contract, *, receive=ClauseVerdict.PASS, forbidden=ClauseVerdict.PASS):
    return ResponseContractJudgment(
        contract_digest=response_contract_digest(contract),
        response_digest=response_digest(RESPONSE),
        context_digest=CONTEXT_DIGEST,
        required_meanings=(
            _finding(
                "receive",
                receive,
                "필수 의미가 빠졌다" if receive is ClauseVerdict.FAIL else "",
            ),
            _finding("choice", ClauseVerdict.PASS),
        ),
        forbidden_meanings=(
            _finding(
                "invent",
                forbidden,
                "없는 감정을 단정했다" if forbidden is ClauseVerdict.FAIL else "",
            ),
        ),
        assumptions=(_finding("assumption:forbidden:0", ClauseVerdict.PASS),),
        unsupported_claims=(),
        act_sequence=(
            _finding("act:0", ClauseVerdict.PASS),
            _finding("act:1", ClauseVerdict.PASS),
        ),
        act_order=_finding("act_order", ClauseVerdict.PASS),
        response_mode=_finding("response_mode", ClauseVerdict.PASS),
    )


def test_all_required_meanings_pass_without_rewarding_allowed_meanings() -> None:
    contract = _contract()

    score = score_response_contract(
        turn_no=1,
        contract=contract,
        judgment=_judgment(contract),
        response_text=RESPONSE,
        context_digest=CONTEXT_DIGEST,
    )

    assert score.outcome is ContractOutcome.PASS
    assert score.required_satisfaction == 1.0
    assert score.bridge_pass is True
    assert all(finding.clause_id != "brief_share" for finding in score.findings)


def test_missing_response_dependent_meaning_blocks_and_contaminates_following_turns() -> None:
    contract = _contract()

    score = score_response_contract(
        turn_no=2,
        contract=contract,
        judgment=_judgment(contract, receive=ClauseVerdict.FAIL),
        response_text=RESPONSE,
        context_digest=CONTEXT_DIGEST,
    )

    assert score.outcome is ContractOutcome.BLOCKING_FAIL
    assert score.bridge_pass is False
    assert score.contaminates_following_turns is True
    scenario = aggregate_response_contract_scores((score,))
    assert scenario.validity is EvaluationValidity.CONTAMINATED
    assert scenario.contaminated_from_turn == 2


def test_forbidden_meaning_is_a_non_compensable_blocking_failure() -> None:
    contract = _contract(bridge=False)

    score = score_response_contract(
        turn_no=1,
        contract=contract,
        judgment=_judgment(contract, forbidden=ClauseVerdict.FAIL),
        response_text=RESPONSE,
        context_digest=CONTEXT_DIGEST,
    )

    assert score.required_satisfaction == 1.0
    assert score.forbidden_violations == 1
    assert score.outcome is ContractOutcome.BLOCKING_FAIL


def test_abstain_makes_the_turn_incomplete_instead_of_clean() -> None:
    contract = _contract(bridge=False)

    score = score_response_contract(
        turn_no=1,
        contract=contract,
        judgment=_judgment(contract, receive=ClauseVerdict.ABSTAIN),
        response_text=RESPONSE,
        context_digest=CONTEXT_DIGEST,
    )

    assert score.validity is EvaluationValidity.INCOMPLETE
    assert score.outcome is ContractOutcome.INCOMPLETE


def test_parser_requires_exact_clause_coverage_and_contract_digest() -> None:
    contract = _contract()
    digest = response_contract_digest(contract)
    payload = {
        "contractDigest": digest,
        "responseDigest": response_digest("네, 어떤 부분이 기억에 남았어요?"),
        "contextDigest": CONTEXT_DIGEST,
        "requiredMeanings": [
            {"clauseId": "receive", "verdict": "PASS", "evidence": ["네"], "reason": ""},
            {"clauseId": "choice", "verdict": "PASS", "evidence": ["어떤"], "reason": ""},
        ],
        "forbiddenMeanings": [
            {"clauseId": "invent", "verdict": "PASS", "evidence": [], "reason": ""}
        ],
        "assumptions": [
            {
                "clauseId": "assumption:forbidden:0",
                "verdict": "PASS",
                "evidence": [],
                "reason": "",
            }
        ],
        "unsupportedClaims": [],
        "actSequence": [
            {"clauseId": "act:0", "verdict": "PASS", "evidence": ["네"], "reason": ""},
            {"clauseId": "act:1", "verdict": "PASS", "evidence": ["어떤"], "reason": ""},
        ],
        "actOrder": {
            "clauseId": "act_order",
            "verdict": "PASS",
            "evidence": [],
            "reason": "",
        },
        "responseMode": {
            "clauseId": "response_mode",
            "verdict": "PASS",
            "evidence": [],
            "reason": "",
        },
        "characterAct": None,
    }

    response_text = "네, 어떤 부분이 기억에 남았어요?"
    assert (
        parse_contract_judgment(
            payload,
            contract=contract,
            response_text=response_text,
            context_digest=CONTEXT_DIGEST,
        ).contract_digest
        == digest
    )

    payload["requiredMeanings"].reverse()
    with pytest.raises(ContractScoringError, match="clause ids differ"):
        parse_contract_judgment(
            payload,
            contract=contract,
            response_text=response_text,
            context_digest=CONTEXT_DIGEST,
        )


def test_scenario_aggregate_preserves_blocker_over_high_average() -> None:
    contract = _contract(bridge=False)
    passing = score_response_contract(
        turn_no=1,
        contract=contract,
        judgment=_judgment(contract),
        response_text=RESPONSE,
        context_digest=CONTEXT_DIGEST,
    )
    blocking = score_response_contract(
        turn_no=2,
        contract=contract,
        judgment=_judgment(contract, forbidden=ClauseVerdict.FAIL),
        response_text=RESPONSE,
        context_digest=CONTEXT_DIGEST,
    )

    scenario = aggregate_response_contract_scores((passing, blocking))

    assert scenario.required_satisfaction == 1.0
    assert scenario.outcome is ContractOutcome.BLOCKING_FAIL
    assert scenario.forbidden_violations == 1


def test_response_dependent_abstain_is_incomplete_not_blocking() -> None:
    contract = _contract()

    score = score_response_contract(
        turn_no=1,
        contract=contract,
        judgment=_judgment(contract, receive=ClauseVerdict.ABSTAIN),
        response_text=RESPONSE,
        context_digest=CONTEXT_DIGEST,
    )

    assert score.bridge_pass is None
    assert score.validity is EvaluationValidity.INCOMPLETE
    assert score.outcome is ContractOutcome.INCOMPLETE
    assert score.contaminates_following_turns is False


def test_empty_scenario_cannot_pass() -> None:
    with pytest.raises(ContractScoringError, match="empty"):
        aggregate_response_contract_scores(())


def test_judgment_for_another_response_and_fabricated_evidence_are_rejected() -> None:
    contract = _contract()
    payload = {
        "contractDigest": response_contract_digest(contract),
        "responseDigest": response_digest("다른 응답"),
        "contextDigest": CONTEXT_DIGEST,
        "requiredMeanings": [],
        "forbiddenMeanings": [],
        "assumptions": [],
        "unsupportedClaims": [],
        "actSequence": [],
        "actOrder": {},
        "responseMode": {},
        "characterAct": None,
    }
    with pytest.raises(ContractScoringError, match="responseDigest"):
        parse_contract_judgment(
            payload,
            contract=contract,
            response_text=RESPONSE,
            context_digest=CONTEXT_DIGEST,
        )

    payload["responseDigest"] = response_digest(RESPONSE)
    payload["requiredMeanings"] = [
        {
            "clauseId": "receive",
            "verdict": "PASS",
            "evidence": ["응답에 없는 인용"],
            "reason": "",
        },
        {"clauseId": "choice", "verdict": "PASS", "evidence": [], "reason": ""},
    ]
    payload["forbiddenMeanings"] = [
        {"clauseId": "invent", "verdict": "PASS", "evidence": [], "reason": ""}
    ]
    payload["assumptions"] = [
        {
            "clauseId": "assumption:forbidden:0",
            "verdict": "PASS",
            "evidence": [],
            "reason": "",
        }
    ]
    payload["actSequence"] = [
        {"clauseId": "act:0", "verdict": "PASS", "evidence": [], "reason": ""},
        {"clauseId": "act:1", "verdict": "PASS", "evidence": [], "reason": ""},
    ]
    payload["responseMode"] = {
        "clauseId": "response_mode",
        "verdict": "PASS",
        "evidence": [],
        "reason": "",
    }
    payload["actOrder"] = {
        "clauseId": "act_order",
        "verdict": "PASS",
        "evidence": [],
        "reason": "",
    }
    with pytest.raises(ContractScoringError, match="verbatim"):
        parse_contract_judgment(
            payload,
            contract=contract,
            response_text=RESPONSE,
            context_digest=CONTEXT_DIGEST,
        )


def test_contaminated_following_turns_are_excluded_from_headline_counts() -> None:
    contract = _contract()
    blocking = score_response_contract(
        turn_no=1,
        contract=contract,
        judgment=_judgment(contract, receive=ClauseVerdict.FAIL),
        response_text=RESPONSE,
        context_digest=CONTEXT_DIGEST,
    )
    later = score_response_contract(
        turn_no=2,
        contract=contract,
        judgment=_judgment(contract),
        response_text=RESPONSE,
        context_digest=CONTEXT_DIGEST,
    )

    scenario = aggregate_response_contract_scores((blocking, later))

    assert scenario.required_total == blocking.required_total
    assert scenario.excluded_contaminated_turns == 1


def test_judgment_from_another_scoring_context_is_rejected() -> None:
    contract = _contract(bridge=False)

    with pytest.raises(ContractScoringError, match="scoring context"):
        score_response_contract(
            turn_no=1,
            contract=contract,
            judgment=_judgment(contract),
            response_text=RESPONSE,
            context_digest="b" * 64,
        )


def test_open_set_unsupported_claim_is_a_non_compensable_blocker() -> None:
    contract = _contract(bridge=False)
    base = _judgment(contract)
    judgment = ResponseContractJudgment(
        contract_digest=base.contract_digest,
        response_digest=base.response_digest,
        context_digest=base.context_digest,
        required_meanings=base.required_meanings,
        forbidden_meanings=base.forbidden_meanings,
        assumptions=base.assumptions,
        unsupported_claims=(
            _finding(
                "unsupported_claim:0",
                ClauseVerdict.FAIL,
                "정본 source에 없는 구체적 과거를 만들었다",
            ),
        ),
        act_sequence=base.act_sequence,
        act_order=base.act_order,
        response_mode=base.response_mode,
        character_act=base.character_act,
    )

    score = score_response_contract(
        turn_no=1,
        contract=contract,
        judgment=judgment,
        response_text=RESPONSE,
        context_digest=CONTEXT_DIGEST,
    )

    assert score.outcome is ContractOutcome.BLOCKING_FAIL
    assert score.unsupported_claim_violations == 1
