from relationship_quest_chat.domain.chapter.contract import TerminalActionType
from relationship_quest_chat.domain.chapter.proposal_router import ProposalRoute
from relationship_quest_chat.domain.chapter.router_registry import router_for


def test_first_meeting_router_registered() -> None:
    router = router_for(TerminalActionType.USER_PROPOSE_ACTIVITY)
    decision = router.route("다음에 같이 뮤지컬 보러 가실래요?")
    assert decision.route is ProposalRoute.FINAL_PROPOSAL
