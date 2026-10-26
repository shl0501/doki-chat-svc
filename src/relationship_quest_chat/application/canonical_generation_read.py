"""Bounded all-or-nothing reads of exact canonical generation results."""

from __future__ import annotations

from collections.abc import Mapping

from relationship_quest_chat.application.errors import RuntimeUseCaseError
from relationship_quest_chat.domain.generation_result_read import (
    CANONICAL_RESULT_ENVELOPE_RESERVE_BYTES,
    MAX_CANONICAL_RESULT_BYTES,
    MAX_CANONICAL_RESULTS,
)
from relationship_quest_chat.domain.generation_result_read import (
    generation_point_result_body as _generation_point_result_body,
)
from relationship_quest_chat.domain.generation_result_read import (
    generation_result_body as _generation_result_body,
)
from relationship_quest_chat.domain.turn_output import (
    GenerationResultSnapshot,
)
from relationship_quest_chat.ports.chapter_run_repository import (
    CanonicalGenerationResult,
    CanonicalResultsConflict,
    ChapterRunRepository,
    GenerationReference,
    validate_canonical_generation_request,
)


def generation_result_body(snapshot: GenerationResultSnapshot) -> dict[str, object]:
    try:
        return _generation_result_body(snapshot)
    except ValueError as exc:
        raise RuntimeUseCaseError(str(exc)) from exc


def generation_point_result_body(snapshot: GenerationResultSnapshot) -> dict[str, object]:
    try:
        return _generation_point_result_body(snapshot)
    except ValueError as exc:
        raise RuntimeUseCaseError(str(exc)) from exc


class CanonicalGenerationRead:
    def __init__(self, repository: ChapterRunRepository) -> None:
        self._repository = repository

    def read(
        self,
        references: tuple[GenerationReference, ...],
        *,
        user_id: str,
        deadline_monotonic: float,
    ) -> tuple[Mapping[str, object], ...]:
        validate_canonical_generation_request(
            references,
            user_id=user_id,
            deadline_monotonic=deadline_monotonic,
        )

        results = self._repository.canonical_generation_results(
            references,
            user_id=user_id,
            deadline_monotonic=float(deadline_monotonic),
        )
        if type(results) is not tuple or len(results) != len(references):
            raise CanonicalResultsConflict("repository returned a partial canonical batch")
        for requested, result in zip(references, results, strict=True):
            if not isinstance(result, CanonicalGenerationResult) or result.reference != requested:
                raise CanonicalResultsConflict("repository returned a reordered canonical batch")
            _validate_body(result.body, requested)
        return tuple(result.body for result in results)


def _validate_body(body: Mapping[str, object], reference: GenerationReference) -> None:
    expected = {
        "runId": reference.run_id,
        "clientMessageId": reference.client_message_id,
        "generationJobId": reference.generation_job_id,
        "attempt": reference.attempt,
        "executionMode": reference.execution_mode.value,
    }
    if any(body.get(name) != value for name, value in expected.items()):
        raise CanonicalResultsConflict("canonical result identity does not match reference")
    terminal = body.get("terminal")
    if not isinstance(terminal, Mapping):
        raise CanonicalResultsConflict("canonical READY result has no terminal")
    if terminal.get("eventId") != reference.terminal_event_id:
        raise CanonicalResultsConflict("canonical terminal does not match reference")
    data = terminal.get("data")
    if not isinstance(data, Mapping) or data.get("attempt") != reference.attempt:
        raise CanonicalResultsConflict("canonical terminal attempt does not match reference")
    ready = body.get("status") == "ready" and terminal.get("eventType") == "output_ready"
    committed_failure = (
        body.get("status") == "failed"
        and terminal.get("eventType") == "failed"
        and type(data.get("committedTurnNo")) is int
        and data["committedTurnNo"] == body.get("turnNo")
        and data["committedTurnNo"] >= 0
        and isinstance(data.get("segments"), list)
    )
    if not ready and not committed_failure:
        raise CanonicalResultsConflict("canonical result has no committed dialogue")


__all__ = [
    "CanonicalGenerationRead",
    "MAX_CANONICAL_RESULTS",
    "MAX_CANONICAL_RESULT_BYTES",
    "CANONICAL_RESULT_ENVELOPE_RESERVE_BYTES",
    "generation_point_result_body",
    "generation_result_body",
    "validate_canonical_generation_request",
]
