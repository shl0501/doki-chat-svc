"""Chat 쪽 명령 단계 계측. 불투명 id만 남기고 대화 내용과 SQL 파라미터는 남기지 않는다.

API 저장소의 `app/services/common/command_stages.py`와 같은 레코드 계약을 쓴다.
`role`과 phase 목록만 다르고 identity 필드는 동일하다. 두 프로세스의
`started_ns`/`ended_ns`는 각자의 monotonic 값이므로 집계기는 같은 프로세스
안에서만 구간을 계산하고, 프로세스 사이는 identity로만 연결한다.

모든 구간은 진입에서 open 레코드를 남기고 종료에서 정확히 한 번의 종료 레코드를
남긴다. 취소로 사라진 구간은 0ms 표본이 아니라 종료 누락으로 보인다. 레코드는
유한한 링 버퍼에만 쌓이고 요청 경로는 디스크를 만지지 않는다. 버퍼가 가득 차면
drop을 세고, drop이 하나라도 있으면 축약 보고서는 무결성 게이트를 실패로 판정한다.

lifecycle 실행은 스레드에서 돌기 때문에 identity는 ContextVar에 담아 스레드마다
따로 유지한다. 실행 스레드는 claim을 받은 직후에 스스로 identity를 묶는다.
"""

from __future__ import annotations

import json
import os
import threading
import time
from collections import OrderedDict, deque
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path

SCHEMA_VERSION = 1
ROLE = "chat"
PHASES = (
    "command_commit",
    "ready_wait",
    "execution_queue",
    "execution_claim",
    "execution_run",
    "completion_commit",
)
# 어떤 phase도 다른 phase 안에 들어가지 않으므로 한 명령에 대해 합산할 수 있다.
# 아래 중첩 구간은 자신을 연 phase 의 자식이므로 따로 보고한다. 부모와 자식을
# 더하면 같은 시간을 두 번 세게 된다.
PHASE_PARENTS = {name: None for name in PHASES}
NESTED_SPANS = ("db_pool_wait", "db_checkout", "runner_wait", "request_owner")
NESTED_PARENTS = {name: "phase" for name in NESTED_SPANS}
# ready_wait 은 명령이 durable 대기 상태로 돌아간 이유로 나눈다. generation 은
# 활성 생성이 남은 경우, assessment 는 cutoff turn 까지 평가가 도달하지 않은
# 경우, retry_due 는 실패나 경합으로 다음 due 시각을 받은 경우다.
READY_WAIT_REASONS = ("generation", "assessment", "retry_due")
COMMAND_KINDS = ("session", "end", "check")
REQUEST_OWNER_SEGMENTS = ("preparation", "binding", "upstream", "stream", "cleanup")
OUTCOMES = ("ok", "error", "timeout", "cancelled", "rejected")
IDENTITY_FIELDS = ("request_id", "call_id", "run_id", "operation_id", "attempt")
DUE_AT_SOURCES = (
    "database_default_now",
    "observed_eligible",
    "committed_transition",
    "unknown",
)
_CAPACITY = 20_000

_records: deque[dict] = deque(maxlen=_CAPACITY)
_dropped = 0
# durable 대기는 한 번의 호출 안에서 끝나지 않는다. 대기에 들어간 시각을 명령마다
# 기억해 두었다가, 같은 프로세스가 그 명령을 다시 claim 했을 때만 실제 ready_wait
# 구간으로 닫는다. 다른 프로세스가 claim 했다면 짝이 맞지 않으므로 구간을 만들지
# 않고 누락으로 남긴다. 벽시계로 두 프로세스의 시각을 이어 붙이지 않는다.
_WAIT_TRACK_LIMIT = 10_000
_waits: "OrderedDict[str, tuple[int, str]]" = OrderedDict()
_waits_lock = threading.Lock()
# runner 대기는 permit 을 받는 순간 끝난다. 그 순간은 runner 안에서 알리므로 열린
# 손잡이를 이 task 의 context 에 둔다. 손잡이가 없으면 알림은 아무 일도 하지 않는다.
_pending_runner_wait: ContextVar[dict | None] = ContextVar(
    "chat_command_stage_runner_wait", default=None
)
_identity: ContextVar[dict | None] = ContextVar("chat_command_stage_identity", default=None)
# 가장 안쪽에서 열려 있는 phase 다. 중첩 구간이 부모 이름을 스스로 찾게 해서 호출
# 지점마다 같은 이름을 반복하지 않는다. 명령 phase 밖에서 열린 구간은
# parent_phase 가 None 으로 남고 집계기에서 미귀속으로 보고된다.
_current_phase: ContextVar[str | None] = ContextVar(
    "chat_command_stage_current_phase", default=None
)
_UNSET = object()


def current_phase() -> str | None:
    return _current_phase.get()


def _parent(parent_phase) -> str | None:
    if parent_phase is _UNSET:
        return _current_phase.get()
    if parent_phase is not None and parent_phase not in PHASES:
        raise ValueError("unknown command stage phase")
    return parent_phase


def _emit(record: dict) -> None:
    global _dropped
    if len(_records) == _CAPACITY:
        _dropped += 1
    _records.append(record)


def _outcome(exc: BaseException | None) -> str:
    if exc is None:
        return "ok"
    if type(exc).__name__ == "CancelledError":
        return "cancelled"
    if isinstance(exc, TimeoutError):
        return "timeout"
    # 용량 거절은 이름으로 판정한다. 계측이 도메인 예외를 import 하지 않게 한다.
    if type(exc).__name__ in {
        "LifecycleBacklogFull",
        "LifecycleAdmissionDisabled",
        "LifecycleCommandConflict",
        "BoundedCallCapacityExceeded",
        "GenerationCapacityExceeded",
        "GenerationInProgress",
    }:
        return "rejected"
    return "error"


def _blank() -> dict:
    return {name: None for name in IDENTITY_FIELDS}


def current() -> dict:
    bound = _identity.get()
    return dict(bound) if bound is not None else _blank()


def _known(values: dict) -> dict:
    unknown = set(values) - set(IDENTITY_FIELDS)
    if unknown:
        raise ValueError("unknown command identity field")
    return {key: value for key, value in values.items() if value is not None}


def bind(**values) -> None:
    """이 스레드의 identity 를 교체한다. 넘기지 않은 필드는 null 로 남긴다."""
    _identity.set({**_blank(), **_known(values)})


def rebind(**values) -> None:
    """도중에 알게 된 id 를 이미 알고 있던 id 를 버리지 않고 덧붙인다."""
    _identity.set({**current(), **_known(values)})


@contextmanager
def identity(**values):
    token = _identity.set({**current(), **_known(values)})
    try:
        yield
    finally:
        _identity.reset(token)


def link(**values) -> None:
    """나중에 알게 된 identity 를 지금 묶여 있는 identity 에 연결하는 레코드다."""
    learned = _known(values)
    _emit(
        {
            "schema_version": SCHEMA_VERSION,
            "event": "command_stage_link",
            "role": ROLE,
            **current(),
            "learned": {key: learned.get(key) for key in IDENTITY_FIELDS},
            "at_ns": time.monotonic_ns(),
        }
    )


def _base(**extra) -> dict:
    return {"schema_version": SCHEMA_VERSION, "role": ROLE, **current(), **extra}


def note_ready_wait(reason: str) -> None:
    """명령이 durable 대기 상태로 돌아간 시각과 이유를 기억한다."""
    if reason not in READY_WAIT_REASONS:
        raise ValueError("unknown ready wait reason")
    key = current()["operation_id"]
    if key is None:
        return
    with _waits_lock:
        _waits[key] = (time.monotonic_ns(), reason)
        _waits.move_to_end(key)
        while len(_waits) > _WAIT_TRACK_LIMIT:
            _waits.popitem(last=False)


def close_ready_wait(*, command_kind: str | None = None) -> bool:
    """같은 프로세스가 기록한 대기 시작과 지금의 claim 을 하나의 구간으로 닫는다."""
    key = current()["operation_id"]
    if key is None:
        return False
    with _waits_lock:
        started = _waits.pop(key, None)
    if started is None:
        return False
    started_ns, reason = started
    emit_phase(
        "ready_wait",
        started_ns=started_ns,
        ended_ns=time.monotonic_ns(),
        command_kind=command_kind,
        reason=reason,
    )
    return True


def pending_ready_waits() -> int:
    with _waits_lock:
        return len(_waits)


def _check_reason(name: str, reason: str | None) -> None:
    if name == "ready_wait" and reason is not None and reason not in READY_WAIT_REASONS:
        raise ValueError("unknown ready wait reason")


@contextmanager
def phase(name: str, *, command_kind: str | None = None, reason: str | None = None, **extra):
    if name not in PHASES:
        raise ValueError("unknown command stage phase")
    if command_kind is not None and command_kind not in COMMAND_KINDS:
        raise ValueError("unknown command kind")
    _check_reason(name, reason)
    started_ns = time.monotonic_ns()
    opened = current()
    _emit(
        _base(
            event="command_stage_open",
            phase=name,
            command_kind=command_kind,
            reason=reason,
            started_ns=started_ns,
            **extra,
        )
    )
    outcome = "ok"
    token = _current_phase.set(name)
    try:
        yield
    except BaseException as exc:
        outcome = _outcome(exc)
        raise
    finally:
        _current_phase.reset(token)
        # 다른 identity 필드는 open 시점 값을 유지해서 open 과 close 가 같은 키로
        # 짝을 이루게 한다. 구간이 실행 도중에 알게 된 값은 `learned` 에 따로
        # 남기고, 원래 값을 조용히 바꾸지 않는다.
        closing = current()
        _emit(
            {
                "schema_version": SCHEMA_VERSION,
                "event": "command_stage",
                "role": ROLE,
                **{
                    key: closing[key]
                    if key == "attempt" and opened["attempt"] is None
                    else opened[key]
                    for key in IDENTITY_FIELDS
                },
                "learned": {
                    key: closing[key]
                    for key in IDENTITY_FIELDS
                    if closing[key] != opened[key]
                },
                "phase": name,
                "command_kind": command_kind,
                "reason": reason,
                "started_ns": started_ns,
                "ended_ns": time.monotonic_ns(),
                "outcome": outcome,
                **extra,
            }
        )


def emit_phase(name: str, *, started_ns: int, ended_ns: int | None, outcome: str = "ok",
               command_kind: str | None = None, reason: str | None = None, **extra) -> None:
    """이미 측정이 끝난 phase 를 기록한다. `ended_ns=None` 은 종료 누락을 뜻한다."""
    if name not in PHASES:
        raise ValueError("unknown command stage phase")
    if outcome not in OUTCOMES:
        raise ValueError("unknown command stage outcome")
    _check_reason(name, reason)
    fields = dict(phase=name, command_kind=command_kind, reason=reason)
    _emit(_base(event="command_stage_open", started_ns=started_ns, **fields))
    if ended_ns is not None:
        _emit(
            _base(
                event="command_stage",
                started_ns=started_ns,
                ended_ns=ended_ns,
                outcome=outcome,
                **fields,
                **extra,
            )
        )


@contextmanager
def nested(span: str, *, parent_phase=_UNSET, reason: str | None = None,
           segment: str | None = None):
    """`parent_phase` 의 자식 구간이다. 집계기는 이 값을 부모에 더하지 않는다."""
    if span not in NESTED_SPANS:
        raise ValueError("unknown command stage nested span")
    parent_phase = _parent(parent_phase)
    if segment is not None and segment not in REQUEST_OWNER_SEGMENTS:
        raise ValueError("unknown request owner segment")
    started_ns = time.monotonic_ns()
    fields = dict(span=span, parent_phase=parent_phase, reason=reason, segment=segment)
    _emit(_base(event="command_stage_nested_open", started_ns=started_ns, **fields))
    outcome = "ok"
    try:
        yield
    except BaseException as exc:
        outcome = _outcome(exc)
        raise
    finally:
        _emit(
            _base(
                event="command_stage_nested",
                started_ns=started_ns,
                ended_ns=time.monotonic_ns(),
                outcome=outcome,
                **fields,
            )
        )


def emit_nested(span: str, *, started_ns: int, ended_ns: int | None, parent_phase=_UNSET,
                outcome: str = "ok", reason: str | None = None, segment: str | None = None,
                **extra) -> None:
    """이미 측정이 끝난 중첩 구간을 기록한다. `ended_ns=None` 은 종료 누락을 뜻한다."""
    if span not in NESTED_SPANS:
        raise ValueError("unknown command stage nested span")
    parent_phase = _parent(parent_phase)
    if outcome not in OUTCOMES:
        raise ValueError("unknown command stage outcome")
    fields = dict(span=span, parent_phase=parent_phase, reason=reason, segment=segment)
    _emit(_base(event="command_stage_nested_open", started_ns=started_ns, **fields))
    if ended_ns is not None:
        _emit(
            _base(
                event="command_stage_nested",
                started_ns=started_ns,
                ended_ns=ended_ns,
                outcome=outcome,
                **fields,
                **extra,
            )
        )


def begin_nested(span: str, *, parent_phase=_UNSET, reason: str | None = None,
                 segment: str | None = None) -> dict:
    """구간의 시작만 먼저 기록한다. 끝은 `end_nested` 가 정확히 한 번 닫는다."""
    if span not in NESTED_SPANS:
        raise ValueError("unknown command stage nested span")
    parent_phase = _parent(parent_phase)
    if segment is not None and segment not in REQUEST_OWNER_SEGMENTS:
        raise ValueError("unknown request owner segment")
    started_ns = time.monotonic_ns()
    fields = dict(span=span, parent_phase=parent_phase, reason=reason, segment=segment)
    _emit(_base(event="command_stage_nested_open", started_ns=started_ns, **fields))
    return {"started_ns": started_ns, "closed": False, **fields}


def end_nested(handle: dict | None, *, outcome: str = "ok") -> None:
    if handle is None or handle["closed"]:
        return
    if outcome not in OUTCOMES:
        raise ValueError("unknown command stage outcome")
    handle["closed"] = True
    _emit(
        _base(
            event="command_stage_nested",
            started_ns=handle["started_ns"],
            ended_ns=time.monotonic_ns(),
            outcome=outcome,
            span=handle["span"],
            parent_phase=handle["parent_phase"],
            reason=handle["reason"],
            segment=handle["segment"],
        )
    )


def begin_runner_wait(*, reason: str | None = None) -> dict:
    handle = begin_nested("runner_wait", reason=reason)
    _pending_runner_wait.set(handle)
    return handle


def close_runner_wait(*, outcome: str = "ok") -> None:
    """runner permit 을 받은 시점에 호출한다. 열린 대기가 없으면 아무 일도 없다."""
    handle = _pending_runner_wait.get()
    if handle is None:
        return
    _pending_runner_wait.set(None)
    end_nested(handle, outcome=outcome)


def readiness(*, command_kind: str | None = None, due_at_source: str,
              eligible_observed_ns: int | None = None,
              ready_commit_ns: int | None = None,
              due_age_ms: float | None = None,
              reason: str | None = None) -> None:
    """최초 eligible 관측과 실제 ready 전환 commit 을 구분해서 남긴다.

    `available_at` 이 데이터베이스 기본값이면 `due_at_source` 는
    `database_default_now` 이다. 이 값은 행이 주장하는 due 시각일 뿐이고 어떤
    프로세스가 그것을 관측할 수 있게 된 시각이 아니다. `ready_commit_ns` 는 이
    프로세스가 직접 그 전환을 commit 한 경우에만 채우고, 그렇지 않으면 벽시계를
    빌려 쓰지 않고 null 로 남긴다.
    """
    if due_at_source not in DUE_AT_SOURCES:
        raise ValueError("unknown due_at source")
    if command_kind is not None and command_kind not in COMMAND_KINDS:
        raise ValueError("unknown command kind")
    _check_reason("ready_wait", reason)
    _emit(
        _base(
            event="command_stage_readiness",
            command_kind=command_kind,
            due_at_source=due_at_source,
            eligible_observed_ns=eligible_observed_ns,
            ready_commit_ns=ready_commit_ns,
            due_age_ms=due_age_ms,
            reason=reason,
        )
    )


def deadline(*, command_kind: str | None = None, absolute_deadline_ns: int,
             first_request_ns: int | None, budget_seconds: float,
             budget_scope: str = "attempt") -> None:
    """이 시도가 실제로 적용받은 마감과 그 마감의 출처를 남긴다.

    `budget_scope="attempt"` 는 최초 요청의 절대 마감을 물려받지 않고 이번 시도가
    예산을 새로 받았다는 뜻이다. 최초 요청의 monotonic 시각을 이 프로세스가 모르면
    `first_request_ns` 는 null 로 남긴다. 절대 마감을 벽시계로 복원하지 않는다.
    """
    if command_kind is not None and command_kind not in COMMAND_KINDS:
        raise ValueError("unknown command kind")
    if budget_scope not in ("attempt", "first_request"):
        raise ValueError("unknown deadline budget scope")
    _emit(
        _base(
            event="command_stage_deadline",
            command_kind=command_kind,
            absolute_deadline_ns=absolute_deadline_ns,
            first_request_ns=first_request_ns,
            budget_seconds=budget_seconds,
            budget_scope=budget_scope,
            observed_ns=time.monotonic_ns(),
        )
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
    _identity.set(None)
    with _waits_lock:
        _waits.clear()


def write_jsonl(path) -> int:
    """요청 경로 밖에서 디스크로 내보낸다. 목적지는 호출자가 정한다."""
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
                    "event": "command_stage_drain",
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
    """운영자가 목적지를 지정했을 때만 링 버퍼를 파일로 내보낸다."""
    path = os.environ.get("COMMAND_STAGE_LOG")
    return write_jsonl(path) if path else None
