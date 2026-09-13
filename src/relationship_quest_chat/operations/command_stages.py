"""Chat 쪽 명령 단계 계측. 불투명 id만 남기고 대화 내용과 SQL 파라미터는 남기지 않는다.

API 저장소의 `app/services/common/command_stages.py`와 같은 레코드 계약을 쓴다.
`role`과 phase 목록만 다르고 identity 필드는 동일하다. 두 프로세스의
`started_ns`/`ended_ns`는 각자의 monotonic 값이므로 집계기는 같은 프로세스
안에서만 구간을 계산하고, 프로세스 사이는 identity로만 연결한다.

모든 구간은 진입에서 open 레코드를 남기고 종료에서 정확히 한 번의 종료 레코드를
남긴다. 취소로 사라진 구간은 0ms 표본이 아니라 종료 누락으로 보인다. 레코드는
유한한 링 버퍼에만 쌓이고 요청 경로는 디스크를 만지지 않는다. 버퍼가 가득 차면
drop을 세고, drop이 하나라도 있으면 축약 보고서는 무결성 게이트를 실패로 판정한다.

링은 유한하므로 종료 때 한 번만 내보내면 링보다 오래 사는 실행은 앞부분을 잃는다.
목적지가 지정되면 수집기가 고정 주기로 링을 비우고, 매 배출마다 표지를 남기며
마지막 배출만 `final`로 표시한다. **final 표지 없이 끝난 증거는 깨끗한 것이
아니라 불완전한 것이다.** 배출이 파일에 쓰지 못하면 이미 링에서 꺼낸 레코드는
사라진 것이므로 drop으로 센다.

lifecycle 실행은 스레드에서 돌기 때문에 identity는 ContextVar에 담아 스레드마다
따로 유지한다. 실행 스레드는 claim을 받은 직후에 스스로 identity를 묶는다.
링 자체도 실행 스레드와 수집기가 함께 만지므로 잠금으로 보호한다.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import threading
import time
from collections import OrderedDict, deque
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path

LOGGER = logging.getLogger(__name__)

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
# Only command-scoped phases are additive. Queue and claim are pass-scoped
# and may overlap the ready_wait of the command eventually claimed.
# 아래 중첩 구간은 자신을 연 phase 의 자식이므로 따로 보고한다. 부모와 자식을
# 더하면 같은 시간을 두 번 세게 된다.
PHASE_PARENTS = {name: None for name in PHASES}
# Chat opens only these two child spans today. `request_owner` belongs to the API
# request path and has no Chat call site, so it is not declared here; the reducer
# still accepts the full set because it reduces both roles.
NESTED_SPANS = ("db_pool_wait", "db_checkout", "runner_wait")
NESTED_PARENTS = {name: "phase" for name in NESTED_SPANS}
# ready_wait 은 명령이 durable 대기 상태로 돌아간 이유로 나눈다. generation 은
# 활성 생성이 남은 경우, assessment 는 cutoff turn 까지 평가가 도달하지 않은
# 경우, retry_due 는 실패나 경합으로 다음 due 시각을 받은 경우다.
READY_WAIT_REASONS = ("generation", "assessment", "retry_due")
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
# 링은 실행 스레드와 수집기가 함께 만진다. 잠금은 deque 주위에서만 잡고 파일
# 쓰기를 감싸지 않는다.
_lock = threading.Lock()
_drains = 0
_write_failures = 0
_collector: asyncio.Task | None = None
_collector_stop: asyncio.Event | None = None
# Serialize drains without holding the request-path ring lock during disk I/O.
_writer_lock = threading.Lock()
# 수집 주기. 링이 넘치기 한참 전에 비우면서도 관측 대상보다 드물게 쓴다.
DEFAULT_COLLECT_SECONDS = 5.0
# Upper bound on joining the collector at shutdown. Long enough for any real
# append; short enough that a blocked local write cannot hold a process open.
DEFAULT_STOP_TIMEOUT_SECONDS = 10.0


def _note_join_timeout() -> None:
    """A join that timed out is a write the evidence cannot vouch for."""
    global _write_failures
    with _lock:
        _write_failures += 1
# durable 대기는 한 번의 호출 안에서 끝나지 않는다. 대기에 들어간 시각을 명령마다
# 기억해 두었다가, 같은 프로세스가 그 명령을 다시 claim 했을 때만 실제 ready_wait
# 구간으로 닫는다. 다른 프로세스가 claim 했다면 짝이 맞지 않으므로 구간을 만들지
# 않고 누락으로 남긴다. 벽시계로 두 프로세스의 시각을 이어 붙이지 않는다.
_WAIT_TRACK_LIMIT = 10_000
_waits: "OrderedDict[str, tuple[int, str, dict]]" = OrderedDict()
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
    with _lock:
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


def note_ready_wait(reason: str, *, started_ns: int | None = None) -> None:
    """durable 대기가 시작된 자리에서 open 레코드를 남긴다.

    예전에는 메모리에만 적어 두었다가 같은 프로세스가 다시 claim 했을 때에야
    open 과 close 를 함께 발표했다. 그래서 재claim 전에 종료·재시작·추적 축출이
    일어나면 **표본도 누락 항목도 남지 않았다.** 지금은 대기가 시작될 때 이미
    open 이 나가므로, 짝이 맞지 않는 대기는 집계기에서 종료 누락으로 보인다.

    open 은 attempt 를 null 로 남긴다. 대기는 어느 시도의 것도 아니고, 대기를
    끝낸 다음 claim 의 attempt 가 close 에서 계승한다. 다른 identity 필드는
    그대로 두어야 open 과 close 가 같은 키로 짝을 이룬다.
    """
    if reason not in READY_WAIT_REASONS:
        raise ValueError("unknown ready wait reason")
    opened = current()
    key = opened["operation_id"]
    if key is None:
        return
    started_ns = time.monotonic_ns() if started_ns is None else started_ns
    identity = {**opened, "attempt": None}
    with _waits_lock:
        _waits[key] = (started_ns, reason, identity)
        _waits.move_to_end(key)
        while len(_waits) > _WAIT_TRACK_LIMIT:
            # 축출된 대기의 open 레코드는 이미 나갔으므로 누락으로 남는다.
            _waits.popitem(last=False)
    _emit(
        {
            "schema_version": SCHEMA_VERSION,
            "event": "command_stage_open",
            "role": ROLE,
            **identity,
            "phase": "ready_wait",
            "command_kind": None,
            "reason": reason,
            "started_ns": started_ns,
        }
    )


def close_ready_wait(*, ended_ns: int | None = None) -> bool:
    """같은 프로세스가 연 대기를 지금의 claim 으로 닫는다.

    `ended_ns` 는 대기가 실제로 끝난 순간, 즉 이 명령을 집은 claim 이 행을
    손에 쥔 시각이다. 호출 시점을 쓰면 대기가 claim 구간 뒤까지 늘어나서
    execution_run 과 겹친다.
    """
    key = current()["operation_id"]
    if key is None:
        return False
    with _waits_lock:
        started = _waits.pop(key, None)
    if started is None:
        return False
    started_ns, reason, identity = started
    _emit(
        {
            "schema_version": SCHEMA_VERSION,
            "event": "command_stage",
            "role": ROLE,
            **identity,
            # 대기를 끝낸 시도를 계승한다. open 의 attempt 는 null 이므로
            # 집계기가 불일치가 아니라 계승으로 읽는다.
            "attempt": current()["attempt"],
            "learned": {"attempt": current()["attempt"]},
            "phase": "ready_wait",
            "command_kind": None,
            "reason": reason,
            "started_ns": started_ns,
            "ended_ns": time.monotonic_ns() if ended_ns is None else ended_ns,
            "outcome": "ok",
        }
    )
    return True


def pending_ready_waits() -> int:
    with _waits_lock:
        return len(_waits)


def _check_reason(name: str, reason: str | None) -> None:
    if name == "ready_wait" and reason is not None and reason not in READY_WAIT_REASONS:
        raise ValueError("unknown ready wait reason")


@contextmanager
def phase(name: str, *, reason: str | None = None, **extra):
    if name not in PHASES:
        raise ValueError("unknown command stage phase")
    _check_reason(name, reason)
    started_ns = time.monotonic_ns()
    opened = current()
    _emit(
        _base(
            event="command_stage_open",
            phase=name,
            # Chat commands are not split into session/end/check, so the field is
            # always null here. It stays in the record for contract symmetry.
            command_kind=None,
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
                "command_kind": None,
                "reason": reason,
                "started_ns": started_ns,
                "ended_ns": time.monotonic_ns(),
                "outcome": outcome,
                **extra,
            }
        )


def emit_phase(name: str, *, started_ns: int, ended_ns: int | None, outcome: str = "ok",
               reason: str | None = None, **extra) -> None:
    """이미 측정이 끝난 phase 를 기록한다. `ended_ns=None` 은 종료 누락을 뜻한다."""
    if name not in PHASES:
        raise ValueError("unknown command stage phase")
    if outcome not in OUTCOMES:
        raise ValueError("unknown command stage outcome")
    _check_reason(name, reason)
    fields = dict(phase=name, command_kind=None, reason=reason)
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


def begin_nested(span: str, *, parent_phase=_UNSET, reason: str | None = None,
                 pass_id: str | None = None) -> dict:
    """구간의 시작만 먼저 기록한다. 끝은 `end_nested` 가 정확히 한 번 닫는다."""
    if span not in NESTED_SPANS:
        raise ValueError("unknown command stage nested span")
    parent_phase = _parent(parent_phase)
    started_ns = time.monotonic_ns()
    # segment names request-owner sub-intervals on the API side only; Chat writes
    # it as null so both roles reduce through the same reducer branch.
    fields = dict(
        span=span, parent_phase=parent_phase, reason=reason, segment=None, pass_id=pass_id
    )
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
            pass_id=handle["pass_id"],
        )
    )


def begin_runner_wait(*, reason: str | None = None, pass_id: str | None = None) -> None:
    """`execution_queue` phase 와 그 안의 `runner_wait` 구간을 함께 연다.

    배출 소비자가 runner permit 을 기다리는 시간이 `execution_queue` 의 전부다.
    permit 을 받은 순간 둘 다 닫히므로 이 phase 는 뒤따르는 `execution_claim` 과
    `execution_run` 을 감싸지 않는다. 따라서 한 명령의 phase 들을 더해도 같은
    시간을 두 번 세지 않는다.

    이 시점에는 어떤 명령을 집게 될지 아직 모르므로 identity 는 전부 null 이다.
    `pass_id` 가 그 공백을 메우는 유일한 연결 고리다. 같은 값이 뒤따르는 claim 과
    실행에도 실리고 `note_pass` 가 그 pass 가 실제로 집은 명령을 발표한다. 여러
    소비자가 동시에 도는 이상 시간 인접성으로는 이 연결을 복원할 수 없다.
    """
    started_ns = time.monotonic_ns()
    handle = begin_nested(
        "runner_wait", parent_phase="execution_queue", reason=reason, pass_id=pass_id
    )
    _emit(
        _base(
            event="command_stage_open",
            phase="execution_queue",
            command_kind=None,
            reason=reason,
            started_ns=started_ns,
            pass_id=pass_id,
        )
    )
    _pending_runner_wait.set(
        {"queue_started_ns": started_ns, "nested": handle, "closed": False, "pass_id": pass_id}
    )


def runner_acquired(*, outcome: str = "ok") -> None:
    """runner permit 을 받은 시점에 호출한다. 열린 대기가 없으면 아무 일도 없다."""
    state = _pending_runner_wait.get()
    if state is None or state["closed"]:
        return
    state["closed"] = True
    _pending_runner_wait.set(None)
    ended_ns = time.monotonic_ns()
    end_nested(state["nested"], outcome=outcome)
    _emit(
        _base(
            event="command_stage",
            phase="execution_queue",
            command_kind=None,
            reason=state["nested"]["reason"],
            started_ns=state["queue_started_ns"],
            ended_ns=ended_ns,
            outcome=outcome,
            learned={},
            pass_id=state["pass_id"],
        )
    )


def discard_runner_wait() -> None:
    """permit 획득을 관측하지 못한 채 호출이 끝났을 때 열린 손잡이를 버린다.

    종료 레코드를 지어내지 않는다. 짝이 없는 open 레코드는 집계기에서 종료 누락으로
    보고되며, 그것이 실제로 일어난 일이다.
    """
    _pending_runner_wait.set(None)


def readiness(*, due_at_source: str,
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
    _check_reason("ready_wait", reason)
    _emit(
        _base(
            event="command_stage_readiness",
            command_kind=None,
            due_at_source=due_at_source,
            eligible_observed_ns=eligible_observed_ns,
            ready_commit_ns=ready_commit_ns,
            due_age_ms=due_age_ms,
            reason=reason,
        )
    )


def note_pass(pass_id: str, *, claimed: int) -> None:
    """한 배출 pass 가 무엇을 집었는지 발표한다.

    `execution_queue` 와 `runner_wait` 는 아직 아무 명령도 모르는 상태에서
    열리므로 identity 가 전부 null 이다. 이 레코드가 그 pass 의 대기 시간을
    실제로 claim 된 명령에 붙이는 유일한 근거다. 지금 묶여 있는 identity 를
    그대로 싣는다. `claimed=0` 은 아무것도 집지 못한 빈 스캔이며, 명령을 실은
    pass 와 구분되어야 한다. 빈 스캔도 permit 을 썼기 때문이다.
    """
    if not pass_id:
        return
    _emit(
        _base(
            event="command_stage_pass",
            pass_id=pass_id,
            claimed=int(claimed),
            at_ns=time.monotonic_ns(),
        )
    )


def dropped() -> int:
    return _dropped


def snapshot() -> dict:
    with _lock:
        records = [dict(record) for record in _records]
    return {
        "schema_version": SCHEMA_VERSION,
        "role": ROLE,
        "dropped": _dropped,
        "buffered": len(records),
        "capacity": _CAPACITY,
        "drains": _drains,
        "write_failures": _write_failures,
        "records": records,
    }


def drain() -> list[dict]:
    """지금 쌓여 있는 것을 모두 가져온다. `_dropped` 는 누적이라 초기화하지 않는다."""
    with _lock:
        records = [dict(record) for record in _records]
        _records.clear()
    return records


def reset() -> None:
    global _dropped, _drains, _write_failures
    with _lock:
        _records.clear()
    _dropped = 0
    _drains = 0
    _write_failures = 0
    _identity.set(None)
    with _waits_lock:
        _waits.clear()


def write_jsonl(path, *, final: bool = False) -> int:
    """요청 경로 밖에서 디스크로 내보낸다. 목적지는 호출자가 정한다.

    표지에 프로세스 identity 와 마지막 배출 여부를 담는다. 그래야 집계기가
    "이 프로세스가 끝까지 쓰고 끝났다" 와 "파일이 그냥 끊겼다" 를 구분한다.
    쓰기가 실패하면 이미 링에서 꺼낸 레코드는 사라진 것이므로 drop 으로 센다.
    """
    with _writer_lock:
        global _drains, _dropped, _write_failures
        records = drain()
        destination_path = Path(path)
        try:
            destination_path.parent.mkdir(parents=True, exist_ok=True)
            with destination_path.open("a") as handle:
                for record in records:
                    handle.write(json.dumps(record, separators=(",", ":")) + "\n")
                _drains += 1
                handle.write(
                    json.dumps(
                        {
                            "schema_version": SCHEMA_VERSION,
                            "event": "command_stage_drain",
                            "role": ROLE,
                            "records": len(records),
                            "dropped": _dropped,
                            "final": final,
                            "sequence": _drains,
                            "pid": os.getpid(),
                            "write_failures": _write_failures,
                        },
                        separators=(",", ":"),
                    )
                    + "\n"
                )
        except Exception:
            with _lock:
                _write_failures += 1
                _dropped += len(records)
            raise
        return len(records)


def destination() -> str | None:
    return os.environ.get("COMMAND_STAGE_LOG") or None


async def _collect(interval_seconds: float, path: str, stop: asyncio.Event) -> None:
    """One bounded batch at a time; stopping wakes the timer and joins the writer."""
    while not stop.is_set():
        try:
            await asyncio.wait_for(stop.wait(), timeout=interval_seconds)
            return
        except TimeoutError:
            pass
        if stop.is_set():
            return
        try:
            await asyncio.to_thread(write_jsonl, path)
        except Exception:
            LOGGER.exception("command_stage.collect_failed")


def start_collection(*, interval_seconds: float | None = None) -> bool:
    """Start one off-request-path collector when a destination is configured."""
    global _collector, _collector_stop
    path = destination()
    if path is None or (_collector is not None and not _collector.done()):
        return False
    interval = interval_seconds if interval_seconds is not None else DEFAULT_COLLECT_SECONDS
    _collector_stop = asyncio.Event()
    _collector = asyncio.create_task(_collect(interval, path, _collector_stop))
    return True


async def stop_collection(*, join_timeout_seconds: float | None = None) -> None:
    """Wake and join, never cancel an executor write that is already running.

    Concurrent callers join the same task. Cancellation of a caller is deferred
    until the writer has completed (including recording any loss). The join is
    bounded: a local append that blocks indefinitely must not turn a shutdown
    into a hang, so after the timeout the collector is left to finish on its own
    and the timeout is recorded as a write failure the integrity gate will see.
    """
    global _collector, _collector_stop
    collector = _collector
    if collector is None:
        return
    _collector_stop.set()
    timeout = DEFAULT_STOP_TIMEOUT_SECONDS if join_timeout_seconds is None else join_timeout_seconds
    deadline = time.monotonic() + timeout
    cancelled = False
    while not collector.done():
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            LOGGER.warning("command_stage.collector_join_timeout timeout_seconds=%s", timeout)
            _note_join_timeout()
            if _collector is collector:
                _collector = None
                _collector_stop = None
            if cancelled:
                raise asyncio.CancelledError
            return
        try:
            await asyncio.wait_for(asyncio.shield(collector), timeout=remaining)
        except TimeoutError:
            continue
        except asyncio.CancelledError:
            cancelled = True
    if _collector is collector:
        _collector = None
        _collector_stop = None
    collector.result()
    if cancelled:
        raise asyncio.CancelledError


def drain_on_shutdown() -> int | None:
    """마지막으로 링을 내보내고 증거가 끝났음을 표시한다."""
    path = destination()
    return write_jsonl(path, final=True) if path else None


async def stop_and_drain() -> int | None:
    """수집기를 합류시킨 뒤 최종 표지를 남긴다. 취소돼도 표지는 남는다.

    종료 경로가 취소되면 `stop_collection()` 은 그 취소를 다시 올린다. 그때
    최종 배출을 건너뛰면 파일은 표지 없이 끊기고, 게이트는 살아 있는 증거를
    미완으로 읽는다. 배출을 finally 에 두면 표지는 언제나 남고 취소는 그대로
    호출자에게 전달된다.
    """
    try:
        await stop_collection()
    finally:
        written = drain_on_shutdown()
    return written
