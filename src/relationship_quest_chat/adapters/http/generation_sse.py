"""SSE encoding and durable generation-event streaming."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator, Mapping

from fastapi import Request

from relationship_quest_chat.adapters.http.service import RunStore
from relationship_quest_chat.domain.turn_output import (
    TERMINAL_GENERATION_EVENTS,
    GenerationStatus,
    TurnOutputEvent,
    public_generation_status,
)


def _json_value(value: object) -> object:
    if isinstance(value, Mapping):
        return {str(key): _json_value(item) for key, item in value.items()}
    if isinstance(value, tuple):
        return [_json_value(item) for item in value]
    if isinstance(value, list):
        return [_json_value(item) for item in value]
    return value


def encode_sse(event: str, payload: object, *, event_id: str | None = None) -> str:
    parts: list[str] = []
    if event_id is not None:
        parts.append(f"id: {event_id}")
    parts.append(f"event: {event}")
    parts.append(
        "data: "
        + json.dumps(_json_value(payload), ensure_ascii=False, separators=(",", ":"))
    )
    return "\n".join(parts) + "\n\n"


def generation_event_payload(event: TurnOutputEvent) -> dict[str, object]:
    payload: dict[str, object] = {
        "generationJobId": event.job_id,
        "runId": event.run_id,
        "turnNo": event.turn_no,
        **dict(event.payload),
    }
    if event.event_type == "accepted":
        raw = payload.get("status")
        if isinstance(raw, str):
            payload["status"] = public_generation_status(raw)
    return payload


def generation_event_frame(event: TurnOutputEvent) -> str:
    return encode_sse(
        event.event_type,
        generation_event_payload(event),
        event_id=str(event.event_id),
    )


def closes_generation_stream(
    store: RunStore,
    run_id: str,
    event: TurnOutputEvent,
    *,
    user_id: str,
) -> bool:
    if event.event_type not in {item.value for item in TERMINAL_GENERATION_EVENTS}:
        return False
    latest = store.latest_generation_job(run_id, user_id=user_id)
    if latest is None:
        return True
    return event.job_id == latest.job_id and latest.status in {
        GenerationStatus.READY,
        GenerationStatus.FAILED,
    }


async def durable_generation_stream(
    *,
    request: Request,
    store: RunStore,
    run_id: str,
    user_id: str,
    cursor: int,
    initial_events: tuple[TurnOutputEvent, ...],
    poll_seconds: float = 0.25,
) -> AsyncIterator[str]:
    pending = initial_events
    last_keepalive = asyncio.get_running_loop().time()
    while True:
        for event in pending:
            cursor = event.event_id
            yield generation_event_frame(event)
            if closes_generation_stream(store, run_id, event, user_id=user_id):
                return
        if await request.is_disconnected():
            return
        now = asyncio.get_running_loop().time()
        if now - last_keepalive >= 10:
            yield ": keepalive\n\n"
            last_keepalive = now
        await asyncio.sleep(poll_seconds)
        pending = await asyncio.to_thread(
            store.generation_events,
            run_id,
            user_id=user_id,
            after_event_id=cursor,
        )
