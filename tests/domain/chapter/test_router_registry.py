from relationship_quest_chat.domain.chapter.confess_router import CONFESS_ROUTER_VERSION
from relationship_quest_chat.domain.chapter.contract import TerminalActionType
from relationship_quest_chat.domain.chapter.mutual_interest_router import (
    MUTUAL_INTEREST_ROUTER_VERSION,
)
from relationship_quest_chat.domain.chapter.proposal_router import ProposalRoute
from relationship_quest_chat.domain.chapter.router_registry import router_for


def test_first_meeting_router_registered() -> None:
    router = router_for(TerminalActionType.USER_PROPOSE_ACTIVITY)
    decision = router.route("다음에 같이 뮤지컬 보러 가실래요?")
    assert decision.route is ProposalRoute.FINAL_PROPOSAL


def test_mutual_interest_router_registered() -> None:
    router = router_for(TerminalActionType.USER_CONFIRM_MUTUAL_INTEREST)
    assert router.version == MUTUAL_INTEREST_ROUTER_VERSION
    decision = router.route(
        "서윤 씨, 저 오늘 확실해졌어요. 서윤 씨한테 마음이 가요. 우리 더 자주 봐요."
    )
    assert decision.route is ProposalRoute.FINAL_PROPOSAL


def test_confess_router_registered() -> None:
    router = router_for(TerminalActionType.USER_CONFESS)
    assert router.version == CONFESS_ROUTER_VERSION
    decision = router.route("서윤 씨, 좋아해요. 저랑 사귀어 줄래요?")
    assert decision.route is ProposalRoute.FINAL_PROPOSAL


def test_every_terminal_action_type_has_a_registered_router() -> None:
    """The registry is the single lookup the runtime uses; a `TerminalActionType` with
    no entry would only fail at run time, inside a chapter."""
    for action in TerminalActionType:
        assert router_for(action) is not None
