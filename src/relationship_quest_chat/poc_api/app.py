"""FastAPI entry for Frontend Pipeline POC.

Run:
  uv run uvicorn relationship_quest_chat.poc_api.app:app --reload --port 8010
"""

from __future__ import annotations

from typing import Any

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

from relationship_quest_chat.poc_api.generation import PocPipelineFactory, default_role_clients
from relationship_quest_chat.poc_api.service import PocGenerationFailure, PocRunStore

app = FastAPI(title="Relationship Quest POC API", version="0.1.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# `default_role_clients()` reads GEMINI_API_KEY lazily (not at module import), but
# constructing the store still needs a real pipeline factory now that the
# synthetic dialogue/assessment path is gone — this is the one live wiring point.
_store = PocRunStore(pipeline_factory=PocPipelineFactory(default_role_clients()))


class CreateRunBody(BaseModel):
    characterId: str
    chapterId: str
    meetingContext: str | None = None


class SendMessageBody(BaseModel):
    userMessage: str = Field(min_length=1)
    clientMessageId: str | None = None


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/v1/runs")
def create_run(body: CreateRunBody) -> dict[str, Any]:
    try:
        return _store.create(
            character_id=body.characterId,
            chapter_id=body.chapterId,
            meeting_context=body.meetingContext,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail={
            "error": {
                "code": "BAD_REQUEST",
                "message": str(exc),
                "retryable": False,
            }
        }) from exc


@app.get("/v1/runs/{run_id}")
def get_run(run_id: str) -> dict[str, Any]:
    try:
        return _store.get(run_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail={
            "error": {
                "code": "RUN_NOT_FOUND",
                "message": "session not found",
                "retryable": False,
                "runId": run_id,
            }
        }) from exc


@app.post("/v1/runs/{run_id}/messages")
def send_message(run_id: str, body: SendMessageBody) -> dict[str, Any]:
    try:
        return _store.send_message(run_id, body.userMessage)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail={
            "error": {
                "code": "RUN_NOT_FOUND",
                "message": "session not found",
                "retryable": False,
                "runId": run_id,
                "turnUnchanged": True,
            }
        }) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=409, detail={
            "error": {
                "code": "CHAPTER_NOT_ACTIVE",
                "message": str(exc),
                "retryable": False,
                "runId": run_id,
                "turnUnchanged": True,
            }
        }) from exc
    except PocGenerationFailure as exc:
        raise HTTPException(status_code=400, detail={
            "error": {
                "code": f"GENERATION_FAILED_{exc.stage}",
                "message": str(exc),
                "retryable": True,
                "runId": run_id,
                "turnUnchanged": exc.turn_unchanged,
            }
        }) from exc
    except (ValueError, RuntimeError) as exc:
        raise HTTPException(status_code=400, detail={
            "error": {
                "code": "RUNTIME_ERROR",
                "message": str(exc),
                "retryable": True,
                "runId": run_id,
                "turnUnchanged": True,
            }
        }) from exc
