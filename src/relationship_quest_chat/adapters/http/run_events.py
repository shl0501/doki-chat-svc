"""Authenticated bounded internal feed; retained ACK paths are independent of admission flags."""

from __future__ import annotations

import asyncio
import hmac
import json
from collections.abc import Callable
from typing import Literal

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


class ManifestReference(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ownerId: str = Field(min_length=1, max_length=128)
    runId: str = Field(min_length=1, max_length=128)
    jobId: str = Field(min_length=1, max_length=128)
    attempt: int = Field(strict=True, ge=1, le=2**31 - 1)
    terminalEventId: str = Field(min_length=1, max_length=19, pattern=r"^[1-9][0-9]*$")


class ResolveBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    references: list[ManifestReference] = Field(min_length=1, max_length=20)


class RecoveryReference(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ownerId: str = Field(min_length=1, max_length=128)
    runId: str = Field(min_length=1, max_length=128)
    jobId: str = Field(min_length=1, max_length=128)
    attempt: int = Field(strict=True, ge=1, le=2**31 - 1)
    clientMessageId: str = Field(min_length=1, max_length=128)
    executionMode: Literal["inline", "worker"]


class RecoveryBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    references: list[RecoveryReference] = Field(min_length=1, max_length=20)


class ReleaseBody(RefBody):
    retryAfterSeconds: int = Field(default=1, strict=True, ge=1, le=60)


class AckBatchBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    acks: list[RefBody] = Field(min_length=1, max_length=20)


def create_run_events_router(
    store,
    *,
    internal_token: Callable[[], str | None],
    runner: BoundedCallRunner | Callable[[], BoundedCallRunner],
    role: str | None = None,
) -> APIRouter:
    router = APIRouter()

    async def body(request, model, *, max_bytes=4096):
        expected = internal_token()
        supplied = request.headers.get("X-RQC-Internal-Token")
        if not expected or not supplied or not hmac.compare_digest(expected, supplied):
            raise HTTPException(401, "valid internal authentication is required")
        data = bytearray()
        try:
            async with asyncio.timeout(1):
                async for chunk in request.stream():
                    if len(data) + len(chunk) > max_bytes:
                        raise HTTPException(413, "run event request exceeds byte limit")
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
                return await active_runner.run(fn, *args, role=role, **kwargs)
        except (BoundedCallCapacityExceeded, TimeoutError):
            raise HTTPException(503, "run event delivery capacity unavailable") from None

    @router.post("/internal/generations:recover")
    async def recover(request: Request):
        from relationship_quest_chat.adapters.storage.postgres.generation_recovery import (
            RecoveryCapacityUnavailable,
            recover_generations,
        )

        parsed = await body(request, RecoveryBody, max_bytes=16 * 1024)
        if store is None:
            raise HTTPException(503, "run event storage unavailable")
        try:
            results = await call(
                recover_generations,
                store._engine,
                [ref.model_dump() for ref in parsed.references],
            )
        except RecoveryCapacityUnavailable:
            raise HTTPException(503, "generation recovery capacity unavailable") from None
        except ValueError:
            raise HTTPException(422, "invalid generation recovery references") from None
        return {"results": results}

    @router.post("/internal/run-events:resolve")
    async def resolve(request: Request):
        from relationship_quest_chat.adapters.storage.postgres.run_event_manifest import (
            ManifestCapacityUnavailable,
            ManifestConflict,
            ManifestUnavailable,
            resolve_manifests,
        )

        parsed = await body(request, ResolveBody, max_bytes=16 * 1024)
        if store is None:
            raise HTTPException(503, "run event storage unavailable")
        try:
            manifests = await call(
                resolve_manifests, store._engine, [ref.model_dump() for ref in parsed.references]
            )
        except ManifestCapacityUnavailable:
            raise HTTPException(503, "manifest read capacity unavailable") from None
        except ManifestUnavailable:
            raise HTTPException(404, "exact terminal references unavailable") from None
        except ManifestConflict:
            raise HTTPException(409, "terminal identity conflict") from None
        except ValueError:
            raise HTTPException(422, "invalid manifest references") from None
        result = {"manifests": manifests}
        if len(json.dumps(result, ensure_ascii=False).encode()) > 64 * 1024:
            raise HTTPException(409, "terminal manifest exceeds byte limit")
        return result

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

    @router.post("/internal/run-events:ackBatch")
    async def ack_batch(request: Request):
        parsed = await body(request, AckBatchBody, max_bytes=16 * 1024)
        if store is None:
            raise HTTPException(503, "run event storage unavailable")
        acknowledged = await call(
            store.ack_batch, [ack.model_dump() for ack in parsed.acks]
        )
        return {"acknowledged": list(acknowledged)}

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
