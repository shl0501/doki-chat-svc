from __future__ import annotations

import re

from relationship_quest_chat.ports.author import ProviderUnconfigured
from relationship_quest_chat.ports.chapter_run_repository import (
    AssessmentBacklog,
    IdempotencyKeyReused,
    OpeningWindowClosed,
    TurnSuperseded,
)

__all__ = [
    "ApplicationError",
    "BoundedCallCapacityExceeded",
    "AssessmentBarrierTimeout",
    "AssessmentBacklog",
    "BadRequest",
    "CatalogUnresolvable",
    "ChapterNotActive",
    "ChapterNotAvailable",
    "ChapterNotInCharacter",
    "CharacterNotFound",
    "ChapterNotFound",
    "ContentNotPublished",
    "ContentReleaseInvalid",
    "GenerationFailure",
    "GenerationCapacityExceeded",
    "IdempotencyKeyReused",
    "LocaleNotAvailable",
    "LocaleSwitchIncompatible",
    "OpeningWindowClosed",
    "InvalidPagination",
    "ProviderUnconfigured",
    "RunNotFound",
    "RuntimeUseCaseError",
    "SafetyEvaluationFailed",
    "SafetyPolicyBlocked",
    "SessionCreateFailed",
    "TurnSuperseded",
]


class ApplicationError(Exception):
    """Use-case failure. The HTTP adapter maps the concrete subclass.

    Subclasses that replace a builtin (`KeyError`, `ValueError`, …) also inherit
    that builtin so existing `pytest.raises(KeyError)` callers keep working.
    """


class CharacterNotFound(ApplicationError, KeyError):
    """No published quest pointer for this character UID (existence hiding)."""


class ChapterNotFound(ApplicationError, KeyError):
    """The requested chapter UID is not a member of the selected release and character."""


class LocaleNotAvailable(ApplicationError, KeyError):
    """The chapter is a member of the release but has no content for the locale.

    Locale availability is judged by content existence only — the release either
    carries that chapter's language variant or it does not. There is no flag that
    turns a locale on.
    """


class LocaleSwitchIncompatible(ApplicationError):
    """The other locale copy differs in judgment contract or assessor pin.

    An open run may continue in another language only when both copies judge the
    same way; otherwise the run keeps its pinned language.
    """


class InvalidPagination(ApplicationError, ValueError):
    """The catalog limit or opaque cursor is invalid."""


class ContentNotPublished(ApplicationError):
    """No immutable content release has been published yet."""


class ContentReleaseInvalid(ApplicationError):
    """A published aggregate cannot be parsed into its typed runtime model."""


class RunNotFound(ApplicationError, KeyError):
    """No such run, or not this user's run (existence hiding)."""


class ChapterNotActive(ApplicationError, PermissionError):
    """The chapter run is not ACTIVE — a turn or finalize is rejected."""


class ChapterNotAvailable(ApplicationError, PermissionError):
    """The chapter card cannot be opened (locked, passed, or another session)."""


class BadRequest(ApplicationError, ValueError):
    """Caller-supplied create/session/carryover input is invalid."""


class ChapterNotInCharacter(BadRequest):
    """The canonical chapter UID is not bound by the selected character's Quest."""


class CatalogUnresolvable(ApplicationError):
    """Published catalog content cannot be interpreted."""


class SessionCreateFailed(ApplicationError, RuntimeError):
    """Session open failed after validation (archive or storage)."""


class RuntimeUseCaseError(ApplicationError, RuntimeError):
    """Turn/finalize operational failure. Maps to HTTP 400 RUNTIME_ERROR."""


class GenerationCapacityExceeded(ApplicationError):
    retry_after_seconds = 1


_PUBLIC_REASON_CODE = re.compile(r"[A-Z][A-Z0-9_]{0,63}\Z")


class SafetyPolicyBlocked(ApplicationError):
    """A deterministic policy blocked a request without retaining source text."""

    def __init__(self, reason_code: str) -> None:
        if _PUBLIC_REASON_CODE.fullmatch(reason_code) is None:
            raise ValueError("reason_code must be an uppercase token of at most 64 characters")
        self.reason_code = reason_code
        super().__init__("safety policy blocked")


class SafetyEvaluationFailed(ApplicationError):
    """Input safety could not be evaluated; its source failure is not public."""

    def __init__(self) -> None:
        super().__init__("safety evaluation failed")


class GenerationFailure(RuntimeError):
    """A split-pipeline call exhausted its one-shot repair and stayed invalid.

    `stage` names which role failed (`"DIALOGUE"` | `"FINAL_DIALOGUE"`) and `turn_unchanged`
    tells the caller whether anything was committed to the run's transcript before the failure —
    `True` for a dialogue-stage failure (nothing committed), `False` for a final
    dialogue failure (the proposal and settlement are already durable; the next
    `send_message` retries only the generation). Ordinary-turn assessments never fail
    in this call: they run in the assessment worker.
    """

    def __init__(self, *, stage: str, turn_unchanged: bool) -> None:
        self.stage = stage
        self.turn_unchanged = turn_unchanged
        super().__init__(
            f"split generation failed at stage={stage} (turn_unchanged={turn_unchanged})"
        )


class AssessmentBarrierTimeout(RuntimeError):
    """An assessment barrier gave up waiting for the outbox worker.

    Spec §6's barrier discipline: when the
    assessments a decision depends on have not landed, the decision is **not** made
    from an estimated state.

    `turn_unchanged` says what the client's message did before the wait, and the two
    barriers differ:

    * final proposal (default, `False`) — the proposal is already durable and the run
      stays RESOLVING, so a re-request resumes at the barrier rather than re-consuming
      the proposal;
    * beat resolution (`True`) — nothing was committed and the beat was deliberately
      **not** pinned (pinning is forward-only, so pinning on a lagging projection would
      permanently discard the user's selection). The same message may simply be sent
      again.
    """

    def __init__(
        self,
        *,
        run_id: str,
        cutoff_turn: int,
        assessed_through_turn: int,
        waited_seconds: float,
        turn_unchanged: bool = False,
    ) -> None:
        self.run_id = run_id
        self.cutoff_turn = cutoff_turn
        self.assessed_through_turn = assessed_through_turn
        self.waited_seconds = waited_seconds
        self.turn_unchanged = turn_unchanged
        super().__init__(
            f"assessment barrier timed out for {run_id} after {waited_seconds:.1f}s "
            f"(assessed through {assessed_through_turn}, cutoff {cutoff_turn})"
        )


class BoundedCallCapacityExceeded(RuntimeError):
    """Admission rejected before a synchronous operation was submitted."""

    retry_after_seconds = 1
