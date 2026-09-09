"""SSE encoding and durable generation-event streaming."""

from __future__ import annotations

import asyncio
import json
import logging
import time
from collections.abc import AsyncIterator, Mapping
from contextlib import aclosing

from fastapi import Request
from starlette.responses import StreamingResponse

from relationship_quest_chat.adapters.http.draft_stream import (
    DraftStreamGap,
    DraftSubscription,
)
from relationship_quest_chat.adapters.http.service import RunStore
from relationship_quest_chat.application.inline_generation import InlineGenerationSession
from relationship_quest_chat.domain.draft_stream import DraftDelta, DraftEvent
from relationship_quest_chat.domain.turn_output import (
    TERMINAL_GENERATION_EVENTS,
    GenerationStatus,
    TurnOutputEvent,
    public_generation_status,
)
from relationship_quest_chat.operations.events import emit_operational_event

LOGGER = logging.getLogger("relationship_quest_chat.adapters.http.generation_sse")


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
        "data: " + json.dumps(_json_value(payload), ensure_ascii=False, separators=(",", ":"))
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


async def inline_generation_stream(
    *, request: Request, session: InlineGenerationSession
) -> AsyncIterator[str]:
    async with aclosing(session.events()) as events:
        try:
            async for item in events:
                if await request.is_disconnected():
                    return
                if item.comment is not None:
                    yield f": {item.comment}\n\n"
                elif item.durable is not None:
                    yield generation_event_frame(item.durable)
                elif item.event is not None:
                    yield encode_sse(item.event, item.payload or {})

        finally:
            await session.aclose()


class InlineStreamingResponse(StreamingResponse):
    """Own cleanup even when ASGI 2.4 send fails outside the body iterator."""

    def __init__(self, session: InlineGenerationSession, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._session = session

    async def _owned_send(self, send, message) -> bool:
        subscription = self._session._subscription
        sending = asyncio.create_task(send(message))
        detached = asyncio.create_task(subscription.closed.wait())
        try:
            done, _ = await asyncio.wait(
                {sending, detached},
                timeout=self._session._service._observer_write_timeout,
                return_when=asyncio.FIRST_COMPLETED,
            )
            if sending in done:
                await sending
                return True
            subscription.detach("send_timeout" if not done else "observer_detached")
            return False
        finally:
            for task in (sending, detached):
                if not task.done():
                    task.cancel()
            # Keep the in-flight frame reserved until the transport releases it.
            await asyncio.gather(sending, detached, return_exceptions=True)

    async def stream_response(self, send):
        if not getattr(self._session, "process_owned", False):
            await super().stream_response(send)
            return
        if not await self._owned_send(
            send,
            {
                "type": "http.response.start",
                "status": self.status_code,
                "headers": self.raw_headers,
            },
        ):
            return
        async for chunk in self.body_iterator:
            if not isinstance(chunk, (bytes, memoryview)):
                chunk = chunk.encode(self.charset)
            if not await self._owned_send(
                send,
                {
                    "type": "http.response.body",
                    "body": chunk,
                    "more_body": True,
                },
            ):
                return
        # The iterator closes its subscription on normal exhaustion. Final send
        # still has a deadline, but must not race that normal closed signal.
        try:
            async with asyncio.timeout(self._session._service._observer_write_timeout):
                await send({"type": "http.response.body", "body": b"", "more_body": False})
        except TimeoutError:
            return

    async def __call__(self, scope, receive, send):
        try:
            await super().__call__(scope, receive, send)
        finally:
            try:
                await self._session.aclose()
            finally:
                closer = getattr(self.body_iterator, "aclose", None)
                if callable(closer):
                    await closer()


def draft_event_frame(event: DraftEvent) -> str:
    if isinstance(event, DraftDelta):
        payload = {
            "generationJobId": event.generation_job_id,
            "runId": event.run_id,
            "turnNo": event.turn_no,
            "draftId": event.draft_id,
            "seq": event.seq,
            "text": event.text,
        }
        return encode_sse("draft_delta", payload)
    payload = {
        "generationJobId": event.generation_job_id,
        "runId": event.run_id,
        "turnNo": event.turn_no,
        "discardedDraftId": event.discarded_draft_id,
        "reasonCode": event.reason_code.value,
    }
    return encode_sse("draft_reset", payload)


def stream_gap_frame(gap: DraftStreamGap, accepted_event: TurnOutputEvent) -> str:
    return encode_sse(
        "draft_reset",
        {
            "generationJobId": accepted_event.job_id,
            "runId": accepted_event.run_id,
            "turnNo": accepted_event.turn_no,
            "discardedDraftId": gap.discarded_draft_id,
            "reasonCode": "STREAM_GAP",
        },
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
    return (
        event.job_id == latest.job_id
        and event.payload.get("attempt") == latest.attempts
        and latest.status
        in {
            GenerationStatus.READY,
            GenerationStatus.FAILED,
        }
    )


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


async def live_generation_stream(
    *,
    request: Request,
    store: RunStore,
    subscription: DraftSubscription,
    run_id: str,
    user_id: str,
    accepted_event: TurnOutputEvent,
    request_started: float,
    poll_seconds: float = 0.25,
) -> AsyncIterator[str]:
    job_id = accepted_event.job_id
    cursor = accepted_event.event_id
    loop = asyncio.get_running_loop()
    next_poll = loop.time() + poll_seconds
    last_keepalive = loop.time()
    live_enabled = True
    active_draft_id: str | None = None
    expected_seq = 0
    discarded_draft_ids: set[str] = set()
    first_draft_yielded = False

    def first_draft_frame(item: DraftDelta) -> str:
        nonlocal first_draft_yielded
        if not first_draft_yielded:
            first_draft_yielded = True
            end_to_end_ms = min(
                86_400_000,
                max(0, round((time.monotonic() - request_started) * 1000)),
            )
            transport_ms = min(
                86_400_000,
                max(0, time.time_ns() // 1_000_000 - item.published_at_unix_ms),
            )
            emit_operational_event(
                LOGGER,
                "generation.draft.first_yielded",
                role="api",
                runId=item.run_id,
                jobId=item.generation_job_id,
                latencyMs=end_to_end_ms,
                transportLatencyMs=transport_ms,
            )
        return draft_event_frame(item)

    try:
        yield generation_event_frame(accepted_event)
        while True:
            if await request.is_disconnected():
                return
            now = loop.time()
            if now >= next_poll:
                pending = await asyncio.to_thread(
                    store.generation_events,
                    run_id,
                    user_id=user_id,
                    after_event_id=cursor,
                )
                next_poll = loop.time() + poll_seconds
                for event in pending:
                    cursor = event.event_id
                    if event.job_id != job_id:
                        continue
                    if event.event_type in {item.value for item in TERMINAL_GENERATION_EVENTS}:
                        subscription.close()
                        yield generation_event_frame(event)
                        return
                    yield generation_event_frame(event)

            if live_enabled:
                item: DraftEvent | DraftStreamGap | None = None
                try:
                    item = await asyncio.wait_for(
                        subscription.get(),
                        timeout=max(0.0, next_poll - loop.time()),
                    )
                except TimeoutError:
                    pass
                if isinstance(item, DraftStreamGap):
                    live_enabled = False
                    subscription.close()
                    yield stream_gap_frame(item, accepted_event)
                elif item is not None and item.generation_job_id == job_id:
                    if isinstance(item, DraftDelta):
                        if item.draft_id in discarded_draft_ids:
                            pass
                        elif active_draft_id is None:
                            if item.seq != 0:
                                live_enabled = False
                                subscription.close()
                                yield stream_gap_frame(
                                    DraftStreamGap(discarded_draft_id=item.draft_id),
                                    accepted_event,
                                )
                            else:
                                active_draft_id = item.draft_id
                                expected_seq = 1
                                yield first_draft_frame(item)
                        elif item.draft_id != active_draft_id:
                            if item.seq != 0:
                                live_enabled = False
                                subscription.close()
                                yield stream_gap_frame(
                                    DraftStreamGap(
                                        discarded_draft_id=active_draft_id or item.draft_id
                                    ),
                                    accepted_event,
                                )
                            else:
                                discarded_draft_ids.add(active_draft_id)
                                active_draft_id = item.draft_id
                                expected_seq = 1
                                yield first_draft_frame(item)
                        elif item.seq < expected_seq:
                            pass
                        elif item.seq > expected_seq:
                            live_enabled = False
                            subscription.close()
                            yield stream_gap_frame(
                                DraftStreamGap(discarded_draft_id=active_draft_id or item.draft_id),
                                accepted_event,
                            )
                        else:
                            expected_seq += 1
                            yield first_draft_frame(item)
                    else:
                        discarded_draft_ids.add(item.discarded_draft_id)
                        if item.discarded_draft_id == active_draft_id:
                            active_draft_id = None
                            expected_seq = 0
                        yield draft_event_frame(item)
            else:
                await asyncio.sleep(max(0.0, next_poll - loop.time()))

            now = loop.time()
            if now - last_keepalive >= 10:
                yield ": keepalive\n\n"
                last_keepalive = now
    finally:
        subscription.close()
