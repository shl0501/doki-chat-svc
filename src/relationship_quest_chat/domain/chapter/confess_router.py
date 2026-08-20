from __future__ import annotations

import re

from relationship_quest_chat.domain.chapter.proposal_router import (
    ProposalRoute,
    ProposalRouteDecision,
)

CONFESS_ROUTER_VERSION = "some-date-confess-router-v1"

# PRD minimum semantic condition for ch3's `USER_CONFESS`: present, first-person
# affection toward the character AND an explicit ask to become a couple — both in the
# same message. Either alone stays NORMAL_CHAT: in a FLIRTING chapter warmth is the
# ordinary register ("서윤 씨 얘기 들을 때가 좋아요"), and talking *about* relationships
# is not entering one.
# The 반하다 family (반했어 / 반한 거 같아 / 반해서 / 반해 버렸어) was widened against
# the 2026-08-10 live-play fixture "우리 사귈래? 너한테 반한거 같아" — a banmal
# confession that leaked to NORMAL_CHAT and so ended in a 15-turn timeout instead of
# the DECLINE ending the settlement would have spoken
# (docs/evaluations/poc-live-user-test-20260810.md, run_0fdc6be859ae). Residual risk in
# the same class as the 사귀 note above: 반하다 also conjugates in the contrast/violate
# sense ("이에 반해서", "뜻에 반했다"), so the relationship-ask conjunction is what
# keeps those out — no Golden turn pairs a contrast-반하다 with 사귀/연인.
_AFFECTION = re.compile(
    r"(?:좋아해요|좋아합니다|좋아해|좋아하는\s*것\s*같아요|좋아졌어요|"
    r"씨가\s*좋아요|마음\s*(?:이\s*)?(?:있어요|있습니다|가요|커요)|"
    r"반했|반한\s*(?:거|것)|반해\s*버|반해서)"
)
# 사귀/사귈 covers every dataset phrasing of the ask (사귀어 줄래요 / 사귀어 주세요 /
# 사귀어요 / 사귈래요 / 사귀는 건 어때요 / 사귀죠). `yajang_no_tsd_fail_09` is the one
# terminal utterance that never uses the verb — "우리 연인으로 만나요" — so 연인 in a
# relationship-forming form is the second alternative. Bare 연인 is deliberately not
# accepted: "연인 같은 사이" or a third-person mention of someone else's 연인 is not an
# ask.
_RELATIONSHIP_ASK = re.compile(r"(?:사귀|사귈|연인(?:으로|이고|이\s*되|\s*하고))")


class ConfessRouter:
    """High-precision, zero-provider-latency router for an explicit love confession
    (ch3's `USER_CONFESS` terminal action).

    Like `FinalProposalRouter` and `MutualInterestConfirmRouter`, this is a
    precision-first v1, not a full-recall classifier: elliptical, pronoun-only, or
    indirect confessions ("우리 이제 그만 친구 하죠?") intentionally stay NORMAL_CHAT
    until a learned router has its own Golden set. Recall is only widened against a
    dataset (CLAUDE.md §9-1), never speculatively.

    Known residual risk, recorded rather than patched: the ask signal accepts 사귀 in
    any context, so a hypothetical message that both expresses affection and asks about
    *making friends* ("사람 사귀는 게 어려워요") in one breath would misroute. No turn in
    `core-some-date-golden-v0.2.0` does this, so narrowing it now would be speculative.
    """

    @property
    def version(self) -> str:
        """Router version identifier."""
        return CONFESS_ROUTER_VERSION

    def route(self, user_message: str) -> ProposalRouteDecision:
        message = user_message.strip()
        if not message:
            raise ValueError("user message must not be empty")
        if _AFFECTION.search(message) and _RELATIONSHIP_ASK.search(message):
            return ProposalRouteDecision(
                route=ProposalRoute.FINAL_PROPOSAL,
                # A confession negotiates no activity: ch1's `ObjectiveActivity` field
                # has no ch3 analogue (`some_date_contract(...).objective_activity is None`).
                activity=None,
                evidence=message,
            )
        return ProposalRouteDecision(route=ProposalRoute.NORMAL_CHAT)


__all__ = [
    "CONFESS_ROUTER_VERSION",
    "ConfessRouter",
]
