"""Authenticated bounded internal feed; retained ACK paths are independent of admission flags."""

from __future__ import annotations

import asyncio
import hmac
import json
from collections.abc import Callable

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from .bounded_calls import BoundedCallCapacityExceeded, BoundedCallRunner


class ClaimBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    limit: int = Field(default=20, strict=True, ge=1, le=20)


class RefBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    eventId: str = Field(min_length=1, max_length=128)
    claimToken: str = Field(min_length=1, max_length=128)
    schemaVersion: int = Field(strict=True, ge=1, le=1)
    digest: str = Field(pattern=r"^[a-f0-9]{64}$")


class ReleaseBody(RefBody):
    retryAfterSeconds: int = Field(default=1, strict=True, ge=1, le=60)


def create_run_events_router(
    store,
    *,
    internal_token: Callable[[], str | None],
    runner: BoundedCallRunner | Callable[[], BoundedCallRunner],
) -> APIRouter:
    router = APIRouter()

    async def body(request, model):
        expected = internal_token()
        supplied = request.headers.get("X-RQC-Internal-Token")
        if not expected or not supplied or not hmac.compare_digest(expected, supplied):
            raise HTTPException(401, "valid internal authentication is required")
        data = bytearray()
        try:
            async with asyncio.timeout(1):
                async for chunk in request.stream():
                    if len(data) + len(chunk) > 4096:
                        raise HTTPException(413, "run event request exceeds 4KiB")
                    data.extend(chunk)
        except TimeoutError:
            raise HTTPException(408, "run event request read deadline exceeded") from None
        try:
            return model.model_validate(json.loads(data))
        except (ValueError, TypeError, ValidationError):
            raise HTTPException(422, "invalid run event request") from None

    async def call(fn, *args, **kwargs):
        if store is None:
            raise HTTPException(503, "run event storage unavailable")
        try:
            async with asyncio.timeout(2.5):
                active_runner = runner() if callable(runner) else runner
                return await active_runner.run(fn, *args, **kwargs)
        except (BoundedCallCapacityExceeded, TimeoutError):
            raise HTTPException(503, "run event delivery capacity unavailable") from None

    @router.post("/internal/run-events:claim")
    async def claim(request: Request):
        parsed = await body(request, ClaimBody)
        if store is None:
            raise HTTPException(503, "run event storage unavailable")
        events = await call(store.claim, limit=parsed.limit)
        return {"events": [event.to_wire() for event in events]}

    @router.post("/internal/run-events:ack")
    async def ack(request: Request):
        parsed = await body(request, RefBody)
        if store is None:
            raise HTTPException(503, "run event storage unavailable")
        return {"acknowledged": await call(store.ack, parsed.model_dump())}

    @router.post("/internal/run-events:release")
    async def release(request: Request):
        parsed = await body(request, ReleaseBody)
        if store is None:
            raise HTTPException(503, "run event storage unavailable")
        return {
            "released": await call(
                store.release,
                parsed.model_dump(exclude={"retryAfterSeconds"}),
                retry_after_seconds=parsed.retryAfterSeconds,
            )
        }

    return router
