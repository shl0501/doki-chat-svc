"""Local harness telemetry; no production patches or cross-host clock assumptions.

Only duration, outcome, fixed metric names, and the local monotonic clock are added.
DB acquisition includes checkout/connect/pre-ping. HTTP pool wait ends at assignment,
before socket connection or response I/O. Provider admission includes slot and rate/
token-budget acquisition, excluding the call body. No latency thresholds are added.
"""

from __future__ import annotations

import asyncio
import atexit
import fcntl
import hashlib
import json
import logging
import math
import os
import struct
import threading
import time
from collections import Counter, defaultdict, deque
from contextlib import asynccontextmanager
from dataclasses import asdict, is_dataclass
from functools import wraps
from pathlib import Path

MONOTONIC_FIELD = "capacityAtMonotonicSeconds"
METRICS = (
    "event_loop_lag_ms",
    "db_acquisition_ms",
    "http_pool_wait_ms",
    "provider_admission_wait_ms",
    "http_admission_wait_ms",
)
_HEALTH = struct.Struct("!QQQQdQQ")
_MIRRORED_FIELDS = {
    "assessment.started": {"runId", "turnNo", "role", "jobAgeMs"},
    "http.request.completed": {"method", "route", "statusClass", "requestId"},
    "db.pool_checkout": {"queueWaitMs", "outcome"},
    "provider.admitted": {
        "queueWaitMs",
        "inFlight",
        "reservedTokens",
        "rpmEnforced",
        "tpmEnforced",
    },
    "provider.call_started": {
        "jobId",
        "attempt",
        "provider",
        "endpoint",
        "runId",
        "turnNo",
        "role",
        "inFlight",
        "providerStartedAtMonotonicMs",
    },
    "provider.call_finished": {
        "jobId",
        "attempt",
        "provider",
        "endpoint",
        "runId",
        "turnNo",
        "role",
        "inFlight",
        "providerStartedAtMonotonicMs",
        "providerCompletedAtMonotonicMs",
        "latencyMs",
        "totalTokens",
        "outcome",
    },
}


class TelemetrySink:
    """One bounded, serialized file sink; sink faults never escape into its caller.

    A fixed-size health sidecar records even failed/partial event writes. Its
    checksum makes a torn health write invalid evidence. Files are unbuffered, so
    there is no separate text/newline write or flush after a business operation.
    This is process-local test evidence, not fsync-backed production durability.
    """

    def __init__(self, path):
        self.path = Path(path)
        self._lock = threading.Lock()
        self._fd = self._health_fd = None
        self._closed = False
        self.attempted = self.written = self.dropped = self.sink_errors = 0
        self.last_at = time.monotonic()
        self.pid, self.instance = os.getpid(), time.monotonic_ns()
        try:
            self._fd = os.open(self.path, os.O_CREAT | os.O_WRONLY | os.O_APPEND, 0o600)
            self._health_fd = os.open(
                self.path.with_suffix(self.path.suffix + ".health"),
                os.O_CREAT | os.O_RDWR | os.O_TRUNC,
                0o600,
            )
        except Exception:
            self.sink_errors += 1
        self._publish_health()

    def _publish_health(self):
        try:
            payload = _HEALTH.pack(
                self.attempted,
                self.written,
                self.dropped,
                self.sink_errors,
                self.last_at,
                self.pid,
                self.instance,
            )
            data = payload + hashlib.sha256(payload).digest()
            if self._health_fd is None or os.pwrite(self._health_fd, data, 0) != len(data):
                raise OSError("telemetry health write incomplete")
        except Exception:
            self.sink_errors += 1

    def _write_bytes(self, data):
        if self._fd is None or self._closed:
            raise OSError("telemetry sink unavailable")
        fcntl.flock(self._fd, fcntl.LOCK_EX)
        try:
            if os.write(self._fd, data) != len(data):
                raise OSError("telemetry write incomplete")
        finally:
            fcntl.flock(self._fd, fcntl.LOCK_UN)

    def emit(self, payload):
        with self._lock:
            self.attempted += 1
            try:
                event = dict(payload)
                if MONOTONIC_FIELD not in event:
                    event[MONOTONIC_FIELD] = time.monotonic()
                self.last_at = event[MONOTONIC_FIELD]
                event.update(
                    telemetrySequence=self.attempted,
                    telemetryDropped=self.dropped,
                    telemetrySinkErrors=self.sink_errors,
                    telemetryPid=self.pid,
                    telemetryInstance=self.instance,
                )
                data = (
                    json.dumps(event, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
                    + "\n"
                ).encode()
                self._write_bytes(data)
                self.written += 1
                success = True
            except Exception:
                self.dropped += 1
                self.sink_errors += 1
                success = False
            self._publish_health()
            return success

    def close(self):
        with self._lock:
            if self._closed:
                return
            self._closed = True
            try:
                self.last_at = time.monotonic()
            except Exception:
                self.sink_errors += 1
            self._publish_health()
            for name in ("_fd", "_health_fd"):
                fd = getattr(self, name)
                if fd is not None:
                    try:
                        os.close(fd)
                    except Exception:
                        pass
                    setattr(self, name, None)


_sink = None


def configure_telemetry():
    """Optional for imports/preflight; live harness roles set an absolute file path."""
    global _sink
    value = os.environ.get("CAPACITY_TELEMETRY_PATH")
    if not value:
        return
    if _sink is not None and _sink.path == Path(value):
        return
    close_telemetry()
    _sink = TelemetrySink(value)


def close_telemetry():
    global _sink
    if _sink is not None:
        _sink.close()
        _sink = None


atexit.register(close_telemetry)


def emit_telemetry(payload):
    """Do not turn observer failures into admission failures or mask cancellation."""
    if _sink is None:
        return False
    try:
        return _sink.emit(payload)
    except Exception:
        # Even an unexpected sink implementation failure is outside business flow.
        # An absent/stale health sidecar prevents an evidence pass.
        return False


def _event_raw(event):
    if is_dataclass(event):
        return asdict(event)
    if isinstance(event, dict):
        return event
    return vars(event)


def _safe_event_value(value):
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value >= 0 else None
    if isinstance(value, float):
        return value if math.isfinite(value) and value >= 0 else None
    if value is None:
        return None
    if isinstance(value, str):
        allowed = all(ch.isalnum() or ch in "._-" for ch in value)
        return value if allowed and len(value) <= 120 else None
    return None


def _emit_api_capacity_event(source, event, fields):
    try:
        raw = _event_raw(event)
        payload = {"event": "api.capacity.event", "source": source}
        for field in fields:
            payload[field] = _safe_event_value(raw.get(field))
        emit_telemetry(payload)
    except Exception:
        # Capacity observations are evidence only; they must not affect product flow.
        emit_telemetry({"event": "api.capacity.event", "source": source, "invalid": True})


class _TelemetryDeque(deque):
    def __init__(self, existing, *, source, fields):
        super().__init__(existing, maxlen=getattr(existing, "maxlen", None))
        self._capacity_event_source = source
        self._capacity_event_fields = fields

    def append(self, event):
        super().append(event)
        _emit_api_capacity_event(
            self._capacity_event_source,
            event,
            self._capacity_event_fields,
        )


def _wrap_event_deque(existing, *, source, fields):
    if isinstance(existing, _TelemetryDeque):
        return existing
    return _TelemetryDeque(existing, source=source, fields=fields)


_CAPACITY_EVENT_FIELDS = ("lane", "purpose", "active", "waiting", "wait_ms", "outcome", "reason")
_STREAM_EVENT_FIELDS = (
    "phase",
    "request_owners",
    "binding_waiters",
    "active_streams",
    "duration_ms",
    "outcome",
    "reason",
)
_LIFECYCLE_EXECUTION_EVENT_FIELDS = (
    "purpose",
    "active",
    "waiting",
    "due_age_ms",
    "claim_wait_ms",
    "execution_ms",
    "outcome",
    "reason",
)
_LIFECYCLE_COMPLETION_EVENT_FIELDS = (
    "purpose",
    "active",
    "waiting",
    "acquire_wait_ms",
    "claim_ms",
    "execution_ms",
    "outcome",
    "reason",
)
_LIFECYCLE_OBSERVER_EVENT_FIELDS = (
    "purpose",
    "active",
    "waiting",
    "wait_ms",
    "outcome",
    "reason",
)


def _bounded_budget_source(event):
    try:
        lane = _safe_event_value(_event_raw(event).get("lane"))
    except Exception:
        lane = None
    if lane in {"short", "history", "finalization"}:
        return f"rest_lanes.{lane}"
    if lane == "lifecycle_execution":
        return "lifecycle_execution.budget"
    return f"bounded_budget.{lane or 'unknown'}"


def instrument_bounded_capacity_events(owner):
    original = owner._record
    if getattr(original, "_capacity_event_stream", False):
        return

    @wraps(original)
    def measured(self, *args, **kwargs):
        value = original(self, *args, **kwargs)
        try:
            _emit_api_capacity_event(
                _bounded_budget_source(self.events[-1]),
                self.events[-1],
                _CAPACITY_EVENT_FIELDS,
            )
        except Exception:
            emit_telemetry({"event": "api.capacity.event", "source": "bounded_budget.unknown"})
        return value

    measured._capacity_event_stream = True
    owner._record = measured


def instrument_stream_capacity_events(owner):
    original = owner._record
    if getattr(original, "_capacity_event_stream", False):
        return

    @wraps(original)
    def measured(self, *args, **kwargs):
        value = original(self, *args, **kwargs)
        try:
            _emit_api_capacity_event("stream_capacity", self.events[-1], _STREAM_EVENT_FIELDS)
        except Exception:
            emit_telemetry({"event": "api.capacity.event", "source": "stream_capacity"})
        return value

    measured._capacity_event_stream = True
    owner._record = measured


def instrument_lifecycle_event_deques(finalization_worker):
    if hasattr(finalization_worker, "lifecycle_events"):
        finalization_worker.lifecycle_events = _wrap_event_deque(
            finalization_worker.lifecycle_events,
            source="lifecycle_execution",
            fields=_LIFECYCLE_EXECUTION_EVENT_FIELDS,
        )
    if hasattr(finalization_worker, "completion_events"):
        finalization_worker.completion_events = _wrap_event_deque(
            finalization_worker.completion_events,
            source="lifecycle_completion",
            fields=_LIFECYCLE_COMPLETION_EVENT_FIELDS,
        )
    worker_class = getattr(finalization_worker, "FinalizationWorker", None)
    if worker_class is None:
        return
    original = worker_class.__init__
    if not getattr(original, "_capacity_event_stream", False):

        @wraps(original)
        def initialize(self, *args, **kwargs):
            original(self, *args, **kwargs)
            self.observer_events = _wrap_event_deque(
                self.observer_events,
                source="lifecycle_observers",
                fields=_LIFECYCLE_OBSERVER_EVENT_FIELDS,
            )

        initialize._capacity_event_stream = True
        worker_class.__init__ = initialize
    for worker in getattr(finalization_worker, "_workers", {}).values():
        if hasattr(worker, "observer_events"):
            worker.observer_events = _wrap_event_deque(
                worker.observer_events,
                source="lifecycle_observers",
                fields=_LIFECYCLE_OBSERVER_EVENT_FIELDS,
            )


def instrument_lifecycle_completion_module(module):
    if hasattr(module, "completion_events"):
        module.completion_events = _wrap_event_deque(
            module.completion_events,
            source="lifecycle_completion",
            fields=_LIFECYCLE_COMPLETION_EVENT_FIELDS,
        )


def telemetry_offset(path):
    """Read a byte boundary while no event write is in progress."""
    try:
        with Path(path).open("rb") as handle:
            fcntl.flock(handle, fcntl.LOCK_SH)
            return os.fstat(handle.fileno()).st_size
    except FileNotFoundError:
        return 0


def read_telemetry(path, *, start_byte=0, end_byte=None, completed_after_monotonic=None):
    """Strictly read dedicated evidence; never skip malformed/truncated JSON lines."""
    path = Path(path)
    events, errors, health = [], [], None
    previous = {}
    try:
        with path.open("rb") as handle:
            fcntl.flock(handle, fcntl.LOCK_SH)
            size = os.fstat(handle.fileno()).st_size
            end = size if end_byte is None else end_byte
            if not 0 <= start_byte <= end <= size:
                raise ValueError("invalid telemetry byte range")
            handle.seek(start_byte)
            raw = handle.read(end - start_byte)
        if raw and not raw.endswith(b"\n"):
            errors.append({"error": "truncated telemetry line"})
        for index, line in enumerate(raw.splitlines(), start=1):
            try:
                event = json.loads(line)
                if not isinstance(event, dict) or not isinstance(event.get("event"), str):
                    raise ValueError("invalid event")
                identity = event["telemetryPid"], event["telemetryInstance"]
                sequence, dropped = event["telemetrySequence"], event["telemetryDropped"]
                if (
                    type(sequence) is not int
                    or sequence < 1
                    or type(dropped) is not int
                    or dropped < 0
                ):
                    raise ValueError("invalid sequence")
                if identity in previous and sequence != previous[identity] + 1:
                    errors.append({"line": index, "error": "telemetry sequence gap"})
                if dropped:
                    errors.append({"line": index, "error": "dropped telemetry records"})
                if event.get("telemetrySinkErrors"):
                    errors.append({"line": index, "error": "telemetry sink write errors"})
                previous[identity] = sequence
                events.append(event)
            except (ValueError, TypeError, KeyError):
                errors.append({"line": index, "error": "malformed telemetry line"})
    except (OSError, ValueError):
        errors.append({"error": "telemetry file unavailable or invalid byte range"})
    try:
        # A concurrent fixed-size write may be caught between payload/checksum;
        # retry a bounded number of reads without accepting a torn snapshot.
        for _ in range(3):
            data = path.with_suffix(path.suffix + ".health").read_bytes()
            payload, checksum = data[: _HEALTH.size], data[_HEALTH.size :]
            if len(payload) == _HEALTH.size and hashlib.sha256(payload).digest() == checksum:
                break
        else:
            raise ValueError("invalid health checksum")
        attempted, written, dropped, sink_errors, last_at, pid, instance = _HEALTH.unpack(payload)
        if attempted != written + dropped or not math.isfinite(last_at):
            raise ValueError("invalid health counters")
        health = dict(
            attempted=attempted,
            written=written,
            dropped=dropped,
            sink_errors=sink_errors,
            last_at_monotonic=last_at,
            pid=pid,
            instance=instance,
        )
        if dropped or sink_errors:
            errors.append({"error": "telemetry sink reported dropped records or write errors"})
        if previous.get((pid, instance), 0) > attempted:
            errors.append({"error": "telemetry health is behind recorded events"})
        if completed_after_monotonic is not None and last_at < completed_after_monotonic:
            errors.append({"error": "stale telemetry health"})
    except (OSError, ValueError, struct.error):
        errors.append({"error": "telemetry health unavailable or corrupt"})
    return {"events": events, "errors": errors, "ok": not errors, "health": health}


def install_event_timestamps():
    """Mirror allowlisted operational fields; leave production LogRecords unchanged."""
    previous = logging.getLogRecordFactory()
    if getattr(previous, "_capacity_timestamp_factory", False):
        return

    def factory(*args, **kwargs):
        record = previous(*args, **kwargs)
        message = record.getMessage()
        if not message.startswith("{"):
            return record
        try:
            payload = json.loads(message)
        except (ValueError, TypeError):
            return record
        if isinstance(payload, dict) and payload.get("event") in _MIRRORED_FIELDS:
            name = payload["event"]
            fields = {key: payload[key] for key in _MIRRORED_FIELDS[name] if key in payload}
            emit_telemetry({"event": name, MONOTONIC_FIELD: time.monotonic(), **fields})
        return record

    factory._capacity_timestamp_factory = True
    logging.setLogRecordFactory(factory)


def _record_wait(metric, started, outcome):
    completed = time.monotonic()
    emit_telemetry(
        {
            "event": "capacity.wait",
            "metric": metric,
            "elapsedMs": (completed - started) * 1000,
            "outcome": outcome,
            MONOTONIC_FIELD: completed,
        }
    )


def _instrument_sync(owner, method, metric):
    original = getattr(owner, method)
    if getattr(original, "_capacity_wait_metric", None) == metric:
        return

    @wraps(original)
    def measured(*args, **kwargs):
        started = time.monotonic()
        outcome = "FAIL"
        try:
            value = original(*args, **kwargs)
            outcome = "PASS"
            return value
        finally:
            _record_wait(metric, started, outcome)

    measured._capacity_wait_metric = metric
    setattr(owner, method, measured)


def instrument_pool_connect(pool):
    """The async SQLAlchemy engine invokes this synchronous method in its greenlet."""
    _instrument_sync(pool, "connect", "db_acquisition_ms")


def instrument_async_permit(owner, metric):
    """Observe admission only; preserve the original context's lifetime and exceptions."""
    if metric not in METRICS:
        raise ValueError("unknown capacity metric")
    original = owner.permit
    if getattr(original, "_capacity_wait_metric", None) == metric:
        return

    @asynccontextmanager
    @wraps(original)
    async def measured(*args, **kwargs):
        started = time.monotonic()
        entered = False
        try:
            async with original(*args, **kwargs) as permit:
                entered = True
                _record_wait(metric, started, "PASS")
                yield permit
        except BaseException as exc:
            if not entered:
                outcome = "CANCELLED" if isinstance(exc, asyncio.CancelledError) else "FAIL"
                _record_wait(metric, started, outcome)
            raise

    measured._capacity_wait_metric = metric
    owner.permit = measured


def instrument_rest_lanes(owner):
    """Time the actual REST lane, excluding reentrant no-op permit wrappers."""
    original = owner.__init__
    if getattr(original, "_capacity_rest_lanes", False):
        return

    @wraps(original)
    def initialize(self, *args, **kwargs):
        original(self, *args, **kwargs)
        for lane in self.lanes.values():
            instrument_async_permit(lane, "http_admission_wait_ms")

    initialize._capacity_rest_lanes = True
    owner.__init__ = initialize


def instrument_http_pools():
    """httpcore calls these for fresh and reused HTTPX sync/async connections.

    This is intentionally a harness-only dependency on httpcore internals; the real
    loopback HTTP tests must keep passing when the installed HTTPX/httpcore changes.
    """
    from httpcore._async.connection_pool import AsyncPoolRequest
    from httpcore._sync.connection_pool import PoolRequest

    _instrument_sync(PoolRequest, "wait_for_connection", "http_pool_wait_ms")
    original = AsyncPoolRequest.wait_for_connection
    if getattr(original, "_capacity_wait_metric", None) == "http_pool_wait_ms":
        return

    @wraps(original)
    async def measured(*args, **kwargs):
        started = time.monotonic()
        outcome = "FAIL"
        try:
            value = await original(*args, **kwargs)
            outcome = "PASS"
            return value
        except asyncio.CancelledError:
            outcome = "CANCELLED"
            raise
        finally:
            _record_wait("http_pool_wait_ms", started, outcome)

    measured._capacity_wait_metric = "http_pool_wait_ms"
    AsyncPoolRequest.wait_for_connection = measured


def install_api_instrumentation():
    """Import only after the harness installs its local API environment/source path."""
    from app.db.session import engine
    from app.services.common.capacity import BoundedBudget, CapacityBudgets
    from app.services.common.provider_capacity import ProviderBudget

    configure_telemetry()
    install_event_timestamps()
    instrument_pool_connect(engine.sync_engine.pool)
    instrument_rest_lanes(CapacityBudgets)
    instrument_bounded_capacity_events(BoundedBudget)
    instrument_async_permit(ProviderBudget, "provider_admission_wait_ms")
    instrument_http_pools()
    try:
        from app.services.chat_stream.capacity import StreamCapacity

        instrument_stream_capacity_events(StreamCapacity)
    except Exception:
        pass
    try:
        from app.services.conversation import finalization_worker

        instrument_lifecycle_event_deques(finalization_worker)
    except Exception:
        pass
    try:
        from app.services.conversation import finalization_lifecycle

        instrument_lifecycle_completion_module(finalization_lifecycle)
    except Exception:
        pass


def soak_window_plan(duration):
    warmup, width = (600, 1200) if duration >= 7200 else (300, 300)
    count = max(0, int((duration - warmup) // width))
    return warmup, width, count


def _applicability(role, metric):
    if role == "fake":
        return False, "local provider fixture; not a serving or assessment role"
    if role not in {"api", "chat"} and not role.startswith("worker"):
        return False, "unknown role"
    if metric == "event_loop_lag_ms" and role.startswith("worker"):
        return False, "assessment worker uses a synchronous scheduler, not an event loop"
    if metric == "http_admission_wait_ms" and role != "api":
        return False, "API REST lane admission exists only in the API process"
    return True, None


def _sample(role, event):
    name = event.get("event", event.get("name"))
    if name == "capacity.loop_lag":
        return "event_loop_lag_ms", event.get("lagMs")
    if name == "capacity.wait" and event.get("metric") in METRICS:
        return event["metric"], event.get("elapsedMs")
    if role != "api" and name == "db.pool_checkout":
        # The production field's legacy name is queueWaitMs, but its actual
        # implementation times the entire checkout/connect/pre-ping operation.
        return "db_acquisition_ms", event.get("queueWaitMs")
    if role != "api" and name == "provider.admitted":
        return "provider_admission_wait_ms", event.get("queueWaitMs")
    return None


def _finite_number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def summarize_timing_windows(events_by_role, roles, *, duration, workload_started_monotonic):
    """Reduce events from this run's log byte ranges using one local-machine clock.

    Untimestamped relevant events cannot be assigned to a window and fail the
    evidence gate. Callers must supply only this run's logs, not historical logs.
    Warmup, unfinished tail windows, and cleanup are excluded. Missing samples are
    never replaced with zero; p95 is the nearest-rank statistic of observed samples.
    """
    if duration < 1800:
        return {"ok": True, "applicable": False, "reason": "short run is not a soak test"}
    if not _finite_number(workload_started_monotonic):
        return {
            "ok": False,
            "applicable": True,
            "errors": [{"error": "missing absolute workload monotonic start"}],
        }
    warmup, width, count = soak_window_plan(duration)
    lower = workload_started_monotonic + warmup
    series, outcomes = defaultdict(list), defaultdict(Counter)
    errors = []
    for role in roles:
        if role not in {"api", "chat", "fake"} and not role.startswith("worker"):
            errors.append({"role": role, "error": "unknown role"})
        for event in (events_by_role or {}).get(role, ()):
            sample = _sample(role, event)
            if sample is None:
                continue
            metric, value = sample
            if not _applicability(role, metric)[0]:
                continue
            timestamp = event.get(MONOTONIC_FIELD)
            if not _finite_number(timestamp):
                errors.append(
                    {"role": role, "metric": metric, "error": "missing monotonic timestamp"}
                )
                continue
            index = math.floor((timestamp - lower) / width)
            if index < 0 or index >= count:
                continue
            if not _finite_number(value) or value < 0:
                errors.append(
                    {
                        "role": role,
                        "metric": metric,
                        "window": index,
                        "error": "invalid timing sample",
                    }
                )
                continue
            key = index, role, metric
            series[key].append(value)
            outcome = event.get(
                "outcome", "PASS" if event.get("event") == "provider.admitted" else "unspecified"
            )
            if outcome not in {"PASS", "FAIL", "CANCELLED"}:
                outcome = "unspecified"
            outcomes[key][outcome] += 1
    windows = []
    for index in range(count):
        role_values = {}
        for role in roles:
            values = {}
            for metric in METRICS:
                applicable, reason = _applicability(role, metric)
                ordered = sorted(series[index, role, metric])
                values[metric] = {
                    "applicable": applicable,
                    "count": len(ordered) if applicable else None,
                    "p95_ms": ordered[math.ceil(len(ordered) * 0.95) - 1] if ordered else None,
                }
                if not applicable:
                    values[metric]["reason"] = reason
                else:
                    values[metric]["outcomes"] = dict(outcomes[index, role, metric])
                    if not ordered:
                        errors.append(
                            {
                                "role": role,
                                "metric": metric,
                                "window": index,
                                "error": "missing required signal",
                            }
                        )
            role_values[role] = values
        windows.append(
            {"index": index, "start_monotonic": lower + index * width, "roles": role_values}
        )
    comparisons = {}
    for role in roles:
        for metric in METRICS:
            if _applicability(role, metric)[0]:
                metrics = [window["roles"][role][metric] for window in windows]
                comparisons[f"{role}.{metric}"] = {
                    "p95_ms": [row["p95_ms"] for row in metrics],
                    "counts": [row["count"] for row in metrics],
                }
    return {
        "ok": not errors,
        "applicable": True,
        "clock": "local-machine monotonic seconds; not comparable across hosts",
        "warmup_seconds": warmup,
        "window_seconds": width,
        "uncompared_tail_seconds": duration - warmup - count * width,
        "windows": windows,
        "comparisons": comparisons,
        "errors": errors,
        "definitions": {
            "db_acquisition_ms": "checkout/connect/pre-ping; excludes SQL execution",
            "http_pool_wait_ms": "httpcore connection assignment; excludes connect/request I/O",
            "provider_admission_wait_ms": (
                "concurrency and rate/token budgets; Chat reports admitted attempts only"
            ),
            "http_admission_wait_ms": "API REST lane admission; excludes HTTP request I/O",
        },
        "policy": "compare observed per-window p95 and counts; no new latency thresholds",
    }
