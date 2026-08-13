from __future__ import annotations

import re

from relationship_quest_chat.domain.chapter.proposal_router import (
    ProposalRoute,
    ProposalRouteDecision,
    split_sentences,
)

MUTUAL_INTEREST_ROUTER_VERSION = "first-date-confirm-router-v1"
MUTUAL_INTEREST_ROUTER_VERSION_V2 = "first-date-confirm-router-v2"

# PRD minimum semantic condition: current, explicit affection toward the character AND
# an explicit desire to keep seeing each other — both must be present in the same
# message. Any one signal alone (praise for the show, a question about the character's
# own taste, speculation) stays NORMAL_CHAT.
#
# 좋아서 / 마음에 들 and the drink-invite progression forms below were widened against
# the 2026-08-10 live-play fixtures ("전 서윤 씨가 좋아서 더 보고 싶거든요", "전 서윤
# 씨가 너무 마음에 들거든요. 술이나 한잔 어때요 담엔") — the class-2 vocabulary gaps
# that leaked two real confirmations to NORMAL_CHAT
# (docs/evaluations/poc-first-live-play-router-recall-20260810.md §8).
_AFFECTION = re.compile(
    r"(?:좋았어요|좋아요|좋아졌|좋아서|"
    r"마음\s*(?:이\s*)?(?:가요|가는|커요|커졌|생겼|있어요)|마음에\s*들|설레|확실해졌)"
)
_PROGRESS = re.compile(
    r"(?:더\s*자주|앞으로\s*(?:더|자주)|계속\s*(?:보고|만나|봐요)|"
    r"둘이\s*(?:더|자주|봐요)|또\s*만나요|만날래요|자주\s*봐요|더\s*보고\s*싶|"
    r"술\s*(?:이나|이라도)?\s*한\s*?잔\s*(?:하실래요|할래요|할까요|어때요|어떠세요))"
)
# Bare `볼래요` only counts as a progression ask when it ends a sentence — unanchored
# it would fire on embedded clauses. The original anchored it to the message end, the
# same defect class as ch1's invitation anchor: a softening sentence after the ask hid
# it from the router.
_PROGRESS_SENTENCE_END = re.compile(r"볼래요$")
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

    def __init__(self, *, character_display_name: str | None = None) -> None:
        self._character_display_name = character_display_name
        name_alternatives = (
            (character_display_name, character_display_name[1:])
            if character_display_name is not None and len(character_display_name) >= 3
            else (character_display_name,)
        )
        authored_names = "|".join(re.escape(name) for name in name_alternatives if name is not None)
        self._about_partner = (
            re.compile(
                rf"(?:{authored_names}|당신|너랑|너와|그쪽|"
                r"씨랑|씨와|같이\s*있으면)"
            )
            if character_display_name is not None
            else _ABOUT_PARTNER
        )

    @property
    def version(self) -> str:
        """Router version identifier."""
        return (
            MUTUAL_INTEREST_ROUTER_VERSION_V2
            if self._character_display_name is not None
            else MUTUAL_INTEREST_ROUTER_VERSION
        )

    def route(self, user_message: str) -> ProposalRouteDecision:
        message = user_message.strip()
        if not message:
            raise ValueError("user message must not be empty")
        progression = _PROGRESS.search(message) or any(
            _PROGRESS_SENTENCE_END.search(sentence) for sentence in split_sentences(message)
        )
        if progression and _AFFECTION.search(message) and self._about_partner.search(message):
            return ProposalRouteDecision(
                route=ProposalRoute.FINAL_PROPOSAL,
                activity=None,
                evidence=message,
            )
        return ProposalRouteDecision(route=ProposalRoute.NORMAL_CHAT)


__all__ = [
    "MUTUAL_INTEREST_ROUTER_VERSION",
    "MUTUAL_INTEREST_ROUTER_VERSION_V2",
    "MutualInterestConfirmRouter",
]
