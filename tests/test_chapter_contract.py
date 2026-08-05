from __future__ import annotations

from relationship_quest_chat.domain.chapter.contract import (
    TerminalActionType,
    first_meeting_contract,
)
from relationship_quest_chat.domain.chapter.settlement import (
    FINAL_SETTLEMENT_METRIC_CATALOG_VERSION,
    FINAL_SETTLEMENT_RULE_SET_VERSION,
    FinalSettlementJudge,
)


def test_first_meeting_contract_mirrors_legacy_judge_constants() -> None:
    contract = first_meeting_contract()
    judge = FinalSettlementJudge()
    assert contract.gate_table.terminal_blockers == judge.terminal_blockers
    assert (
        contract.gate_table.min_positive_meaningful
        == judge.minimum_positive_meaningful_turns
    )
    assert (
        contract.gate_table.min_distinct_reasons
        == judge.minimum_distinct_positive_reasons
    )
    assert contract.settlement_rule_set_version == FINAL_SETTLEMENT_RULE_SET_VERSION
    assert contract.metric_catalog_version == FINAL_SETTLEMENT_METRIC_CATALOG_VERSION
    assert contract.terminal_action is TerminalActionType.USER_PROPOSE_ACTIVITY
