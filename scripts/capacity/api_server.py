from __future__ import annotations

import asyncio
import hashlib
import ipaddress
import json
import math
import os
import secrets
import sys
from dataclasses import asdict, is_dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse

from fastapi import FastAPI, HTTPException, Request, status
from pydantic import BaseModel, Field

from scripts.capacity.paths import run_root

DEFAULT_RUNTIME = run_root() / "runtime.json"
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 28500
DEV_JWT_SECRET = "dokilabs-dev-secret-change-in-production"
_MISSING = object()


class BootstrapRequest(BaseModel):
    member_id: int = Field(ge=1)
    label: str | None = Field(default=None, max_length=80)


@lru_cache(maxsize=1)
def runtime() -> dict[str, Any]:
    path = Path(os.getenv("CAPACITY_RUNTIME_JSON", str(DEFAULT_RUNTIME)))
    data = json.loads(path.read_text())
    required = {"API_DATABASE_URL", "CHAT_URL", "INTERNAL_TOKEN", "SOURCE_API"}
    missing = sorted(required - set(data))
    if missing:
        raise RuntimeError(f"capacity runtime missing required keys: {', '.join(missing)}")
    return data


def _source_path() -> Path:
    path = Path(str(runtime()["SOURCE_API"])).resolve()
    if not (path / "app").is_dir():
        raise RuntimeError("SOURCE_API does not point at an API checkout")
    return path


def _ensure_source_path() -> None:
    source = str(_source_path())
    if source not in sys.path:
        sys.path.insert(0, source)


def _loopback_host(value: str | None) -> bool:
    if value in {"localhost", "testclient"}:
        return True
    if value is None:
        return False
    try:
        return ipaddress.ip_address(value).is_loopback
    except ValueError:
        return False


def _require_loopback_url(url: str, *, field: str) -> None:
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https", "postgresql+asyncpg"}:
        raise RuntimeError(f"{field} uses an unsupported scheme")
    if not _loopback_host(parsed.hostname):
        raise RuntimeError(f"{field} must point at a loopback host")


def _api_db_parts(url: str) -> dict[str, str]:
    _require_loopback_url(url, field="API_DATABASE_URL")
    parsed = urlparse(url)
    if parsed.scheme != "postgresql+asyncpg":
        raise RuntimeError("API_DATABASE_URL must use postgresql+asyncpg")
    if parsed.hostname is None or parsed.port is None or not parsed.path.strip("/"):
        raise RuntimeError("API_DATABASE_URL must include host, port, and database")
    return {
        "POSTGRES_HOST": parsed.hostname,
        "POSTGRES_PORT": str(parsed.port),
        "POSTGRES_USER": unquote(parsed.username or ""),
        "POSTGRES_PASSWORD": unquote(parsed.password or ""),
        "POSTGRES_DB": unquote(parsed.path.strip("/")),
    }


def _jwt_secret(data: dict[str, Any]) -> str:
    explicit = str(data.get("API_JWT_SECRET") or "").strip()
    if explicit and explicit != DEV_JWT_SECRET and len(explicit) >= 32:
        return explicit
    token = str(data["INTERNAL_TOKEN"])
    return hashlib.sha256(("capacity-api-jwt:" + token).encode("utf-8")).hexdigest()


def prepare_environment() -> None:
    if "app.main" in sys.modules or "app.db.session" in sys.modules:
        raise RuntimeError(
            "capacity runtime must be installed before importing app.main/app.db.session"
        )

    from scripts.capacity.fake_provider import loopback_network_guard

    loopback_network_guard()
    data = runtime()
    api_db = str(data["API_DATABASE_URL"])
    chat_url = str(data["CHAT_URL"]).rstrip("/")
    _require_loopback_url(chat_url, field="CHAT_URL")
    _ensure_source_path()

    os.environ.update(_api_db_parts(api_db))
    os.environ.update(
        {
            "APP_NAME": "dokilabs-backend",
            "DEBUG": "false",
            "ALLOWED_HOSTS": "127.0.0.1,localhost",
            "CORS_ORIGINS": "",
            "JWT_SECRET": _jwt_secret(data),
            "CHAT_SVC_BASE_URL": chat_url,
            "CHAT_SVC_INTERNAL_TOKEN": str(data["INTERNAL_TOKEN"]),
            "CHAT_STREAM_ENABLED": "true",
            "HIDDEN_CHARACTER_IDS": "",
            "CHAT_LLM_PROVIDER": "stub",
            "PLANNER_ENABLED": "false",
            "CLIP_PICK_ENABLED": "true",
            "TTS_ENABLED": "false",
            "EVENT_LOG_ENABLED": "false",
            "VOICE_SERVICE_URL": "",
            "VOICE_SERVICE_TOKEN": "",
            "AWS_ACCESS_KEY_ID": "",
            "AWS_SECRET_ACCESS_KEY": "",
            "AWS_S3_BUCKET": "",
            "AWS_S3_ENDPOINT_URL": "",
            "CDN_BASE_URL": "",
            "FCM_CREDENTIALS_FILE": "",
        }
    )

    overrides = data.get("API_ENV", {})
    allowed = {
        "CHAT_REST_HTTP_MAX_CONNECTIONS",
        "CHAT_REST_MAX_WAITERS",
        "CHAT_REST_SHORT_CONCURRENCY",
        "CHAT_HISTORY_LOOKUP_CONCURRENCY",
        "CHAT_STREAM_MAX_CONCURRENT_STREAMS",
        "CHAT_STREAM_HTTP_MAX_CONNECTIONS",
        "CHAT_STREAM_HTTP_MAX_KEEPALIVE_CONNECTIONS",
        "CHAT_STREAM_RELAY_PROCESS_MAX_BYTES",
        "API_PROCESS_ROLE",
        "API_FLEET_BUDGET_MANIFEST",
        "API_FLEET_PROCESS_GROUP",
        "DB_POOL_SIZE",
        "DB_MAX_OVERFLOW",
        "CHAT_STREAM_MAX_PREPARING_REQUESTS",
        "CHAT_STREAM_MAX_ACTIVE_STREAMS",
        "CHAT_STREAM_MAX_UNFINISHED_PER_PAIR",
        "CHAT_STREAM_BOUNDED_RELAY_ENABLED",
        "CHAT_RUN_EVENTS_ENABLED",
        "CHAT_BOUND_RUN_ADMISSION_ENABLED",
        "CHAT_EVENT_DRIVEN_RECOVERY_ENABLED",
        "CHAT_HISTORY_BATCH_ENABLED",
        "CHAT_LIFECYCLE_COMMANDS_ENABLED",
        "CALL_FINALIZATION_CONCURRENCY",
        "CHAT_FINALIZATION_HTTP_CONCURRENCY",
        "API_PROVIDER_CAPACITY_MODE",
        "API_PROVIDER_MAX_CONCURRENT",
        "API_PROVIDER_MAX_WAITERS",
        "API_PROVIDER_WAIT_SECONDS",
        "API_PROVIDER_RPM",
        "API_PROVIDER_TPM",
        "API_PROVIDER_OUTPUT_TOKEN_RESERVE",
    }
    if not isinstance(overrides, dict) or set(overrides) - allowed:
        raise ValueError("API_ENV accepts capacity settings only")
    os.environ.update({key: str(value) for key, value in overrides.items()})

    import app.config as config

    config.Settings.model_config = {**config.Settings.model_config, "env_file": None}
    config.get_settings.cache_clear()


class DelayedCapacityClipClient:
    model = "capacity-local-clip-picker"

    def __init__(self) -> None:
        self.calls = 0
        self.capacity_admissions = 0
        self.total_elapsed_seconds = 0.0
        self.last_elapsed_seconds = 0.0

    async def complete(self, request):
        import time

        from app.config import get_settings
        from app.services.character_chat.llm.types import ChatCompletion
        from app.services.common.provider_capacity import get_provider_budget

        started = time.perf_counter()
        settings = get_settings()
        kwargs = {
            "model": self.model,
            "messages": [
                {"role": message.role, "content": message.content} for message in request.messages
            ],
        }
        async with get_provider_budget(settings).permit(kwargs):
            self.capacity_admissions += 1
            await asyncio.sleep(float(os.getenv("CAPACITY_CLIP_DELAY_SECONDS", "0.1")))
        elapsed = time.perf_counter() - started
        self.calls += 1
        self.last_elapsed_seconds = elapsed
        self.total_elapsed_seconds += elapsed
        return ChatCompletion(
            content="판단: local capacity clip choice\n1위: smile 95\n2위: none 0\n3위: giggle 0",
            model=self.model,
            usage={"capacityLocalFake": True},
        )

    def snapshot(self) -> dict[str, Any]:
        return {
            "model": self.model,
            "calls": self.calls,
            "capacity_admissions": self.capacity_admissions,
            "last_elapsed_seconds": self.last_elapsed_seconds,
            "total_elapsed_seconds": self.total_elapsed_seconds,
            "delay_seconds": float(os.getenv("CAPACITY_CLIP_DELAY_SECONDS", "0.1")),
        }


def install_delayed_clip_client() -> None:
    from functools import lru_cache

    from app.services.character import clip_picker

    client = DelayedCapacityClipClient()

    @lru_cache(maxsize=1)
    def _capacity_client():
        return client

    clip_picker._client = _capacity_client


def _assert_bootstrap_allowed(request: Request) -> None:
    expected = str(runtime()["INTERNAL_TOKEN"])
    supplied = request.headers.get("X-Capacity-Internal-Token", "")
    if not secrets.compare_digest(supplied, expected):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED)

    forwarded = request.headers.get("X-Forwarded-For")
    if forwarded:
        hosts = [part.strip() for part in forwarded.split(",") if part.strip()]
        if not hosts or any(not _loopback_host(host) for host in hosts):
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN)

    host = request.client.host if request.client else None
    allow_testclient = getattr(request.app.state, "capacity_allow_testclient", False)
    if host == "testclient" and allow_testclient:
        return
    if not _loopback_host(host):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN)


def _plain_event(event: Any, fields: tuple[str, ...]) -> dict[str, Any]:
    if is_dataclass(event):
        raw = asdict(event)
    elif isinstance(event, dict):
        raw = event
    else:
        raw = vars(event)
    result: dict[str, Any] = {}
    for field in fields:
        value = raw.get(field)
        if isinstance(value, bool):
            result[field] = None
        elif isinstance(value, int):
            result[field] = value if value >= 0 else None
        elif isinstance(value, float):
            result[field] = value if math.isfinite(value) and value >= 0 else None
        elif value is None:
            result[field] = None
        elif isinstance(value, str):
            result[field] = (
                value if len(value) <= 120 and value.replace("_", "").isalnum() else None
            )
        else:
            result[field] = str(value) if len(str(value)) <= 120 else None
    return result


def _event_block(events: Any, fields: tuple[str, ...]) -> dict[str, Any]:
    if events is None:
        return {
            "available": False,
            "retained": None,
            "capacity": None,
            "possibly_truncated": None,
            "items": None,
        }
    retained = len(events)
    capacity = getattr(events, "maxlen", None)
    items = [_plain_event(event, fields) for event in list(events)[-512:]]
    return {
        "available": True,
        "retained": retained,
        "capacity": capacity,
        "possibly_truncated": capacity is not None and retained >= capacity,
        "items": items,
    }


def _gauge(owner: Any, name: str, default: Any = None) -> Any:
    value = getattr(owner, name, _MISSING)
    if value is _MISSING:
        value = default
    if type(value) is int and value >= 0:
        return value
    return None


def _lifecycle_execution_snapshot(settings: Any) -> dict[str, Any]:
    try:
        from app.services.conversation import finalization_worker
    except Exception:
        return {
            "available": False,
            "active": None,
            "waiting": None,
            "limit": getattr(settings, "call_finalization_concurrency", None),
            "events": _event_block(None, ()),
        }
    # R01 removed the control execution lane, so a build after it has no
    # control_budget at all. That is a deliberate absence, not a broken process:
    # the API's own /internal/capacity reports control as null for the same
    # reason. One harness has to read both builds, so the lane is reported
    # absent here instead of raising, and the configured concurrency still
    # carries the ceiling that remains meaningful.
    read_budget = getattr(finalization_worker, "control_budget", None)
    if read_budget is None:
        # The fixed consumer set still has a gauge of its own: how many of the
        # consumers are inside a dispatch pass right now. It never queues, so
        # waiting is always zero, and both are integers the evidence gate and
        # the final drain check can read like the lane they replace.
        in_flight = getattr(finalization_worker, "dispatch_in_flight", None)
        return {
            "available": True,
            "control_lane": "absent",
            "budget_initialized": False,
            "gauge_source": "dispatch_in_flight" if in_flight is not None else None,
            "active": _gauge(in_flight, "active") if in_flight is not None else None,
            "waiting": _gauge(in_flight, "waiting") if in_flight is not None else None,
            "limit": getattr(settings, "call_finalization_concurrency", None),
            "events": _event_block(
                getattr(finalization_worker, "lifecycle_events", None),
                (
                    "purpose",
                    "active",
                    "waiting",
                    "due_age_ms",
                    "claim_wait_ms",
                    "execution_ms",
                    "outcome",
                    "reason",
                ),
            ),
            "budget_events": _event_block(
                getattr(finalization_worker, "budget_events", None),
                ("role", "active", "waiting", "limit", "outcome"),
            ),
        }
    budget = read_budget()
    return {
        "available": True,
        "control_lane": "present",
        "budget_initialized": budget is not None,
        "active": _gauge(budget, "active", 0) if budget is not None else 0,
        "waiting": _gauge(budget, "waiting", 0) if budget is not None else 0,
        "limit": _gauge(budget, "limit", getattr(settings, "call_finalization_concurrency", None))
        if budget is not None
        else getattr(settings, "call_finalization_concurrency", None),
        "events": _event_block(
            getattr(finalization_worker, "lifecycle_events", None),
            (
                "purpose",
                "active",
                "waiting",
                "due_age_ms",
                "claim_wait_ms",
                "execution_ms",
                "outcome",
                "reason",
            ),
        ),
        "budget_events": _event_block(
            getattr(budget, "events", None) if budget is not None else None,
            ("lane", "purpose", "active", "waiting", "wait_ms", "outcome", "reason"),
        ),
    }


def _lifecycle_completion_snapshot() -> dict[str, Any]:
    events = None
    for module_name in (
        "app.services.conversation.finalization_worker",
        "app.services.conversation.finalization_lifecycle",
    ):
        try:
            module = __import__(module_name, fromlist=["completion_events"])
        except Exception:
            continue
        events = getattr(module, "completion_events", None)
        if events is not None:
            break
    return {
        "events": _event_block(
            events,
            (
                "purpose",
                "active",
                "waiting",
                "acquire_wait_ms",
                "claim_ms",
                "execution_ms",
                "outcome",
                "reason",
            ),
        ),
    }


def _lifecycle_observer_snapshot() -> dict[str, Any]:
    try:
        from app.services.conversation import finalization_worker
    except Exception:
        return {
            "available": False,
            "active": None,
            "observed_runs": None,
            "workers": None,
            "events": _event_block(None, ()),
        }
    workers = list(getattr(finalization_worker, "_workers", {}).values())
    observer_events: list[Any] = []
    event_capacity = 0
    possibly_truncated = False
    for worker in workers:
        events = getattr(worker, "observer_events", None)
        if events is None:
            return {
                "available": True,
                "active": sum(_gauge(worker, "_observer_count", 0) for worker in workers),
                "observed_runs": sum(
                    len(getattr(worker, "observations", {})) for worker in workers
                ),
                "workers": len(workers),
                "events": _event_block(None, ()),
            }
        observer_events.extend(list(events))
        capacity = getattr(events, "maxlen", None)
        if isinstance(capacity, int):
            event_capacity += capacity
            possibly_truncated = possibly_truncated or len(events) >= capacity
    items = [
        _plain_event(
            event,
            ("purpose", "active", "waiting", "wait_ms", "outcome", "reason"),
        )
        for event in observer_events[-512:]
    ]
    return {
        "available": True,
        "active": sum(_gauge(worker, "_observer_count", 0) for worker in workers),
        "observed_runs": sum(len(getattr(worker, "observations", {})) for worker in workers),
        "workers": len(workers),
        "events": {
            "available": True,
            "retained": len(observer_events),
            "capacity": event_capacity or None,
            "possibly_truncated": possibly_truncated or len(observer_events) > 512,
            "items": items,
        },
    }


def add_capacity_routes(app: FastAPI, *, allow_testclient: bool = False) -> FastAPI:
    app.state.capacity_allow_testclient = allow_testclient

    @app.post("/capacity-local/v1/auth/bootstrap")
    async def bootstrap(request: Request, body: BootstrapRequest) -> dict[str, Any]:
        _assert_bootstrap_allowed(request)
        _ensure_source_path()
        from app.services.auth import create_access_token

        access_token = create_access_token(body.member_id)
        return {
            "member_id": body.member_id,
            "label": body.label,
            "access_token": access_token,
            "auth": {"Authorization": f"Bearer {access_token}"},
        }

    @app.get("/capacity-local/v1/clip-metrics")
    async def clip_metrics(request: Request) -> dict[str, Any]:
        _assert_bootstrap_allowed(request)
        _ensure_source_path()
        from app.services.character import clip_picker

        client = clip_picker._client()
        if hasattr(client, "snapshot"):
            from app.config import get_settings
            from app.services.common.capacity import get_budgets
            from app.services.common.provider_capacity import get_provider_budget

            settings = get_settings()
            provider = get_provider_budget(settings).concurrent
            stream = getattr(request.app.state, "chat_stream_capacity", None)
            return {
                **client.snapshot(),
                "capacity_health_schema": 1,
                "provider": {
                    "active": provider.active,
                    "waiting": provider.waiting,
                    "events": _event_block(
                        getattr(provider, "events", None),
                        (
                            "lane",
                            "purpose",
                            "active",
                            "waiting",
                            "wait_ms",
                            "outcome",
                            "reason",
                        ),
                    ),
                },
                "stream_capacity": (
                    {
                        **_stream_relay_snapshot(stream),
                        "active": stream.active,
                        "active_streams": _gauge(stream, "active_streams", stream.active),
                        "request_owners": _gauge(
                            stream, "request_owners", getattr(stream, "_request_owners", 0)
                        ),
                        "binding_waiters": _gauge(
                            stream, "binding_waiters", getattr(stream, "_binding_waiters", 0)
                        ),
                        "limit": _gauge(stream, "limit", getattr(stream, "_limit", None)),
                        "events": _event_block(
                            getattr(stream, "events", None),
                            (
                                "phase",
                                "request_owners",
                                "binding_waiters",
                                "active_streams",
                                "duration_ms",
                                "outcome",
                                "reason",
                            ),
                        ),
                    }
                    if stream is not None
                    else None
                ),
                "unfinished_limit_per_pair": settings.chat_stream_max_unfinished_per_pair,
                "rest_lanes": {
                    name: {
                        "active": lane.active,
                        "waiting": lane.waiting,
                        "limit": lane.limit,
                        "events": _event_block(
                            getattr(lane, "events", None),
                            (
                                "lane",
                                "purpose",
                                "active",
                                "waiting",
                                "wait_ms",
                                "outcome",
                                "reason",
                            ),
                        ),
                    }
                    for name, lane in get_budgets().lanes.items()
                },
                "lifecycle_execution": _lifecycle_execution_snapshot(settings),
                "lifecycle_completion": _lifecycle_completion_snapshot(),
                "lifecycle_observers": _lifecycle_observer_snapshot(),
            }
        return {"model": getattr(client, "model", None), "calls": None, "capacity_admissions": None}

    return app


def create_bootstrap_app() -> FastAPI:
    return add_capacity_routes(FastAPI(title="capacity-api-bootstrap"), allow_testclient=True)


def task_inventory(tasks):
    known = {
        "generation_finalizers": "FinalizationWorker._consume",
        "completion_consumers": "consume_completions",
        "receipt_consumers": "consume_events",
        "recovery_consumers": "consume_recovery",
        "observation_loops": "FinalizationWorker._observe_changes",
    }
    names = [getattr(task.get_coro(), "__qualname__", "") for task in tasks]
    return {label: names.count(name) for label, name in known.items()}


def instrument_capacity_tasks(app):
    from functools import wraps

    def visit(routes):
        for route in routes:
            nested = getattr(route, "original_router", None)
            if nested is not None and visit(nested.routes):
                return True
            if getattr(route, "path", None) == "/internal/capacity":
                original = route.endpoint

                @wraps(original)
                async def observed(*args, _original=original, **kwargs):
                    result = await _original(*args, **kwargs)
                    return result | {
                        "harness_control_tasks": task_inventory(asyncio.all_tasks()),
                        "harness_response_abort_capable": getattr(
                            app.state, "capacity_response_abort_capable", False
                        ),
                    }

                route.endpoint = route.dependant.call = observed
                return True
        return False

    if not visit(app.routes):
        raise RuntimeError("capacity route unavailable for role fixture")


def instrument_shutdown(app):
    import time
    from contextlib import asynccontextmanager

    from scripts.capacity.runtime import private_json

    original = app.router.lifespan_context
    label = os.environ["CAPACITY_PROCESS_LABEL"]
    generation = int(os.environ["CAPACITY_PROCESS_GENERATION"])
    marker = Path(os.environ["CAPACITY_RUN_DIR"]) / f"{label}-{generation}-shutdown.json"

    @asynccontextmanager
    async def observed(app):
        async with original(app):
            yield
        private_json(
            marker,
            {
                "pid": os.getpid(),
                "label": label,
                "generation": generation,
                "application_shutdown_complete": True,
                "at": time.time(),
            },
        )

    app.router.lifespan_context = observed


def install_control_claim_barrier():
    """Harness-only crash boundary after source claim, before local receipt apply."""
    data = runtime()
    if data.get("PROFILE", {}).get("replica_fault") in (
        "control-after-apply-kill",
        "control-ack-db-outage",
    ):
        from scripts.capacity.after_apply_fault import install

        install(
            Path(os.environ["CAPACITY_RUN_DIR"]),
            database_outage=data["PROFILE"]["replica_fault"] == "control-ack-db-outage",
        )
        return
    if data.get("PROFILE", {}).get("replica_fault") != "control-claim-kill":
        return
    from app.services.character import chat_svc_events

    from scripts.capacity.runtime import private_json

    directory = Path(os.environ["CAPACITY_RUN_DIR"])
    arm, reached = directory / "control-barrier.arm", directory / "control-barrier.reached.json"
    original = chat_svc_events.claim_events

    async def claim(*args, **kwargs):
        claims = await original(*args, **kwargs)
        if (
            arm.exists()
            and not reached.exists()
            and any(
                item.event.to_wire().get("eventKind") == "GENERATION_TERMINAL"
                and item.event.to_wire().get("jobId") == json.loads(arm.read_text())["jobId"]
                for item in claims
            )
        ):
            private_json(
                reached,
                {
                    "pid": os.getpid(),
                    "boundary": "source_claim_before_api_apply",
                    "claims": [
                        {
                            "eventId": item.event.to_wire()["eventId"],
                            "digest": item.event.to_wire()["digest"],
                            "jobId": item.event.to_wire().get("jobId"),
                            "claimDeadline": item.claim_deadline.isoformat(),
                            "claimTokenHash": hashlib.sha256(item.claim_token.encode()).hexdigest(),
                        }
                        for item in claims
                    ],
                },
            )
            await asyncio.Event().wait()
        return claims

    chat_svc_events.claim_events = claim


def create_capacity_app() -> FastAPI:
    prepare_environment()
    from scripts.capacity.telemetry import install_api_instrumentation

    install_api_instrumentation()
    from app.main import create_app as create_real_app

    app = create_real_app()
    if runtime().get("API_FLEET_MANIFEST") is not None:
        instrument_capacity_tasks(app)
        if "--check" not in sys.argv:
            instrument_shutdown(app)
    if os.getenv("API_PROCESS_ROLE", "combined") == "control":
        install_control_claim_barrier()
        return app
    install_delayed_clip_client()
    return add_capacity_routes(app)


def production_protocol_module():
    from importlib import import_module

    try:
        return import_module("app.server_protocol")
    except ModuleNotFoundError as exc:
        if exc.name not in {"app", "app.server_protocol"}:
            raise
        return None  # Frozen historical API source predates transport abort.


def api_transport_options(app, data):
    product = production_protocol_module()
    protocol = product.auto_protocol() if product is not None else None
    probe_id = data.get("API_SENDER_PROBE_ID")
    wrapped = app
    options = {}
    if probe_id is not None:
        if data.get("API_ENV", {}).get("API_PROCESS_ROLE") != "http":
            raise ValueError("sender probe requires an explicit HTTP role")
        from scripts.capacity.api_sender_probe import install_api_transport_probe

        wrapped, protocol = install_api_transport_probe(
            app, probe_id=probe_id, token=data["INTERNAL_TOKEN"]
        )
        options["loop"] = "asyncio"
    if protocol is not None:
        options["http"] = protocol
    product_types = tuple(
        cls
        for cls in (
            getattr(product, "BoundedH11Protocol", None),
            getattr(product, "BoundedHttpToolsProtocol", None),
        )
        if cls is not None
    )
    app.state.capacity_response_abort_capable = bool(
        protocol is not None and product_types and issubclass(protocol, product_types)
    )
    return wrapped, options


class LazyCapacityApp:
    def __init__(self) -> None:
        self._app: FastAPI | None = None

    async def __call__(self, scope, receive, send) -> None:
        if self._app is None:
            self._app = create_capacity_app()
        await self._app(scope, receive, send)


app = LazyCapacityApp()


def _stream_relay_snapshot(stream):
    snapshot = getattr(stream, "snapshot", None)
    value = snapshot() if callable(snapshot) else None
    if isinstance(value, dict) and "relay_retained_bytes" in value:
        return {"relay_retained_bytes": value["relay_retained_bytes"]}
    return {}


if __name__ == "__main__":
    if "--check" in sys.argv:
        create_capacity_app()
        from app.config import get_settings
        from app.services.common.fleet_startup import validate_startup_fleet

        validate_startup_fleet(get_settings())
        raise SystemExit(0)
    import uvicorn

    from scripts.capacity.loop_lag import RecordLoopLag
    from scripts.capacity.timing import RecordRequestTiming

    measured_app, transport_options = api_transport_options(create_capacity_app(), runtime())
    uvicorn.run(
        RecordLoopLag(RecordRequestTiming(measured_app)),
        host=DEFAULT_HOST,
        port=urlparse(runtime()["API_URL"]).port,
        log_level="info",
        **transport_options,
    )
