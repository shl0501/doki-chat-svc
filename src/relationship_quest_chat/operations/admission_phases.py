"""Chat 쪽 접수 단계 계측. 불투명 id만 남기고 대화 내용·SQL 파라미터는 남기지 않는다.

API 저장소의 `app/services/common/admission_phases.py`와 같은 레코드 계약을 쓴다.
`role`만 다르고 `correlation_id`는 두 프로세스가 공유하는 `X-Request-Id`다. 두
프로세스의 `started_ns`/`ended_ns`는 각자의 monotonic 값이므로 집계기는 같은
프로세스 안에서만 구간을 계산하고, 프로세스 사이는 id로만 연결한다.

모든 구간은 진입에서 open 레코드, 종료에서 정확히 한 번의 종료 레코드를 남긴다.
취소로 사라진 구간은 0ms 표본이 아니라 "종료 누락"으로 보인다. 레코드는 유한한 링
버퍼에만 쌓이고 요청 경로는 디스크를 만지지 않는다. 버퍼가 가득 차면 drop을 세고,
drop이 하나라도 있으면 축약 보고서는 무결성 게이트를 실패로 판정한다.
"""

from __future__ import annotations

import asyncio
import json
import os
import time
from collections import deque
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from uuid import uuid4

SCHEMA_VERSION = 1
ROLE = "chat"
PHASES = ("admission_tx", "provider_wait", "provider_run")
# provider_run 은 provider_wait 뒤에 오는 형제 구간이고 admission_tx 안에 들어가지
# 않는다. db_call 구간만 admission_tx 의 자식이므로 합산할 때 제외한다.
PHASE_PARENTS = {"admission_tx": None, "provider_wait": None, "provider_run": None}
OUTCOMES = ("ok", "error", "timeout", "cancelled", "rejected")
_CAPACITY = 20_000

_records: deque[dict] = deque(maxlen=_CAPACITY)
_dropped = 0
_correlation: ContextVar[tuple[str, int | None] | None] = ContextVar(
    "chat_admission_correlation", default=None
)


def _emit(record: dict) -> None:
    global _dropped
    if len(_records) == _CAPACITY:
        _dropped += 1
    _records.append(record)


def _outcome(exc: BaseException | None) -> str:
    if exc is None:
        return "ok"
    if isinstance(exc, asyncio.CancelledError):
        return "cancelled"
    if isinstance(exc, TimeoutError):
        return "timeout"
    # 용량 거절은 이름으로 판정한다. 계측이 도메인 예외를 import 하지 않게 한다.
    if type(exc).__name__ in {
        "GenerationCapacityExceeded",
        "BoundedCallCapacityExceeded",
        "AssessmentBacklog",
        "GenerationInProgress",
    }:
        return "rejected"
    return "error"


def _identity() -> tuple[str, int | None]:
    current = _correlation.get()
    return current if current is not None else ("unbound", None)


def bind(correlation_id: str | None, *, attempt: int | None = None) -> None:
    """요청 task 안에서 묶는다. 요청이 끝나면 context 복사본과 함께 사라진다."""
    if not correlation_id:
        correlation_id = "local-" + uuid4().hex
    _correlation.set((correlation_id, attempt))


def rebind(correlation_id: str | None = None, *, attempt: int | None = None) -> None:
    current = _correlation.get()
    if current is None:
        return
    _correlation.set(
        (
            correlation_id if correlation_id is not None else current[0],
            attempt if attempt is not None else current[1],
        )
    )


@contextmanager
def correlation(correlation_id: str, *, attempt: int | None = None):
    if not isinstance(correlation_id, str) or not correlation_id.strip():
        raise ValueError("correlation id must be a non-empty string")
    token = _correlation.set((correlation_id, attempt))
    try:
        yield
    finally:
        _correlation.reset(token)


def link(*, run_id=None, generation_job_id=None, attempt=None) -> None:
    """요청 correlation 을 run/job/attempt 에 잇는다. 없는 id 를 만들지 않는다."""
    correlation_id, bound_attempt = _identity()
    _emit(
        {
            "schema_version": SCHEMA_VERSION,
            "event": "admission_link",
            "role": ROLE,
            "correlation_id": correlation_id,
            "run_id": run_id,
            "generation_job_id": generation_job_id,
            "attempt": attempt if attempt is not None else bound_attempt,
            "at_ns": time.monotonic_ns(),
        }
    )


def begin(name: str, *, operation: str | None = None) -> dict:
    """구간을 연다. 반환한 handle 은 정확히 한 번 `end` 로 닫아야 한다."""
    if name not in PHASES:
        raise ValueError("unknown admission phase")
    correlation_id, attempt = _identity()
    handle = {
        "phase": name,
        "operation": operation,
        "correlation_id": correlation_id,
        "attempt": attempt,
        "started_ns": time.monotonic_ns(),
        "closed": False,
    }
    _emit(
        {
            "schema_version": SCHEMA_VERSION,
            "event": "admission_phase_open",
            "role": ROLE,
            "phase": name,
            "correlation_id": correlation_id,
            "attempt": attempt,
            "started_ns": handle["started_ns"],
        }
    )
    return handle


def end(handle: dict | None, *, outcome: str = "ok") -> None:
    if handle is None or handle["closed"]:
        return
    if outcome not in OUTCOMES:
        raise ValueError("unknown admission outcome")
    handle["closed"] = True
    _emit(
        {
            "schema_version": SCHEMA_VERSION,
            "event": "admission_phase",
            "role": ROLE,
            "phase": handle["phase"],
            "correlation_id": handle["correlation_id"],
            "attempt": handle["attempt"],
            "started_ns": handle["started_ns"],
            "ended_ns": time.monotonic_ns(),
            "outcome": outcome,
        }
    )


@contextmanager
def phase(name: str):
    handle = begin(name)
    outcome = "ok"
    try:
        yield handle
    except BaseException as exc:
        outcome = _outcome(exc)
        raise
    finally:
        end(handle, outcome=outcome)


@contextmanager
def db_call(operation: str):
    """저장소 트랜잭션 한 건의 점유 시간. 네트워크 대기는 포함하지 않는다."""
    correlation_id, attempt = _identity()
    started_ns = time.monotonic_ns()
    outcome = "ok"
    try:
        yield
    except BaseException as exc:
        outcome = _outcome(exc)
        raise
    finally:
        _emit(
            {
                "schema_version": SCHEMA_VERSION,
                "event": "admission_db_call",
                "role": ROLE,
                "phase": "admission_tx",
                "operation": operation,
                "correlation_id": correlation_id,
                "attempt": attempt,
                "started_ns": started_ns,
                "ended_ns": time.monotonic_ns(),
                "outcome": outcome,
            }
        )


def dropped() -> int:
    return _dropped


def snapshot() -> dict:
    return {
        "schema_version": SCHEMA_VERSION,
        "role": ROLE,
        "dropped": _dropped,
        "buffered": len(_records),
        "capacity": _CAPACITY,
        "records": [dict(record) for record in _records],
    }


def drain() -> list[dict]:
    records = [dict(record) for record in _records]
    _records.clear()
    return records


def reset() -> None:
    global _dropped
    _records.clear()
    _dropped = 0


def write_jsonl(path) -> int:
    records = drain()
    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    with destination.open("a") as handle:
        for record in records:
            handle.write(json.dumps(record, separators=(",", ":")) + "\n")
        handle.write(
            json.dumps(
                {
                    "schema_version": SCHEMA_VERSION,
                    "event": "admission_phase_drain",
                    "role": ROLE,
                    "records": len(records),
                    "dropped": _dropped,
                },
                separators=(",", ":"),
            )
            + "\n"
        )
    return len(records)


def drain_on_shutdown() -> int | None:
    path = os.environ.get("ADMISSION_PHASE_LOG")
    return write_jsonl(path) if path else None
