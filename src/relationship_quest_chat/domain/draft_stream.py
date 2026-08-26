"""Transport-neutral events for ephemeral generated-draft streaming."""

from __future__ import annotations

import json
from dataclasses import dataclass
from enum import StrEnum

DRAFT_EVENT_SCHEMA_VERSION = "rqc-draft-event-v1"
DRAFT_NOTIFY_CHANNEL = "rqc_draft_events_v1"
MAX_DRAFT_NOTIFY_PAYLOAD_BYTES = 7_000


class DraftResetReason(StrEnum):
    GENERATION_RETRY = "GENERATION_RETRY"
    WORKER_RECLAIMED = "WORKER_RECLAIMED"
    STREAM_GAP = "STREAM_GAP"
    OUTPUT_REJECTED = "OUTPUT_REJECTED"


def _validate_identifier(value: object, field_name: str) -> None:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field_name} must not be empty")


def _validate_non_negative_int(value: object, field_name: str) -> None:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"{field_name} must be a non-negative integer")


@dataclass(frozen=True, slots=True)
class DraftDelta:
    generation_job_id: str
    run_id: str
    turn_no: int
    draft_id: str
    seq: int
    text: str
    published_at_unix_ms: int

    def __post_init__(self) -> None:
        _validate_identifier(self.generation_job_id, "generation_job_id")
        _validate_identifier(self.run_id, "run_id")
        _validate_identifier(self.draft_id, "draft_id")
        if isinstance(self.turn_no, bool) or not isinstance(self.turn_no, int) or self.turn_no < 1:
            raise ValueError("turn_no must be a positive integer")
        _validate_non_negative_int(self.seq, "seq")
        if not isinstance(self.text, str) or not self.text:
            raise ValueError("text must not be empty")
        _validate_non_negative_int(self.published_at_unix_ms, "published_at_unix_ms")


@dataclass(frozen=True, slots=True)
class DraftReset:
    generation_job_id: str
    run_id: str
    turn_no: int
    discarded_draft_id: str
    reason_code: DraftResetReason
    published_at_unix_ms: int

    def __post_init__(self) -> None:
        _validate_identifier(self.generation_job_id, "generation_job_id")
        _validate_identifier(self.run_id, "run_id")
        _validate_identifier(self.discarded_draft_id, "discarded_draft_id")
        if isinstance(self.turn_no, bool) or not isinstance(self.turn_no, int) or self.turn_no < 1:
            raise ValueError("turn_no must be a positive integer")
        if not isinstance(self.reason_code, DraftResetReason):
            raise ValueError("reason_code must be a DraftResetReason")
        _validate_non_negative_int(self.published_at_unix_ms, "published_at_unix_ms")


type DraftEvent = DraftDelta | DraftReset


def encode_draft_event(event: DraftEvent) -> str:
    if isinstance(event, DraftDelta):
        payload = {
            "schemaVersion": DRAFT_EVENT_SCHEMA_VERSION,
            "event": "draft_delta",
            "generationJobId": event.generation_job_id,
            "runId": event.run_id,
            "turnNo": event.turn_no,
            "draftId": event.draft_id,
            "seq": event.seq,
            "text": event.text,
            "publishedAtUnixMs": event.published_at_unix_ms,
        }
    elif isinstance(event, DraftReset):
        payload = {
            "schemaVersion": DRAFT_EVENT_SCHEMA_VERSION,
            "event": "draft_reset",
            "generationJobId": event.generation_job_id,
            "runId": event.run_id,
            "turnNo": event.turn_no,
            "discardedDraftId": event.discarded_draft_id,
            "reasonCode": event.reason_code.value,
            "publishedAtUnixMs": event.published_at_unix_ms,
        }
    else:
        raise TypeError("event must be a draft event")
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":"))


def _reject_duplicate_keys(pairs: list[tuple[str, object]]) -> dict[str, object]:
    payload: dict[str, object] = {}
    for key, value in pairs:
        if key in payload:
            raise ValueError("duplicate JSON object key")
        payload[key] = value
    return payload


def _decode_draft_delta(payload: dict[str, object]) -> DraftDelta:
    expected_keys = {
        "schemaVersion",
        "event",
        "generationJobId",
        "runId",
        "turnNo",
        "draftId",
        "seq",
        "text",
        "publishedAtUnixMs",
    }
    if set(payload) != expected_keys:
        raise ValueError("unexpected draft delta keys")
    return DraftDelta(
        generation_job_id=payload["generationJobId"],  # type: ignore[arg-type]
        run_id=payload["runId"],  # type: ignore[arg-type]
        turn_no=payload["turnNo"],  # type: ignore[arg-type]
        draft_id=payload["draftId"],  # type: ignore[arg-type]
        seq=payload["seq"],  # type: ignore[arg-type]
        text=payload["text"],  # type: ignore[arg-type]
        published_at_unix_ms=payload["publishedAtUnixMs"],  # type: ignore[arg-type]
    )


def _decode_draft_reset(payload: dict[str, object]) -> DraftReset:
    expected_keys = {
        "schemaVersion",
        "event",
        "generationJobId",
        "runId",
        "turnNo",
        "discardedDraftId",
        "reasonCode",
        "publishedAtUnixMs",
    }
    if set(payload) != expected_keys:
        raise ValueError("unexpected draft reset keys")
    return DraftReset(
        generation_job_id=payload["generationJobId"],  # type: ignore[arg-type]
        run_id=payload["runId"],  # type: ignore[arg-type]
        turn_no=payload["turnNo"],  # type: ignore[arg-type]
        discarded_draft_id=payload["discardedDraftId"],  # type: ignore[arg-type]
        reason_code=DraftResetReason(payload["reasonCode"]),  # type: ignore[arg-type]
        published_at_unix_ms=payload["publishedAtUnixMs"],  # type: ignore[arg-type]
    )


def decode_draft_event(raw: str) -> DraftEvent:
    try:
        if not isinstance(raw, str):
            raise ValueError("raw payload must be a string")
        payload = json.loads(raw, object_pairs_hook=_reject_duplicate_keys)
        if not isinstance(payload, dict):
            raise ValueError("draft event must be a JSON object")
        if payload.get("schemaVersion") != DRAFT_EVENT_SCHEMA_VERSION:
            raise ValueError("unexpected draft event schema")
        event_type = payload.get("event")
        if event_type == "draft_delta":
            return _decode_draft_delta(payload)
        if event_type == "draft_reset":
            return _decode_draft_reset(payload)
        raise ValueError("unexpected draft event type")
    except Exception:
        raise ValueError("invalid draft event payload") from None
