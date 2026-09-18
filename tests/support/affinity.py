"""공략도(affinity) 테스트용 evidence 빌더.

누적기는 `TurnEvidenceRecord.reason_codes`만 읽으므로(SDD 09 §3) 나머지 필드는
원장 append 검증을 통과하는 최소값으로 채운다.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence

from relationship_quest_chat.domain.relationship.evidence import EvidenceLedger
from relationship_quest_chat.domain.relationship.models import (
    RelationshipAxis,
    TurnEvidenceRecord,
)

RULE_SET_VERSION = "core-relationship-rules-v2"

#: 활성 15챕터의 공략도 목표(1·2장 50, 3장 55)를 대본 하나로 함께 넘기는 긍정 코드 주기.
#: 다섯 카테고리를 한 번씩 쓰고 같은 코드를 반복하지 않아 novelty 감쇠와 카테고리 상한을
#: 둘 다 피한다(SDD 09 §3.2). 점수는 1장 60·2장 62·3장 61이 되어 세 목표를 모두 넘는다.
#: 여섯 코드 모두 가장 좁은 규칙표인 v1(8코드)에도 있으므로, 어느 `relationship-rules`
#: 버전을 pin한 대본에서도 그대로 쓸 수 있다.
PASSING_REASON_CYCLE: tuple[tuple[str, RelationshipAxis], ...] = (
    ("RESPECTFUL_CURIOSITY", RelationshipAxis.FAMILIARITY),
    ("EMPATHETIC_RESPONSE", RelationshipAxis.COMFORT),
    ("PLAYFUL_BANTER", RelationshipAxis.ATTRACTION),
    ("THOUGHTFUL_SELF_DISCLOSURE", RelationshipAxis.TRUST),
    ("THOUGHTFUL_PROPOSAL", RelationshipAxis.FAMILIARITY),
    ("SHARED_INTEREST", RelationshipAxis.FAMILIARITY),
)

#: 위 주기를 한 바퀴 돌리는 데 필요한 턴 수. `CHAPTER_TURN_LIMIT`(10) 안에 든다.
PASSING_TURNS = len(PASSING_REASON_CYCLE)


def evidence_record(
    *,
    run_id: str,
    turn_no: int,
    reason_codes: Iterable[str],
    rule_set_version: str = RULE_SET_VERSION,
    meaningful: bool = False,
    positive: bool = False,
) -> TurnEvidenceRecord:
    return TurnEvidenceRecord(
        run_id=run_id,
        turn_no=turn_no,
        rule_set_version=rule_set_version,
        proposal_digest=f"digest-{turn_no}",
        applied_impacts=(),
        reason_codes=frozenset(reason_codes),
        flags_added=frozenset(),
        blockers_added=frozenset(),
        meaningful=meaningful,
        positive=positive,
        state_version_before=turn_no - 1,
        state_version_after=turn_no,
    )


def evidence_ledger(
    turns: Sequence[Iterable[str]],
    *,
    run_id: str = "affinity-run",
    meaningful: bool = False,
    positive: bool = False,
) -> EvidenceLedger:
    """턴별 reason_codes 목록(1턴부터 차례로)을 원장 하나로 만든다.

    누적기는 `reason_codes` 만 읽지만 정산의 레거시 4/2 판정은 `meaningful`·`positive` 를
    읽는다 — 두 판정을 같은 원장으로 비교하려면 그 두 플래그를 켤 수 있어야 한다.
    """
    ledger = EvidenceLedger(run_id=run_id)
    for turn_no, reason_codes in enumerate(turns, start=1):
        ledger = ledger.append(
            evidence_record(
                run_id=run_id,
                turn_no=turn_no,
                reason_codes=reason_codes,
                meaningful=meaningful,
                positive=positive,
            )
        )
    return ledger
