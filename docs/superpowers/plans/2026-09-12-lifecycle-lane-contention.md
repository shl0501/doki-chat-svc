# Lifecycle Execution Lane Contention Removal Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 한 프로세스가 1,000명 혼합 부하를 견디게 만든다. 라이프사이클 실행 차선과 종료 관측자의 자기 제한이 자기 작업을 거절하면서 정산을 45초 상한까지 밀어내던 순환을 없애고, 차선 크기를 그 차선이 지키는 물리 자원에서 유도한다.

**Architecture:** 거절을 대기로 바꾸고(`max_waiters=None`, `wait_seconds=None`), 프로세스 공용 실행 차선의 크기를 그 프로세스의 DB 연결 상한(`db_pool_size + db_max_overflow`)에서 유도한다. 종료 관측자 상한을 지우고, 재시도 백오프를 복구하고, 완료 소비를 묶음으로 처리하고, 알림·적용 판정을 같은 `required_turn_no`로 맞춘다. 전환 도구로만 남아 있던 중복 경로(영수증 예약 슬롯, 관측자 상한, 죽은 설정 키)를 같은 작업에서 지운다. 물리 자원은 하나이고, 각 차선의 크기는 그 자원에서 계산한다.

**Tech Stack:** Python 3.12, asyncio, FastAPI, SQLAlchemy async, PostgreSQL, pytest, JSONL 부하 하네스(`scripts/capacity/`), asyncio_mode=auto(API `pyproject.toml:33-34`).

**Spec:** [라이프사이클 실행 차선의 자기 경합 제거 설계](../specs/2026-09-12-lifecycle-lane-contention-design.md)(§1–10)를 실행 단위로 옮긴 계획이다. 아래 **스펙 정정**을 먼저 읽고, 스펙 본문과 어긋나는 곳은 이 계획을 기준으로 한다.

## Repository Baseline

| 별칭 | 위치 | 기준 |
|---|---|---|
| API | `/tmp/rqc-api-origin-main` (worktree) | `origin/main` = `60d1e0a` |
| Chat | `/Users/johnhuh619/projects/relationship-quest-chat` | `codex/retire-session-head-shadow` = `79a4d7b6` |
| 부하 증거(동결) | `/private/tmp/rqc-concurrency-a6-normal1000-20260910/` | `normal-1000-probe`, API `ca88c211` / Chat `30ccddab` |

API 시험 실행기: `/Users/johnhuh619/projects/api-svc/.venv/bin/python -m pytest` (작업 디렉터리 `/tmp/rqc-api-origin-main`). SQLite in-memory로 돌며 실제 PostgreSQL이 필요 없다.
Chat 시험 실행기: `.venv/bin/python -m pytest` (작업 디렉터리 Chat 루트).

기준선 실측: API 목표 8개 파일(`tests/test_shared_capacity.py tests/test_internal_capacity.py tests/test_control_role_budget.py tests/test_receipt_reserved_slot.py tests/test_completion_durable_due.py tests/test_fleet_budget.py tests/test_fleet_startup.py tests/test_db_capacity.py`)이 **117/117 통과, 1.62초**. Chat `tests/capacity/`는 **3 실패 / 130 통과**이며 그 셋은 이 계획이 고칠 대상이다(`test_normal1000_profile.py`의 `test_lifecycle_runner_cannot_exceed_its_http_reserve`, `test_lifecycle_http_reserve_cannot_spend_existing_other_lanes`, `test_existing_high_profile_keeps_old_execution_and_quota_configuration`).

## Global Constraints

- 프로세스·레플리카 증설과 오토스케일링은 범위 밖이다. 한 컨테이너의 처리량을 올린다. 모든 변경은 지연 감소나 경합 제거로 설명하고, 용량 추가로 설명하지 않는다.
- `/end` 계약을 바꾸지 않는다. 종료 응답은 지금처럼 정산 결과를 본문에 담아 돌려준다. 202 접수와 상태 조회로 바꾸는 iOS 수정 전제안은 이번 범위가 아니다.
- 종료 지연 목표는 p95 3초 이하다. 기존 45초 상한은 계약으로 유지한다.
- 정상 범위의 초과는 거절이 아니라 대기로 흡수한다. 거절은 물리 자원이 실제로 고갈됐을 때만 남긴다.
- 같은 물리 자원을 두 번 세지 않는다. 중첩 permit을 두지 않는다.
- 차선 크기는 손으로 고르지 않고 지키는 물리 자원에서 유도한다. 프로세스 공용 실행 차선의 실효 상한은 `db_pool_size + db_max_overflow`다.
- `run_one_due()` 안의 `capacity_scope("finalization")` 호출은 지우지 않는다. 이것은 슬롯을 잡는 permit이 아니라 `current_capacity_purpose()`로 읽히는 ContextVar 표시자이며, 지우면 원격 거절 텔레메트리의 목적 라벨이 항상 `"end"`로 떨어진다.
- 기존 실패 증거와 archived 산출물은 동결이다. `transport-smoke-20260909.json`, `docs/superpowers/reports/normal1000-final-2-2026-09-10/`, `/private/tmp/rqc-concurrency-a6-normal1000-20260910/`를 수정하지 않는다.
- 작업 트리의 관련 없는 변경과 untracked 산출물(`outputs/…`, 다른 `docs/…`)은 건드리지 않는다. 커밋은 각 태스크가 만진 파일만 stage한다.
- 시험은 작게 먼저 돌린다. 전체 부하·실제 PG·장애 시험은 서로 겹치지 않게 실행한다. push와 배포는 이 작업에 포함하지 않는다.
- 두 저장소를 오간다. 각 태스크의 `Files:`에 저장소를 접두로 적는다.

## 스펙 정정 (Spec Erratum)

스펙 본문에서 다음 세 곳을 이 계획 기준으로 정정한다. 실행자는 스펙을 읽을 때 이 정정을 함께 적용한다.

1. **실행 차선 크기는 프로세스별 유도값이다.** 스펙 §5.2(`design.md:118`, `:122`)는 "4에서 15로"라고 적는다. 15는 단일 프로세스가 HTTP와 control을 겸하는 standalone probe의 값(`api_pool 5 + api_overflow 10`)이다. 고정 fleet fixture에서는 프로세스 그룹마다 다르다. control 그룹은 `db_pool 6 + db_overflow 0 = 6`, HTTP 그룹은 `8 / replicas + 0 = 8/4/2`다. 스펙 `:123-125`가 HTTP 차선(`rest_lanes.finalization`)을 4로 유지하라는 부분은 그대로 맞다.
2. **차선 크기는 fleet 예산 항목으로 선언하지 않는다.** 실행 차선은 이미 선언된 `db_connections`와 같은 물리 자원을 지키므로, 별도 `control_execution_slots` 예산을 차선 크기로 겹쳐 세지 않는다. manifest의 `control_execution_slots`는 **고정 소비자 종류 수**(`call_finalization_concurrency`)로 남고, 차선 크기는 `db_pool + db_overflow`에서 런타임에 계산한다.
3. **소비자 수 조건은 하드 검증이 아니라 배치 조건이다.** 스펙 §5.2는 "차선 크기가 고정 소비자 수 이상이어야 하고, `2 × call_finalization_concurrency + 2`가 DB 연결 상한을 넘지 않는지 검증에 넣는다"고 적는다. 무제한 대기 모드에서는 차선보다 소비자가 많아도 거절이 아니라 대기가 될 뿐이므로, 이 관계는 `api_process_role != "http"`인 프로세스에만 하드 검증으로 넣고, HTTP 프로세스는 소비자를 돌리지 않으므로 제외한다. fleet fixture는 이 관계를 만족하도록 control 그룹의 소비자 종류 수를 2로 조정한다(6 소비자 = 6 슬롯).

또한 스펙 §5의 기준 소스 표기(`design.md:5`)는 Chat `a1a91b6c`라고 적지만 이 브랜치 HEAD는 `79a4d7b6`이다. 이 계획은 `79a4d7b6`을 기준으로 한다.

배제 근거: `/private/tmp/rqc-concurrency-a6-normal1000-20260910/api.telemetry.jsonl`에서 `"reason":"observer_capacity_full"` 394건(첫 사건은 `"active":128, "waiting":0`), `"reason":"capacity_queue_full"` 373건이 확인된다. `results/normal-1000-probe/requests.jsonl`의 `end` 1,727건은 `200: 1,292` + `503: 435`, 지연은 p50 1.116초·p90 23.905초·p95 45.024초·최대 45.259초다(`cleanup` 1,000건 + `paced` 727건). 같은 실행의 `report.json`은 `functional_passed: false`, `latency_passed: false`이고 `scheduler_lag` p95는 1.09ms다. 스케줄러와 DB 획득은 병목이 아니다.

## Task 1: `BoundedBudget`에 거절 없는 대기 모드를 넣는다

**Files:**
- API: `app/services/common/capacity.py` (`BoundedBudget.__init__` 30–53, `_permit` 67–114, `snapshot` 121–128)
- API(T): `tests/test_shared_capacity.py`

**Interfaces:**
- `BoundedBudget(limit: int, *, max_waiters: int | None, wait_seconds: float | None, name: str = "unnamed")`
- `max_waiters=None`이면 대기 수를 세어 거절하지 않는다. `wait_seconds=None`이면 대기 시간 제한을 걸지 않는다.
- 기존 호출부는 정수·실수를 그대로 넘기므로 동작이 변하지 않는다. `snapshot()["max_waiters"]`는 `None`일 때 `null`로 직렬화된다.

- [ ] `None` 두 값을 받아들이고 잘못된 값은 계속 거부하는 시험을 먼저 쓴다.

```python
# tests/test_shared_capacity.py
import pytest

from app.services.common.capacity import BoundedBudget


def test_unlimited_wait_mode_accepts_none():
    budget = BoundedBudget(4, max_waiters=None, wait_seconds=None)
    assert budget.max_waiters is None
    assert budget.wait_seconds is None
    assert budget.snapshot()["max_waiters"] is None


@pytest.mark.parametrize("kwargs", [
    {"max_waiters": -1, "wait_seconds": 0.25},
    {"max_waiters": 0, "wait_seconds": 0.25},
    {"max_waiters": 1, "wait_seconds": 0.0},
    {"max_waiters": 1, "wait_seconds": float("inf")},
    {"max_waiters": 1, "wait_seconds": float("nan")},
])
def test_still_rejects_invalid_wait_configuration(kwargs):
    with pytest.raises(ValueError):
        BoundedBudget(4, **kwargs)
```

- [ ] 생성자 검증을 `None` 허용 형태로 바꾼다. 사유 문자열은 유지한다.

```python
        if (
            limit < 1
            or (max_waiters is not None and (type(max_waiters) is not int or max_waiters < 0))
            or (wait_seconds is not None and (wait_seconds <= 0 or not math.isfinite(wait_seconds)))
        ):
            raise ValueError("capacity requires positive limit/time and nonnegative waiters")
```

`max_waiters=0`은 "대기 0자리, 즉 즉시 거절"이라는 기존 의미로 유지한다. `None`만 무제한이다.

- [ ] `_permit()`의 대기열 검사를 `max_waiters`가 있을 때만 수행한다. 여기가 이 계획의 핵심 한 줄이다.

```python
        waiting = semaphore.locked()
        if waiting and self.max_waiters is not None and self.waiting >= self.max_waiters:
            self._record(started, purpose, "rejected", "capacity_queue_full")
            raise CapacityExceeded("capacity queue full")
```

- [ ] `async with asyncio.timeout(self.wait_seconds)`는 그대로 둔다. 라이브 확인 결과 `asyncio.timeout(None)`은 정상 동작하고 `CancelledError`를 `TimeoutError`로 바꾸지 않는다. 분기를 추가하지 않는다.
- [ ] 거절 사유 문자열(`capacity_queue_full`, `capacity_wait_cancelled`, `capacity_wait_expired`)과 취소·오류 시 슬롯 반환 규칙, `wait_count`/`wait_ms` 계측을 바꾸지 않는다. 무제한 모드에서도 대기 수는 계속 센다.

```bash
cd /tmp/rqc-api-origin-main
/Users/johnhuh619/projects/api-svc/.venv/bin/python -m pytest tests/test_shared_capacity.py -q
```

기대: 기존 통과분 유지 + 신규 6건 통과. 실패가 남으면 다음 태스크로 넘어가지 않는다.

- [ ] `tests/test_shared_capacity.py:117-118`의 `{"chat_rest_max_waiters": -1}`와 `{"chat_rest_wait_seconds": float("inf")}` 파라미터는 Task 2 뒤에도 유효한 거절이므로 유지한다. `{"call_finalization_concurrency": 5}` 항목은 Task 4에서 검증을 지운 뒤 대체한다.
- [ ] 커밋한다.

```bash
git -C /tmp/rqc-api-origin-main add app/services/common/capacity.py tests/test_shared_capacity.py
git -C /tmp/rqc-api-origin-main commit -m "feat(capacity): allow unbounded waiting in BoundedBudget"
```

**완료 기준:** `None` 두 값이 대기 무제한 모드를 켜고, 잘못된 값은 계속 거부되며, 기존 호출부의 동작·계측치·거절 사유가 변하지 않는다.

## Task 2: 설정과 REST 차선이 `None`을 받게 하고, 대기 포함 산식을 보정한다

**Files:**
- API: `app/config.py`(136–147 필드), `app/services/common/capacity.py`(`CapacityBudgets.__init__` 207–213, `from_settings` 215–221), `app/services/conversation/finalization_worker.py`(`attempt_timeout_seconds` 437–451), `app/services/chat_stream/reconcile_schedule.py`(`execution_seconds()` 28–36)
- API(T): `tests/test_shared_capacity.py`, `tests/test_db_capacity.py`, `tests/test_chat_stream_lifespan.py`

**Interfaces:**
- `chat_rest_max_waiters: int | None = Field(default=None, ge=0)`
- `chat_rest_wait_seconds: float | None = Field(default=None, gt=0, allow_inf_nan=False)`
- `CapacityBudgets(short=8, history=8, finalization=4, max_waiters=None, wait_seconds=None)`
- `attempt_timeout_seconds(settings)`와 `reconcile_schedule.execution_seconds()`는 `wait_seconds=None`에서도 계산된다(대기 항을 0으로 본다).

`chat_rest_wait_seconds`는 지금 `CapacityBudgets`의 대기 만료, `attempt_timeout_seconds()`의 직렬 최악 시간, `reconcile_schedule.execution_seconds()`의 lease 산정이라는 세 곳에서 함께 읽힌다. 무제한 대기로 바꾸면 뒤 두 곳의 산식이 `None + float`으로 깨지고, lease가 커버해야 할 대상도 달라진다.

- [ ] 필드 기본값을 `None`으로 바꾸고 `capacity_metrics._number()`가 `null`로 내보내는지 확인한다. `_number()`는 `int`/`float`가 아닌 값을 그대로 직렬화하므로 계측 코드는 고치지 않는다.

```python
    chat_rest_max_waiters: int | None = Field(default=None, ge=0)
    chat_rest_wait_seconds: float | None = Field(default=None, gt=0, allow_inf_nan=False)
```

- [ ] `CapacityBudgets`가 `None`을 그대로 통과시키게 한다. 생성자 서명과 `from_settings`만 바꾸면 되고, 안쪽 `BoundedBudget`은 Task 1에서 준비됐다.

```python
    def __init__(self, *, short=8, history=8, finalization=4, max_waiters=None, wait_seconds=None):

    @classmethod
    def from_settings(cls, settings):
        return cls(short=settings.chat_rest_short_concurrency,
                   history=settings.chat_history_lookup_concurrency,
                   finalization=settings.chat_finalization_http_concurrency,
                   max_waiters=settings.chat_rest_max_waiters,
                   wait_seconds=settings.chat_rest_wait_seconds)
```

- [ ] `attempt_timeout_seconds()`가 대기 항을 0으로 정규화하게 한다. 상한을 무한대로 만들지 않는다. attempt deadline은 원격 작업 시간을 묶는 값이고, 무제한 대기 때문에 그 값을 무한으로 두면 lease가 성립하지 않는다.

```python
def attempt_timeout_seconds(settings):
    from app.services.chat_stream.retrieval import MAX_RECONCILE_TURNS

    # Wireless lane waits are not part of the attempt deadline: queueing is
    # bounded by the connection cap and by service time, not by a wait budget.
    wait = settings.chat_rest_wait_seconds if settings.chat_rest_wait_seconds is not None else 0.0
    return max(
        MAX_RECONCILE_TURNS * (wait + settings.chat_svc_timeout_seconds)
        + 3 * (wait + settings.chat_svc_turn_timeout_seconds),
        2 * (wait + settings.chat_svc_turn_timeout_seconds)
        + 2 * (wait + settings.chat_svc_timeout_seconds),
    ) + 10.0
```

- [ ] 같은 정규화를 `app/services/chat_stream/reconcile_schedule.py의` `execution_seconds()`에 넣는다. `lease_seconds()`는 `execution_seconds()`를 통해 자동으로 안전해진다.

```python
def execution_seconds():
    settings = get_settings()
    wait = settings.chat_rest_wait_seconds if settings.chat_rest_wait_seconds is not None else 0.0
    return (
        MAX_RECONCILE_TURNS * (wait + settings.chat_svc_timeout_seconds)
        + settings.call_finalization_db_timeout_seconds
    )
```

- [ ] `tests/test_db_capacity.py:293`의 고정값을 새 산식 결과로 갱신한다. 기본 설정(`chat_rest_wait_seconds=None`, `chat_svc_timeout_seconds=3.0`, `chat_svc_turn_timeout_seconds=45.0`, `MAX_RECONCILE_TURNS=32`)에서 `249.75` → `241.0`이다. 이 시험은 lease 부등식도 함께 확인하므로 약화하지 않는다.

```python
    assert attempt == 241.0
    assert w.lease_timeout_seconds(settings) >= attempt + 2 * transaction + operation + cleanup + 30
```

- [ ] `tests/test_chat_stream_lifespan.py:100-101`의 `SimpleNamespace(chat_rest_max_waiters=32, chat_rest_wait_seconds=0.25)`는 유한 모드 시험으로 그대로 둔다. 유한 모드가 여전히 동작한다는 증거로 남긴다.

```bash
cd /tmp/rqc-api-origin-main
/Users/johnhuh619/projects/api-svc/.venv/bin/python -m pytest tests/test_shared_capacity.py tests/test_db_capacity.py tests/test_chat_stream_lifespan.py -q
```

기대: 전부 통과. `attempt == 241.0`을 못 맞추면 `Settings(_env_file=None)`의 기본값을 먼저 확인한다.

- [ ] 커밋한다.

```bash
git -C /tmp/rqc-api-origin-main add app/config.py app/services/common/capacity.py app/services/conversation/finalization_worker.py app/services/chat_stream/reconcile_schedule.py tests/test_shared_capacity.py tests/test_db_capacity.py tests/test_chat_stream_lifespan.py
git -C /tmp/rqc-api-origin-main commit -m "feat(capacity): make REST lanes wait without rejection"
```

**완료 기준:** REST 차선과 프로세스 공용 실행 차선이 기본 설정에서 거절하지 않고 대기한다. deadline·lease 산식이 `None`에서도 성립하고, lease 부등식이 유지된다.

## Task 3: 실행 차선 크기를 프로세스 DB 상한에서 유도하고 `execution_budget()`을 공개한다

**Files:**
- API: `app/services/common/lane_sizing.py`(신규), `app/services/conversation/finalization_worker.py`(`_execution_budget` 625–638, `run_one_due` 498–519), `app/config.py`(검증 447–452), `app/api/routes/internal_capacity.py`(30)
- API(T): `tests/test_lane_sizing.py`(신규), `tests/test_db_capacity.py`, `tests/test_completion_phase_diagnostics.py`, `tests/test_receipt_phase_diagnostics.py`, `tests/test_call_lifecycle_commands.py`, `tests/test_internal_capacity.py`, `tests/test_call_finalization_worker.py`
- API: `app/services/conversation/run_event_consumer.py`(113), `app/services/conversation/event_driven_recovery.py`(176, 180), `app/services/conversation/finalization_lifecycle.py`(543)

**Interfaces:**
- `lane_sizing.required_slots(*, arrival_per_second: float, stages: int, hold_seconds: float, utilization: float) -> int` = `max(1, ceil(a * s * h / u))` (§6 산정식)
- `lane_sizing.execution_lane_slots(settings) -> int` = `settings.db_pool_size + settings.db_max_overflow`
- `finalization_worker.execution_budget() -> BoundedBudget` (기존 `_execution_budget()`의 공개 이름)
- `finalization_worker.control_budget() -> BoundedBudget | None` (기존 `_execution` 비공개 캐시 접근 대체)

`_execution_budget()`은 지금 `call_finalization_concurrency`(프로필 4) 크기와 `max_waiters` 4, `wait_seconds=chat_rest_wait_seconds`(0.25초)로 예산을 만들고, 함수 본문 안에서 `ReceiptReservedBudget`을 import해 플래그로 분기한다. 슬롯 하나가 `attempt_timeout_seconds()`(`run_one_due` 513 → 566 `asyncio.timeout(deadline)`)까지 열린 시도 전체를 감싸므로, 실효 동시성은 "동시 시도 4개"가 아니라 "길게 열린 시도 4개"다.

- [ ] 산정식과 유도 함수를 새 모듈로 만든다. 상수를 손으로 고르지 않는다는 원칙(§5.1)을 시험으로 고정한다.

```python
# app/services/common/lane_sizing.py
"""Derive lane sizes from the physical resource each lane protects."""
import math


def required_slots(*, arrival_per_second: float, stages: int, hold_seconds: float,
                   utilization: float) -> int:
    """ceil(arrival * stages * hold / utilization), never below one."""
    if (not math.isfinite(arrival_per_second) or not math.isfinite(hold_seconds)
            or not math.isfinite(utilization) or arrival_per_second <= 0
            or hold_seconds <= 0 or utilization <= 0 or type(stages) is not int or stages < 1):
        raise ValueError("lane sizing requires finite positive measurements")
    return max(1, math.ceil(arrival_per_second * stages * hold_seconds / utilization))


def execution_lane_slots(settings) -> int:
    """The process-wide execution lane cannot exceed its DB connection cap."""
    return settings.db_pool_size + settings.db_max_overflow
```

- [ ] 산정식 시험을 쓴다. 관측값(`normal-1000-probe`)은 실행 차선 도착률 약 4.3/s, 단계 1개, DB 보유 50ms, 목표 이용률 0.7이다.

```python
# tests/test_lane_sizing.py
import pytest

from app.config import Settings
from app.services.common.lane_sizing import execution_lane_slots, required_slots


def test_measured_execution_lane_floor_is_one_slot():
    assert required_slots(arrival_per_second=4.3, stages=1, hold_seconds=0.05,
                          utilization=0.7) == 1


def test_derived_lane_matches_the_process_db_cap():
    settings = Settings(_env_file=None)
    assert execution_lane_slots(settings) == settings.db_pool_size + settings.db_max_overflow
    assert required_slots(arrival_per_second=4.3, stages=1, hold_seconds=0.05,
                          utilization=0.7) <= execution_lane_slots(settings)


@pytest.mark.parametrize("kwargs", [
    {"arrival_per_second": 0.0, "stages": 1, "hold_seconds": 0.05, "utilization": 0.7},
    {"arrival_per_second": float("inf"), "stages": 1, "hold_seconds": 0.05, "utilization": 0.7},
    {"arrival_per_second": 4.3, "stages": 0, "hold_seconds": 0.05, "utilization": 0.7},
    {"arrival_per_second": 4.3, "stages": 1, "hold_seconds": 0.0, "utilization": 0.7},
    {"arrival_per_second": 4.3, "stages": 1, "hold_seconds": 0.05, "utilization": 0.0},
])
def test_lane_sizing_rejects_unmeasured_inputs(kwargs):
    with pytest.raises(ValueError):
        required_slots(**kwargs)
```

- [ ] `_execution_budget()`을 `execution_budget()`으로 바꾸고, 크기를 물리 자원에서 유도하고, 영수증 분기와 그 분기 안의 import를 지운다. 캐시 키 규칙(`_execution_loop`)은 유지한다.

```python
execution_lane = None
execution_lane_loop = None


def execution_budget():
    """One lane per process, sized by the DB connections it protects."""
    global execution_lane, execution_lane_loop
    loop = asyncio.get_running_loop()
    if execution_lane is None or execution_lane_loop is not loop:
        settings = get_settings()
        execution_lane = BoundedBudget(
            execution_lane_slots(settings),
            max_waiters=None,
            wait_seconds=None,
            name="lifecycle_execution",
        )
        execution_lane_loop = loop
    return execution_lane


def control_budget():
    """The already-created execution lane, or None before its first use."""
    return execution_lane
```

- [ ] `internal_capacity.py:30`의 비공개 캐시 접근을 공개 접근자로 바꾼다. `capacity_snapshot()`의 `control_budget` 인자는 `snapshot()`을 가진 객체를 받으므로 dict가 아니라 객체를 넘긴다.

```python
        control_budget=finalization_worker.control_budget() if role != 'http' else None,
```

- [ ] 호출부를 전부 새 이름으로 바꾼다. `run_event_consumer.py:113`은 `receipt_permit()` 대신 `permit()`을 쓴다(단일 예산에서 둘은 같은 풀이다).

```python
# app/services/conversation/finalization_lifecycle.py:543
        budget = worker.execution_budget()

# app/services/conversation/run_event_consumer.py:113
                async with diagnostics.permit(worker.execution_budget().permit()):

# app/services/conversation/event_driven_recovery.py:176,180
            async with worker.execution_budget().permit():
                count = await recover_due_turns(session_factory, owned_only=owned_only)
            async with worker.execution_budget().permit():
                count += await recover_legacy_markers(session_factory, owned_only=owned_only)
```

주석의 "Release the shared execution slot between bounded kinds" 문장은 유지한다. 두 permit을 순차로 잡는 의도가 사라진 것이 아니다.

- [ ] 설정 검증에 소비자 수 관계를 추가한다. `api_process_role != "http"`인 프로세스만 소비자를 돌리므로 그 경우에만 검사한다.

```python
        if (
            self.api_process_role != "http"
            and 2 * self.call_finalization_concurrency + 2
            > self.db_pool_size + self.db_max_overflow
        ):
            raise ValueError(
                "CALL_FINALIZATION_CONCURRENCY consumers must fit DB_POOL_SIZE + DB_MAX_OVERFLOW"
            )
```

- [ ] 시험의 monkeypatch 대상과 직접 접근을 새 이름으로 바꾼다. 아래 목록을 빠짐없이 처리한다.

```text
tests/test_db_capacity.py                235, 561
tests/test_call_finalization_worker.py    561, 562, 1130
tests/test_completion_phase_diagnostics.py 22, 80
tests/test_receipt_phase_diagnostics.py    71, 93
tests/test_call_lifecycle_commands.py     416, 452, 493, 607, 683, 698
tests/test_internal_capacity.py            50
tests/test_receipt_reserved_slot.py       123, 126   # Task 4에서 파일 자체를 지운다
```

`monkeypatch.setattr(worker, '_execution_budget', ...)`는 `execution_budget`으로, `worker._execution`을 읽는 자리는 `worker.control_budget()`으로 바꾼다.

```bash
cd /tmp/rqc-api-origin-main
/Users/johnhuh619/projects/api-svc/.venv/bin/python -m pytest tests/test_lane_sizing.py tests/test_db_capacity.py tests/test_call_finalization_worker.py tests/test_internal_capacity.py tests/test_completion_phase_diagnostics.py tests/test_receipt_phase_diagnostics.py tests/test_call_lifecycle_commands.py -q
```

기대: 전부 통과. `_execution_budget` 잔여 참조가 있으면 `AttributeError`로 즉시 드러난다.

- [ ] 커밋한다.

```bash
git -C /tmp/rqc-api-origin-main add app/services/common/lane_sizing.py app/services/conversation app/api/routes/internal_capacity.py app/config.py tests/
git -C /tmp/rqc-api-origin-main commit -m "feat(lifecycle): size the execution lane from the DB connection cap"
```

**완료 기준:** 프로세스 공용 실행 차선의 크기가 `db_pool_size + db_max_overflow`와 같고, 대기 무제한이며, 산정식이 그 하한을 시험으로 고정한다. 영수증 분기와 그 import가 사라지고, 소비자 수 관계가 설정 검증에 들어간다.

## Task 4: 영수증 예약 슬롯 기능을 퇴역시킨다

**Files:**
- API: `app/services/common/capacity.py`(`receipt_permit` 55–60, `ReceiptReservedBudget` 157–183), `app/config.py`(146 필드, 449·451 검증), `app/services/common/capacity_metrics.py`(`_budget`의 partitions 50–56)
- API(T): `tests/test_receipt_reserved_slot.py`(삭제), `tests/test_internal_capacity.py`, `tests/test_control_role_budget.py`, `tests/test_shared_capacity.py`

**Interfaces:**
- 삭제: `ReceiptReservedBudget`, `BoundedBudget.receipt_permit()`, `Settings.chat_receipt_reserved_slot_enabled`
- 유지: `capacity_scope(lane, purpose=...)`, `BoundedBudget.permit()`, 고정 소비 루프 개수(`call_finalization_concurrency`)

이 기능은 실행 차선 안에 빌릴 수 없는 영수증 슬롯 하나를 예약하던 전환 장치다. 예약 분할이 남으면 실행 차선과 예약 차선이 같은 DB 연결을 두 번 세게 되고(Global Constraints 위반), 관측 텔레메트리도 `partitions` 때문에 두 갈래로 갈린다.

- [ ] `receipt_permit()`의 호출부가 Task 3에서 `permit()`으로 바뀌었는지 확인한다. 남아 있으면 여기서 먼저 바꾼다.

```bash
grep -rn "receipt_permit\|ReceiptReservedBudget\|chat_receipt_reserved_slot_enabled" /tmp/rqc-api-origin-main/app /tmp/rqc-api-origin-main/tests
```

기대: `capacity.py`의 정의와 `tests/test_receipt_reserved_slot.py`, 그리고 `tests/test_internal_capacity.py`, `tests/test_control_role_budget.py`의 참조만 남는다. 그 외 호출부가 남아 있으면 그 자리가 Task 3의 누락이다.

- [ ] `ReceiptReservedBudget` 클래스, `receipt_permit()`, 그 클래스의 시험 파일, `capacity_metrics._budget()`의 `partitions` 처리 블록, `config.py`의 설정 필드를 지운다.

```python
# app/config.py: 삭제
    chat_receipt_reserved_slot_enabled: bool = False

# app/config.py:449 삭제
        if self.chat_receipt_reserved_slot_enabled and self.call_finalization_concurrency < 2:
            raise ValueError("CHAT_RECEIPT_RESERVED_SLOT_ENABLED requires at least 2 control slots")

# app/config.py:451 삭제
        if self.call_finalization_concurrency > self.chat_finalization_http_concurrency:
            raise ValueError("CALL_FINALIZATION_CONCURRENCY must fit finalization HTTP reserve")
```

451 검증이 사라지는 이유를 함께 남긴다. 실행 차선과 HTTP 차선이 서로 다른 물리 자원을 가리키게 됐으므로 이 부등식은 성립하지 않는다.

- [ ] `tests/test_internal_capacity.py:36-50`(`test_protected_control_partitions_match_aggregate`)을 단일 예산 기준으로 다시 쓴다. `reserved` 파라미터와 `ReceiptReservedBudget` import를 지운다.

```python
def test_control_execution_reports_one_lane():
    from app.services.conversation import finalization_worker as worker

    budget = worker.execution_budget()
    snapshot = budget.snapshot()
    assert snapshot["limit"] == get_settings().db_pool_size + get_settings().db_max_overflow
    assert snapshot["max_waiters"] is None
    assert "partitions" not in snapshot
```

- [ ] `tests/test_control_role_budget.py:34`의 `SimpleNamespace(call_finalization_concurrency=2, chat_receipt_reserved_slot_enabled=...)`에서 플래그와 `reserved_receipt` 파라미터를 지운다. `calls.count('finalization') == 2`, `completion == 2`, `recovery == 1`, `observer == http_replicas` 단언은 유지한다.
- [ ] `tests/test_receipt_reserved_slot.py`를 지운다.

```bash
git -C /tmp/rqc-api-origin-main rm -q tests/test_receipt_reserved_slot.py
cd /tmp/rqc-api-origin-main
/Users/johnhuh619/projects/api-svc/.venv/bin/python -m pytest tests/test_shared_capacity.py tests/test_internal_capacity.py tests/test_control_role_budget.py tests/test_db_capacity.py tests/test_fleet_startup.py -q
```

기대: 전부 통과. `tests/test_shared_capacity.py`의 `{"call_finalization_concurrency": 5}` 항목은 이제 통과해야 하므로 그 파라미터를 지우고, 대신 `{"call_finalization_concurrency": 99, "api_process_role": "control"}` 같은 **유효한** 소비자 수 초과 사례를 새로 넣는다.

- [ ] 커밋한다.

```bash
git -C /tmp/rqc-api-origin-main commit -am "refactor(capacity): retire the receipt reserved slot"
```

**완료 기준:** 영수증 예약 슬롯이 코드·설정·계측·시험에서 사라지고, 그 슬롯만을 검사하던 두 검증도 함께 사라진다. 실행 차선은 하나이며, 파티션 개념이 응답 스키마에 남지 않는다.

## 스펙 정정 이어서 (Spec Erratum 4)

4. **바인딩 대기 입장에는 상한이 없다.** 스펙 §5는 실행 차선·관측자·전달 큐의 자기 제한만 다루고, 채팅 스트림의 바인딩 대기 입장 상한(`CHAT_STREAM_MAX_BINDING_WAITERS`)은 언급하지 않는다. 이 상한은 같은 자기 제한 순환의 세 번째 입구이므로 함께 지운다. 근거: 동결 증거의 opening 503 108건 중 59건이 `binding_wait_capacity_full`이고, 같은 실행에서 128칸 관측자 슬롯이 394건, 32칸 바인딩 슬롯이 59건을 거절했다. 요청 소유권 상한(`chat_stream_max_concurrent_streams`)과 단계 상한(`preparing`/`active`)은 남긴다. 이 둘은 프로세스 밖 물리 자원(다운스트림 스트림 소켓과 HTTP 연결 풀)을 지키는 상한이고, 바인딩 대기는 소켓이 아니라 이미 소유한 요청 하나가 붙잡은 상태라 별도로 셀 대상이 아니다.

## Task 5: 바인딩 대기 입장 상한을 제거한다

**Files:**
- API: `app/services/chat_stream/capacity.py`(`__init__` 59–85, `_enter_binding_wait` 113–131, `snapshot()` 234–244), `app/config.py`(174 필드, 491–495 검증), `app/main.py`(126), `app/services/common/capacity_metrics.py`(`_STREAM_LIMITS` 21), `app/services/common/fleet_budget.py`(`ProcessGroup.binding_slots` 29와 78), `app/services/common/fleet_startup.py`(14)
- API(T): `tests/test_chat_stream_capacity.py`, `tests/test_stream_capacity_phases.py`, `tests/test_conversation_stream_api.py`, `tests/test_internal_capacity.py`, `tests/test_chat_stream_lifespan.py`, `tests/test_fleet_startup.py`
- Chat(하네스): `CHAT_STREAM_MAX_BINDING_WAITERS`를 보내는 쪽은 Task 10에서 정리한다. 이 태스크를 끝낸 뒤 부하를 돌리면 하네스가 죽은 키를 보내므로, 부하 실행은 Task 10 뒤에 한다. pydantic 은 짝이 없는 환경변수를 무시하므로 이 태스크만으로 API 가 죽지는 않는다.

**Interfaces:**
- `StreamCapacity(limit, *, relay_limits=None, preparing_limit=None, stream_limit=None, relay_process_max_bytes=8_388_608)` — `binding_wait_limit` 매개변수가 사라진다.
- `snapshot()["limits"]`는 `request_owners`, `preparing_requests`, `active_streams`, `relay_bytes` 네 키만 갖는다. `binding_waiters`는 점유 게이지로 계속 노출한다.
- 삭제: `Settings.chat_stream_max_binding_waiters`, `ProcessGroup.binding_slots`
- 유지: 거절 사유 allowlist의 `binding_wait_capacity_full` 슬롯. 고정 스키마 슬롯이라 지우면 텔레메트리 스키마와 증거 검증기가 함께 흔들린다. 이 슬롯은 이후 항상 0이다.

`_enter_binding_wait()`은 지금 `self._binding_waiters >= self._binding_wait_limit`일 때 `binding_wait_capacity_full`을 기록하고 `ChatStreamCapacityExceeded`를 던진다. 요청 소유권은 `acquire_request()`가 이미 상한까지 지켰으므로 바인딩 대기자 수는 `request_owners`를 넘을 수 없다. 상한을 지워도 새로 열리는 자원이 없다.

- [ ] 상한이 사라진 상태를 시험으로 먼저 고정한다. 지금 구현에서는 이 시험이 실패해야 한다.

```python
# tests/test_chat_stream_capacity.py: test_binding_wait_is_bounded_without_spending_stream_capacity 를 대체
@pytest.mark.asyncio
async def test_binding_wait_never_spends_stream_capacity_or_rejects():
    """A binding-wait bound would reject the third lease here."""
    capacity = StreamCapacity(limit=4)
    leases = [await capacity.acquire_request() for _ in range(4)]
    for lease in leases:
        await lease.enter_binding_wait()

    assert capacity.binding_waiters == 4
    assert capacity.active_streams == 0
    assert capacity.request_owners == 4

    with pytest.raises(ChatStreamCapacityExceeded):
        await capacity.acquire_request()
    assert capacity.events[-1].reason == "request_owner_capacity_full"

    await asyncio.gather(*(lease.aclose() for lease in leases))
    assert capacity.binding_waiters == capacity.request_owners == 0
```

- [ ] 설정 키가 사라졌고 단계 상한 검증은 남았음을 시험으로 고정한다. 지금의 `test_binding_wait_configuration_defaults_to_32_and_fits_total_owners`(174–182)를 대체한다.

```python
def test_binding_wait_setting_is_gone_and_phase_limits_still_validate():
    settings = Settings(_env_file=None)
    assert not hasattr(settings, "chat_stream_max_binding_waiters")
    with pytest.raises(ValidationError):
        Settings(
            _env_file=None,
            chat_stream_max_concurrent_streams=31,
            chat_stream_max_preparing_requests=32,
        )
```

```bash
cd /tmp/rqc-api-origin-main
/Users/johnhuh619/projects/api-svc/.venv/bin/python -m pytest tests/test_chat_stream_capacity.py -q
```

기대: 새 시험 둘이 실패한다. 실패 메시지가 `binding_wait_limit` 미지원과 `chat_stream_max_binding_waiters` 부재를 가리키는지 확인한다.

- [ ] `StreamCapacity.__init__`에서 바인딩 상한 매개변수와 그 검증을 지운다. 남는 검증은 전체 상한과 단계 상한뿐이다.

```python
class StreamCapacity:
    def __init__(
        self, limit: int, *,
        relay_limits: RelayLimits | None = None,
        preparing_limit: int | None = None,
        stream_limit: int | None = None,
        relay_process_max_bytes: int = 8_388_608,
    ):
        self._relay_limits = relay_limits
        self._relay_budget = RelayBudget(relay_process_max_bytes)
        if limit <= 0:
            raise ValueError("limit must be greater than zero")
        preparing_limit = limit if preparing_limit is None else preparing_limit
        stream_limit = limit if stream_limit is None else stream_limit
        if any(type(value) is not int or not 1 <= value <= limit for value in (preparing_limit, stream_limit)):
            raise ValueError("phase limits must be positive integers within aggregate limit")
        self._preparing_limit = preparing_limit
        self._stream_limit = stream_limit
        self.rejections: Counter[str] = Counter()
        self._limit = limit
        self._request_owners = 0
        self._binding_waiters = 0
        self._active_streams = 0
        self._lock = asyncio.Lock()
        self.events: deque[StreamCapacityEvent] = deque(maxlen=512)
```

- [ ] `_enter_binding_wait()`에서 상한 검사와 `binding_wait_capacity_full` 기록을 지운다. 카운터 증가와 단계 전이는 그대로 둔다.

```python
    async def _enter_binding_wait(self, lease: RequestLease) -> None:
        async with self._lock:
            if lease._phase == "binding":
                return
            if lease._phase != "request":
                raise RuntimeError("request lease cannot enter binding wait")
            self._binding_waiters += 1
            lease._binding_started = time.monotonic()
            lease._phase = "binding"
```

- [ ] `snapshot()`의 `limits`에서 `binding_waiters` 키를 뺀다. 점유 필드(`binding_waiters`)와 `preparing_without_binding` 계산은 그대로 둔다.

```python
            "limits": {"request_owners": self._limit, "preparing_requests": self._preparing_limit,
                       "active_streams": self._stream_limit,
                       "relay_bytes": self._relay_budget.max_bytes},
```

- [ ] 계측 allowlist에서도 같은 이름을 뺀다. `_STREAM_FIELDS`의 점유 항목은 건드리지 않는다.

```python
# app/services/common/capacity_metrics.py:21
_STREAM_LIMITS = ("request_owners", "preparing_requests", "active_streams", "relay_bytes")
```

- [ ] 설정 필드와 검증을 지우고, 생성부의 인자를 지운다.

```python
# app/config.py:174 삭제
    chat_stream_max_binding_waiters: int = Field(default=32, ge=1)

# app/config.py:491-495 삭제
        if self.chat_stream_max_binding_waiters > self.chat_stream_max_concurrent_streams:
            raise ValueError(
                "CHAT_STREAM_MAX_BINDING_WAITERS must not exceed "
                "CHAT_STREAM_MAX_CONCURRENT_STREAMS"
            )

# app/main.py:126 삭제
                binding_wait_limit=settings.chat_stream_max_binding_waiters,
```

- [ ] fleet 예산에서 `binding_slots`를 지운다. 이 값은 런타임 상한을 옮겨 적은 것뿐이라 실제 물리 자원을 세지 않았다.

```python
# app/services/common/fleet_budget.py:29 삭제
    binding_slots: int = 0

# app/services/common/fleet_budget.py:78
        if max(group.preparing_slots, group.active_stream_slots) > group.request_slots:
            raise ValueError("phase allocation exceeds request slots")

# app/services/common/fleet_startup.py:14 삭제
        binding_slots=settings.chat_stream_max_binding_waiters if http else 0,
```

- [ ] 남은 시험 호출부를 정리한다. `binding_wait_limit` 인자를 넘기던 자리에서 인자만 빼면 되고, 상한 거절을 단언하던 자리는 Task 5의 새 시험으로 대체됐다.

```text
tests/test_chat_stream_capacity.py      100, 117, 153   # 인자만 제거
tests/test_stream_capacity_phases.py      8,  79       # 인자만 제거
tests/test_conversation_stream_api.py   1553          # 인자만 제거 + 아래 참조
tests/test_internal_capacity.py           18           # StreamCapacity(2)
tests/test_chat_stream_lifespan.py    60-62, 108, 180 # fake 서명/설정/단언
tests/test_fleet_startup.py             56            # parametrize 목록에서 binding_slots 제거
tests/test_fleet_budget.py              51-56         # 위 목록을 참조하는 시험은 그대로
```

`tests/test_conversation_stream_api.py:1546`의 `test_binding_quota_rejects_second_unbound_request_and_cancellation_releases_owner`는 상한이 있던 시절의 시험이다. 상한이 없으면 두 번째 요청은 503이 아니라 대기로 들어간다. 기존 헬퍼(`_stream_app`, `FakeUpstream`, `_request`, `_seed_member_and_character`)를 그대로 쓰고 본문만 바꾼다.

```python
@pytest.mark.asyncio
async def test_binding_wait_admits_past_the_old_quota_and_releases_owner_on_cancellation(
    monkeypatch, maker
):
    await _seed_member_and_character(maker)
    entered = asyncio.Event()
    release = asyncio.Event()
    capacity = StreamCapacity(limit=2)
    arrivals = 0

    async def blocked_ensure(*args):  # noqa: ARG001
        nonlocal arrivals
        arrivals += 1
        if arrivals == 2:
            entered.set()
        await release.wait()
        return "run-late"

    monkeypatch.setattr(conversation_stream.chat_svc, "ensure_run_for_stream", blocked_ensure)
    app, get_settings = _stream_app(
        monkeypatch, upstream=FakeUpstream([]), capacity=capacity, session_factory=maker,
    )
    tasks = [
        asyncio.create_task(
            _request(
                app,
                "POST",
                "/api/v1/conversations/luna/messages:stream",
                json={"message": name, "client_message_id": f"binding-{name}"},
            )
        )
        for name in ("one", "two")
    ]
    try:
        await asyncio.wait_for(entered.wait(), 1)
        # 옛 상한(1)이라면 두 번째가 503 이었고 두 번째 요청 소유권은 남지 않았다.
        assert capacity.request_owners == 2
        assert capacity.binding_waiters == 2
        assert capacity.active_streams == 0
    finally:
        release.set()
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        get_settings.cache_clear()
    assert capacity.request_owners == 0
    assert capacity.binding_waiters == 0
    assert capacity.active_streams == 0
```

쓰이지 않게 된 import(`select`, `ChatStreamTurn`)가 남으면 지운다.

- [ ] `tests/test_chat_stream_lifespan.py`의 대역을 새 서명에 맞춘다. `SimpleNamespace` 설정에서도 키를 빼고, 생성 단언은 남는 값으로 바꾼다.

```python
# tests/test_chat_stream_lifespan.py:60-62
    def __init__(self, limit: int, *, preparing_limit, stream_limit, relay_limits, relay_process_max_bytes: int):
        self.limit = limit
        type(self).instances.append(self)

# :108 삭제
        chat_stream_max_binding_waiters=32,

# :180
    assert RecordingCapacity.instances[0].limit == 100
```

```bash
cd /tmp/rqc-api-origin-main
/Users/johnhuh619/projects/api-svc/.venv/bin/python -m pytest tests/test_chat_stream_capacity.py tests/test_stream_capacity_phases.py tests/test_conversation_stream_api.py tests/test_internal_capacity.py tests/test_chat_stream_lifespan.py tests/test_capacity_metrics.py tests/test_fleet_budget.py tests/test_fleet_startup.py tests/test_control_role_budget.py -q
```

기대: 전부 통과. `binding_wait_limit` 잔여 참조가 있으면 `TypeError`로 즉시 드러난다. `test_control_role_budget.py`를 함께 돌리는 이유는 `capacity_snapshot`의 `limits` 키가 줄어든 것을 그 파일이 확인하기 때문이다.

- [ ] 커밋한다.

```bash
git -C /tmp/rqc-api-origin-main add app/services/chat_stream/capacity.py app/services/common/capacity_metrics.py app/services/common/fleet_budget.py app/services/common/fleet_startup.py app/config.py app/main.py tests/
git -C /tmp/rqc-api-origin-main commit -m "feat(chat-stream): remove the binding wait admission cap"
```

**완료 기준:** 바인딩 대기 입장이 거절하지 않고, 요청 소유권·단계 상한만 남는다. `snapshot()`과 계측 payload의 `limits`에서 `binding_waiters` 항목이 사라지고 점유 게이지는 남는다. 설정 키와 fleet 예산 항목이 함께 사라진다.


## Task 6: 재시도 백오프를 원격 due에 덮어쓰지 않는다

**Files:**
- API: `app/services/conversation/finalization.py` (`record_retry` 552–577, `_utc` 513–515)
- API(T): `tests/test_completion_durable_due.py`

**Interfaces:**
- `record_retry(db, *, claim, error_code, now, next_due=None) -> AttemptOutcome` (시그니처 유지)
- `normal_wait`(`code == "GENERATION_PENDING"`)이고 `next_due`가 있고 `row.request_version == claim.claimed_version`일 때, `available_at`은 `max(<로컬 백오프 적용값>, _utc(next_due))`가 된다. 로컬 백오프(`retry_delay_seconds`가 `GENERATION_PENDING`에 주는 1.0초)는 원격 due가 이미 과거여도 유지된다.

**배경:** 지금 이 자리는 `max(now, _utc(next_due))`다. `now`는 이번 시도의 기준 시각이라 항상 과거일 수 있는 `next_due`를 이겨낸다. 즉 "1초 뒤에 다시 본다"는 로컬 백오프가 사라지고, `available_at = now`가 되어 다음 폴링에서 곧바로 다시 집힌다. 1,000명 실행에서 `generation_pending` 완료 지연이 2,693건 쌓인 이유의 한 축이다. `GENERATION_PENDING`은 실패가 아니라 정상 대기이므로 `failure_count`를 올리지 않고, 그 대기 하한이 곧 이 1초다.

- [ ] `record_retry()`의 마지막 due 계산을 고친다.

```python
# app/services/conversation/finalization.py:573-574 현재
    row.available_at = now + timedelta(seconds=delay)
    if normal_wait and next_due is not None and row.request_version == claim.claimed_version:
        row.available_at = max(now, _utc(next_due))
```

```python
# app/services/conversation/finalization.py:573-574 수정 후
    row.available_at = now + timedelta(seconds=delay)
    if normal_wait and next_due is not None and row.request_version == claim.claimed_version:
        row.available_at = max(row.available_at, _utc(next_due))
```

`row.available_at`은 바로 위 줄에서 `now + delay`(`GENERATION_PENDING`이면 1초 뒤)로 이미 정해졌으므로, 여기서 `row.available_at`을 하한으로 쓰는 것이 곧 "로컬 백오프 1초"를 지키는 일이다. 원격 due가 그보다 뒤면 원격 due를 택하고, 앞서면 로컬 백오프를 택한다. 두 값 중 늦은 쪽이 항상 이긴다.

- [ ] 과거 `next_due`가 들어와도 로컬 백오프가 살아남는 시험을 더한다. 기존 `test_remote_one_second_redelivery_cannot_reclaim_five_second_local_due`(`tests/test_completion_durable_due.py:11`) 아래에 붙인다.

```python
async def test_past_remote_due_still_waits_the_local_backoff(db):
    identity, _, _, body = await prepared(db)
    event = await completion_for(db, identity, body)
    claim, _ = await lifecycle.claim_completion(db, event=event, now=NOW, lease_seconds=90)
    # 원격 due 가 이미 지나 있으면 옛 코드는 available_at 을 NOW 로 당겼다(즉시 재클레임).
    await f.record_retry(db, claim=claim, error_code="GENERATION_PENDING",
        now=NOW, next_due=NOW - timedelta(seconds=5))
    await db.commit()
    row = await db.get(ChatRunFinalization, identity.run_id)
    assert row.available_at == NOW + timedelta(seconds=1)
    with pytest.raises(RuntimeError, match="completion is not locally due"):
        await lifecycle.claim_completion(db, event=event, now=NOW + timedelta(seconds=0.5), lease_seconds=90)
    ready, applied = await lifecycle.claim_completion(db, event=event, now=NOW + timedelta(seconds=1), lease_seconds=90)
    assert ready is not None and not applied
```

이 시험은 옛 코드에서 `assert row.available_at == NOW + timedelta(seconds=1)` 첫 줄에서 깨진다(`NOW`가 나온다). 새 코드에서만 통과한다.

```bash
cd /tmp/rqc-api-origin-main
/Users/johnhuh619/projects/api-svc/.venv/bin/python -m pytest tests/test_completion_durable_due.py -q
```

기대: 전부 통과. `record_retry`를 부르는 다른 자리(`finalization_lifecycle.py`)는 `next_due`를 넘기지 않으므로 이 변경의 영향을 받지 않는다.

- [ ] 커밋한다.

```bash
git -C /tmp/rqc-api-origin-main add app/services/conversation/finalization.py tests/test_completion_durable_due.py
git -C /tmp/rqc-api-origin-main commit -m "fix(lifecycle): keep the local retry backoff when the remote due is stale"
```

**완료 기준:** `GENERATION_PENDING` 재시도가 원격 due가 과거여도 최소 1초는 기다린다. 완료 지연 폴링이 같은 행을 연속으로 다시 집지 않는다.

## Task 7: 완료 수신을 묶음 단위로 집는다

**Files:**
- API: `app/services/conversation/finalization_lifecycle.py` (`consume_completions` 526–620, `transport.claim_completions(limit=1)` 567)
- API(T): `tests/test_call_lifecycle_commands.py`, `tests/test_completion_phase_diagnostics.py`, `tests/integration/test_call_lifecycle_postgres.py`

**Interfaces:**
- `transport.claim_completions(limit: int)` — 호출부가 20을 넘긴다. 전송 계층 시그니처는 그대로다(`tests/test_chat_lifecycle_transport.py:60`의 기본값 20과 같은 값).
- `consume_completions`는 반환된 이벤트를 순서대로 `_process_completion`에 넘기고, 각 적용 뒤 ACK를 flush한다. 고정 수신자 하나만 ACK를 쓰는 규칙과 `finally` flush는 그대로 남는다.

**배경:** 지금은 한 번에 완료 1건만 집고, 그 1건을 처리하는 동안 나머지 완료는 `synchronous_commit=on`인 DB에 쌓여 있다. 수신 루프 1회가 "DB 한 번 + 원격 클레임 1회"를 쓰므로, 완료가 N건이면 왕복도 N배다. 같은 실행에서 종료 정산이 45초 창을 넘긴 503이 82건 있었다. 묶음으로 집으면 왕복이 줄어 창 안에 더 많이 들어간다.

- [ ] 클레임 수를 20으로 올린다. `limit`을 시험에서 1로 고정하던 자리는 모두 함께 고친다.

```python
# app/services/conversation/finalization_lifecycle.py:567 현재
                        events = await phase_metrics.observe("remote_claim", transport.claim_completions(limit=1), result_count=True)
```

```python
# app/services/conversation/finalization_lifecycle.py:567 수정 후
                        events = await phase_metrics.observe("remote_claim", transport.claim_completions(limit=20), result_count=True)
```

- [ ] 다음 세 가지는 지우지 않는다.

1. `pending` 게이트(`Run.lifecycle_operation_id.is_not(None)` + `lifecycle_acknowledged_at.is_(None)`, `.limit(1)`). 대기할 완료가 없으면 원격을 부르지 않는다.
2. 루프 안의 `flush_acknowledgements`(`applied and flush_acks`). 묶음에서 한 건씩 반영될 때마다 ACK를 밀어 준다.
3. `finally`의 `flush_acknowledgements`. 도중에 `TimeoutError`가 나도 이미 반영한 참조를 남긴다.

```python
# app/services/conversation/finalization_lifecycle.py:543 근처 — Task 3 가 _execution_budget() 을
# execution_budget() 으로 바꿨다면 여기 이름도 그에 맞춘다.
        budget = worker.execution_budget()
```

- [ ] `limit == 1`을 단언하는 대역을 20으로 바꾼다. 각 `async def claim_completions(*, limit)` 안의 `assert limit == 1` 한 줄만 고친다.

```text
tests/test_call_lifecycle_commands.py          324, 381, 431, 468, 565, 657, 714
tests/test_completion_phase_diagnostics.py      88   # assert kw == {'limit': 1} -> {'limit': 20}
tests/integration/test_call_lifecycle_postgres.py 222
```

`tests/test_chat_lifecycle_transport.py:60,230`은 전송 계층을 직접 부르는 시험이라 손대지 않는다(기본값이 이미 20이다). `tests/integration/test_call_lifecycle_postgres.py`는 실제 PostgreSQL이 필요해 이번 실행에서는 돌리지 않고 호출부만 맞춘다.

```bash
cd /tmp/rqc-api-origin-main
/Users/johnhuh619/projects/api-svc/.venv/bin/python -m pytest tests/test_call_lifecycle_commands.py tests/test_completion_phase_diagnostics.py tests/test_completion_durable_due.py -q
```

기대: 전부 통과. 대역이 여전히 `limit == 1`을 요구하면 `AssertionError`로 즉시 드러난다.

- [ ] 커밋한다.

```bash
git -C /tmp/rqc-api-origin-main add app/services/conversation/finalization_lifecycle.py tests/test_call_lifecycle_commands.py tests/test_completion_phase_diagnostics.py tests/integration/test_call_lifecycle_postgres.py
git -C /tmp/rqc-api-origin-main commit -m "perf(lifecycle): claim completions in batches of twenty"
```

**완료 기준:** 완료 수신 루프 1회가 최대 20건을 처리한다. `pending` 게이트와 두 ACK flush 지점이 남아 있고, 이미 반영한 참조는 어떤 경로로 빠져나가도 ACK된다.

## Task 8: 종료 관측자 상한을 지우고 폴링 조회를 쪼갠다

**Files:**
- API: `app/services/conversation/finalization_worker.py` (`observe` 799–846, `_observer_count` 761, `_observer_capacity_error` 697–702, `_observe_changes` 907–940, `wait_for_call_session` 943–983, `wait_for_pair` 705–735, `wait_for_call_end` 663–687)
- API(T): `tests/services/test_call_observer_capacity.py`

**Interfaces:**
- `FinalizationWorker.observe(run_id, *, purpose="check")` — 상한 검사와 `observer_capacity_full` 이벤트를 지운다. `_observer_count` 게이지와 `observer_events` 로그, `references` 회계는 남는다.
- `_observe_changes()` — 한 번에 최대 200개 키씩 나눠 조회하고, 조각에서 읽은 지문을 합쳐 같은 폴링 주기 안에서 알린다. `_OBSERVE_CHUNK = 200` 모듈 상수를 쓴다.
- `CapacityExceeded` import와 `wait_for_*`의 `except CapacityExceeded` 처리 형태는 남긴다(`observe`를 부르는 다른 경로가 없어지면 죽은 분기가 되지만, 이 태스크는 관측자 상한만 지우고 그 밖의 상한은 건드리지 않는다).

**배경:** 상한 128은 프로세스당 값이고, 45초를 기다리는 `/end` 요청이 이 슬롯을 계속 물고 있다. 동결 증거에서 첫 두 `observer_capacity_full` 사건은 `"active":128, "waiting":0`이었고, 종료 503 435건 중 394건이 이 사유로 설명된다. 관측자는 물리 자원이 아니라 대기 표시자다. 관측자가 늘면 메모리는 `observations` 사전 하나만큼만 늘고, 실제 상한은 DB 연결과 HTTP 슬롯이 이미 잡는다.

- [ ] `observe()`에서 상한 검사와 거절 이벤트를 지운다.

```python
# app/services/conversation/finalization_worker.py:805-816 삭제
        if self._observer_count >= get_settings().call_finalization_max_observers:
            self.observer_events.append(
                ObserverEvent(
                    purpose,
                    self._observer_count,
                    0,
                    0.0,
                    "rejected",
                    "observer_capacity_full",
                )
            )
            raise CapacityExceeded("finalization observer capacity full")
        observation = self.observations.setdefault(run_id, _Observation())
```

```python
# app/services/conversation/finalization_worker.py:805 수정 후 — 곧바로 등록으로 들어간다
        observation = self.observations.setdefault(run_id, _Observation())
        observation.references += 1
        self._observer_count += 1
        self.wake()
```

`get_settings`를 이 함수에서 다른 목적으로 쓰지 않으면 파일 상단 import에서 지운다. `get_settings().call_finalization_max_observers`는 이 순간부터 읽히지 않게 되지만, 설정 필드 삭제는 Task 10에서 한꺼번에 한다(같은 커밋에서 죽은 키를 정리한다).

- [ ] `_observe_changes()`가 만드는 `IN (...)` 목록을 200개씩 나눈다. 상한이 사라지면 관측자 수가 1,000을 넘을 수 있고, `run_id`/키 문자열이 그대로 들어가 SQL 파라미터와 계획 비용이 함께 커진다.

```python
# app/services/conversation/finalization_worker.py — 모듈 상단 상수 추가
_OBSERVE_CHUNK = 200
```

```python
# app/services/conversation/finalization_worker.py:907-932 수정 후
    async def _observe_changes(self):
        # One bounded SELECT per chunk for all observed runs, including commits
        # made by a different process. Same-run /end and ensure_run waiters share it.
        while True:
            try:
                ids = tuple(self.observations)
                fingerprints = {}
                for start in range(0, len(ids), _OBSERVE_CHUNK):
                    chunk = ids[start:start + _OBSERVE_CHUNK]
                    from app.models.chatting.call_finalization_intent import CallFinalizationIntent as Intent
                    call_ids = [int(key[5:]) for key in chunk if key.startswith("call:")]
                    async with _session(self.session_factory) as db:
                        calls = (await db.execute(select(
                            Intent.call_id, Intent.run_id, Intent.session_attempt_count,
                            Intent.session_claim_token, Intent.session_last_error_code,
                            Intent.end_requested_at, Intent.completed_at,
                        ).where(Intent.call_id.in_(call_ids)))).all() if call_ids else []
                        rows = (await db.execute(select(
                            ChatRunFinalization.run_id, ChatRunFinalization.state,
                            ChatRunFinalization.request_version, ChatRunFinalization.attempt_count,
                            ChatRunFinalization.updated_at,
                        ).where(ChatRunFinalization.run_id.in_(chunk)))).all()
                    fingerprints.update({row[0]: tuple(row[1:]) for row in rows})
                    fingerprints.update({f"call:{row[0]}": tuple(row[1:]) for row in calls})
                for run_id in ids:
                    observation = self.observations.get(run_id)
                    if observation is not None:
                        fingerprint = fingerprints.get(run_id)
                        if fingerprint != observation.fingerprint:
                            observation.fingerprint = fingerprint
                            observation.notify()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning("finalization.observe_failed error_type=%s", type(exc).__name__)
            await asyncio.sleep(self.poll_seconds)
```

```python
# app/services/conversation/finalization_worker.py:907-932 현재 — 참고용 원본
                    async with _session(self.session_factory) as db:
                        calls = (await db.execute(select(
                            Intent.call_id, Intent.run_id, Intent.session_attempt_count,
                            Intent.session_claim_token, Intent.session_last_error_code,
                            Intent.end_requested_at, Intent.completed_at,
                        ).where(Intent.call_id.in_(call_ids)))).all() if call_ids else []
                        rows = (await db.execute(select(
                            ChatRunFinalization.run_id, ChatRunFinalization.state,
                            ChatRunFinalization.request_version, ChatRunFinalization.attempt_count,
                            ChatRunFinalization.updated_at,
                        ).where(ChatRunFinalization.run_id.in_(ids)))).all()
                    fingerprints = {row[0]: tuple(row[1:]) for row in rows}
                    fingerprints.update({f"call:{row[0]}": tuple(row[1:]) for row in calls})
```

- [ ] `tests/services/test_call_observer_capacity.py`를 상한 제거 기준으로 다시 쓴다. 파일 첫 docstring도 "관측자 거절"이 아니라 "관측자 동시 입장"을 말하도록 고친다.

```python
# tests/services/test_call_observer_capacity.py:37-42 수정 후
def observer_worker(monkeypatch, factory):
    # Exercise the real admission counter without starting an unrelated runner.
    worker = w.FinalizationWorker(factory)
    monkeypatch.setattr(w, "_worker_for", lambda _: worker)
    return worker
```

`call_finalization_max_observers`를 1로 낮추던 `monkeypatch.setattr` 줄을 지운다. 이제 두 번째 관측자는 거절되지 않고 입장해야 한다.

시험별 변경:

- `test_opening_observer_rejection_is_capacity_and_preserves_session_claim`(70) → `test_opening_request_admits_past_an_existing_observer_and_preserves_session_claim`으로 다시 쓴다. 바깥에서 `worker.observe("other-call", purpose="session")`를 쥐고, 그 안에서 HTTP 요청을 `asyncio.create_task`로 띄운 뒤 `worker._observer_count`가 2가 될 때까지(최대 1초, 0.01초 간격) 기다려 입장을 확인한다. 그 다음 `finish_call_session_bind`로 영속 클레임을 커밋하고 응답을 받는다. `chat_svc_turn_timeout_seconds`를 2.0으로 낮춰 세션 대기가 45초까지 늘어나지 않게 한다(`get_settings()`를 통해 monkeypatch). 503 상한 단언(`response.status_code == 503`, `CHAT_STREAM_CAPACITY_EXCEEDED`, `retry-after == "1"`)은 지우고, 요청이 입장했다는 사실(`_observer_count == 2`)과 영속 클레임이 그대로 남았다는 단언(`intent_snapshot` 동일, `ChatStreamTurn`/`ChattingHistory` 0건)은 남긴다. 마지막의 `finish_call_session_bind` 후 `wait_for_call_session(... timeout_seconds=1) == identity.run_id`도 남긴다.

```python
# tests/services/test_call_observer_capacity.py:91-105 수정 후 — 핵심 교체부
    try:
        async with worker.observe("other-call", purpose="session"):
            pending = asyncio.create_task(_request(
                app, "POST",
                f"/api/v1/conversations/{identity.character_id}/opening:stream",
                json={},
            ))
            # 옛 상한(1)이라면 두 번째 관측자가 503 으로 거절됐다. 이제는 입장한다.
            for _ in range(100):
                if worker._observer_count >= 2:
                    break
                await asyncio.sleep(0.01)
            assert worker._observer_count == 2
            assert capacity.active == 0
            assert await intent_snapshot(db_session_factory, call.id) == before
            async with db_session_factory() as check:
                assert await check.scalar(select(func.count()).select_from(ChatStreamTurn)) == 0
                assert await check.scalar(select(func.count()).select_from(ChattingHistory)) == 0
            async with db_session_factory() as recovery:
                assert await s.finish_call_session_bind(
                    recovery, claim=claim, identity=identity, now=NOW,
                )
                await recovery.commit()
            response = await asyncio.wait_for(pending, 5)
            assert response.status_code != 503
```

`worker.observe("other-call")`에 `purpose="session"`을 붙이지 않아도 되지만, 붙이면 로그의 목적 라벨이 시험 의도와 맞는다.

- `test_pending_pair_capacity_is_distinct_from_timeout`(132) → `test_pending_pair_wait_returns_state_while_another_observer_waits`. 바깥 관측자를 쥔 채 `wait_for_pair`를 `timeout_seconds=0.01`로 부르면 이제 `False`(아직 미완료)를 돌려준다. `HTTPException` 상한 단언과 `_observer_count == 1`을 지우고 `_observer_count == 2`를 쓴다. `intent_snapshot` 동일 단언은 남긴다.

```python
# tests/services/test_call_observer_capacity.py:140-152 수정 후
    worker = observer_worker(monkeypatch, db_session_factory)
    async with worker.observe("other-call"):
        assert not await w.wait_for_pair(
            db_session_factory, member_id=identity.member_id,
            character_id=identity.character_id, timeout_seconds=0.01,
        )
        assert worker._observer_count == 2
        assert await intent_snapshot(db_session_factory, call.id) == before
```

- `test_observer_metrics_keep_purpose_and_return_gauge_after_cancellation`(161) → 그대로 둔다. `observer_worker`가 더 이상 `call_finalization_max_observers`를 낮추지 않으므로 이 시험은 이제 실제 기본 설정에서 돈다. 취소 후 `_observer_count == 0`, `observations == {}`, 마지막 이벤트의 `purpose`/`outcome`/`reason` 단언은 그대로 유효하다. 여기에 "상한 제거 후에도 거절 이벤트가 없다"는 단언을 더한다.

```python
    assert [event.reason for event in worker.observer_events] == [None, "observer_cancelled"]
```

- `test_observer_capacity_final_read_preserves_committed_winner`(187–252) → `test_final_read_preserves_committed_winner_while_another_observer_waits`. `complete_before_admission` 대역은 그대로 두되, 그 안에서 `worker.observe`를 다시 부르는 부분이 이제 상한에 걸리지 않는다. 바깥 관측자를 쥔 상태에서 `wait_for_call_session`/`wait_for_pair`/`wait_for_call_end`를 부르던 부분은 이제 거절이 아니라 정상 결과를 받는다. 네 파라미터 모두 `505`/`503` 기대를 지운다. 현재 이미 `session_bound`·`end`는 정상 결과를 기대하므로, `session_closed`만 `CALL_FINALIZATION_IN_PROGRESS` 409 기대를 지우고 `purpose="session"` 관측자가 입장했음을 확인하는 형태로 바꾼다. 마지막 `assert worker._observer_count == 1`(251)은 `== 2`로 바꾼다(바깥 관측자 + 완료 후에도 남아 있는 관측자).

```python
# tests/services/test_call_observer_capacity.py:224-251 수정 후
        if winner.startswith("session"):
            assert await w.wait_for_call_session(
                db_session_factory, member_id=identity.member_id,
                character_id=identity.character_id, call_id=call.id,
                timeout_seconds=1,
            ) == identity.run_id
        elif winner == "pair":
            assert await w.wait_for_pair(
                db_session_factory, member_id=identity.member_id,
                character_id=identity.character_id, timeout_seconds=1,
            )
        else:
            state = await w.wait_for_call_end(
                db_session_factory, member_id=identity.member_id,
                call_id=call.id, timeout_seconds=1,
            )
            assert state.completed and state.settlement.reason_codes == ("GOOD",)
        assert worker._observer_count == 2
```

- `test_end_observer_rejection_keeps_intent_and_later_returns_completed_200`(255) → `test_end_admits_while_another_observer_waits_and_returns_completed_200`. 정산(`settle`)을 요청 **앞으로** 옮긴다. 그러면 바깥 관측자를 쥔 상태에서도 `/end`가 200을 돌려준다.

```python
# tests/services/test_call_observer_capacity.py:258-279 수정 후
    f, identity, call = await seed(db)
    (await db.get(Character, identity.character_id)).chat_enabled = True
    await db.commit()
    worker = observer_worker(monkeypatch, db_session_factory)
    await settle(db_session_factory, f, identity)
    async with worker.observe("other-call", purpose="end"):
        assert worker._observer_count == 1
        response = await client.post(
            f"/api/v1/calls/{call.id}/end", headers=_auth(identity.member_id), json={},
        )
        assert response.status_code == 200
        assert response.json()["status"] == "ended"
        assert response.json()["mission_cleared"] is True
        assert worker._observer_count == 1
```

그 아래의 "두 번 더 호출해도 200" 루프와 `ChattingHistory` 1건 단언, 마지막 `_observer_count == 0 and observations == {}` 단언은 남긴다. `HTTPException`을 쓰지 않게 되면 import도 정리한다.

- [ ] 시험을 돌린다.

```bash
cd /tmp/rqc-api-origin-main
/Users/johnhuh619/projects/api-svc/.venv/bin/python -m pytest tests/services/test_call_observer_capacity.py tests/test_conversation_stream_api.py tests/services/test_call_session.py -q
```

기대: 전부 통과. 첫 관측자 시험들이 45초를 기다리지 않는지 확인한다(전체 실행 시간이 눈에 띄게 늘면 `chat_svc_turn_timeout_seconds` monkeypatch가 빠진 것이다).

- [ ] 커밋한다.

```bash
git -C /tmp/rqc-api-origin-main add app/services/conversation/finalization_worker.py tests/services/test_call_observer_capacity.py
git -C /tmp/rqc-api-origin-main commit -m "perf(lifecycle): remove the finalization observer cap and chunk the observe poll"
```

**완료 기준:** 관측자 수가 상한으로 거절되지 않는다. `observer_capacity_full` 사유가 텔레메트리에서 사라진다. 폴링 조회가 200개 단위로 나뉘고, 취소·오류 회계와 점유 게이지는 그대로 남는다.

## Task 9: 완료 알림과 적용 판정을 같은 `required_turn_no`로 맞춘다

**Files:**
- API: `app/services/conversation/finalization.py` (`wake_ready_completion` 755–771)
- API: `app/services/conversation/run_event_application.py` (`wake_ready_completion` 호출 168)
- API(T): `tests/test_run_state_projection.py`

**Interfaces:**
- `wake_ready_completion(db, *, run_id, required_turn_no: int | None = None) -> None`
- `run_event_application.py`의 적용 경로가 `required_turn_no=data['turnNo']`를 넘긴다. `run_state_projection.apply_state_snapshot()`(81–83)는 넘기지 않는다(그 경로의 판정은 `data['usedTurns']`와 `cutoffTurn`으로 이미 이뤄진다).

**배경:** `_unfinished_reference_due(db, run_id, *, required_turn_no=None)`(740)는 이미 인자를 받아 `completion_projection_due`로 넘긴다. 그런데 유일한 호출자인 `wake_ready_completion`이 인자를 버리고 `_unfinished_reference_due(db, run_id)`로 부른다. 그래서 적용 경로가 "3턴까지 왔으니 완료"라고 판단해도, 알림 경로는 `required_turn_no=None`으로 다시 계산해 `max(used_turns, cutoff_turn, 0)`만 본다. `applied_through_turn`이 그 값에 못 미치면 due가 있다고 보고 이벤트를 지우지 않아, 완료가 한 턴 더 늦게 열린다.

- [ ] `wake_ready_completion`에 인자를 만들고 전달한다.

```python
# app/services/conversation/finalization.py:755-771 수정 후
async def wake_ready_completion(db, *, run_id, required_turn_no=None):
    """Advance an existing retry only after committed prerequisites are ready.

    Receipt callers already hold the lifecycle pair/run locks. Do not create a
    new request, replace an active lease, or change the accepted completion.
    """
    row = await _run(db, run_id)
    if row is None or row.state != "pending" or row.last_error_code != "GENERATION_PENDING":
        return
    if await _unfinished_reference_due(db, run_id, required_turn_no=required_turn_no) is not None:
        return
    now = await database_now(db)
    if _utc(row.available_at) > now:
        row.available_at = now
        row.updated_at = now
        await db.flush()
```

- [ ] 적용 경로가 턴 번호를 넘기게 한다.

```python
# app/services/conversation/run_event_application.py:168 수정 후
    await f.wake_ready_completion(db, run_id=data['runId'], required_turn_no=data['turnNo'])
```

`data['turnNo']`는 같은 함수의 `target_status == 'completed'` 가지에서 `turn.committed_turn_no = data['turnNo']`(159)로 이미 쓰이므로 그 자리에서 유효하다. `run_state_projection.py:81-83`의 호출은 인자 없이 두어, 상태 스냅샷 경로가 `usedTurns`/`cutoffTurn` 기준을 계속 쓰게 한다.

- [ ] 시험에서 단언할 지점을 맞춘다. 기존 `test_completion_cutoff_stricter_than_cached_state_stays_pending`은 이미 `required_turn_no=1`을 직접 넘기므로 그대로 통과한다. 적용 경로를 지나는 시험(`tests/test_run_state_projection.py:51-58`의 terminal `DEFERRED` 시험)에 두 번째 단계를 더해, 같은 이벤트를 다시 적용할 때 now `APPLIED`가 되는지 확인한다.

```python
# tests/test_run_state_projection.py:52-58 수정 후
    async with maker() as db:
        assert await apply_run_event(db, terminal) == ApplyOutcome.DEFERRED
        assert await apply_run_event(db, RunEventV1.parse(signed(second))) == ApplyOutcome.APPLIED
        # 이제 applied_through_turn 이 turnNo 에 도달했다. 알림도 같은 턴 번호로
        # 판정하므로 재적용이 즉시 APPLIED 로 끝난다(옛 코드는 한 번 더 DEFERRED).
        assert await apply_run_event(db, terminal) == ApplyOutcome.APPLIED
        await db.commit()
        control = await db.get(ChatRunControlProjection, base['runId'])
        assert control.applied_through_turn == 2
        assert await f._unfinished_reference_due(db, base['runId']) is None
```

`test_run_state_projection.py:82`의 `required_turn_no=1` 단언은 그대로 둔다.

```bash
cd /tmp/rqc-api-origin-main
/Users/johnhuh619/projects/api-svc/.venv/bin/python -m pytest tests/test_run_state_projection.py tests/test_completion_durable_due.py -q
```

기대: 전부 통과. `wake_ready_completion`에 키워드 인자를 빠뜨린 호출이 있으면 `TypeError`가 아니라 기본값 `None`으로 조용히 지나가므로, 위 시험의 `APPLIED` 단언이 그 차이를 잡는다.

- [ ] 커밋한다.

```bash
git -C /tmp/rqc-api-origin-main add app/services/conversation/finalization.py app/services/conversation/run_event_application.py tests/test_run_state_projection.py
git -C /tmp/rqc-api-origin-main commit -m "fix(lifecycle): judge completion readiness at the applied turn number"
```

**완료 기준:** 적용 경로가 알림 경로에 `turnNo`를 넘긴다. 같은 상태 이벤트를 재적용하면 `DEFERRED`가 아니라 `APPLIED`로 끝나고, `GENERATION_PENDING` 완료가 한 턴 늦게 열리지 않는다.


## Task 10: 하네스와 fleet 예산에서 죽은 상한 배선을 지운다

**Files:**
- Chat: `scripts/capacity/profiles.py`(19), `scripts/capacity/runtime.py`(`api_capacity_environment` 215–217·235–241), `scripts/capacity/replica_fixture.py`(20·22·45·47·90·92), `scripts/capacity/api_server.py`(125·151·153·172–177·347·523–526), `scripts/capacity/fleet_load.py`(10·25·26·61·66), `scripts/capacity/profiles.json`(163–197), `scripts/capacity/FLEET_LOAD.md`(3·5·7·13·15)
- Chat(T): `tests/capacity/test_receipt_slot_experiment.py`(삭제), `tests/capacity/test_api_environment.py`, `tests/capacity/test_operational_evidence.py`(124), `tests/capacity/test_fleet_load.py`(117–120)
- API: `app/config.py`(`call_finalization_max_observers` 147), `app/services/common/fleet_budget.py`(`ProcessGroup.end_observers` 14, 검증 82·94), `app/services/common/fleet_startup.py`(17)
- API(T): `tests/test_fleet_budget.py`(8–16·30·36·48), `tests/test_fleet_startup.py`(56), `tests/test_chat_completion_recovery.py`(157)

**Interfaces:**
- 삭제: `Settings.call_finalization_max_observers`, `ProcessGroup.end_observers`
- 삭제(하네스): 프로필 키 `reserve_receipt_slot`, CLI 인자 `--reserve-receipt-slot`, 방출 `CHAT_RECEIPT_RESERVED_SLOT_ENABLED`·`CHAT_EXECUTION_ROLE_PARTITION_ENABLED`·`CALL_FINALIZATION_RESERVED_NORMAL`·`_COMPLETION`·`_RECEIPT`·`_RECOVERY`, API 허용 목록의 같은 일곱 항목과 `CALL_FINALIZATION_MAX_OBSERVERS`·`CHAT_STREAM_MAX_BINDING_WAITERS`, `RQC_INLINE_DB_MAX_WAITERS`·`RQC_INLINE_GENERATION_MAX_WAITERS`·`RQC_PROVIDER_MAX_WAITERS`
- 유지: `CALL_FINALIZATION_CONCURRENCY`, `CHAT_FINALIZATION_HTTP_CONCURRENCY`, `API_PROVIDER_MAX_CONCURRENT`, `CHAT_REST_MAX_WAITERS`, `API_PROVIDER_MAX_WAITERS`, `RQC_DB_POOL_SIZE`, `RQC_DB_MAX_OVERFLOW`, `RQC_INLINE_DB_MAX_CONCURRENCY`, `RQC_INLINE_GENERATION_MAX_IN_FLIGHT`, `RQC_PROVIDER_MAX_CONCURRENCY`, RPM·TPM

**배경:** 이 태스크는 서비스 동작을 바꾸지 않고 하네스가 죽은 키를 보내지 않게만 만든다. Task 4·5·8이 설정 키를 지우면, 그 키를 계속 방출하는 하네스는 두 가지로 깨진다. API 부팅에서는 짝 없는 환경변수가 조용히 무시되고(그래서 API가 죽지는 않는다), fleet 경로에서는 manifest가 `ProcessGroup`에 없는 필드를 선언해 `validate_startup_fleet()`이 "fleet process allocation differs from runtime …"으로 멈춘다. manifest의 필드 집합과 데이터클래스의 필드 집합이 같아야 하므로, 상한 제거와 배선 정리는 같은 실행에서 끝낸다.

Standalone probe의 토폴로지는 그대로 단일 API + 단일 Chat이다. 이 태스크는 probe를 fleet으로 바꾸지 않는다. 실행 차선은 standalone에서 `api_pool(5) + api_overflow(10) = 15`로 유지되고, fleet은 그룹마다 `db_pool + db_overflow`로 계산되는 별개 값이다. `profile.update(reserve_receipt_slot=…)`는 남긴다. 그 호출이 지금 하는 일은 프로필 dict에 키를 하나 심는 것뿐이고, 방출 지점이 사라진 뒤에는 아무 곳에서도 읽히지 않는다. 호출까지 지우면 `test_api_environment.py`의 프로필 합성 경로와 `fleet_load.main()`의 인자 처리가 함께 흔들려, 이 태스크가 지키려는 경계가 오히려 넓어진다.

- [ ] `profiles.py`에서 영수증 실험 키를 지운다.

```python
# scripts/capacity/profiles.py:16-20 수정 후
    result = {
        "name": name,
        "expected_overload": False,
        "worker_slots": 4,
```

- [ ] `runtime.api_capacity_environment()`에서 죽은 방출 여섯 항목을 지운다. 같은 dict의 다른 키-값 쌍은 그대로 둔다. 지우는 줄만 나열한다.

```python
# scripts/capacity/runtime.py:215-217 삭제
        "CHAT_RECEIPT_RESERVED_SLOT_ENABLED": (
            "true" if profile.get("reserve_receipt_slot") is True else "false"
        ),

# scripts/capacity/runtime.py:235-241 삭제
        "CHAT_EXECUTION_ROLE_PARTITION_ENABLED": (
            "true" if profile.get("execution_role_partition") is True else "false"
        ),
        "CALL_FINALIZATION_RESERVED_NORMAL": str(profile.get("reserved_normal", 0)),
        "CALL_FINALIZATION_RESERVED_COMPLETION": str(profile.get("reserved_completion", 0)),
        "CALL_FINALIZATION_RESERVED_RECEIPT": str(profile.get("reserved_receipt", 0)),
        "CALL_FINALIZATION_RESERVED_RECOVERY": str(profile.get("reserved_recovery", 0)),
```

`233`행의 `CALL_FINALIZATION_CONCURRENCY`와 `234`행의 `CHAT_FINALIZATION_HTTP_CONCURRENCY`는 남는다. 이것들은 실행 차선과 HTTP 차선의 크기이고, Task 3이 실행 차선을 물리 자원에서 유도한 뒤에도 fleet 그룹마다 다른 값으로 선언되어야 한다.

- [ ] `replica_fixture.py`에서 상한 필드 두 개를 지운다. Task 5가 `ProcessGroup.binding_slots`를, 이 태스크가 `ProcessGroup.end_observers`를 지운다. manifest가 데이터클래스에 없는 필드를 선언하지 못하게 하는 것이 목적이다.

```python
# scripts/capacity/replica_fixture.py:11-36 수정 후 (http 그룹)
    http = dict(
        name="http",
        role="http",
        replicas=replicas,
        workers=1,
        surge=replicas,
        draining=0,
        request_slots=100 // replicas,
        preparing_slots=100 // replicas,
        active_stream_slots=100 // replicas,
        stream_http_connections=100 // replicas,
        rest_http_connections=16 // replicas,
        rest_short_slots=4 // replicas,
        history_slots=4 // replicas,
        control_http_slots=8 // replicas,
        control_execution_slots=0,
        db_pool=8 // replicas,
        db_overflow=0,
        relay_bytes=8 * 1024**2 // replicas,
        frame_bytes=262144,
        provider_slots=4 // replicas,
        fd_baseline=64,
        fd_limit=1024,
    )
```

```python
# scripts/capacity/replica_fixture.py:37-51 수정 후 (control 그룹)
    control = dict(
        http,
        name="control",
        role="control",
        replicas=1,
        surge=0,
        request_slots=0,
        preparing_slots=0,
        active_stream_slots=0,
        stream_http_connections=0,
        rest_http_connections=8,
        rest_short_slots=2,
        history_slots=2,
        control_http_slots=4,
        control_execution_slots=4,
        db_pool=6,
        relay_bytes=0,
        frame_bytes=0,
        provider_slots=0,
    )
```

```python
# scripts/capacity/replica_fixture.py:86-98 수정 후
        if group["role"] == "http":
            config.update(
                CHAT_STREAM_MAX_CONCURRENT_STREAMS=group["request_slots"],
                CHAT_STREAM_MAX_PREPARING_REQUESTS=group["preparing_slots"],
                CHAT_STREAM_MAX_ACTIVE_STREAMS=group["active_stream_slots"],
                CHAT_STREAM_HTTP_MAX_CONNECTIONS=group["stream_http_connections"],
                CHAT_STREAM_HTTP_MAX_KEEPALIVE_CONNECTIONS=min(
                    20, group["stream_http_connections"]
                ),
                CHAT_STREAM_RELAY_PROCESS_MAX_BYTES=group["relay_bytes"],
            )
```

- [ ] `api_server.py`에서 hardcode·허용 목록·거절 게이지를 지우고, 실행 예산 접근을 Task 3의 공개 이름으로 맞춘다.

```python
# scripts/capacity/api_server.py:125 삭제
            "CHAT_RECEIPT_RESERVED_SLOT_ENABLED": "false",

# scripts/capacity/api_server.py: 허용 목록에서 삭제
        "CALL_FINALIZATION_MAX_OBSERVERS",
        "CHAT_STREAM_MAX_BINDING_WAITERS",
        "CHAT_RECEIPT_RESERVED_SLOT_ENABLED",
        "CHAT_EXECUTION_ROLE_PARTITION_ENABLED",
        "CALL_FINALIZATION_RESERVED_NORMAL",
        "CALL_FINALIZATION_RESERVED_COMPLETION",
        "CALL_FINALIZATION_RESERVED_RECEIPT",
        "CALL_FINALIZATION_RESERVED_RECOVERY",

# scripts/capacity/api_server.py:523-526 삭제
                        "binding_wait_limit": _gauge(
                            stream,
                            "binding_wait_limit",
                            getattr(stream, "_binding_wait_limit", None),
                        ),
```

```python
# scripts/capacity/api_server.py:347 수정 후
    budget = finalization_worker.control_budget()
```

`getattr(finalization_worker, "_execution", None)`은 Task 3에서 공개 이름으로 바뀐 캐시를 우회해 읽는다. Task 3 뒤에는 `control_budget()`이 그 캐시를 반환하므로, 비공개 속성 이름을 시험 하네스가 계속 붙들 이유가 없다.

- [ ] `fleet_load.py`에서 재유도 항목과 영수증 인자를 지운다. 남는 키는 각 프로세스에 실제로 나눠지는 총량뿐이다.

```python
# scripts/capacity/fleet_load.py:9-15 수정 후
    totals = {
        'RQC_DB_POOL_SIZE': profile['chat_pool'] + profile['chat_overflow'],
        'RQC_INLINE_GENERATION_MAX_IN_FLIGHT': profile['generation_slots'],
        'RQC_PROVIDER_MAX_CONCURRENCY': profile['generation_slots'],
        'RQC_PROVIDER_RPM': profile['chat_provider_rpm'],
        'RQC_PROVIDER_TPM': profile['chat_provider_tpm'],
    }
```

```python
# scripts/capacity/fleet_load.py:22-26 수정 후
        env.update({key: value // replicas for key, value in totals.items()})
        env.update(RQC_DB_MAX_OVERFLOW=0,
                   RQC_INLINE_DB_MAX_CONCURRENCY=min(8, env['RQC_DB_POOL_SIZE']))
```

`RQC_INLINE_GENERATION_MAX_WAITERS`와 `RQC_PROVIDER_MAX_WAITERS`는 방금 전 단계에서 이미 방출된 값의 재유도였다. Task 11이 두 대기자 수를 무제한으로 만들면 그 키 자체가 의미를 잃으므로, 여기서 함께 지운다.

```python
# scripts/capacity/fleet_load.py:61 삭제
    parser.add_argument('--reserve-receipt-slot', action='store_true')

# scripts/capacity/fleet_load.py:66 수정 후
    profile.update(require_relay_bytes=True, api_http_replicas=args.api_http_replicas, chat_replicas=args.chat_replicas,
                   execution_state=True, process_owned_generation=True, run_events=True,
                   session_heads=True, bound_run_admission=True, event_driven_recovery=True)
```

`CHAT_REST_MAX_WAITERS`와 `API_PROVIDER_MAX_WAITERS` 방출은 커밋된 상태 그대로 둔다. 두 값은 Task 1·2에서 무제한 대기 모드로 넘어가므로 필드가 사라지는 것이 아니라, 기본값이 `None`이 된다.

- [ ] `profiles.json`에서 role-partition 프로필을 지운다. 이 프로필은 `execution_role_partition`·`lifecycle_role_partition`을 참으로 선언하는 유일한 곳이고, 두 플래그를 켜는 경로가 이 태스크와 Task 11에서 사라진다.

```bash
grep -rn "normal-1000-probe-role-partition" /Users/johnhuh619/projects/relationship-quest-chat
```

기대: `scripts/capacity/profiles.json`의 정의 한 곳만 남는다. 다른 참조가 있으면 그 자리를 먼저 확인한다.

```python
# scripts/capacity/profiles.json:163-197 삭제 (블록 전체)
  "normal-1000-probe-role-partition": { ... },
```

- [ ] `FLEET_LOAD.md`의 관측자 상한·대기자 문장을 고친다. 문서가 선언한 상한과 코드가 지키는 상한이 어긋나면 증거 검증기가 잘못된 기대를 고정한다.

```text
# scripts/capacity/FLEET_LOAD.md:5 수정 후 (마지막에서 두 번째 문장 삭제)
… Chat retains total 8 DB connections and 16 generation/provider owners for
normal-1000-probe, divided to 4 DB and 8 owners each in the two-Chat case. All
seven assessment workers remain unchanged. …

# scripts/capacity/FLEET_LOAD.md:13 수정 후
Chat relay admission has no per-process observer ceiling: the observer cap was
removed, and the remaining bound is per-execution subscriber bytes (2 × 64 KiB)
with 16 owners per process. API relay bytes remain an exactly divided total 8 MiB.

# scripts/capacity/FLEET_LOAD.md:15 수정 후
HTTP REST waiters retain total 32 per lane and API provider waiters retain total 8,
divided across HTTP replicas; control retains its separate fixed 32 REST waiters
per lane, and both wait counts are absent limits rather than rejection caps. …
```

`3`행은 CLI 예시 그대로 두고, `7`행은 standalone 실행의 `15 API DB connections` 문장을 그대로 둔다. 두 행을 함께 고치지 않는 이유는 그 문장들이 이 태스크에서 바뀌는 값을 언급하지 않기 때문이다.

- [ ] Chat 시험을 고친다. 영수증 실험 시험은 기능과 함께 사라지고, 나머지 셋은 죽은 키 단언을 지운다.

```bash
git -C /Users/johnhuh619/projects/relationship-quest-chat rm -q scripts/../tests/capacity/test_receipt_slot_experiment.py
```

```python
# tests/capacity/test_api_environment.py:13-16 수정 후
@pytest.mark.parametrize("invalid_override", [False, True])
@pytest.mark.parametrize("profile_name", [None, "normal-1000-probe"])
def test_actual_runtime_api_budget_passes_only_capacity_environment(
    monkeypatch, invalid_override, profile_name
):
    from scripts.capacity.profiles import load_profile

    profile = load_profile(profile_name) if profile_name else None
    overrides = runtime.api_capacity_environment(profile)
    assert overrides["CHAT_STREAM_MAX_UNFINISHED_PER_PAIR"] == "64"
```

```python
# tests/capacity/test_api_environment.py:24-27 수정 후 (영수증 전제 삭제)
    if invalid_override:
        overrides["OPENAI_API_KEY"] = "must-not-be-installed"
```

```python
# tests/capacity/test_api_environment.py:51 수정 후
    if invalid_override:
        with pytest.raises(ValueError, match="capacity settings only"):
            api_server.prepare_environment()
        assert os.environ.get("OPENAI_API_KEY") != "must-not-be-installed"
    else:
        api_server.prepare_environment()
        assert all(os.environ[key] == value for key, value in overrides.items())
        module.get_settings.cache_clear.assert_called_once()
```

```python
# tests/capacity/test_api_environment.py:204-212 수정 후
    finalization_worker.control_budget = Mock(return_value=None)
```

```python
# tests/capacity/test_api_environment.py:244 수정 후
    app.state.chat_stream_capacity = SimpleNamespace(
        active=0,
        active_streams=0,
        _limit=64,
        request_owners=0,
        binding_waiters=0,
```

```python
# tests/capacity/test_operational_evidence.py:124 삭제
            "binding_wait_limit": 32,
```

```python
# tests/capacity/test_fleet_load.py:117-120 삭제
def test_db_waiters_are_split_and_allowlisted():
    from scripts.capacity.fake_provider import CAPACITY_KEYS
    rows = chat_allocations(load_profile('normal-1000-probe'), 2)
    assert [row['RQC_INLINE_DB_MAX_WAITERS'] for row in rows] == [4, 4]
    assert 'RQC_INLINE_DB_MAX_WAITERS' in CAPACITY_KEYS
```

`test_fleet_load.py:76-78`의 `test_chat_split_keeps_total_budgets`는 지우는 세 키 중 어느 것도 단언하지 않으므로 그대로 둔다. `test_replica_fixture.py`도 `binding_slots`나 `end_observers`를 단언하지 않으므로 수정하지 않는다.

- [ ] API 쪽 필드와 시험을 고친다. `chat_receipt_reserved_slot_enabled`는 Task 4가 이미 지웠으므로 여기서는 `call_finalization_max_observers`만 다룬다.

```python
# /tmp/rqc-api-origin-main/app/config.py: 삭제
    call_finalization_max_observers: int = Field(default=128, ge=1)

# /tmp/rqc-api-origin-main/app/services/common/fleet_startup.py: 삭제
        end_observers=settings.call_finalization_max_observers if http else 0,
```

```python
# /tmp/rqc-api-origin-main/app/services/common/fleet_budget.py: 수정 후
@dataclass(frozen=True)
class ProcessGroup:
    name: str
    role: str
    replicas: int
    workers: int
    surge: int
    draining: int
    request_slots: int
    stream_http_connections: int
    rest_http_connections: int
    rest_short_slots: int
    history_slots: int
    control_http_slots: int
    control_execution_slots: int
    db_pool: int
    db_overflow: int
    relay_bytes: int
    frame_bytes: int
    provider_slots: int
    fd_baseline: int
    fd_limit: int
    preparing_slots: int = 0
    binding_slots: int = 0
    active_stream_slots: int = 0
```

```python
# /tmp/rqc-api-origin-main/app/services/common/fleet_budget.py:82 수정 후
        if group.role == 'control' and (group.request_slots
                                        or group.stream_http_connections or group.relay_bytes):
            raise ValueError('control role cannot own HTTP observer resources')

# /tmp/rqc-api-origin-main/app/services/common/fleet_budget.py:94 수정 후
        descriptors = (group.fd_baseline + group.request_slots
                       + group.stream_http_connections + group.rest_http_connections + database)
```

`binding_slots`는 Task 5가 `ProcessGroup`에서 이미 지운다. 위 스니펫에 남아 있는 것은 Task 5 적용 전 상태를 기준으로 한 것이므로, 실행 시점에 그 줄이 없으면 지우지 않는다.

```python
# /tmp/rqc-api-origin-main/tests/test_fleet_budget.py:8-16 수정 후
def group(**changes):
    base = ProcessGroup(name='http', role='http', replicas=2, workers=1, surge=1,
                        draining=1, request_slots=100,
                        stream_http_connections=120, rest_http_connections=20,
                        rest_short_slots=8, history_slots=8, control_http_slots=4,
                        control_execution_slots=0, db_pool=5, db_overflow=10,
                        relay_bytes=8_388_608, frame_bytes=262_144,
                        provider_slots=0, fd_baseline=64, fd_limit=1024)
    return replace(base, **changes)

# tests/test_fleet_budget.py:30 수정 후
    assert result['groups'][0]['fd_required_per_process'] == 319

# tests/test_fleet_budget.py:36 수정 후
    control = group(name='control', role='control', replicas=1, surge=0, draining=0,
                    request_slots=0, stream_http_connections=0,
                    control_execution_slots=2, relay_bytes=0)

# tests/test_fleet_budget.py:48 수정 후
    ({'fd_limit': 300}, 'file descriptors'),
```

`319`는 `fd_baseline(64) + request_slots(100) + stream_http_connections(120) + rest_http_connections(20) + database(15)`다. 관측자 슬롯 128개가 디스크립터 계산에서 빠지므로 상한도 `400`이 아니라 `300`에서 걸린다.

```python
# /tmp/rqc-api-origin-main/tests/test_fleet_startup.py:56 수정 후
@pytest.mark.parametrize('field', ['request_slots', 'preparing_slots', 'active_stream_slots', 'stream_http_connections', 'rest_http_connections', 'provider_slots', 'relay_bytes', 'frame_bytes', 'db_overflow'])
```

`binding_slots`는 Task 5가, `end_observers`는 이 태스크가 각각 지운다. 두 필드가 `runtime_allocation()`에서 사라지면 manifest 유일성 검사가 "런타임 할당과 다름"으로 실패해야 하므로, parametrize 목록에서도 빼야 한다.

```python
# /tmp/rqc-api-origin-main/tests/test_chat_completion_recovery.py:157 삭제
        chat_receipt_reserved_slot_enabled=False,
```

- [ ] Task 5가 대체한 시험 파일을 교차 확인한다. `tests/test_chat_stream_capacity.py:174-182`는 Task 5가 `test_binding_wait_setting_is_gone_and_phase_limits_still_validate`로 바꾼다. 여기서 다시 지우지 않는다.

```bash
cd /tmp/rqc-api-origin-main && /Users/johnhuh619/projects/api-svc/.venv/bin/python -m pytest tests/test_fleet_budget.py tests/test_fleet_startup.py tests/test_internal_capacity.py tests/test_control_role_budget.py tests/test_chat_completion_recovery.py -q
cd /Users/johnhuh619/projects/relationship-quest-chat && .venv/bin/python -m pytest tests/capacity -q
```

기대: API 쪽은 전부 통과. Chat `tests/capacity`는 Task 12가 고칠 세 실패와 `test_reconciliation_fault.py`의 선행 실패 두 건만 남는다. 그 밖의 실패가 나오면 이 태스크가 지운 키를 아직 읽는 코드가 있다는 뜻이므로 그 자리를 찾아 함께 고친다.

- [ ] 커밋한다. Chat 하네스 파일과 API 파일은 서로 다른 저장소·작업 트리이므로 각각 stage한다.

```bash
git -C /tmp/rqc-api-origin-main add app/config.py app/services/common/fleet_budget.py app/services/common/fleet_startup.py tests/test_fleet_budget.py tests/test_fleet_startup.py tests/test_chat_completion_recovery.py
git -C /tmp/rqc-api-origin-main commit -m "perf(capacity): retire the dead receipt, observer and binding-wait harness wiring"
git -C /Users/johnhuh619/projects/relationship-quest-chat add scripts/capacity/profiles.py scripts/capacity/runtime.py scripts/capacity/replica_fixture.py scripts/capacity/api_server.py scripts/capacity/fleet_load.py scripts/capacity/profiles.json scripts/capacity/FLEET_LOAD.md tests/capacity/test_receipt_slot_experiment.py tests/capacity/test_api_environment.py tests/capacity/test_operational_evidence.py tests/capacity/test_fleet_load.py
git -C /Users/johnhuh619/projects/relationship-quest-chat commit -m "test(capacity): drop the dead receipt, observer and binding-wait harness wiring"
```

**완료 기준:** 하네스가 지운 설정 키를 방출하지 않고, API 허용 목록과 fleet manifest가 실행 중인 코드의 필드 집합과 일치한다. `ProcessGroup`과 `Settings`에 관측자 상한이 남지 않고, `replica_fixture`·`api_server`·`fleet_load`가 같은 필드 이름을 쓴다. `fd_required_per_process`가 관측자 슬롯을 세지 않는다.

## Task 11: Chat 측 처리량 제한기를 퇴역시킨다

**Files:**
- Chat: `src/relationship_quest_chat/config.py`(`_optional_int`·`_optional_float`, provider 브리지 255–259, 필드 203–207·321–329, 검증 350–364·397–402), `src/relationship_quest_chat/adapters/http/inline_capacity.py`(31–95), `src/relationship_quest_chat/adapters/llm/provider_budget.py`(`__post_init__` 37–45, `from_env` 47–56, `_begin` 228–240, `acquire` 250–267, `acquire_async` 269–284), `src/relationship_quest_chat/adapters/http/app.py`(313–328·338–356)
- Chat(T): `tests/adapters/http/test_inline_capacity.py`, `tests/adapters/llm/test_provider_budget.py`, `tests/operations/test_bounded_db_config.py`, `tests/operations/test_runtime_config.py`
- Chat(하네스): `scripts/capacity/runtime.py`(67·78–82), `scripts/capacity/fleet_load.py`(`chat_allocations`), `scripts/capacity/fake_provider.py`(`CAPACITY_KEYS` 57–59)

**Interfaces:**
- `InlineGenerationCapacity(*, max_in_flight: int, max_waiters: int | None, wait_timeout: float | None)`
- `max_waiters=None`이면 대기열 길이로 거절하지 않는다. `wait_timeout=None`이면 대기 시간 상한을 걸지 않는다.
- `ProviderBudgetSettings.wait_timeout_seconds: float | None = None` + `max_waiters: int | None`
- `Settings.lifecycle_max_concurrency`는 유지하고, `lifecycle_role_partition_enabled`·`lifecycle_reserved_receipt`·`lifecycle_reserved_lifecycle`·`inline_role_partition_enabled`·`inline_reserved_renewal`은 삭제한다.
- 삭제: `RQC_LIFECYCLE_ROLE_PARTITION_ENABLED`, `RQC_LIFECYCLE_RESERVED_RECEIPT`, `RQC_LIFECYCLE_RESERVED_LIFECYCLE`
- 유지: `RQC_INLINE_GENERATION_MAX_IN_FLIGHT`, `RQC_INLINE_DB_MAX_CONCURRENCY`, `RQC_LIFECYCLE_MAX_CONCURRENCY`

**배경:** 동결 증거에서 Chat 프로세스는 한 번도 거절하지 않았다. `chat.telemetry.jsonl` 140,439개 이벤트에 거절성 결과가 0건이고, 같은 실행의 거절은 전부 API 쪽 텔레메트리에 있다(`observer_capacity_full` 394, `capacity_queue_full` 373, `capacity_wait_expired` 234, `binding_wait_capacity_full` 59). 그래서 이 태스크의 Chat 변경은 예방적이다. 지금 관측되지 않는 거절을 만들 수 있는 상한을 미리 없애, Task 13의 `/end` 수용 시험에서 Chat이 새 병목으로 떠오르지 않게 한다.

상한 자체가 왜 문제인가. `InlineGenerationCapacity`는 대기자가 `max_waiters`를 넘으면 `GenerationCapacityExceeded`를 던지고, 프로바이더 예산은 `max_waiters`를 넘거나 `wait_timeout_seconds`를 넘기면 `ProviderBudgetRejected`를 던진다. 두 상한 모두 "이미 도착한 요청"을 거절하는데, 그 요청이 기다리는 자원은 같은 프로세스의 실행 슬롯과 DB 연결이다. 상한을 낮게 두면 자원이 노는 동안 요청이 죽고, 높게 두면 같은 자원에 대한 대기열이 길어진다. 어느 쪽이든 상한이 자원을 지키지 않는다. 무제한 대기로 바꾸면 초과는 거절이 아니라 순서가 된다.

- [ ] `None` 대기 모드를 시험으로 먼저 고정한다. 지금 구현에서는 이 시험이 실패해야 한다.

```python
# tests/adapters/http/test_inline_capacity.py 에 추가
def test_unbounded_wait_mode_queues_instead_of_rejecting() -> None:
    async def scenario() -> None:
        capacity = InlineGenerationCapacity(max_in_flight=1, max_waiters=None, wait_timeout=None)
        active = await capacity.acquire()
        waiters = [asyncio.create_task(capacity.acquire()) for _ in range(5)]
        await asyncio.sleep(0)
        assert capacity.waiting == 5
        assert capacity.rejections == 0
        for lease in list(waiters):
            await active.release()
            active = await lease
        await active.release()
        assert capacity.active == 0
        await capacity.close()

    asyncio.run(asyncio.wait_for(scenario(), timeout=5))
```

- [ ] `InlineGenerationCapacity`에 `None` 모드를 넣는다. 거절 분기와 시간 제한 래퍼를 조건부로 만든다.

```python
# src/relationship_quest_chat/adapters/http/inline_capacity.py:31-72 수정 후
class InlineGenerationCapacity:
    def __init__(
        self, *, max_in_flight: int, max_waiters: int | None, wait_timeout: float | None
    ) -> None:
        if max_in_flight < 1 or (max_waiters is not None and max_waiters < 1):
            raise ValueError("inline generation capacity values must be positive")
        if wait_timeout is not None and wait_timeout <= 0:
            raise ValueError("inline generation wait timeout must be positive")
        self._max_in_flight = max_in_flight
        self._max_waiters = max_waiters
        self._wait_timeout = wait_timeout
        self._condition = asyncio.Condition()
        self._queue: deque[object] = deque()
        self._active = 0
        self._closed = False
        self._rejections = 0

    async def acquire(self) -> InlineGenerationLease:
        async with self._condition:
            if self._closed:
                self._reject()
            if self._active < self._max_in_flight and not self._queue:
                self._active += 1
                return InlineGenerationLease(self)
            if self._max_waiters is not None and len(self._queue) >= self._max_waiters:
                self._reject()
            ticket = object()
            self._queue.append(ticket)
            try:
                await self._wait_for_turn(ticket)
                if self._closed:
                    self._queue.remove(ticket)
                    self._reject()
                self._queue.popleft()
                self._active += 1
                self._condition.notify_all()
                return InlineGenerationLease(self)
            except TimeoutError:
                try:
                    self._queue.remove(ticket)
                except ValueError:
                    pass
                self._condition.notify_all()
                self._reject()
            except asyncio.CancelledError:
                try:
                    self._queue.remove(ticket)
                except ValueError:
                    pass
                self._condition.notify_all()
                raise

    async def _wait_for_turn(self, ticket: object) -> None:
        if self._wait_timeout is None:
            while not self._closed and (
                self._queue[0] is not ticket or self._active >= self._max_in_flight
            ):
                await self._condition.wait()
            return
        async with asyncio.timeout(self._wait_timeout):
            while not self._closed and (
                self._queue[0] is not ticket or self._active >= self._max_in_flight
            ):
                await self._condition.wait()
```

- [ ] `config.py`에 선택적 숫자 헬퍼를 넣고, 무제한 모드가 환경에서 켜질 수 있게 한다.

```python
# src/relationship_quest_chat/config.py: (모듈 수준 헬퍼) 추가
def _optional_int(env, name, default=None):
    value = env.get(name)
    if value is None or value == "":
        return default
    try:
        return int(value)
    except (TypeError, ValueError) as exc:
        raise SettingsError(f"{name} must be an integer") from exc


def _optional_float(env, name, default=None):
    value = env.get(name)
    if value is None or value == "":
        return default
    try:
        return float(value)
    except (TypeError, ValueError) as exc:
        raise SettingsError(f"{name} must be a number") from exc
```

- [ ] 프로바이더 대기자를 무제한으로 만든다. 남는 상한은 동시 실행 수(`max_concurrency`)와 RPM·TPM 쿼터뿐이다.

```python
# src/relationship_quest_chat/adapters/llm/provider_budget.py:30-56 수정 후
@dataclass
class ProviderBudgetSettings:
    max_concurrency: int = 4
    max_waiters: int | None = None
    wait_timeout_seconds: float | None = None
    requests_per_minute: int = 0
    tokens_per_minute: int = 0

    def __post_init__(self):
        for name in ("max_concurrency", "requests_per_minute", "tokens_per_minute"):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                raise ValueError(f"provider {name} must be a nonnegative integer")
        if self.max_concurrency == 0:
            raise ValueError("provider max_concurrency must be positive")
        if self.max_waiters is not None and (
            isinstance(self.max_waiters, bool) or not isinstance(self.max_waiters, int)
            or self.max_waiters < 1
        ):
            raise ValueError("provider max_waiters must be a positive integer when set")
        if self.wait_timeout_seconds is not None and (
            not math.isfinite(self.wait_timeout_seconds) or self.wait_timeout_seconds <= 0
        ):
            raise ValueError("provider wait_timeout_seconds must be finite and positive when set")

    @classmethod
    def from_env(cls, environ=None):
        env = os.environ if environ is None else environ
        return cls(
            max_concurrency=int(env.get("RQC_PROVIDER_MAX_CONCURRENCY", "4")),
            max_waiters=_optional_int(env, "RQC_PROVIDER_MAX_WAITERS"),
            wait_timeout_seconds=_optional_float(env, "RQC_PROVIDER_WAIT_TIMEOUT_SECONDS"),
            requests_per_minute=int(env.get("RQC_PROVIDER_RPM", "0")),
            tokens_per_minute=int(env.get("RQC_PROVIDER_TPM", "0")),
        )
```

```python
# src/relationship_quest_chat/adapters/llm/provider_budget.py:228-240 수정 후
    def _begin(self, tokens):
        if tokens < 0:
            raise ValueError("token reservation must be nonnegative")
        if self.settings.tokens_per_minute and tokens > self.settings.tokens_per_minute:
            self._reject(oversize=True)
        if not self._waiters and self._available(tokens):
            return self._enter(tokens, 0), None
        if self.settings.max_waiters is not None and len(self._waiters) >= self.settings.max_waiters:
            self._reject()
        ticket = object()
        self._waiters.append(ticket)
        return None, ticket
```

```python
# src/relationship_quest_chat/adapters/llm/provider_budget.py:250-284 수정 후
    def acquire(self, tokens):
        # A real monotonic deadline keeps test clocks and rate clocks from suspending bounds.
        started = time.monotonic()
        with self._condition:
            permit, ticket = self._begin(tokens)
            if permit is not None:
                return permit
            try:
                while True:
                    elapsed = time.monotonic() - started
                    if self._timed_out(elapsed):
                        self._reject()
                    if self._waiters[0] is ticket and self._available(tokens):
                        return self._enter(tokens, elapsed)
                    self._condition.wait(min(0.01, self._remaining(elapsed)))
            finally:
                self._waiters.remove(ticket)
                self._condition.notify_all()

    async def acquire_async(self, tokens):
        started = time.monotonic()
        with self._condition:
            permit, ticket = self._begin(tokens)
        if permit is not None:
            return permit
        try:
            while True:
                with self._condition:
                    elapsed = time.monotonic() - started
                    if self._timed_out(elapsed):
                        self._reject()
                    if self._waiters[0] is ticket and self._available(tokens):
                        return self._enter(tokens, elapsed)
                await asyncio.sleep(min(0.01, self._remaining(elapsed)))
        finally:
            with self._condition:
                self._waiters.remove(ticket)
                self._condition.notify_all()

    def _timed_out(self, elapsed: float) -> bool:
        return self.settings.wait_timeout_seconds is not None and (
            elapsed >= self.settings.wait_timeout_seconds
        )

    def _remaining(self, elapsed: float) -> float:
        if self.settings.wait_timeout_seconds is None:
            return 0.01
        return max(0.001, self.settings.wait_timeout_seconds - elapsed)
```

- [ ] `config.py`의 브리지를 선택적 값에 맞춘다. `SimpleNamespace`로 설정을 흉내 내는 시험들이 `None`을 그대로 통과시키도록 한다.

```python
# src/relationship_quest_chat/config.py:255-259 수정 후
            provider_max_concurrency=provider_budget.max_concurrency,
            provider_max_waiters=provider_budget.max_waiters,
            provider_wait_timeout_seconds=provider_budget.wait_timeout_seconds,
            provider_rpm=provider_budget.requests_per_minute,
            provider_tpm=provider_budget.tokens_per_minute,
```

- [ ] 역할 분할 죽은 플래그를 퇴역시킨다. 이 플래그들은 `getattr` 기본값으로만 살아 있었고, 켜면 같은 DB 연결을 두 번 센다.

```python
# src/relationship_quest_chat/config.py:203-207 수정 후 (필드)
    lifecycle_commands_enabled: bool
    lifecycle_max_concurrency: int
    lifecycle_max_waiters: int | None
    lifecycle_wait_timeout_seconds: float | None
    voice_live_channel_ttl_seconds: float
```

```python
# src/relationship_quest_chat/config.py:350-364 삭제
        if settings.lifecycle_role_partition_enabled:
            reserved = settings.lifecycle_reserved_receipt + settings.lifecycle_reserved_lifecycle
            if reserved < 1:
                raise SettingsError("lifecycle role partition requires at least one reserved slot")
            if reserved > settings.lifecycle_max_concurrency:
                raise SettingsError("lifecycle reservations must fit RQC_LIFECYCLE_MAX_CONCURRENCY")
            if settings.lifecycle_max_concurrency < 2:
                raise SettingsError("lifecycle role partition requires at least 2 runner slots")
        if settings.inline_role_partition_enabled:
            if settings.inline_reserved_renewal < 1:
                raise SettingsError("inline role partition requires a reserved renewal slot")
            if settings.inline_reserved_renewal >= settings.inline_db_max_concurrency:
                raise SettingsError("renewal reservation must leave generation capacity")
            if settings.inline_db_max_concurrency < 2:
                raise SettingsError("inline role partition requires at least 2 db slots")

# src/relationship_quest_chat/config.py:397-402 삭제
        if (
            self.inline_role_partition_enabled
            and self.inline_db_max_concurrency > self.db_pool_size + self.db_max_overflow
        ):
            raise SettingsError(
                "inline role partition must fit RQC_DB_POOL_SIZE + RQC_DB_MAX_OVERFLOW"
            )
```

```python
# src/relationship_quest_chat/adapters/http/app.py:313-328 수정 후
_inline_capacity = InlineGenerationCapacity(
    max_in_flight=_inline_settings.inline_generation_max_in_flight,
    max_waiters=_inline_settings.inline_generation_max_waiters,
    wait_timeout=_inline_settings.inline_generation_wait_timeout_seconds,
)
_inline_calls = BoundedCallRunner(
    _inline_settings.inline_db_max_concurrency,
    max_waiters=_inline_settings.inline_db_max_waiters,
    wait_timeout=_inline_settings.inline_db_wait_timeout_seconds,
)

# src/relationship_quest_chat/adapters/http/app.py:338-356 수정 후
def _new_lifecycle_runner() -> BoundedCallRunner:
    settings = _inline_settings
    return BoundedCallRunner(
        settings.lifecycle_max_concurrency,
        max_waiters=settings.lifecycle_max_waiters,
        wait_timeout=settings.lifecycle_wait_timeout_seconds,
        thread_name_prefix="rqc-lifecycle",
    )
```

`BoundedCallRunner`는 이미 `max_waiters=None`을 무제한으로 처리한다(`bounded_calls.py`의 `_waiting >= self._max_waiters` 검사가 `None`일 때 건너뛴다). 그래서 이 러너에는 새 모드를 만들지 않고 죽은 예약 분기만 지운다.

- [ ] 하네스가 무제한 모드를 선언하게 한다. 하네스가 실행 차선과 DB 연결을 같은 물리 자원으로 두 번 세지 않도록, inline DB 동시성을 남은 몫에서 유도한다.

```python
# scripts/capacity/runtime.py:60-84 수정 후 (해당 줄만)
        "RQC_INLINE_GENERATION_MAX_IN_FLIGHT": profile["generation_slots"],
        "RQC_INLINE_DB_MAX_CONCURRENCY": max(1, pool + overflow - 2),
        "RQC_LIFECYCLE_MAX_CONCURRENCY": 2,

# scripts/capacity/runtime.py:78-82 삭제
        "RQC_LIFECYCLE_ROLE_PARTITION_ENABLED": (
            "true" if profile.get("lifecycle_role_partition") is True else "false"
        ),
        "RQC_LIFECYCLE_RESERVED_RECEIPT": str(profile.get("lifecycle_reserved_receipt", 0)),
        "RQC_LIFECYCLE_RESERVED_LIFECYCLE": str(profile.get("lifecycle_reserved_lifecycle", 0)),
```

```python
# scripts/capacity/fleet_load.py: chat_allocations 수정 후
                   RQC_INLINE_DB_MAX_CONCURRENCY=max(1, env['RQC_DB_POOL_SIZE'] - 2))
```

```python
# scripts/capacity/fake_provider.py:57-59 삭제
        "RQC_LIFECYCLE_ROLE_PARTITION_ENABLED",
        "RQC_LIFECYCLE_RESERVED_RECEIPT",
        "RQC_LIFECYCLE_RESERVED_LIFECYCLE",
```

`RQC_INLINE_GENERATION_MAX_WAITERS`·`RQC_PROVIDER_MAX_WAITERS` 방출은 Task 10이 이미 지웠다. Chat은 그 두 키의 기본값 `None`을 쓰므로, 하네스는 대기자 수를 선언하지 않는다. 이 배치 조건이 왜 하드 검증이 아닌가: 현재 커밋된 설정이 이미 `lifecycle 2 + inline 8 = 10 > pool 8`로 어긋나 있다. 무제한 대기 모드에서는 차선보다 소비자가 많아도 거절이 아니라 대기이므로, 이 합산 관계는 `api_process_role != "http"`인 프로세스의 배치 조건이고 하네스가 `pool + overflow - lifecycle`로 유도해 만족시킨다.

- [ ] 시험을 고치고 돌린다.

```python
# tests/adapters/llm/test_provider_budget.py:109 대체
def test_queue_is_unbounded_and_cancelled_waiter_does_not_leak() -> None:
    settings = ProviderBudgetSettings(max_concurrency=1)
    budget = ProviderBudget(settings)
    permit = budget.acquire(0)
    waiters = [threading.Thread(target=budget.acquire, args=(0,)) for _ in range(6)]
    for waiter in waiters:
        waiter.start()
    deadline = time.monotonic() + 2
    while len(budget._waiters) < 6 and time.monotonic() < deadline:
        time.sleep(0.01)
    assert len(budget._waiters) == 6
    permit.release()
    for waiter in waiters:
        waiter.join(timeout=2)
    assert not budget._waiters
```

```python
# tests/operations/test_bounded_db_config.py:26-70 대체
def test_lifecycle_runner_is_one_lane_without_partitions():
    settings = RuntimeSettings.from_env({"RQC_DATABASE_URL": "postgresql+psycopg://localhost/test"})
    assert settings.lifecycle_max_concurrency == 2
    assert not hasattr(settings, "lifecycle_role_partition_enabled")
    assert not hasattr(settings, "inline_role_partition_enabled")
    settings.validate_api()


def test_lifecycle_runner_rejects_invalid_limits():
    with pytest.raises(SettingsError):
        RuntimeSettings.from_env({"RQC_LIFECYCLE_MAX_CONCURRENCY": "0"})
    with pytest.raises(SettingsError):
        RuntimeSettings.from_env({"RQC_LIFECYCLE_ROLE_PARTITION_ENABLED": "true"})
```

```bash
cd /Users/johnhuh619/projects/relationship-quest-chat
.venv/bin/python -m pytest tests/adapters/http/test_inline_capacity.py tests/adapters/llm/test_provider_budget.py tests/operations/test_bounded_db_config.py tests/operations/test_runtime_config.py -q
.venv/bin/python -m pytest tests/capacity -q
```

기대: 지정한 네 파일이 전부 통과하고, `tests/capacity`에는 Task 12 대상 세 실패와 `reconciliation_fault` 선행 실패만 남는다.

- [ ] 커밋한다. Chat 코드와 하네스를 한 커밋으로 묶는다. 하네스가 코드의 새 기본값과 어긋나면 부하 실행이 설정 오류로 멈추기 때문이다.

```bash
git -C /Users/johnhuh619/projects/relationship-quest-chat add src/relationship_quest_chat/config.py src/relationship_quest_chat/adapters/http/inline_capacity.py src/relationship_quest_chat/adapters/llm/provider_budget.py src/relationship_quest_chat/adapters/http/app.py tests/adapters/http/test_inline_capacity.py tests/adapters/llm/test_provider_budget.py tests/operations/test_bounded_db_config.py tests/operations/test_runtime_config.py scripts/capacity/runtime.py scripts/capacity/fleet_load.py scripts/capacity/fake_provider.py
git -C /Users/johnhuh619/projects/relationship-quest-chat commit -m "perf(chat): retire the inline generation and provider waiter limits"
```

**완료 기준:** Chat 프로세스가 대기자 수나 대기 시간 때문에 요청을 거절하지 않는다. 남는 상한은 동시 실행 수와 provider RPM·TPM 쿼터뿐이고, 죽은 역할 분할 플래그가 코드·설정·환경·시험에서 사라진다. 하네스가 inline DB 동시성을 `pool + overflow - lifecycle`로 유도해 같은 DB 연결을 두 차선이 두 번 세지 않는다.

## Task 12: 오래된 Chat 하네스 시험 셋을 고친다

**Files:**
- Chat(T): `tests/capacity/test_normal1000_profile.py`(122–132·147–153), `tests/capacity/test_reconciliation_fault.py`(선행 실패 기록)

**Interfaces:**
- 새 표면 없음. 기존 `validate_profile()`과 `api_capacity_environment()`의 실제 동작에 시험 기대를 맞춘다.

**배경:** 이 세 시험은 `profiles.py`의 검증 규칙이 바뀌기 전에 쓰였다. 첫째는 영수증 예약 슬롯을 전제로 실행 슬롯 상한을 기대하고, 둘째는 실행 슬롯을 REST 예약에서 빼는 옛 부등식을 기대하며, 셋째는 `high-100`이 실행 슬롯 2를 쓴다고 단언한다. 지금 `load_profile()`은 `high-100`에 `api_finalization_slots: 8`과 `api_finalization_http_slots: 16` 기본값을 물려주므로 실제 값은 8이다. 세 시험을 실제 규칙에 맞추면 `tests/capacity`의 실패가 선행 두 건만 남는다.

- [ ] 첫째 시험을 실제 검증에 맞춘다. `api_finalization_slots = 5`는 더 이상 "finalization reserve" 위반이 아니다. 실행 차선은 물리 자원에서 유도되므로 슬롯 수 자체에 상한이 없고, 남는 상한은 REST 풀 예약뿐이다.

```python
# tests/capacity/test_normal1000_profile.py:122-126 대체
def test_lifecycle_runner_slots_do_not_consume_the_rest_reserve():
    profile = load_profile("normal-1000-probe")
    profile["api_finalization_slots"] = 5
    assert validate_profile(profile)["lifecycle"]["execution_slots"] == 5
```

- [ ] 둘째 시험을 실제 경계값에 맞춘다. `api_finalization_http_slots = 5`는 `16 + 16 + 5 = 37 <= 64`이므로 통과한다. 위반을 만들려면 `48`이 필요하다.

```python
# tests/capacity/test_normal1000_profile.py:128-132 대체
def test_lifecycle_http_reserve_cannot_spend_existing_other_lanes():
    profile = load_profile("normal-1000-probe")
    profile["api_finalization_http_slots"] = 48
    with pytest.raises(ValueError, match="REST.*reserve"):
        validate_profile(profile)
```

`profiles.py:96-97`이 `16 + 16 + api_finalization_http_slots > 64`를 검사한다. `48`을 넣으면 `80 > 64`로 그 검사가 걸린다.

- [ ] 셋째 시험을 상속된 기본값에 맞춘다. `high-100`은 `load_profile()`의 기본 `api_finalization_slots: 8`과 `api_finalization_http_slots: 16`을 그대로 쓴다.

```python
# tests/capacity/test_normal1000_profile.py:147-153 대체
def test_existing_high_profile_keeps_old_quota_configuration():
    profile = load_profile("high-100")
    result = validate_profile(profile)
    assert result["lifecycle"]["execution_slots"] == 8
    assert result["synthetic_provider_quota"]["concurrency"] == 32
    assert api_capacity_environment(profile)["CALL_FINALIZATION_CONCURRENCY"] == "8"
    assert driver_timeout_seconds(profile) == 420
```

`driver_timeout_seconds(profile) == 420`은 `120 + lifecycle_overhead_seconds(300)`이고, `synthetic_provider_quota["concurrency"] == 32`도 그대로 통과한다. 이 두 단언은 바뀌지 않는다.

- [ ] 선행 실패 두 건을 기록하고 확인한다. `tests/capacity/test_reconciliation_fault.py`는 `scripts/capacity/reconciliation_fault.py:245`의 `ValueError: dedicated disposable database guard failed`로 실패한다. 이 가드는 DB 이름이 `api_test_` 또는 `rqc_test_`로 시작할 것을 요구하며, 이 계획의 변경과 무관하다. 두 실패를 고치지 않고 그대로 남긴다.

```bash
cd /Users/johnhuh619/projects/relationship-quest-chat
.venv/bin/python -m pytest tests/capacity/test_normal1000_profile.py -q
.venv/bin/python -m pytest tests/capacity -q
```

기대: `test_normal1000_profile.py`가 61개 전부 통과하고(3 실패 → 0 실패), `tests/capacity` 전체는 `test_reconciliation_fault.py`의 두 실패만 남는다.

- [ ] 커밋한다.

```bash
git -C /Users/johnhuh619/projects/relationship-quest-chat add tests/capacity/test_normal1000_profile.py
git -C /Users/johnhuh619/projects/relationship-quest-chat commit -m "test(capacity): align the profile expectations with the derived lane rules"
```

**완료 기준:** `tests/capacity/test_normal1000_profile.py`가 전부 통과하고, `tests/capacity` 전체의 실패가 선행 `reconciliation_fault` 두 건뿐이다. 세 시험이 코드가 실제로 강제하는 규칙만 단언한다.

## Task 13: `/end` 수용 시험을 추가하고 1,000명 목표를 재판정한다

**Files:**
- Chat: `scripts/capacity/lifecycle_end_probe.py`(신규)
- Chat(T): `tests/capacity/test_lifecycle_end_probe.py`(신규)

**Interfaces:**
- `lifecycle_end_probe.profile_for(users=100, rate=1.5, duration=40) -> dict` — 단일 API + 단일 Chat. `api_http_replicas`·`chat_replicas`를 설정하지 않는다.
- `lifecycle_end_probe.case(*, config, output, processes, inventory, descriptors, launch) -> int`
- `main() -> int`가 `runtime.execute(profile, api_source=…, output=…, case_runner=lambda **kwargs: asyncio.run(case(**kwargs)))`를 호출한다.

**배경:** Task 1–12가 거절을 대기로 바꾸고 상한을 지웠지만, 그 결과를 재는 시험이 아직 없다. 동결 증거의 `end` 지연은 p95 45.024초이고 실패는 435건인데, 이 계획이 그것을 실제로 줄였는지 확인할 도구가 없으면 §7의 gate는 선언으로만 남는다. 이 태스크는 이미 준비된 통화 집합에 독립적인 종료 도착을 주고 `/end`의 지연과 거절을 직접 잰다.

동결 증거에서 `/end`가 45초까지 밀린 이유는 두 가지다. 첫째, API가 종료 응답 본문에 정산 결과를 담아 돌려주려고 최대 45초를 기다린다. 둘째, 그 대기가 관측자 슬롯 128개를 점유해 `observer_capacity_full` 394건을 만들고, 넘친 요청이 `CHAT_SETTLEMENT_UNAVAILABLE` 503으로 떨어진다. Task 8이 관측자 상한을 지웠으므로 이 probe는 같은 부하에서 503과 관측자 거절이 0인지 확인한다.

- [ ] probe를 쓴다. `api_backpressure_fixture.py`와 같은 골격(`profile_for` → `case` → `main`)을 쓰되, 케이스 본문은 준비된 통화를 심고 종료 파동을 재는 일만 한다.

```python
# scripts/capacity/lifecycle_end_probe.py
"""One owned end-path acceptance case on a standalone API and Chat pair."""

from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path
from types import SimpleNamespace


def profile_for(users=100, rate=1.5, duration=40):
    from scripts.capacity.profiles import load_profile

    if type(users) is not int or not 1 <= users <= 1000:
        raise ValueError("bounded synthetic user count required before fixture creation")
    if type(rate) not in (int, float) or not 0 < rate <= 20:
        raise ValueError("bounded end arrival rate required")
    if type(duration) not in (int, float) or not 5 <= duration <= 120:
        raise ValueError("bounded measurement window required")
    profile = load_profile("end-throughput-100", workers=1)
    profile.update(
        name="lifecycle-end-probe",
        users=users,
        active_users=users,
        rate=rate,
        duration=duration,
        lifecycle_overhead_seconds=180,
        # 단일 API + 단일 Chat. probe를 fleet 토폴로지로 바꾸지 않는다.
        execution_state=True,
        process_owned_generation=True,
        run_events=True,
        session_heads=True,
        bound_run_admission=True,
        event_driven_recovery=True,
    )
    return profile
```

- [ ] `case()`에서 통화를 심고 종료를 잰다. 준비 단계는 `call_start` + `opening:stream`이고, 측정 단계는 그 통화들에 대한 `POST /api/v1/calls/{id}/end`다.

```python
async def case(*, config, output, processes, inventory, descriptors, launch):
    import httpx

    from scripts.capacity.driver import Driver, User
    from scripts.capacity.measure import Measurements
    from scripts.capacity.telemetry import read_telemetry, telemetry_offset
    from scripts.capacity.transport_probe import private_report

    users_wanted = config["PROFILE"]["users"]
    seed = json.loads((output / "seed.json").read_text())
    rows = seed["members"][:users_wanted]
    users = [
        User(int(row.get("member_id", row.get("id"))),
             row.get("token", row.get("access_token")),
             int(seed["character_id"]))
        for row in rows
    ]
    measurements = Measurements(output / "preparation")
    api_telemetry = output / "api.telemetry.jsonl"
    chat_telemetry = output / "chat.telemetry.jsonl"
    api_start = telemetry_offset(api_telemetry)
    chat_start = telemetry_offset(chat_telemetry)
    try:
        async with (
            asyncio.timeout(config["PROFILE"]["duration"] + 120),
            httpx.AsyncClient(
                base_url=config["API_URLS"][0], timeout=60, trust_env=False
            ) as client,
        ):
            driver = Driver(
                client, measurements, SimpleNamespace(stream_deadline=60, workload="end_throughput")
            )
            for user in users:
                if not await driver.begin(user):
                    raise ValueError("end probe preparation requires a ready opening")
            results = await asyncio.gather(*(driver.end(user) for user in users))
            ended = await _wait_until_settled(measurements, len(users))
        api_events = read_telemetry(api_telemetry, start_byte=api_start)
        chat_events = read_telemetry(chat_telemetry, start_byte=chat_start)
        report = _verdict(
            output, measurements, results, ended, api_events, chat_events
        )
        private_report(output / "end-probe.json", report)
        return 0 if report["functional_passed"] else 1
    except Exception as exc:
        private_report(
            output / "preparation-failure.json",
            {"result": "FAIL", "error_type": type(exc).__name__},
        )
        return 1
    finally:
        measurements.close()
```

- [ ] 판정을 §7의 gate로 고정한다. 지연 gate와 거절 gate를 함께 계산하고, 하나라도 어긋나면 `functional_passed`를 거짓으로 둔다.

```python
def _verdict(output, measurements, results, ended, api_events, chat_events):
    ends = [row for row in measurements.requests if row["operation"] in {"end", "repeat_end"}]
    elapsed = sorted(row["elapsed"] for row in ends)
    p95 = elapsed[min(len(elapsed) - 1, int(len(elapsed) * 0.95))] if elapsed else None
    rejected = [row for row in ends if not row["ok"]]
    reasons = {}
    for event in api_events:
        reason = event.get("reason")
        if reason in {
            "observer_capacity_full",
            "capacity_queue_full",
            "capacity_wait_expired",
            "binding_wait_capacity_full",
        }:
            reasons[reason] = reasons.get(reason, 0) + 1
    chat_rejections = [
        event for event in chat_events
        if str(event.get("event", "")).endswith(("_rejected", "_exceeded"))
    ]
    gates = {
        "end_p95_under_three_seconds": p95 is not None and p95 <= 3.0,
        "end_503_is_zero": not rejected,
        "observer_capacity_full_is_zero": reasons.get("observer_capacity_full", 0) == 0,
        "capacity_queue_full_is_zero": reasons.get("capacity_queue_full", 0) == 0,
        "capacity_wait_expired_is_zero": reasons.get("capacity_wait_expired", 0) == 0,
        "rest_lane_rejections_are_zero": reasons.get("binding_wait_capacity_full", 0) == 0,
        "chat_admission_rejections_are_zero": not chat_rejections,
        "every_request_ended": ended == len(results) and all(results),
    }
    return {
        "result": "PASS" if all(gates.values()) else "FAIL",
        "functional_passed": all(gates.values()),
        "end_latency_ms": {
            "p50": _percentile(elapsed, 0.50),
            "p90": _percentile(elapsed, 0.90),
            "p95": _percentile(elapsed, 0.95),
            "max": elapsed[-1] if elapsed else None,
        },
        "end_counts": {"total": len(ends), "rejected": len(rejected)},
        "api_reject_reasons": reasons,
        "chat_rejection_events": len(chat_rejections),
        "gates": gates,
    }


def _percentile(values, fraction):
    if not values:
        return None
    return values[min(len(values) - 1, int(len(values) * fraction))]


async def _wait_until_settled(measurements, expected):
    for _ in range(600):
        if len(measurements.requests) >= expected:
            break
        await asyncio.sleep(0.1)
    return sum(1 for row in measurements.requests if row.get("ok"))
```

- [ ] `main()`을 `api_backpressure_fixture.py:263-283`과 같은 모양으로 쓴다. `private_report`가 `O_EXCL`로 쓰므로 출력 디렉터리는 실행마다 새로 만든다.

```python
def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--api-source", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--users", type=int, default=100)
    parser.add_argument("--rate", type=float, default=1.5)
    parser.add_argument("--duration", type=float, default=40)
    args = parser.parse_args()
    profile = profile_for(args.users, args.rate, args.duration)
    from scripts.capacity.runtime import execute

    return execute(
        profile,
        api_source=args.api_source,
        output=args.output,
        case_runner=lambda **kwargs: asyncio.run(case(**kwargs)),
    )


if __name__ == "__main__":
    raise SystemExit(main())
```

- [ ] 프로필 상한 시험을 쓴다. probe가 fleet 토폴로지로 새지 않는지, 그리고 `profile_for()`가 상한 밖 인자를 거절하는지 고정한다.

```python
# tests/capacity/test_lifecycle_end_probe.py
import pytest

from scripts.capacity.lifecycle_end_probe import profile_for


def test_probe_stays_on_a_standalone_api_and_chat_pair():
    profile = profile_for(users=50, rate=1.0, duration=10)
    assert "api_http_replicas" not in profile
    assert "chat_replicas" not in profile
    assert profile["users"] == profile["active_users"] == 50
    assert profile["workload"] == "end_throughput"


@pytest.mark.parametrize("kwargs", [
    {"users": 0}, {"users": 1001}, {"rate": 0}, {"rate": 21}, {"duration": 4}, {"duration": 121},
])
def test_probe_rejects_unbounded_parameters(kwargs):
    with pytest.raises(ValueError):
        profile_for(**kwargs)
```

- [ ] probe를 돌린다. API 작업 트리가 동결 상태여야 하고, 출력 디렉터리는 새로 만든다.

```bash
cd /Users/johnhuh619/projects/relationship-quest-chat
.venv/bin/python -m pytest tests/capacity/test_lifecycle_end_probe.py -q
.venv/bin/python -m scripts.capacity.lifecycle_end_probe --api-source /tmp/rqc-api-origin-main --output /private/tmp/rqc-end-probe-$(date +%Y%m%d%H%M) --users 100 --rate 1.5 --duration 40
```

기대: 시험 두 개가 통과한다. probe는 `end-probe.json`에 `gates` 여덟 항목을 남기고, `/end` 503이 0건이고 p95가 3초 이하일 때만 `functional_passed: true`를 쓴다. gate 하나라도 어긋나면 `result: FAIL`과 함께 어떤 gate가 어긋났는지 남기고 종료 코드 1을 돌려준다.

- [ ] 커밋한다.

```bash
git -C /Users/johnhuh619/projects/relationship-quest-chat add scripts/capacity/lifecycle_end_probe.py tests/capacity/test_lifecycle_end_probe.py
git -C /Users/johnhuh619/projects/relationship-quest-chat commit -m "test(capacity): add the end-path acceptance probe"
```

**완료 기준:** `/end` 수용 시험이 지연·거절·기능 gate를 한 보고서에 남기고, 1,000명 목표는 이 시험의 여섯 번째 gate가 통과하기 전까지 다시 선언되지 않는다. probe는 단일 API + 단일 Chat에서 돌고, 프로세스·레플리카를 늘려 결과를 만들지 않는다.

## Self-Review 체크리스트 (계획 작성자용, 완료됨)

- 스펙 커버리지: 스펙 §5(자기 제한 제거)는 Task 1·5·8·11이, §6(산정식)은 Task 3이, §7(수용 gate)은 Task 13이 담당하고, 두 저장소의 배선 정리는 Task 10이 맡는다. Task 4·11은 스펙 §5.3의 중복 경로를 지우고, Task 6·7·9는 완료 처리의 재시도·묶음·판정 시점을 고친다. 스펙 본문과 어긋나는 네 곳은 Task 4 앞의 스펙 정정 절에서 이 계획 기준으로 바꾼다.
- 타입 일관성: `BoundedBudget(name=…)`(Task 1·3), `execution_budget()`·`control_budget()`(Task 3·10), `_optional_int`·`_optional_float`(Task 11), `max_waiters=None`·`wait_timeout_seconds=None`(Task 1·2·11)이 태스크 사이에서 같은 이름과 의미를 쓴다. `ProcessGroup`의 필드 집합은 Task 5와 10을 지나면 `binding_slots`와 `end_observers`를 모두 잃고, 하네스의 `replica_fixture`·`fleet_load`·`api_server`가 그 집합을 따른다.
- 잔존 위험: 기본값이 `False`인 전환 플래그(`RQC_PROCESS_OWNED_GENERATION_ENABLED`, `RQC_SESSION_HEADS_ENABLED`, `RQC_EXECUTION_STATE_ENABLED`, `RQC_RUN_EVENTS_ENABLED`)는 Task 13의 gate 6이 통과할 때까지 남는다. `tests/capacity/test_reconciliation_fault.py`의 두 실패는 이 계획 이전부터 있었고 고치지 않는다. API의 `chat_stream_max_binding_waiters`와 `call_finalization_max_observers` 필드 삭제는 Task 5와 10에 나뉘어 각각 한 커밋으로 들어간다.

## 선행 계획 대체 범위

`docs/superpowers/plans/2026-09-10-completion-contention-remediation.md`는 완료 처리 자원 경쟁 계획이다. 이 계획은 그 문서의 **T1–T2 진행 중 범위만 대체한다.** T1(계측 누락 제거)과 T2(부하 기록 보완)는 이 계획의 Task 6·7·9와 Task 13이 더 좁은 실행 단위로 다시 정의하므로, 그 문서의 `## 범위와 불변 조건`이 "이번 요청에서 즉시 실행하는 범위는 T1과 T2"라고 적은 부분은 더 이상 유효하지 않다.

T3–T7의 계획 전용 지위는 그대로다. 같은 문서의 T3(역할별 실행 자원 배분)와 T4(ACK 직렬 차단 제거)는 이 계획의 Task 1–5가 부분집합을 구현하지만, 그 문서가 "계획 수립만으로 완료 표시하지 않는다"고 정한 상태와 기존 FAIL 두 건은 유지한다. T5·T6·T7도 실행하지 않은 채로 둔다.

이 대체는 문서 삭제가 아니다. `## 실행 근거`가 기록한 T1 API `122261b`, T2 Chat `12ec6aeb`·`dce9baa7`은 이미 통합된 이력이고, 그 두 FAIL은 이 계획의 gate가 모두 통과하기 전까지 PASS로 바뀌지 않는다.

## 실행 순서

```text
Task 1 → Task 2 → Task 3 ─┬→ Task 4
                          └→ Task 5

Task 6 → Task 7 → Task 8 → Task 9        (API 쪽 직렬)

Task 3 → Task 10 → Task 11 → Task 12 → Task 13
```

- Task 1–3은 저장소 공용 예산과 그 크기 유도이므로 먼저 직렬 수행한다. Task 3이 `execution_budget()`·`control_budget()` 이름을 확정한 뒤에 Task 4·5가 그 이름 위에서 정리한다.
- Task 4·5는 Task 3 뒤 서로 독립이다. 같은 파일(`capacity.py`, `config.py`)을 만지므로 한쪽을 끝내고 stage한 뒤 다른 쪽을 시작한다.
- Task 6–9는 API 쪽 직렬 사슬이다. Task 4·5와 겹쳐 실행해도 되지만, Task 13 전에는 반드시 끝나야 한다. Task 13이 재는 `/end` 경로가 Task 8의 관측자 상한 제거와 Task 9의 판정 시점에 의존한다.
- Task 10은 Task 3·4·5 뒤에만 시작한다. 하네스가 지우는 키를 API가 먼저 지워야 allowlist와 manifest가 맞는다.
- Task 11은 Task 10 뒤다. Task 10이 `RQC_INLINE_GENERATION_MAX_WAITERS`·`RQC_PROVIDER_MAX_WAITERS` 방출을 지운 상태에서 Chat이 그 키의 기본값 `None`을 쓰므로, 순서를 뒤집으면 하네스가 죽은 키를 한 번 더 보낸다.
- Task 12는 Task 11 뒤다. `test_normal1000_profile.py`가 보는 `api_capacity_environment()` 출력이 Task 10·11에서 바뀐다.
- Task 13은 마지막이다. 앞선 모든 태스크가 끝난 트리에서만 `/end` 수용 gate를 재고, API 작업 트리는 그 시점에 동결한다.
- 각 태스크는 자기 파일만 stage한다. `git add -A` 금지. Task 13은 동결된 API 작업 트리와, 이름이 `rqc_test_`로 시작하는 일회용 loopback DB가 필요하다. push와 배포는 이 계획에 포함하지 않는다.

## 출시 판정

이 계획의 목표는 한 컨테이너가 1,000명 혼합 부하를 견디게 만드는 것이다. 아래 표는 각 영역의 현재 상태와 Task 13 gate 통과 후 상태를 구분한다. gate 6이 통과하지 않은 상태에서 1,000명 지원을 선언하지 않는다.

| 영역 | 현재 | 이 계획 완료 후 |
|---|---|---|
| 실행 차선 크기 | `call_finalization_concurrency` 고정 4 | 프로세스 DB 상한 `pool + overflow`에서 유도 |
| 정상 초과 흡수 | 대기 상한 초과 시 거절 | 무제한 대기, 거절은 물리 고갈 때만 |
| 종료 관측자 상한 | 128칸, 394건 거절 | 상한 없음, per-execution 바이트 상한만 |
| 바인딩 대기 상한 | 32칸, 59건 거절 | 상한 없음, 요청 소유권 상한이 지킴 |
| 재시도 백오프 | 이미 지난 `available_at` | `max(available_at, next_due)` |
| 완료 소비 | 건당 ACK | 20건 묶음당 ACK 1회 |
| 완료 판정 시점 | 알림과 적용이 다른 기준 | 같은 `required_turn_no` |
| Chat 처리량 제한기 | 대기자 수·대기 시간 상한 | 동시 실행 수와 RPM·TPM만 |
| 죽은 전환 배선 | 설정·하네스·manifest에 잔존 | 코드·설정·환경·시험에서 제거 |
| `/end` p95 | 45.024초, 503 435건 | 3초 이하, 503 0건 (Task 13 gate) |
| 1,000명 목표 | 선언 불가 | Task 13 gate 6 통과 시 재선언 |

판단은 명확하다. 지금 1,000명을 못 견디는 원인은 채팅 로직 자체가 아니라, 프로세스가 자기 물리 자원보다 작은 상한을 스스로에게 씌우고 그 상한 초과를 거절로 처리한 데 있다. 실행 차선은 `call_finalization_concurrency` 4개로 고정됐지만 그 차선이 지키는 DB 연결은 8개였고, 관측자 슬롯 128개는 같은 시점에 394건을 거절했으며, 바인딩 대기 슬롯 32개는 59건을 거절했다. 세 상한 모두 자기 작업을 자기 상한으로 막았다. 이 계획은 그 상한을 물리 자원에서 유도하고, 초과를 대기로 흡수하고, 상한이 사라진 뒤 남은 죽은 배선을 지운다. 프로세스나 레플리카를 늘리지 않고 한 컨테이너가 낼 수 있는 처리량을 끌어올리는 것이 목표다.

