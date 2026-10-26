"""Pure serialization of persisted generation-result domain values."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime

from relationship_quest_chat.domain.turn_output import (
    GenerationResultSnapshot,
    public_generation_status,
)

MAX_CANONICAL_RESULTS = 20
MAX_CANONICAL_RESULT_BYTES = 48 * 1024
CANONICAL_RESULT_ENVELOPE_RESERVE_BYTES = 4 * 1024


def generation_result_body(snapshot: GenerationResultSnapshot) -> dict[str, object]:
    """Serialize the point and batch result contract from the same persisted snapshot."""

    job = snapshot.job
    terminal = snapshot.terminal
    terminal_body: dict[str, object] | None = None
    if terminal is not None:
        data = _plain_json(terminal.payload)
        if terminal.event_type == "failed" and job.committed_turn_no is not None:
            data = dict(data) | {
                "committedTurnNo": job.committed_turn_no,
                "segments": [
                    {"segmentId": segment.segment_id, "text": segment.text}
                    for segment in job.committed_segments
                ],
            }
        terminal_body = {
            "eventId": terminal.event_id,
            "eventType": terminal.event_type,
            "occurredAt": _occurred_at(terminal.created_at),
            "data": data,
        }
    return {
        "runId": job.run_id,
        "clientMessageId": job.client_message_id,
        "generationJobId": job.job_id,
        "turnNo": job.turn_no,
        "attempt": job.attempts,
        "executionMode": job.execution_mode.value,
        "status": public_generation_status(job.status).lower(),
        "userMessage": None if job.turn_no == 0 else job.user_text,
        "terminal": terminal_body,
    }


def generation_point_result_body(snapshot: GenerationResultSnapshot) -> dict[str, object]:
    """The single-message read (`GET …/generation` and the fence response).

    Adds `userMessageFingerprint` to the shared body. A fingerprint-only fenced job
    stores `userMessage == ""`, so the caller matches the message by this digest.
    The batch contract keeps the shared body unchanged; its reader checks exact keys.
    """

    return generation_result_body(snapshot) | {
        "userMessageFingerprint": snapshot.job.message_fingerprint()
    }


def _occurred_at(value: datetime | float | None) -> str:
    if isinstance(value, datetime):
        resolved = value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        resolved = datetime.fromtimestamp(value, tz=UTC)
    else:
        raise ValueError("terminal generation event has no persisted creation time")
    return resolved.isoformat()


def _plain_json(value: object) -> object:
    if isinstance(value, Mapping):
        return {str(key): _plain_json(item) for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [_plain_json(item) for item in value]
    return value
