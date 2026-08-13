from __future__ import annotations

import re
from dataclasses import dataclass
from enum import StrEnum

from relationship_quest_chat.domain.activity.models import ActivityDefinition
from relationship_quest_chat.domain.objective.models import ObjectiveActivity

FINAL_PROPOSAL_ROUTER_VERSION = "first-meeting-final-proposal-router-v1"
ACTIVITY_INVITATION_ROUTER_VERSION = "activity-invitation-router-v2"


class ProposalRoute(StrEnum):
    NORMAL_CHAT = "NORMAL_CHAT"
    FINAL_PROPOSAL = "FINAL_PROPOSAL"


@dataclass(frozen=True, slots=True)
class ProposalRouteDecision:
    route: ProposalRoute
    activity: ObjectiveActivity | None = None
    evidence: str | None = None


_MUSICAL = re.compile(r"뮤지컬")
_SHARED_PARTICIPATION = re.compile(r"(?:같이|함께|저랑|저와|우리(?:\s*둘)?|데이트)")
# Anchored to the end of a *sentence* (see `split_sentences`), not the whole message:
# an invitation ending a sentence is an actual ask, while the same verb mid-sentence
# ("보러 가자고 했어요") is reported speech or speculation. v1 anchored to the message
# end, which misrouted the politeness pattern of appending a softening sentence after
# the ask ("…보러 가실래요? 서윤 씨와 좀더 이야기 해보고 싶네요") — 3/3 of the
# 2026-08-10 live-play proposals missed exactly this way
# (docs/evaluations/poc-first-live-play-router-recall-20260810.md §2).
_INVITATION_SENTENCE_END = re.compile(
    r"(?:보러\s*(?:가실래요|갈래요|갈까요|가요|가자)|"
    r"(?:보실래요|볼래요|볼까요|봐요|보자)|"
    r"뮤지컬(?:은|이)?\s*어때요|"
    r"볼\s*수\s*있을까요)$"
)

_SENTENCE_BOUNDARY = re.compile(r"[?!.~…\n]+")


def split_sentences(message: str) -> tuple[str, ...]:
    """Split a chat message into sentences for sentence-end anchored matching.

    Terminal punctuation is consumed by the split, so sentence-end patterns anchor
    with a bare `$`. Korean chat routinely omits the final period, which is why the
    message end itself also terminates a sentence.
    """
    return tuple(
        sentence
        for sentence in (part.strip() for part in _SENTENCE_BOUNDARY.split(message))
        if sentence
    )


class FinalProposalRouter:
    """High-precision, zero-provider-latency router for explicit musical invitations.

    Ambiguous references intentionally remain normal chat until a learned router has its own
    Golden set. A client can also send an explicit proposal action using the same route contract.

    Known residual risk, recorded rather than patched: sentence-end anchoring cannot see
    quotation marks, so a message quoting a complete invitation verbatim ("친구가 '저랑
    뮤지컬 보러 가실래요?'라더라") would misroute. No Golden turn or live-play utterance
    does this; the reported-speech form that actually occurs ("보러 가자고 했어요") stays
    NORMAL_CHAT because the invitation ending is conjugated away from the sentence end.
    """

    def __init__(self, activity: ActivityDefinition | None = None) -> None:
        self._activity = activity

    @property
    def version(self) -> str:
        """Router version identifier."""
        return (
            ACTIVITY_INVITATION_ROUTER_VERSION
            if self._activity is not None
            else FINAL_PROPOSAL_ROUTER_VERSION
        )

    def route(self, user_message: str) -> ProposalRouteDecision:
        message = user_message.strip()
        if not message:
            raise ValueError("user message must not be empty")
        if self._activity is not None:
            compact = _compact(message)
            sentences = tuple(_compact(sentence) for sentence in split_sentences(message))
            has_activity = any(_compact(token) in compact for token in self._activity.aliases)
            has_participation = any(
                _compact(token) in compact for token in self._activity.participation_terms
            )
            has_invitation = any(
                sentence.endswith(_compact(ending))
                for sentence in sentences
                for ending in self._activity.invitation_endings
            )
            if has_activity and has_participation and has_invitation:
                try:
                    objective_activity = ObjectiveActivity(self._activity.activity_id)
                except ValueError as exc:
                    raise ValueError(
                        f"unsupported objective activity: {self._activity.activity_id}"
                    ) from exc
                return ProposalRouteDecision(
                    route=ProposalRoute.FINAL_PROPOSAL,
                    activity=objective_activity,
                    evidence=message,
                )
            return ProposalRouteDecision(route=ProposalRoute.NORMAL_CHAT)
        if (
            _MUSICAL.search(message)
            and _SHARED_PARTICIPATION.search(message)
            and any(
                _INVITATION_SENTENCE_END.search(sentence) for sentence in split_sentences(message)
            )
        ):
            return ProposalRouteDecision(
                route=ProposalRoute.FINAL_PROPOSAL,
                activity=ObjectiveActivity.MUSICAL,
                evidence=message,
            )
        return ProposalRouteDecision(route=ProposalRoute.NORMAL_CHAT)


def _compact(value: str) -> str:
    """Safe authored-token normalization; definitions never carry executable regex."""

    return re.sub(r"\s+", "", value).casefold()


__all__ = [
    "FINAL_PROPOSAL_ROUTER_VERSION",
    "ACTIVITY_INVITATION_ROUTER_VERSION",
    "FinalProposalRouter",
    "ProposalRoute",
    "ProposalRouteDecision",
    "split_sentences",
]
