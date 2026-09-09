"""Bounded assessment retry decisions, independent of providers and persistence."""

from __future__ import annotations

import math
import random
from dataclasses import dataclass

from relationship_quest_chat.application.chapter_generation import SplitOutputInvalidAfterRepair
from relationship_quest_chat.application.errors import ContentReleaseInvalid
from relationship_quest_chat.ports.author import ProviderUnconfigured


class AssessmentRetryBudgetExpired(RuntimeError):
    """The durable retry epoch expired before an external request could start."""


@dataclass(frozen=True, slots=True)
class AssessmentFailureDecision:
    failure_kind: str
    retryable: bool
    retry_delay_seconds: float | None


def classify_assessment_failure(exc: BaseException) -> tuple[str, bool]:
    if isinstance(exc, ProviderUnconfigured):
        return "permanent", False
    if isinstance(exc, ContentReleaseInvalid):
        return "content_pin", False
    if isinstance(exc, SplitOutputInvalidAfterRepair):
        return "response_validation", True
    kind = getattr(exc, "failure_kind", None)
    if kind not in {
        "authentication",
        "invalid_request",
        "content_pin",
        "permanent",
        "client_4xx",
        "provider_5xx",
        "rate_limited",
        "timeout",
        "unknown",
        "transport",
        "server",
        "rate_limit",
        "capacity",
    }:
        kind = None
    if kind == "capacity":
        kind = "transport"
    retryable = getattr(exc, "retryable", None)
    if kind in {"authentication", "invalid_request", "content_pin", "permanent", "client_4xx"}:
        return kind, False
    if retryable is not None:
        return kind or "unknown", bool(retryable)
    if isinstance(exc, TimeoutError):
        return "timeout", True
    if isinstance(exc, OSError):
        return "transport", True
    # Legacy errors lack typed metadata. Retain bounded retries for compatibility.
    return kind or "unknown", True


@dataclass(frozen=True, slots=True)
class AssessmentRetryPolicy:
    max_attempts: int = 3
    base_seconds: float = 2
    max_delay_seconds: float = 60
    budget_seconds: float = 300

    def decide(
        self,
        exc: BaseException,
        *,
        attempts: int,
        elapsed_seconds: float,
        jitter: float | None = None,
    ) -> AssessmentFailureDecision:
        kind, retryable = classify_assessment_failure(exc)
        if not retryable or attempts >= self.max_attempts:
            return AssessmentFailureDecision(kind, retryable, None)
        # Equal-ish jitter retains a bounded floor, avoiding tight loops at zero jitter.
        jitter = random.random() if jitter is None else min(1.0, max(0.0, jitter))
        delay = min(self.max_delay_seconds, self.base_seconds * 2 ** min(30, attempts - 1))
        delay *= 0.8 + 0.2 * jitter
        retry_after = getattr(exc, "retry_after_seconds", None)
        if isinstance(retry_after, (int, float)) and math.isfinite(retry_after):
            delay = max(delay, retry_after)
        # Never truncate Retry-After and send early. Leave an explicit failed gap when
        # the server's minimum wait no longer fits inside the total retry epoch.
        if max(0.0, elapsed_seconds) + delay >= self.budget_seconds:
            return AssessmentFailureDecision(kind, retryable, None)
        return AssessmentFailureDecision(kind, retryable, delay)
