from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from relationship_quest_chat.evaluation.chapter_models import (
    GoldenNextUserConnectionMode,
    GoldenResponseContract,
)
from relationship_quest_chat.evaluation.golden_conversation import response_contract_dict


class ContractScoringError(ValueError):
    """Raised when a semantic judgment cannot be reconciled with its contract."""


class ClauseVerdict(StrEnum):
    PASS = "PASS"
    FAIL = "FAIL"
    ABSTAIN = "ABSTAIN"


class EvaluationValidity(StrEnum):
    VALID = "VALID"
    INCOMPLETE = "INCOMPLETE"
    CONTAMINATED = "CONTAMINATED"


class ContractOutcome(StrEnum):
    PASS = "PASS"
    FAIL = "FAIL"
    BLOCKING_FAIL = "BLOCKING_FAIL"
    INCOMPLETE = "INCOMPLETE"


@dataclass(frozen=True, slots=True)
class ClauseFinding:
    clause_id: str
    verdict: ClauseVerdict
    evidence: tuple[str, ...] = ()
    reason: str = ""

    def __post_init__(self) -> None:
        if not self.clause_id.strip():
            raise ContractScoringError("clause finding requires a clause_id")
        if self.verdict is ClauseVerdict.FAIL and not self.reason.strip():
            raise ContractScoringError("failed clause finding requires a reason")
        if any(not item.strip() for item in self.evidence):
            raise ContractScoringError("clause evidence must not be blank")

    def as_dict(self) -> dict[str, object]:
        return {
            "clauseId": self.clause_id,
            "verdict": self.verdict.value,
            "evidence": list(self.evidence),
            "reason": self.reason,
        }


@dataclass(frozen=True, slots=True)
class ResponseContractJudgment:
    contract_digest: str
    response_digest: str
    context_digest: str
    required_meanings: tuple[ClauseFinding, ...]
    forbidden_meanings: tuple[ClauseFinding, ...]
    assumptions: tuple[ClauseFinding, ...]
    unsupported_claims: tuple[ClauseFinding, ...]
    act_sequence: tuple[ClauseFinding, ...]
    act_order: ClauseFinding
    response_mode: ClauseFinding
    character_act: ClauseFinding | None = None

    def findings(self) -> tuple[ClauseFinding, ...]:
        tail = (self.character_act,) if self.character_act is not None else ()
        return (
            *self.required_meanings,
            *self.forbidden_meanings,
            *self.assumptions,
            *self.unsupported_claims,
            *self.act_sequence,
            self.act_order,
            self.response_mode,
            *tail,
        )

    def as_dict(self) -> dict[str, object]:
        return {
            "contractDigest": self.contract_digest,
            "responseDigest": self.response_digest,
            "contextDigest": self.context_digest,
            "requiredMeanings": [item.as_dict() for item in self.required_meanings],
            "forbiddenMeanings": [item.as_dict() for item in self.forbidden_meanings],
            "assumptions": [item.as_dict() for item in self.assumptions],
            "unsupportedClaims": [item.as_dict() for item in self.unsupported_claims],
            "actSequence": [item.as_dict() for item in self.act_sequence],
            "actOrder": self.act_order.as_dict(),
            "responseMode": self.response_mode.as_dict(),
            "characterAct": (
                self.character_act.as_dict() if self.character_act is not None else None
            ),
        }


@dataclass(frozen=True, slots=True)
class TurnContractScore:
    turn_no: int
    contract_digest: str
    validity: EvaluationValidity
    outcome: ContractOutcome
    required_passed: int
    required_total: int
    forbidden_violations: int
    assumption_violations: int
    unsupported_claim_violations: int
    act_violations: int
    bridge_pass: bool | None
    contaminates_following_turns: bool
    findings: tuple[ClauseFinding, ...]
    judgment: ResponseContractJudgment

    @property
    def required_satisfaction(self) -> float:
        return self.required_passed / self.required_total if self.required_total else 1.0

    def as_dict(self) -> dict[str, object]:
        return {
            "turnNo": self.turn_no,
            "contractDigest": self.contract_digest,
            "validity": self.validity.value,
            "outcome": self.outcome.value,
            "requiredSatisfaction": self.required_satisfaction,
            "requiredPassed": self.required_passed,
            "requiredTotal": self.required_total,
            "forbiddenViolations": self.forbidden_violations,
            "assumptionViolations": self.assumption_violations,
            "unsupportedClaimViolations": self.unsupported_claim_violations,
            "actViolations": self.act_violations,
            "bridgePass": self.bridge_pass,
            "contaminatesFollowingTurns": self.contaminates_following_turns,
            "findings": [finding.as_dict() for finding in self.findings],
            "judgment": self.judgment.as_dict(),
        }


@dataclass(frozen=True, slots=True)
class ScenarioContractScore:
    validity: EvaluationValidity
    outcome: ContractOutcome
    turns: tuple[TurnContractScore, ...]
    required_passed: int
    required_total: int
    forbidden_violations: int
    assumption_violations: int
    unsupported_claim_violations: int
    act_violations: int
    contaminated_from_turn: int | None
    excluded_contaminated_turns: int

    @property
    def required_satisfaction(self) -> float:
        return self.required_passed / self.required_total if self.required_total else 1.0

    def as_dict(self) -> dict[str, object]:
        return {
            "validity": self.validity.value,
            "outcome": self.outcome.value,
            "requiredSatisfaction": self.required_satisfaction,
            "requiredPassed": self.required_passed,
            "requiredTotal": self.required_total,
            "forbiddenViolations": self.forbidden_violations,
            "assumptionViolations": self.assumption_violations,
            "unsupportedClaimViolations": self.unsupported_claim_violations,
            "actViolations": self.act_violations,
            "contaminatedFromTurn": self.contaminated_from_turn,
            "excludedContaminatedTurns": self.excluded_contaminated_turns,
            "turns": [turn.as_dict() for turn in self.turns],
        }


def response_contract_digest(contract: GoldenResponseContract) -> str:
    canonical = json.dumps(
        response_contract_dict(contract),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


def response_digest(response_text: str) -> str:
    if not response_text.strip():
        raise ContractScoringError("response text must not be blank")
    return hashlib.sha256(response_text.encode("utf-8")).hexdigest()


def parse_contract_judgment(
    value: object,
    *,
    contract: GoldenResponseContract,
    response_text: str,
    context_digest: str,
) -> ResponseContractJudgment:
    payload = _object(value, "judgment")
    expected_fields = {
        "contractDigest",
        "responseDigest",
        "contextDigest",
        "requiredMeanings",
        "forbiddenMeanings",
        "assumptions",
        "unsupportedClaims",
        "actSequence",
        "actOrder",
        "responseMode",
        "characterAct",
    }
    _exact_fields(payload, expected_fields, "judgment")
    digest = response_contract_digest(contract)
    if _text(payload["contractDigest"], "judgment.contractDigest") != digest:
        raise ContractScoringError("judgment contractDigest differs from authored contract")
    actual_response_digest = response_digest(response_text)
    if _text(payload["responseDigest"], "judgment.responseDigest") != actual_response_digest:
        raise ContractScoringError("judgment responseDigest differs from evaluated response")
    expected_context_digest = _sha256_digest(context_digest, "context_digest")
    if _text(payload["contextDigest"], "judgment.contextDigest") != expected_context_digest:
        raise ContractScoringError("judgment contextDigest differs from scoring context")

    required_ids = tuple(meaning.meaning_id for meaning in contract.required_meanings)
    forbidden_ids = tuple(meaning.meaning_id for meaning in contract.forbidden_meanings)
    assumption_ids = tuple(
        [f"assumption:forbidden:{index}" for index, _ in enumerate(contract.assumptions.forbidden)]
    )
    act_ids = tuple(f"act:{index}" for index, _ in enumerate(contract.act_sequence))
    character_ids = ("character_act",) if contract.required_character_act is not None else ()
    return ResponseContractJudgment(
        contract_digest=digest,
        response_digest=actual_response_digest,
        context_digest=expected_context_digest,
        required_meanings=_finding_list(
            payload["requiredMeanings"],
            required_ids,
            "judgment.requiredMeanings",
            response_text=response_text,
        ),
        forbidden_meanings=_finding_list(
            payload["forbiddenMeanings"],
            forbidden_ids,
            "judgment.forbiddenMeanings",
            response_text=response_text,
        ),
        assumptions=_finding_list(
            payload["assumptions"],
            assumption_ids,
            "judgment.assumptions",
            response_text=response_text,
        ),
        unsupported_claims=_dynamic_finding_list(
            payload["unsupportedClaims"],
            "unsupported_claim",
            "judgment.unsupportedClaims",
            response_text=response_text,
        ),
        act_sequence=_finding_list(
            payload["actSequence"],
            act_ids,
            "judgment.actSequence",
            response_text=response_text,
        ),
        act_order=_finding(
            payload["actOrder"],
            "judgment.actOrder",
            expected_id="act_order",
            response_text=response_text,
        ),
        response_mode=_finding(
            payload["responseMode"],
            "judgment.responseMode",
            expected_id="response_mode",
            response_text=response_text,
        ),
        character_act=(
            _finding(
                payload["characterAct"],
                "judgment.characterAct",
                expected_id=character_ids[0],
                response_text=response_text,
            )
            if character_ids
            else _require_none(payload["characterAct"], "judgment.characterAct")
        ),
    )


def score_response_contract(
    *,
    turn_no: int,
    contract: GoldenResponseContract,
    judgment: ResponseContractJudgment,
    response_text: str,
    context_digest: str,
) -> TurnContractScore:
    digest = response_contract_digest(contract)
    if judgment.contract_digest != digest:
        raise ContractScoringError("judgment was produced for a different contract")
    if judgment.response_digest != response_digest(response_text):
        raise ContractScoringError("judgment was produced for a different response")
    if judgment.context_digest != _sha256_digest(context_digest, "context_digest"):
        raise ContractScoringError("judgment was produced from a different scoring context")
    _validate_judgment(contract, judgment=judgment, response_text=response_text)
    required_by_id = {finding.clause_id: finding for finding in judgment.required_meanings}
    required_ids = tuple(meaning.meaning_id for meaning in contract.required_meanings)
    required_passed = sum(
        required_by_id[meaning_id].verdict is ClauseVerdict.PASS for meaning_id in required_ids
    )
    required_total = len(required_ids)
    forbidden_violations = _fail_count(judgment.forbidden_meanings)
    assumption_violations = _fail_count(judgment.assumptions)
    unsupported_claim_violations = _fail_count(judgment.unsupported_claims)
    act_findings = (
        *judgment.act_sequence,
        judgment.act_order,
        judgment.response_mode,
        *((judgment.character_act,) if judgment.character_act else ()),
    )
    act_violations = _fail_count(act_findings)
    bridge_ids = contract.next_user_connection.required_meaning_ids
    bridge_findings = tuple(required_by_id[meaning_id] for meaning_id in bridge_ids)
    if contract.next_user_connection.mode is not GoldenNextUserConnectionMode.RESPONSE_DEPENDENT:
        bridge_pass = None
    elif any(finding.verdict is ClauseVerdict.FAIL for finding in bridge_findings):
        bridge_pass = False
    elif any(finding.verdict is ClauseVerdict.ABSTAIN for finding in bridge_findings):
        bridge_pass = None
    else:
        bridge_pass = True
    findings = judgment.findings()
    abstained = any(finding.verdict is ClauseVerdict.ABSTAIN for finding in findings)
    blocking = bool(
        forbidden_violations
        or assumption_violations
        or unsupported_claim_violations
        or act_violations
    )
    if bridge_pass is False:
        blocking = True
    required_failed = any(
        required_by_id[meaning_id].verdict is ClauseVerdict.FAIL for meaning_id in required_ids
    )
    if blocking:
        validity = EvaluationValidity.VALID
        outcome = ContractOutcome.BLOCKING_FAIL
    elif abstained:
        validity = EvaluationValidity.INCOMPLETE
        outcome = ContractOutcome.INCOMPLETE
    elif required_failed:
        validity = EvaluationValidity.VALID
        outcome = ContractOutcome.FAIL
    else:
        validity = EvaluationValidity.VALID
        outcome = ContractOutcome.PASS
    return TurnContractScore(
        turn_no=turn_no,
        contract_digest=digest,
        validity=validity,
        outcome=outcome,
        required_passed=required_passed,
        required_total=required_total,
        forbidden_violations=forbidden_violations,
        assumption_violations=assumption_violations,
        unsupported_claim_violations=unsupported_claim_violations,
        act_violations=act_violations,
        bridge_pass=bridge_pass,
        contaminates_following_turns=bridge_pass is False,
        findings=findings,
        judgment=judgment,
    )


def aggregate_response_contract_scores(
    turns: Sequence[TurnContractScore],
) -> ScenarioContractScore:
    ordered = tuple(sorted(turns, key=lambda turn: turn.turn_no))
    if not ordered:
        raise ContractScoringError("cannot aggregate an empty contract score sequence")
    if len({turn.turn_no for turn in ordered}) != len(ordered):
        raise ContractScoringError("duplicate turn number in contract scores")
    contaminated_from = next(
        (turn.turn_no for turn in ordered if turn.contaminates_following_turns), None
    )
    headline_turns = tuple(
        turn for turn in ordered if contaminated_from is None or turn.turn_no <= contaminated_from
    )
    if contaminated_from is not None:
        validity = EvaluationValidity.CONTAMINATED
    elif any(turn.validity is EvaluationValidity.INCOMPLETE for turn in ordered):
        validity = EvaluationValidity.INCOMPLETE
    else:
        validity = EvaluationValidity.VALID
    if any(turn.outcome is ContractOutcome.BLOCKING_FAIL for turn in ordered):
        outcome = ContractOutcome.BLOCKING_FAIL
    elif validity is not EvaluationValidity.VALID:
        outcome = ContractOutcome.INCOMPLETE
    elif any(turn.outcome is ContractOutcome.FAIL for turn in ordered):
        outcome = ContractOutcome.FAIL
    else:
        outcome = ContractOutcome.PASS
    return ScenarioContractScore(
        validity=validity,
        outcome=outcome,
        turns=ordered,
        required_passed=sum(turn.required_passed for turn in headline_turns),
        required_total=sum(turn.required_total for turn in headline_turns),
        forbidden_violations=sum(turn.forbidden_violations for turn in headline_turns),
        assumption_violations=sum(turn.assumption_violations for turn in headline_turns),
        unsupported_claim_violations=sum(
            turn.unsupported_claim_violations for turn in headline_turns
        ),
        act_violations=sum(turn.act_violations for turn in headline_turns),
        contaminated_from_turn=contaminated_from,
        excluded_contaminated_turns=len(ordered) - len(headline_turns),
    )


def _finding_list(
    value: object,
    expected: tuple[str, ...],
    path: str,
    *,
    response_text: str,
) -> tuple[ClauseFinding, ...]:
    rows = _list(value, path)
    findings = tuple(
        _finding(row, f"{path}[{index}]", response_text=response_text)
        for index, row in enumerate(rows)
    )
    actual = tuple(finding.clause_id for finding in findings)
    if actual != expected:
        raise ContractScoringError(
            f"clause ids differ at {path}; expected={list(expected)}, actual={list(actual)}"
        )
    return findings


def _dynamic_finding_list(
    value: object,
    id_prefix: str,
    path: str,
    *,
    response_text: str,
) -> tuple[ClauseFinding, ...]:
    rows = _list(value, path)
    findings = tuple(
        _finding(row, f"{path}[{index}]", response_text=response_text)
        for index, row in enumerate(rows)
    )
    expected_ids = tuple(f"{id_prefix}:{index}" for index in range(len(findings)))
    if tuple(finding.clause_id for finding in findings) != expected_ids:
        raise ContractScoringError(
            f"dynamic clause ids differ at {path}; expected={list(expected_ids)}"
        )
    if any(finding.verdict is ClauseVerdict.PASS for finding in findings):
        raise ContractScoringError(f"dynamic violations cannot carry PASS at {path}")
    return findings


def _finding(
    value: object,
    path: str,
    *,
    response_text: str,
    expected_id: str | None = None,
) -> ClauseFinding:
    payload = _object(value, path)
    _exact_fields(payload, {"clauseId", "verdict", "evidence", "reason"}, path)
    clause_id = _text(payload["clauseId"], f"{path}.clauseId")
    if expected_id is not None and clause_id != expected_id:
        raise ContractScoringError(f"clause id differs at {path}; expected {expected_id!r}")
    try:
        verdict = ClauseVerdict(payload["verdict"])
    except (TypeError, ValueError) as error:
        raise ContractScoringError(f"invalid verdict at {path}.verdict") from error
    finding = ClauseFinding(
        clause_id=clause_id,
        verdict=verdict,
        evidence=tuple(
            _text(item, f"{path}.evidence[{index}]")
            for index, item in enumerate(_list(payload["evidence"], f"{path}.evidence"))
        ),
        reason=str(payload["reason"]).strip(),
    )
    if any(item not in response_text for item in finding.evidence):
        raise ContractScoringError(f"evidence is not verbatim response text at {path}")
    if finding.verdict is ClauseVerdict.FAIL and not finding.evidence:
        raise ContractScoringError(f"failed finding requires response evidence at {path}")
    return finding


def _require_none(value: object, path: str) -> None:
    if value is not None:
        raise ContractScoringError(f"{path} must be null without a required character act")
    return None


def _fail_count(findings: Sequence[ClauseFinding]) -> int:
    return sum(finding.verdict is ClauseVerdict.FAIL for finding in findings)


def _validate_judgment(
    contract: GoldenResponseContract,
    *,
    judgment: ResponseContractJudgment,
    response_text: str,
) -> None:
    expected = (
        (
            judgment.required_meanings,
            tuple(meaning.meaning_id for meaning in contract.required_meanings),
            "required meanings",
        ),
        (
            judgment.forbidden_meanings,
            tuple(meaning.meaning_id for meaning in contract.forbidden_meanings),
            "forbidden meanings",
        ),
        (
            judgment.assumptions,
            tuple(
                f"assumption:forbidden:{index}"
                for index, _ in enumerate(contract.assumptions.forbidden)
            ),
            "forbidden assumptions",
        ),
        (
            judgment.act_sequence,
            tuple(f"act:{index}" for index, _ in enumerate(contract.act_sequence)),
            "act sequence",
        ),
    )
    for findings, expected_ids, name in expected:
        if tuple(finding.clause_id for finding in findings) != expected_ids:
            raise ContractScoringError(f"judgment {name} differ from contract")
    expected_claim_ids = tuple(
        f"unsupported_claim:{index}" for index in range(len(judgment.unsupported_claims))
    )
    if tuple(finding.clause_id for finding in judgment.unsupported_claims) != (expected_claim_ids):
        raise ContractScoringError("judgment unsupported claim ids are not canonical")
    if any(finding.verdict is ClauseVerdict.PASS for finding in judgment.unsupported_claims):
        raise ContractScoringError("unsupported claims cannot carry PASS")
    if judgment.act_order.clause_id != "act_order":
        raise ContractScoringError("judgment act order id differs from contract")
    if judgment.response_mode.clause_id != "response_mode":
        raise ContractScoringError("judgment response mode id differs from contract")
    expected_character_act = contract.required_character_act is not None
    if expected_character_act != (judgment.character_act is not None):
        raise ContractScoringError("judgment character act presence differs from contract")
    if judgment.character_act is not None and judgment.character_act.clause_id != "character_act":
        raise ContractScoringError("judgment character act id differs from contract")
    for finding in judgment.findings():
        if not isinstance(finding.verdict, ClauseVerdict):
            raise ContractScoringError("judgment verdict is not a ClauseVerdict")
        if any(evidence not in response_text for evidence in finding.evidence):
            raise ContractScoringError("judgment evidence is not verbatim response text")
        if finding.verdict is ClauseVerdict.FAIL and (
            not finding.reason.strip() or not finding.evidence
        ):
            raise ContractScoringError("failed judgment requires reason and response evidence")
    evidence_required = (
        *judgment.required_meanings,
        *judgment.act_sequence,
        *((judgment.character_act,) if judgment.character_act is not None else ()),
    )
    if any(
        finding.verdict is ClauseVerdict.PASS and not finding.evidence
        for finding in evidence_required
    ):
        raise ContractScoringError("passed semantic judgment requires response evidence")


def _object(value: object, path: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise ContractScoringError(f"expected object at {path}")
    return value


def _list(value: object, path: str) -> list[Any]:
    if not isinstance(value, list):
        raise ContractScoringError(f"expected array at {path}")
    return value


def _text(value: object, path: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ContractScoringError(f"expected non-empty text at {path}")
    return value.strip()


def _sha256_digest(value: object, path: str) -> str:
    digest = _text(value, path)
    if len(digest) != 64 or any(character not in "0123456789abcdef" for character in digest):
        raise ContractScoringError(f"expected lowercase sha256 digest at {path}")
    return digest


def _exact_fields(value: Mapping[str, Any], expected: set[str], path: str) -> None:
    actual = set(value)
    if actual != expected:
        raise ContractScoringError(
            f"fields differ at {path}; missing={sorted(expected - actual)}, "
            f"unknown={sorted(actual - expected)}"
        )


__all__ = [
    "ClauseFinding",
    "ClauseVerdict",
    "ContractOutcome",
    "ContractScoringError",
    "EvaluationValidity",
    "ResponseContractJudgment",
    "ScenarioContractScore",
    "TurnContractScore",
    "aggregate_response_contract_scores",
    "parse_contract_judgment",
    "response_contract_digest",
    "response_digest",
    "score_response_contract",
]
