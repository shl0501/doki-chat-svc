from __future__ import annotations

from typing import Protocol

from relationship_quest_chat.domain.activity.models import ActivityDefinition
from relationship_quest_chat.domain.chapter.confess_router import ConfessRouter
from relationship_quest_chat.domain.chapter.contract import TerminalActionType
from relationship_quest_chat.domain.chapter.mutual_interest_router import (
    MutualInterestConfirmRouter,
)
from relationship_quest_chat.domain.chapter.proposal_router import (
    FinalProposalRouter,
    ProposalRouteDecision,
)


class TerminalActionRouter(Protocol):
    """Protocol for terminal action routers that classify user messages."""

    @property
    def version(self) -> str:
        """Router version identifier."""
        ...

    def route(self, user_message: str) -> ProposalRouteDecision:
        """Route a user message to determine if it triggers a terminal action."""
        ...


# Module-level registry of terminal action routers
_final_proposal_router = FinalProposalRouter()
_mutual_interest_router = MutualInterestConfirmRouter()
_confess_router = ConfessRouter()

ROUTER_REGISTRY: dict[TerminalActionType, TerminalActionRouter] = {
    TerminalActionType.USER_PROPOSE_ACTIVITY: _final_proposal_router,
    TerminalActionType.USER_CONFIRM_MUTUAL_INTEREST: _mutual_interest_router,
    TerminalActionType.USER_CONFESS: _confess_router,
}


def router_for(
    action: TerminalActionType,
    *,
    activity: ActivityDefinition | None = None,
    character_display_name: str | None = None,
) -> TerminalActionRouter:
    """Retrieve the registered router for a terminal action type.

    Raises:
        KeyError: If no router is registered for the given action type.
    """
    if action is TerminalActionType.USER_PROPOSE_ACTIVITY and activity is not None:
        return FinalProposalRouter(activity)
    if (
        action is TerminalActionType.USER_CONFIRM_MUTUAL_INTEREST
        and character_display_name is not None
    ):
        return MutualInterestConfirmRouter(character_display_name=character_display_name)
    return ROUTER_REGISTRY[action]


__all__ = [
    "TerminalActionRouter",
    "ROUTER_REGISTRY",
    "router_for",
]
