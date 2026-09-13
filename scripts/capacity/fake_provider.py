"""Loopback-only provider wire fixture; real SDKs and production adapters remain active.

No source edits, remote calls, model simulation claims, or transcript logging.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import hmac
import ipaddress
import json
import math
import os
import socket
import sys
import time
from collections import deque
from pathlib import Path
from urllib.parse import urlsplit

ROLES = ("dialogue", "assessment", "final", "user_final")
PROFILES = {"baseline": (0.5, 1.0), "diagnostic": (0.05, 0.1), "slow": (3.0, 5.0)}
CAPACITY_KEYS = frozenset(
    {
        "RQC_PROVIDER_MAX_CONCURRENCY",
        "RQC_PROVIDER_RPM",
        "RQC_PROVIDER_TPM",
        "RQC_PROVIDER_TIMEOUT_SECONDS",
        "RQC_DB_POOL_SIZE",
        "RQC_DB_MAX_OVERFLOW",
        "RQC_DB_POOL_TIMEOUT_SECONDS",
        "RQC_DB_POOL_RECYCLE_SECONDS",
        "RQC_DB_CONNECT_TIMEOUT_SECONDS",
        "RQC_DB_STATEMENT_TIMEOUT_MS",
        "RQC_WORKER_POLL_SECONDS",
        "RQC_LIFECYCLE_COMMANDS_ENABLED",
        "RQC_PROCESS_OWNED_GENERATION_ENABLED",
        "RQC_RUN_EVENTS_ENABLED",
        "RQC_SESSION_HEADS_ENABLED",
        "RQC_EXECUTION_STATE_ENABLED",
        "RQC_ASSESSMENT_BATCH_SIZE",
        "RQC_ASSESSMENT_MAX_IN_FLIGHT",
        "RQC_WORKER_LEASE_SECONDS",
        "RQC_ASSESSMENT_RETRY_BUDGET_SECONDS",
        "RQC_ASSESSMENT_BACKOFF_MAX_SECONDS",
        "RQC_WORKER_MAX_ATTEMPTS",
        "RQC_WORKER_BACKOFF_BASE_SECONDS",
        "RQC_INLINE_GENERATION_MAX_IN_FLIGHT",
        "RQC_INLINE_DB_MAX_CONCURRENCY",
        "RQC_LIFECYCLE_MAX_CONCURRENCY",
    }
)


def validate_local_url(value: str, *, database: bool = False):
    parsed = urlsplit(value)
    allowed_schemes = {"postgresql", "postgresql+psycopg"} if database else {"http"}
    if (
        parsed.scheme not in allowed_schemes
        or parsed.hostname not in {"127.0.0.1", "::1", "localhost"}
        or parsed.query
        or parsed.fragment
        or (not database and parsed.username)
    ):
        raise ValueError("only explicit loopback URLs without query options are allowed")
    if parsed.port is None:
        raise ValueError("loopback target must have an explicit port")
    return parsed


def read_runtime(path):
    path = Path(path)
    if path.stat().st_mode & 0o077:
        raise ValueError("runtime credentials file must have mode 0600")
    data = json.loads(path.read_text())
    for key in ("CHAT_URL", "FAKE_URL"):
        validate_local_url(data[key])
    validate_local_url(data["RQC_DATABASE_URL"], database=True)
    if not isinstance(data["INTERNAL_TOKEN"], str) or not data["INTERNAL_TOKEN"]:
        raise ValueError("local internal token is required")
    source = Path(data["SOURCE_CHAT"]).resolve()
    if not (source / "src/relationship_quest_chat/config.py").is_file():
        raise ValueError("SOURCE_CHAT is not a Chat source tree")
    return data


def loopback_network_guard():
    """Defense in depth: fail closed if any SDK unexpectedly uses its vendor URL."""
    original = socket.socket.connect
    original_ex = socket.socket.connect_ex

    def check(sock, address):
        if sock.family in (socket.AF_INET, socket.AF_INET6):
            host = address[0]
            try:
                valid = ipaddress.ip_address(host).is_loopback
            except ValueError:
                valid = host == "localhost"
            if not valid:
                raise OSError("capacity fixture blocked a non-loopback connection")

    def connect(sock, address):
        check(sock, address)
        return original(sock, address)

    def connect_ex(sock, address):
        check(sock, address)
        return original_ex(sock, address)

    socket.socket.connect = connect
    socket.socket.connect_ex = connect_ex


def configure_runtime(path):
    data = read_runtime(path)
    overrides = data.get("CHAT_ENV", {})
    if not isinstance(overrides, dict) or set(overrides) - CAPACITY_KEYS:
        raise ValueError("CHAT_ENV accepts capacity settings only")
    preserved = {
        key: os.environ[key]
        for key in (
            "PATH",
            "HOME",
            "TMPDIR",
            "LANG",
            "TZ",
            "CAPACITY_RUN_DIR",
            "CAPACITY_TELEMETRY_PATH",
            # The launcher chooses one command-stage destination per process.
            # Dropping it here is what left both revised R04 runs without any
            # Chat command-stage evidence, so it survives the clear like the
            # telemetry path does. A tree without a sink ignores it.
            "COMMAND_STAGE_LOG",
            "CAPACITY_PROCESS_LABEL",
            "CAPACITY_PROCESS_GENERATION",
        )
        if key in os.environ
    }
    os.environ.clear()
    os.environ.update(preserved)
    os.environ.update(
        {
            "RQC_ENV": "production",
            "RQC_DATABASE_URL": data["RQC_DATABASE_URL"],
            "RQC_AUTH_MODE": "trusted-header",
            "RQC_INTERNAL_AUTH_TOKEN": data["INTERNAL_TOKEN"],
            "GENERATION_EXECUTION_MODE": "inline",
            "RQC_TEXT_ONLY_BETA": "true",
            "RQC_API_HOST": "127.0.0.1",
            "RQC_API_PORT": str(urlsplit(data["CHAT_URL"]).port),
            "GEMINI_API_KEY": "capacity-local-fake",
            "OPENAI_API_KEY": "capacity-local-fake",
            "XAI_API_KEY": "capacity-local-fake",
        }
    )
    os.environ.update({key: str(value) for key, value in overrides.items()})
    source = Path(data["SOURCE_CHAT"]).resolve()
    sys.path.insert(0, str(source / "src"))
    os.chdir(source)
    import dotenv

    dotenv.load_dotenv = lambda *args, **kwargs: False
    loopback_network_guard()
    from relationship_quest_chat.config import RuntimeSettings
    from relationship_quest_chat.domain.turn_output import GenerationExecutionMode

    settings = RuntimeSettings.from_env()
    if (
        settings.generation_execution_mode is not GenerationExecutionMode.INLINE
        or not settings.text_only_beta
    ):
        raise RuntimeError("capacity fixture requires real inline/text-only settings")
    return data


def _role(config):
    revision = config.config_version
    if revision.startswith("assessor-"):
        return "assessment"
    if revision.startswith("final-dialogue-"):
        return "final"
    if "user-final" in revision:
        return "user_final"
    if revision.startswith("dialogue-"):
        return "dialogue"
    raise ValueError("unsupported role config in local capacity fixture")


def install_provider_boundary(data):
    """Inject actual SDKs with loopback base URLs into unchanged adapter constructors."""
    validate_local_url(data["FAKE_URL"])
    from google import genai
    from google.genai import types
    from openai import DefaultHttpxClient, OpenAI

    from relationship_quest_chat.adapters.llm import role_clients
    from relationship_quest_chat.adapters.llm.gemini_native import (
        GeminiNativeTextAuthorClient,
    )
    from relationship_quest_chat.adapters.llm.gemini_openai_compatible import (
        GeminiOpenAICompatibleAuthorClient,
    )
    from relationship_quest_chat.adapters.llm.openai_compatible_chat import (
        OpenAICompatibleChatAuthorClient,
    )
    from relationship_quest_chat.adapters.llm.openai_responses import (
        OpenAIResponsesAuthorClient,
    )

    fake = data["FAKE_URL"].rstrip("/")
    role_clients.load_dotenv = lambda *args, **kwargs: False

    def build(*, config, api_key=None, langfuse_tracing=False):
        headers = {
            "X-RQC-Internal-Token": data["INTERNAL_TOKEN"],
            "X-Capacity-Role": _role(config),
        }
        if (config.provider, config.endpoint) == ("google-gemini", "generate-content"):
            sdk = genai.Client(
                vertexai=False,
                api_key="capacity-local-fake",
                http_options=types.HttpOptions(
                    base_url=fake,
                    api_version="v1beta",
                    headers=headers,
                    timeout=int(config.timeout_seconds * 1000),
                    retry_options=types.HttpRetryOptions(attempts=1),
                    client_args={"trust_env": False},
                    async_client_args={"trust_env": False},
                ),
            )
            return GeminiNativeTextAuthorClient(config=config, client=sdk)
        sdk = OpenAI(
            api_key="capacity-local-fake",
            base_url=fake + "/v1",
            default_headers=headers,
            timeout=config.timeout_seconds,
            max_retries=0,
            http_client=DefaultHttpxClient(trust_env=False),
        )
        constructors = {
            (
                "google-gemini",
                "openai-chat-completions",
            ): GeminiOpenAICompatibleAuthorClient,
            ("openai", "responses"): OpenAIResponsesAuthorClient,
            ("openai", "openai-chat-completions"): OpenAICompatibleChatAuthorClient,
            ("xai", "openai-chat-completions"): OpenAICompatibleChatAuthorClient,
        }
        constructor = constructors.get((config.provider, config.endpoint))
        if constructor is None:
            sdk.close()
            raise ValueError("unsupported SDK endpoint in local capacity fixture")
        return constructor(config=config, client=sdk)

    role_clients.build_author_client = build


def output_text(role, body, *, dialogue_characters=0):
    if type(dialogue_characters) is not int or not 0 <= dialogue_characters <= 500:
        raise ValueError("synthetic dialogue must not exceed 500 characters")
    if dialogue_characters:
        if role != "dialogue" or dialogue_characters < 2:
            raise ValueError("sized synthetic output is dialogue-only")
        return "가" * (dialogue_characters - 2) + "요."

    if role == "assessment":
        return json.dumps(
            {
                "schemaVersion": "turn-assessment-v1",
                "impacts": [],
                "flagCandidates": [],
                "blockerCandidates": [],
                "topicEventCandidates": [],
                "meaningful": False,
            },
            ensure_ascii=False,
        )
    if role == "user_final":
        return json.dumps(
            {"schemaVersion": "user-final-message-v1", "message": "다음에 같이 봐요."},
            ensure_ascii=False,
        )
    if role == "final":
        raise ValueError("terminal dialogue generation is outside settlement-only fixture scope")
    # Inspect only the active speech-level marker emitted by the real compiler.
    packed = json.dumps(body, ensure_ascii=False)
    casual = "[ACTIVE_SPEECH_LEVEL: CASUAL_KOREAN]" in packed
    return "이렇게 이야기 나누니 반가워." if casual else "이렇게 이야기 나누니 반가워요."


def request_input_metrics(body, raw):
    """Measure SDK request text without retaining transcript content.

    Token figures match this synthetic provider's bytes/4 usage placeholder;
    they are not a tokenizer result or billed provider usage.
    """

    def texts(value):
        if isinstance(value, str):
            yield value
        elif isinstance(value, list):
            for item in value:
                yield from texts(item)
        elif isinstance(value, dict):
            for key in ("text", "content", "parts"):
                if key in value:
                    yield from texts(value[key])

    values = [
        text
        for key in (
            "messages",
            "contents",
            "systemInstruction",
            "system_instruction",
            "input",
            "instructions",
        )
        for text in texts(body.get(key))
    ]
    return {
        "input_bytes": len(raw),
        "input_text_utf8_bytes": sum(len(value.encode("utf-8")) for value in values),
        "input_text_characters": sum(map(len, values)),
        "estimated_input_tokens": max(1, len(raw) // 4),
        "token_accounting": "synthetic_wire_bytes_div4_not_billed",
    }


class ControlState:
    """One event-loop-owned bounded state; update/take contain no awaits."""

    def __init__(self):
        self.controls = {
            role: {
                "delay_seconds": 1.0 if role == "assessment" else 0.5,
                "status": 200,
                "remaining": 0,
                "retry_after_seconds": 1.0,
                "dialogue_characters": 0,
                "chunk_characters": None,
            }
            for role in ROLES
        }
        self.metrics = {
            role: {
                "started": 0,
                "completed": 0,
                "failed": 0,
                "cancelled": 0,
                "active": 0,
                "peak_active": 0,
                "synthetic_tokens": 0,
            }
            for role in ROLES
        }
        self.recent = deque(maxlen=256)
        self.sequence = 0

    def snapshot(self):
        return {
            "synthetic": True,
            "controls": {r: dict(v) for r, v in self.controls.items()},
            "roles": {r: dict(v) for r, v in self.metrics.items()},
            "recent": list(self.recent),
        }

    def update(self, body):
        if not isinstance(body, dict) or set(body) - {
            "profile",
            "role",
            "delay_seconds",
            "status",
            "next_count",
            "retry_after_seconds",
            "dialogue_characters",
            "chunk_characters",
        }:
            raise ValueError("unknown control fields")
        changes = {r: dict(v) for r, v in self.controls.items()}
        if "profile" in body:
            if body["profile"] not in PROFILES or len(body) != 1:
                raise ValueError("profile must be a standalone known profile")
            writer, assessor = PROFILES[body["profile"]]
            for role in ROLES:
                changes[role].update(
                    delay_seconds=assessor if role == "assessment" else writer,
                    remaining=0,
                    status=200,
                    dialogue_characters=0,
                    chunk_characters=None,
                )
        else:
            role = body.get("role")
            if role not in ROLES:
                raise ValueError("known role is required")
            for key, lower, upper in (
                ("dialogue_characters", 2, 500),
                ("chunk_characters", 1, 256),
            ):
                if key in body:
                    if (
                        role != "dialogue"
                        or type(body[key]) is not int
                        or not lower <= body[key] <= upper
                    ):
                        raise ValueError("invalid bounded dialogue control")
                    changes[role][key] = body[key]
            for key in ("delay_seconds", "retry_after_seconds"):
                if key in body:
                    value = body[key]
                    if (
                        isinstance(value, bool)
                        or not isinstance(value, (int, float))
                        or not math.isfinite(value)
                        or not 0 <= value <= 300
                    ):
                        raise ValueError("delay must be finite and between 0 and 300 seconds")
                    changes[role][key] = value
            if "status" in body or "next_count" in body:
                status, count = body.get("status", 200), body.get("next_count", 0)
                if (
                    status not in {200, 400, 401, 403, 429, 500, 503}
                    or isinstance(count, bool)
                    or not isinstance(count, int)
                    or not 0 <= count <= 10000
                ):
                    raise ValueError("invalid bounded fault")
                changes[role].update(status=status, remaining=count)
        self.controls = changes
        return self.snapshot()

    def take(self, role):
        control = self.controls[role]
        status = control["status"] if control["remaining"] else 200
        control["remaining"] = max(0, control["remaining"] - 1)
        return control["delay_seconds"], status, control["retry_after_seconds"]


def create_fake_app(token):
    from fastapi import FastAPI, Request
    from fastapi.responses import JSONResponse, StreamingResponse

    # FastAPI resolves postponed annotations against module globals.
    globals()["Request"] = Request
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    state = ControlState()
    app.state.control = state

    @app.middleware("http")
    async def authenticate(request: Request, call_next):
        if request.url.path != "/live" and not hmac.compare_digest(
            request.headers.get("X-RQC-Internal-Token", ""), token
        ):
            return JSONResponse({"error": "local fixture authentication required"}, status_code=401)
        return await call_next(request)

    @app.get("/live")
    async def live():
        return {"status": "ok", "fixture": "synthetic-local-provider"}

    @app.get("/metrics")
    async def metrics():
        return state.snapshot()

    @app.post("/control")
    async def control(request: Request):
        try:
            return state.update(await request.json())
        except (ValueError, TypeError):
            return JSONResponse({"error": "invalid control"}, status_code=400)

    async def serve(request, wire, model=None):
        role = request.headers.get("X-Capacity-Role")
        if role not in ROLES:
            return JSONResponse({"error": "explicit capacity role required"}, status_code=400)
        raw = await request.body()
        if len(raw) > 8 * 1024 * 1024:
            return JSONResponse({"error": "fixture request exceeds 8 MiB"}, status_code=413)
        body = json.loads(raw)
        schema_name = body.get("response_format", {}).get("json_schema", {}).get("name", "")
        if schema_name == "user_final_message_v1":
            role = "user_final"
        delay, status, retry_after = state.take(role)
        output_control = dict(state.controls[role])
        metric = state.metrics[role]
        metric["started"] += 1
        state.sequence += 1
        call_id = f"fake-{state.sequence}"
        state.recent.append(
            {
                "id": call_id,
                "role": role,
                "started_at": time.time(),
                "status": status,
                **request_input_metrics(body, raw),
                "input_sha256": hashlib.sha256(raw).hexdigest(),
            }
        )
        if status != 200:
            metric["failed"] += 1
            return JSONResponse(
                {
                    "error": {
                        "code": status,
                        "message": "injected local provider error",
                        "status": "RESOURCE_EXHAUSTED" if status == 429 else "INTERNAL",
                    }
                },
                status_code=status,
                headers={"Retry-After": str(retry_after).removesuffix(".0")},
            )
        try:
            text = output_text(
                role, body, dialogue_characters=output_control["dialogue_characters"]
            )
        except ValueError:
            metric["failed"] += 1
            return JSONResponse({"error": {"message": "unsupported fixture role"}}, status_code=400)
        model = model or body.get("model", "synthetic-model")
        usage = {
            "prompt_tokens": max(1, len(raw) // 4),
            "completion_tokens": max(1, len(text) // 4),
        }
        usage["total_tokens"] = sum(usage.values())

        async def chunks():
            # Own the active counter only while this generator actually executes.
            # A response abandoned before its iterator starts owns no stream resource.
            metric["active"] += 1
            metric["peak_active"] = max(metric["peak_active"], metric["active"])
            completed = False
            try:
                step = output_control["chunk_characters"] or max(1, math.ceil(len(text) / 4))
                pieces = [text[i : i + step] for i in range(0, len(text), step)]
                for index, part in enumerate(pieces):
                    await asyncio.sleep(delay / len(pieces))
                    last = index == len(pieces) - 1
                    if wire == "native":
                        payload = {
                            "candidates": [
                                {
                                    "content": {
                                        "role": "model",
                                        "parts": [{"text": part}],
                                    },
                                    **({"finishReason": "STOP"} if last else {}),
                                }
                            ]
                        }
                        if last:
                            payload["usageMetadata"] = {
                                "promptTokenCount": usage["prompt_tokens"],
                                "candidatesTokenCount": usage["completion_tokens"],
                                "totalTokenCount": usage["total_tokens"],
                            }
                    else:
                        payload = {
                            "id": call_id,
                            "object": "chat.completion.chunk",
                            "model": model,
                            "created": int(time.time()),
                            "choices": [
                                {
                                    "index": 0,
                                    "delta": {"content": part},
                                    "finish_reason": "stop" if last else None,
                                }
                            ],
                            "usage": usage if last else None,
                        }
                    yield "data: " + json.dumps(payload, ensure_ascii=False) + "\n\n"
                if wire != "native":
                    yield "data: [DONE]\n\n"
                completed = True
                metric["completed"] += 1
                metric["synthetic_tokens"] += usage["total_tokens"]
            finally:
                metric["active"] -= 1
                if not completed:
                    metric["cancelled"] += 1

        if wire == "responses":
            metric["active"] += 1
            metric["peak_active"] = max(metric["peak_active"], metric["active"])
            try:
                await asyncio.sleep(delay)
                metric["completed"] += 1
                metric["synthetic_tokens"] += usage["total_tokens"]
                return {
                    "id": call_id,
                    "object": "response",
                    "created_at": time.time(),
                    "status": "completed",
                    "model": model,
                    "output": [
                        {
                            "type": "message",
                            "id": call_id + "-message",
                            "role": "assistant",
                            "status": "completed",
                            "content": [{"type": "output_text", "text": text, "annotations": []}],
                        }
                    ],
                    "usage": {
                        "input_tokens": usage["prompt_tokens"],
                        "output_tokens": usage["completion_tokens"],
                        "total_tokens": usage["total_tokens"],
                    },
                }
            finally:
                metric["active"] -= 1
        return StreamingResponse(chunks(), media_type="text/event-stream")

    @app.post("/v1/chat/completions")
    async def chat(request: Request):
        return await serve(request, "chat")

    @app.post("/v1/responses")
    async def responses(request: Request):
        return await serve(request, "responses")

    @app.post("/v1beta/models/{model}:streamGenerateContent")
    async def native(model: str, request: Request):
        return await serve(request, "native", model)

    return app


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--runtime", required=True)
    args = parser.parse_args()
    data = configure_runtime(args.runtime)
    import uvicorn

    url = urlsplit(data["FAKE_URL"])
    uvicorn.run(
        create_fake_app(data["INTERNAL_TOKEN"]),
        host=url.hostname,
        port=url.port,
        access_log=False,
    )


if __name__ == "__main__":
    main()
