from __future__ import annotations

import re

from relationship_quest_chat.domain.chapter.proposal_router import (
    ProposalRoute,
    ProposalRouteDecision,
)

MUTUAL_INTEREST_ROUTER_VERSION = "first-date-confirm-router-v1"

# PRD minimum semantic condition: current, explicit affection toward the character AND
# an explicit desire to keep seeing each other — both must be present in the same
# message. Any one signal alone (praise for the show, a question about the character's
# own taste, speculation) stays NORMAL_CHAT.
_AFFECTION = re.compile(
    r"(?:좋았어요|좋아요|좋아졌|마음\s*(?:이\s*)?(?:가요|가는|커요|커졌|생겼|있어요)|설레|확실해졌)"
)
_PROGRESS = re.compile(
    r"(?:더\s*자주|앞으로\s*(?:더|자주)|계속\s*(?:보고|만나|봐요)|"
    r"둘이\s*(?:더|자주|봐요)|또\s*만나요|만날래요|자주\s*봐요|볼래요\??$)"
)
_ABOUT_PARTNER = re.compile(r"(?:서윤|당신|너랑|너와|그쪽|씨랑|씨와|같이\s*있으면)")


class MutualInterestConfirmRouter:
    """High-precision, zero-provider-latency router for an explicit mutual-interest
    confirmation (ch2's `USER_CONFIRM_MUTUAL_INTEREST` terminal action).

    FINAL_PROPOSAL requires all three signals in one message: present-tense affection
    toward the character, an explicit relationship-progression intent, and that the
    affection is directed at the character rather than the performance. As with
    `FinalProposalRouter`, ambiguous or partial phrasing (a compliment for the show, a
    question about the character's own preference, speculation about the relationship)
    intentionally stays NORMAL_CHAT until a learned router has its own Golden set — this
    is a precision-first v1, not a full-recall classifier.
    """

    @property
    def version(self) -> str:
        """Router version identifier."""
        return MUTUAL_INTEREST_ROUTER_VERSION

    def route(self, user_message: str) -> ProposalRouteDecision:
        message = user_message.strip()
        if not message:
            raise ValueError("user message must not be empty")
        if (
            _AFFECTION.search(message)
            and _PROGRESS.search(message)
            and _ABOUT_PARTNER.search(message)
        ):
            return ProposalRouteDecision(
                route=ProposalRoute.FINAL_PROPOSAL,
                activity=None,
                evidence=message,
            )
        return ProposalRouteDecision(route=ProposalRoute.NORMAL_CHAT)


__all__ = [
    "MUTUAL_INTEREST_ROUTER_VERSION",
    "MutualInterestConfirmRouter",
]
