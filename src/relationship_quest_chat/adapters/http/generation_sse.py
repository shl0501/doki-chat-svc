"""SSE encoding and durable generation-event streaming."""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import AsyncIterator, Mapping
from contextlib import aclosing

from fastapi import Request
from starlette.responses import StreamingResponse

from relationship_quest_chat.adapters.http.service import RunStore
from relationship_quest_chat.application.inline_generation import InlineGenerationSession
from relationship_quest_chat.domain.turn_output import (
    TERMINAL_GENERATION_EVENTS,
    GenerationStatus,
    TurnOutputEvent,
    public_generation_status,
)

LOGGER = logging.getLogger("relationship_quest_chat.adapters.http.generation_sse")

#: 종단 이벤트를 흘린 뒤 이 턴의 칩을 기다리는 상한(초).
#: 이 저장소 어디에도 앱이나 api-svc가 Last-Event-ID로 다시 붙는다는 증거가 없다. 그래서
#: 끊고 재접속하기를 기대하는 대신 잠깐 붙들고 있는 쪽을 기본으로 둔다. 0 이하면 유예 없이
#: 종단에서 닫는다.
ASSESSMENT_GRACE_SECONDS: float = 20.0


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
                    # 호출자(Platform API)가 먼저 끊었다. 생성 쪽 로그에는 provider_closed 만
                    # 남으므로 여기서 "누가 닫았는지"를 적는다.
                    LOGGER.info(
                        "inline stream closed by client disconnect for %s (job=%s attempt=%s)",
                        session.job.run_id,
                        session.job.job_id,
                        session.job.attempts,
                    )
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


def settled_turn_behind_cursor(
    store: RunStore,
    run_id: str,
    *,
    user_id: str,
    cursor: int,
) -> tuple[int | None, tuple[TurnOutputEvent, ...]]:
    """커서가 이미 마지막 생성의 종단 뒤에 있으면 그 턴 번호를 돌려준다.

    종단을 받은 앱은 칩만 더 기다리며 Last-Event-ID 로 다시 붙는다. 그 재생에는 종단이 다시
    오지 않으므로, 종단을 만날 때만 닫는 루프는 칩이 없는 run 에서 끝나지 않는다. 이 경우를
    "이미 종단을 지났다"로 보고 같은 유예 규칙을 태운다.

    잡 상태를 먼저 읽고 이벤트를 나중에 읽는다. 끝난 잡의 종단은 상태와 함께 남으므로, 상태가
    끝났는데 커서 뒤에 그 종단이 없으면 종단은 커서 앞에 있다. 함께 읽은 이벤트를 돌려줘
    부르는 쪽이 그 묶음부터 흘리게 한다 — 그 사이에 붙은 칩을 놓치지 않는다.
    """

    latest = store.latest_generation_job(run_id, user_id=user_id)
    if latest is None or latest.status not in {GenerationStatus.READY, GenerationStatus.FAILED}:
        return None, store.generation_events(run_id, user_id=user_id, after_event_id=cursor)
    events = store.generation_events(run_id, user_id=user_id, after_event_id=cursor)
    terminal_types = {item.value for item in TERMINAL_GENERATION_EVENTS}
    if any(
        event.job_id == latest.job_id and event.event_type in terminal_types for event in events
    ):
        return None, events
    return latest.turn_no, events


async def durable_generation_stream(
    *,
    request: Request,
    store: RunStore,
    run_id: str,
    user_id: str,
    cursor: int,
    initial_events: tuple[TurnOutputEvent, ...],
    poll_seconds: float = 0.25,
    assessment_grace_seconds: float | None = None,
) -> AsyncIterator[str]:
    """Replay durable generation events, holding the connection open for a pending chip.

    `assessment_ready`는 종단이 아니다. 그래서 두 가지를 지킨다. 첫째, 종단을 만나도 이미
    읽어 온 묶음은 끝까지 흘린다 — 같은 재생 묶음에서 종단 뒤에 있는 칩을 버리면 재접속한
    앱이 그 턴의 점수를 영영 못 본다. 둘째, 종단을 흘린 뒤에도 이 턴의 칩이 아직 안 나왔고
    평가가 남아 있으면 유예 동안 기다린다. 이 저장소에 Last-Event-ID 재접속을 증명하는
    곳이 없어서, 끊고 다시 붙기를 기대하는 대신 짧게 붙들고 있는 쪽이 안전하다.
    """

    pending = initial_events
    # 커서 앞에 이미 종단이 있는 재조회는 종단을 다시 만나지 못한다. 처음 묶음에서 종단을
    # 만난 것으로 친다(settled_turn_behind_cursor).
    behind_turn: int | None = None
    if cursor > 0 and not any(
        closes_generation_stream(store, run_id, event, user_id=user_id) for event in pending
    ):
        behind_turn, pending = await asyncio.to_thread(
            settled_turn_behind_cursor, store, run_id, user_id=user_id, cursor=cursor
        )
    loop = asyncio.get_running_loop()
    last_keepalive = loop.time()
    grace_deadline: float | None = None
    delivered_chip_turns: set[int] = set()
    grace = (
        ASSESSMENT_GRACE_SECONDS if assessment_grace_seconds is None else assessment_grace_seconds
    )
    while True:
        terminal_turn: int | None = behind_turn
        behind_turn = None
        for event in pending:
            cursor = event.event_id
            yield generation_event_frame(event)
            if event.event_type == "assessment_ready":
                delivered_chip_turns.add(event.turn_no)
                # 유예 중에 온 칩이 이 연결이 기다리던 것이다. 그 앞에 온 칩은 대사를
                # 기다리는 스트림을 끊지 않는다.
                if grace_deadline is not None:
                    return
                continue
            if closes_generation_stream(store, run_id, event, user_id=user_id):
                terminal_turn = event.turn_no
        if terminal_turn is not None and grace_deadline is None:
            if terminal_turn in delivered_chip_turns:
                return
            if grace <= 0:
                return
            outstanding = await asyncio.to_thread(
                store.pending_assessment_count, run_id, user_id=user_id
            )
            if outstanding <= 0:
                return
            grace_deadline = loop.time() + grace
        if await request.is_disconnected():
            return
        now = loop.time()
        if grace_deadline is not None and now >= grace_deadline:
            return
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
