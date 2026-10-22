"""Pure failure policy shared by inline and worker generation."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from relationship_quest_chat.application.chapter_generation import (
    SplitOutputInvalidAfterRepair,
)
from relationship_quest_chat.domain.chapter_output_contracts import (
    SplitOutputValidationError,
)
from relationship_quest_chat.ports.author import AuthorClientError, ProviderUnconfigured


class GenerationFailureAction(StrEnum):
    RETRY = "retry"
    FALLBACK = "fallback"
    FATAL = "fatal"


class GenerationStage(StrEnum):
    """Which generation role is failing.

    The public failure codes for invalid model output differ per stage:
    ordinary dialogue turns use the contract code `DIALOGUE_RESPONSE_INVALID`,
    while session openings use `OPENING_OUTPUT_INVALID`.
    """

    DIALOGUE = "dialogue"
    OPENING = "opening"


_OUTPUT_INVALID_CODES = {
    GenerationStage.DIALOGUE: "DIALOGUE_RESPONSE_INVALID",
    GenerationStage.OPENING: "OPENING_OUTPUT_INVALID",
}

_INVARIANT_CODES = {
    GenerationStage.DIALOGUE: "DIALOGUE_RESPONSE_INVALID",
    GenerationStage.OPENING: "OPENING_INVARIANT_FAILED",
}


@dataclass(frozen=True, slots=True)
class GenerationFailure:
    action: GenerationFailureAction
    code: str
    failure_kind: str

    @property
    def retryable(self) -> bool:
        return self.action is GenerationFailureAction.RETRY


def classify_generation_failure(
    error: BaseException,
    *,
    stage: GenerationStage = GenerationStage.DIALOGUE,
) -> GenerationFailure:
    """Classify without inspecting or returning exception messages."""

    if isinstance(error, (SplitOutputValidationError, SplitOutputInvalidAfterRepair)):
        return GenerationFailure(
            GenerationFailureAction.FALLBACK,
            _OUTPUT_INVALID_CODES[stage],
            "permanent",
        )
    if isinstance(error, ProviderUnconfigured):
        return GenerationFailure(
            GenerationFailureAction.FALLBACK,
            "PROVIDER_UNCONFIGURED",
            "permanent",
        )

    status = _status_code(error)
    if isinstance(error, TimeoutError) or status == 408:
        return GenerationFailure(
            GenerationFailureAction.RETRY,
            "PROVIDER_TIMEOUT",
            "timeout",
        )
    if status == 429:
        return GenerationFailure(
            GenerationFailureAction.RETRY,
            "PROVIDER_RATE_LIMITED",
            "rate_limited",
        )
    if isinstance(status, int) and status >= 500:
        return GenerationFailure(
            GenerationFailureAction.RETRY,
            "PROVIDER_UNAVAILABLE",
            "provider_5xx",
        )

    retryable = getattr(error, "retryable", None)
    if isinstance(error, AuthorClientError) and retryable is True:
        return GenerationFailure(
            GenerationFailureAction.RETRY,
            "PROVIDER_UNAVAILABLE",
            "unknown",
        )
    if (
        retryable is False
        or "Permanent" in type(error).__name__
        or (isinstance(status, int) and 400 <= status < 500)
    ):
        return GenerationFailure(
            GenerationFailureAction.FALLBACK,
            "PROVIDER_REQUEST_REJECTED",
            "client_4xx" if isinstance(status, int) else "permanent",
        )
    if isinstance(error, AuthorClientError):
        return GenerationFailure(
            GenerationFailureAction.RETRY,
            "PROVIDER_UNAVAILABLE",
            "unknown",
        )
    if isinstance(error, ValueError):
        return GenerationFailure(
            GenerationFailureAction.FATAL,
            _OUTPUT_INVALID_CODES[stage],
            "permanent",
        )
    return GenerationFailure(
        GenerationFailureAction.FATAL,
        _INVARIANT_CODES[stage],
        "unknown",
    )


def _status_code(error: BaseException) -> int | None:
    current: BaseException | None = error
    visited: set[int] = set()
    while current is not None and id(current) not in visited:
        visited.add(id(current))
        status = getattr(current, "status_code", None)
        if isinstance(status, int) and not isinstance(status, bool):
            return status
        current = current.__cause__
    return None


__all__ = [
    "GenerationFailure",
    "GenerationFailureAction",
    "GenerationStage",
    "classify_application_failure",
    "classify_generation_failure",
]


def classify_application_failure(error: BaseException) -> GenerationFailure:
    """서비스 자체 전제가 깨진 실패 — 콘텐츠 pin·run 상태·저장소 불변식.

    공급사 실패와 달리 다시 보내도 같은 결과라 재시도하지 않는다(FATAL). 코드는 HTTP 오류와
    같은 이름을 써서 어느 창구로 보든 같은 원인이 같은 이름으로 보이게 한다. 예외 메시지는
    싣지 않는다.
    """

    from relationship_quest_chat.application.errors import (
        ChapterNotActive,
        ContentReleaseInvalid,
        RunNotFound,
    )
    from relationship_quest_chat.ports.chapter_run_repository import ChapterRepositoryError

    fatal = GenerationFailureAction.FATAL
    if isinstance(error, ContentReleaseInvalid):
        return GenerationFailure(fatal, "CONTENT_RELEASE_INVALID", "content_pin")
    if isinstance(error, ChapterRepositoryError):
        return GenerationFailure(fatal, "GENERATION_STATE_INVALID", "persistence")
    if isinstance(error, ChapterNotActive):
        return GenerationFailure(fatal, "CHAPTER_NOT_ACTIVE", "permanent")
    if isinstance(error, RunNotFound):
        return GenerationFailure(fatal, "RUN_NOT_FOUND", "permanent")
    return GenerationFailure(fatal, "GENERATION_PRECONDITION_FAILED", "permanent")
