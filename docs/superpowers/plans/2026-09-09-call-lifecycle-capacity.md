# Call Lifecycle Capacity Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 통화 생성·종료·주기 확인의 실행 순서와 오프닝 준비의 자원 수명을 분리해, 같은 자원 총량에서 통화 전환 적체를 줄입니다.

**Architecture:** API의 기존 DB intent, `FinalizationWorker`와 HTTP observer를 유지합니다. 계측과 유한한 준비/stream 수명 분리를 먼저 적용하고, 확인된 작업 간 간섭에 한해 claim 또는 HTTP 실행 정책을 추가합니다.

**Tech Stack:** Python, FastAPI, asyncio, SQLAlchemy async, PostgreSQL, httpx, pytest입니다.

**Spec:** [통화·이력 개선 설계](../specs/2026-09-09-call-lifecycle-history-capacity-design.md)의 A 영역을 구현합니다.

상태: **현재 구현 상태를 반영해 보존하는 계획입니다.** Task 1의 lifecycle metrics와 Task 4의 preparation/stream 분리는 구현되었습니다. Task 2·3의 weighted claim/HTTP scheduler 후보는 durable finite execution과 같은 예산의 병렬 completion receiver 설계가 선택되면서 조건부 미구현 상태로 남았습니다. 아래 체크박스는 원래 pseudocode와 검증 후보를 남기는 기록이므로 소급해 완료 표시하지 않습니다. 현재 통합 기준은 [durable call lifecycle 계획](2026-09-09-durable-call-lifecycle.md)의 Task 3 및 Task 5, 그리고 [durable lifecycle 결과 문서](../../durable-lifecycle-results-20260909.md)에 둡니다.

실행 우선순위는 [개선 우선순위](../../call-history-improvement-priorities-20260909.md)를 따릅니다. **실제 첫 묶음은 Task 1 계측, Task 4 준비/stream 분리, Task 5의 harness·archive audit 준비를 이력 batch와 함께 검증하는 흐름입니다.** Task 2·3의 상세안은 조건부 후보로 남깁니다. 첫 통합 측정에서 claim 간섭이 확인되면 Task 2를, claim 정책 적용 후에도 독립적인 HTTP 간섭이 확인되면 Task 3을 선택합니다. 추가 scheduling이 필요 없으면 그 판단 근거를 기록하고 구현하지 않습니다.

현재 상태 매핑:

- Task 1: 목적별 lifecycle execution/completion/observer metrics, loss-aware telemetry capture, reducer strict decoding이 구현되었습니다.
- Task 4: binding 대기와 active stream 수명 분리 구현·회귀 검증이 반영되었습니다.
- Task 5: capacity 계측과 보충 archive 감사 준비 및 실행이 완료되었습니다. 원격 호환성 조사와 legacy 48KiB 확인은 아직 남아 있습니다. 최종 후보는 Chat `675e56d`와 API `4873632` 기준으로 Chat 일반 회귀 2858, Chat PG 459(b9), API 1047, capacity/tooling 383을 통과했습니다. FREE 12/100, backlog, faults 100, overload 100도 PASS했고, 특히 `high100-02`는 800/800 성공, 0 실패, server added p95 196.216ms, end p95 2120.986ms였습니다. 최종 4개 archive의 1501개 lifecycle command 감사도 PASS했습니다. 다만 `normal1000-03`은 예정 4500턴 중 4468턴 시작, 32회 누락, 292회 실패한 attempt로 1,000 논리 통화 자격 판정이 FAIL입니다. 실패한 attempt는 opening 145회, message 14회, end 133회였고, server added p95는 1301.429ms, end p95는 17027.803ms였습니다.
- Task 2·3: 현재 선택된 durable finite execution과 같은 budget의 병렬 receiver 경로 아래서는 필수 구현이 아니며, 조건부 후보로 보존합니다.

## Global Constraints

- 공개 계약은 통화 생성 HTTP 201, 오프닝 POST/SSE, 완료된 동일 call의 종료 HTTP 200을 유지합니다. 공개 202 응답은 도입하지 않습니다.
- 생성·종료 의도, 고정 session 요청과 멱등키, 정확한 run/job/attempt/terminal 연결, DB lease와 fencing을 유지합니다.
- API에는 새 대화 원문을 저장하지 않습니다. 원문 조회 결과는 해당 HTTP 요청이 끝나면 해제합니다.
- 실행 슬롯은 기본 2개·기존 1,000명 probe 4개, lifecycle REST 4개, REST pool 20개, lifecycle REST 대기자 32개·대기 0.25초, observer 총 128개를 유지합니다.
- 준비와 stream의 요청 소유권 합계는 기존 100개를 유지합니다. 연결 대기 준비 상한 32개는 새 검증 후보입니다.
- DB pool, generation·assessment·provider 예산, replica 수를 이 변경의 통과를 위해 늘리지 않습니다.
- 기존 실패 기록과 [출시 검증 기준](../../release-verification-20260909.md)을 유지합니다. 재시도 성공으로 정상 부하의 최초 실패를 상쇄하지 않습니다.

작업 저장소는 API `/private/tmp/api-capacity-1-5-20260908`, 통합 시험 저장소는 Chat `/private/tmp/rqc-capacity-1-5-20260908`입니다. 아래 제품 파일 경로와 기본 명령은 API 저장소 기준입니다. 기존 사용자 변경을 덮어쓰지 않고, 각 작업을 검토 가능한 별도 로컬 커밋으로 마칩니다. 원격 push·배포는 이 계획 실행과 분리합니다.

## Task 1: 목적별 지표와 회귀 fixture를 추가합니다

**Files:** `app/services/conversation/finalization_worker.py`, `app/services/common/capacity.py`, `app/services/chat_stream/capacity.py`, `app/services/chat_stream/retrieval.py`, 기존 `tests/services/test_call_observer_capacity.py`, `tests/test_shared_capacity.py`, 신규 `tests/services/test_lifecycle_scheduler.py`를 변경합니다.

**Interfaces:** 새 `app/services/conversation/lifecycle_types.py`에 `LifecyclePurpose = Literal["session", "end", "check"]`를 정의합니다. claim 종류, REST 목적, observer 요청 목적은 별도 값으로 기록합니다. `wait_for_pair`는 무엇을 관찰하느냐와 관계없이 호출자의 목적을 전달받습니다.

- [ ] 기존 테스트 fixture에 원격 호출을 멈추는 `asyncio.Event`와 실제 진행을 기록하는 bounded 목록을 추가하고, 생성·종료·확인 요청을 독립적으로 포화시키는 회귀를 작성합니다.

```python
started, release = asyncio.Event(), asyncio.Event()

async def blocked_remote():
    started.set()
    await release.wait()

# 새 회귀의 관측 대상입니다. 실제 counters는 아래 계측에서 채웁니다.
expected_fields = {
    "purpose", "active", "waiting", "wait_ms", "outcome", "reason"
}
```

- [ ] 종류별 due age, claim 대기·실행시간, REST 점유·거절, observer 점유·거절, binding 대기, preparation/stream 수를 기록합니다. history의 reconciliation 시간과 hydration 시간·요청 수도 분리합니다. 지표 label에 call ID·회원 ID·본문을 넣지 않고, 필요한 request correlation은 기존 제한된 구조화 이벤트에 둡니다.
- [ ] `tests/services/test_call_observer_capacity.py`와 `tests/test_shared_capacity.py`에서 정상·timeout·취소·오류 후 gauge가 0으로 돌아오는지 검증합니다. 계측이 없을 때 새 assertion이 실패하는 것을 먼저 확인합니다.
- [ ] `.venv/bin/python -m pytest tests/services/test_call_observer_capacity.py tests/test_shared_capacity.py -q`를 실행해 통과시킵니다. 계측만으로 admission이나 retry 동작이 달라지지 않는지 diff를 검토하고 커밋합니다.

완료 산출물은 목적별 원인 분리가 가능한 지표와 반복 가능한 경합 fixture입니다. 과거 오류 시각으로 observer 포화를 확정하지 않습니다.

## Task 2: claim 간섭이 확인되면 최소 실행 정책을 구현합니다

**진입 조건:** 계측, 이력 batch와 준비/stream 분리 후에도 Check 등 다른 종류의 점유로 생성·종료의 due age와 대기가 증가하는 근거가 남아야 합니다. 처리량 자체가 부족한 경우를 scheduling만으로 해결했다고 판단하지 않습니다. 아래 2:1:1 순환과 Check 상한은 검증 후보이며, 측정된 간섭을 해결하는 더 단순한 정책이 충분하면 그것을 채택합니다. 일반 용도의 scheduling 프레임워크는 만들지 않습니다.

**Files:** `app/services/conversation/call_session.py`, `finalization.py`, `finalization_worker.py`, 신규 `lifecycle_scheduler.py`, `tests/services/test_call_session.py`, `tests/services/test_call_finalization.py`, `tests/test_call_finalization_worker.py`, 신규 `tests/services/test_lifecycle_scheduler.py`, `tests/integration/test_lifecycle_scheduler_postgres.py`를 변경합니다.

**Interfaces:** 기존 `CallSessionClaim`, `FinalizationClaim`을 유지합니다. 새 `LifecycleScheduler(session_factory, *, limit: int)`는 `async run_one() -> bool`로 한 작업의 claim부터 기존 처리·정리까지 실행하고, `False`는 runnable claim이 없었음을 뜻합니다. 기존 `run_one_due`와 worker consumer는 같은 인스턴스를 사용합니다. claim 함수에는 명시적 목적을 전달하고 기존 토큰·lease·버전 검사를 유지합니다.

```python
LifecyclePurpose = Literal["session", "end", "check"]
CLAIM_ROTATION: tuple[LifecyclePurpose, ...] = (
    "end", "session", "end", "check"
)

def allowed_active(purpose: LifecyclePurpose, active: int, total: int) -> bool:
    return active < (1 if purpose == "check" else total)
```

- [ ] 세 종류의 선택 조건이 겹치지 않는 회귀를 작성합니다. 준비된 unbound intent, unbound end-before-dispatch, dispatched-unbound end, bound forced end, routine due check를 모두 seed합니다. `force_finalize` 또는 미완료 end intent를 가진 run이 Check로 선택되면 실패하도록 합니다.
- [ ] `.venv/bin/python -m pytest tests/services/test_call_session.py tests/services/test_call_finalization.py tests/services/test_lifecycle_scheduler.py -q`로 수정 전 실패를 확인합니다.
- [ ] 설계의 Session/End/Check 조건을 기존 due/만료 lease 조건에 결합합니다. End-before-dispatch는 즉시 완료하고, dispatched-unbound End는 같은 저장 요청으로 회수·bind한 뒤 종료 의도를 남깁니다. 외부 호출은 DB 트랜잭션 밖에서 실행합니다.
- [ ] scheduler의 하나의 조정 경계 안에서 가용 자리를 예약하고 순환 순서에 맞춰 bounded claim을 시도합니다. 비어 있는 종류는 건너뛰되 새로운 종류의 공정한 다음 순서를 잃지 않습니다. claim이 없거나 commit이 실패하면 예약을 정리합니다. 원격 실행 전에 조정 잠금을 풀고, 실행 중 작업의 정리가 끝난 뒤 slot을 반환합니다.
- [ ] Check가 종료 필요 상태를 발견하면 fenced DB 갱신으로 End를 예약하고 반환합니다. Session의 복구도 bind 후 End를 예약하고 반환합니다. 다른 lifecycle 실행 slot을 중첩 획득하지 않습니다.
- [ ] Check·Session·End 모두에 지속 backlog를 주고 한 class가 무한히 추월당하지 않는지 검사합니다. C=1/2/4를 parameterize하고, 다른 종류가 비면 Session/End가 남는 전체 자리를 쓸 수 있는지도 확인합니다. 실행 중 작업의 선점은 요구하지 않습니다.

```python
@pytest.mark.parametrize("limit", [1, 2, 4])
async def test_all_classes_progress_and_claims_stay_bounded(limit, scheduler_case):
    # scheduler_case는 같은 limit의 실제 scheduler와 제어 가능한 원격 fixture입니다.
    evidence = await scheduler_case.run_contended_rounds(limit=limit, rounds=12)
    assert set(evidence.completed_purposes) == {"session", "end", "check"}
    assert evidence.max_owned_claims <= limit
    assert evidence.max_check_claims <= 1
    assert evidence.duplicate_claims == 0
```

- [ ] 신규 PG fixture는 기존 `tests/integration/test_call_finalization_postgres.py::pg_factory`를 재사용합니다. 두 독립 연결의 SKIP LOCKED, 살아 있는 lease 보호, 만료 claim 회수, check promotion과 explicit end의 경합, 응답 직후 bind 전 프로세스 소실, HTTP observer 없는 재시작 복구를 검증합니다.
- [ ] task 전용 PostgreSQL의 `FINALIZATION_TEST_DATABASE_URL`을 구성한 뒤 `.venv/bin/python -m pytest tests/services/test_lifecycle_scheduler.py tests/test_call_finalization_worker.py tests/integration/test_call_session_postgres.py tests/integration/test_call_finalization_postgres.py tests/integration/test_lifecycle_scheduler_postgres.py -q`를 실행합니다. PG skip은 미검증으로 처리합니다.
- [ ] 실제 claim 쿼리의 `EXPLAIN (ANALYZE, BUFFERS)`를 익명 fixture에서 확인합니다. 신규 index가 필요하면 측정 근거와 별도 migration 변경을 제시합니다. 기본 계획은 기존 schema `065`를 유지합니다. 검토 후 이 작업을 커밋합니다.

## Task 3: HTTP의 독립적인 간섭이 남으면 배정 정책을 보완합니다

**진입 조건:** Task 2 또는 충분한 단순 claim 정책을 검증한 뒤에도, 종류별 HTTP wait·실행 점유와 거절 이벤트가 HTTP 경계의 별도 간섭을 보여야 합니다. 근거가 없으면 기존 HTTP 예산과 재진입 규칙을 유지하고 이 작업을 수행하지 않습니다. 아래 가중 queue는 후보이며 claim과 동시에 기본 구현하지 않습니다.

**Files:** `app/services/common/capacity.py`, `app/services/conversation/finalization_worker.py`, `app/services/character/chat_svc_http.py`, `tests/test_shared_capacity.py`, `tests/test_call_finalization_worker.py`를 변경합니다.

**Interfaces:** 기존 `capacity_scope(lane)`를 유지하며 optional keyword `purpose: LifecyclePurpose | None = None`을 추가합니다. `finalization` lane에서 purpose가 없는 기존 호출은 호출부를 조사해 명시적으로 분류합니다. 새 별도 4-slot lane을 추가하지 않습니다.

- [ ] 각 class가 REST를 경쟁하고 Check reconciliation이 자식 task를 만드는 회귀를 작성합니다. 전체 활성 요청 4 이하, Check 1 이하, 총 대기자 32 이하를 검증합니다. End와 Session이 지속 Check 요청 뒤에서도 진행하는 것을 확인합니다.
- [ ] `.venv/bin/python -m pytest tests/test_shared_capacity.py -q`로 기존 semaphore만으로 새 공정성 회귀가 실패함을 확인합니다.
- [ ] 하나의 queue controller가 class별 FIFO와 `End → Session → End → Check` grant를 관리하도록 구현합니다. ticket 등록 시 전체 대기 상한과 0.25초 deadline을 적용합니다. timeout/cancel은 정확한 ticket을 제거합니다.

```python
# permit의 소유권은 현재 task까지 포함합니다.
owner = (budget, lane, purpose, asyncio.current_task())
# 부모의 ContextVar가 자식 task에 복사돼도 같은 owner로 보지 않습니다.
```

- [ ] 같은 task의 재진입은 기존 permit을 사용하고 목적 변경은 거절합니다. 이미 permit을 가진 부모가 자식 요청들의 permit 획득을 기다리는 fan-out은 없애고, 각 자식의 실제 HTTP 범위에서만 차감합니다. DB lock과 HTTP permit을 잡은 채 다른 class permit을 기다리지 않습니다.
- [ ] 정상 완료, timeout, cancellation, decode 오류, upstream 503, 재진입과 자식 task 회귀를 통과시킵니다. `.venv/bin/python -m pytest tests/test_shared_capacity.py tests/test_call_finalization_worker.py tests/test_chat_stream_backlog_capacity.py -q`를 실행하고 커밋합니다.

## Task 4: run 연결 대기를 stream 단계에서 분리합니다

**Files:** `app/services/chat_stream/capacity.py`, `app/api/routes/conversation_stream.py`, `app/services/character/chat_svc.py`, `app/config.py`, `tests/test_chat_stream_capacity.py`, `tests/test_opening_stream.py`, `tests/test_conversation_stream_api.py`, `tests/test_conversation_stream_concurrency.py`, `tests/integration/test_stream_admission_clock_postgres.py`를 변경합니다.

**Interfaces:** 기존 `StreamCapacity(limit)`와 stream lease의 `aclose()` 계약을 보존합니다. `StreamCapacity`에 `async acquire_request() -> RequestLease`를 추가하고, `RequestLease`가 `async enter_binding_wait() -> None`, `async promote_to_stream() -> StreamLease`, `async aclose() -> None`을 제공합니다. 단계 전환은 같은 controller 잠금에서 수행하며, promote 성공 후 소유권은 StreamLease 하나로 이전합니다.

- [ ] 바인딩이 정지한 32개 요청과 이미 연결된 call의 요청을 함께 실행하는 회귀를 작성합니다. 다음 상태를 검사하고 현재의 조기 stream lease 획득에서 실패함을 확인합니다.

```python
assert capacity.binding_waiters == 32
assert capacity.active_streams == 0
assert capacity.request_owners == 32
# 33번째 binding waiter는 유한한 capacity 오류를 받고,
# 이미 bound된 call은 남은 총량 안에서 streaming을 시작해야 합니다.
```

- [ ] 모든 요청은 총 100개 소유권 안에서 시작하고, 실제 binding 대기만 추가 32개 제한을 적용합니다. `enter_binding_wait`는 무한 대기하지 않습니다. 이미 bound된 call과 immutable replay는 binding quota를 요구하지 않습니다.
- [ ] 오프닝과 첫 메시지의 unbound 경로에서 run 준비·관찰 후 기존 call/end/run 검증을 다시 수행하고, stream 단계로 전환한 뒤 upstream POST를 엽니다. turn admission, exact attempt, PostgreSQL admission 시각과 pair lock 순서는 보존합니다.
- [ ] end-during-binding, late bind, client disconnect, 준비 quota 거절, upstream 접수 직후 취소, 두 번 close, relay로 lease 이전 뒤 오류를 검사합니다. 미접수 unbound turn의 기존 정리만 허용하고 commit된 session/end 의도나 accepted turn을 삭제하지 않습니다.
- [ ] `.venv/bin/python -m pytest tests/test_chat_stream_capacity.py tests/test_opening_stream.py tests/test_conversation_stream_api.py tests/test_conversation_stream_concurrency.py tests/integration/test_stream_admission_clock_postgres.py -q`를 실행합니다. 장시간 DB connection 보유와 owner 음수·이중 반환이 없음을 확인하고 커밋합니다.

## Task 5: 계약·복구를 확인하고 이력 변경과 합쳐 검증합니다

**Files:** `docs/api-capacity.md`, `llmwiki/decisions/ADR-0017-conversation-progression-ownership.md`, Chat의 `scripts/capacity/api_server.py`, `scripts/capacity/telemetry.py`, `scripts/capacity/operational_evidence.py`, `tests/capacity/test_operational_evidence.py`를 변경합니다. 기존 release report는 덮어쓰지 않습니다.

- [ ] public 201·opening SSE·동일 call end 200, FREE 12/100턴 종료·반복 종료·재진입, 불확실한 session 생성 복구, bounded ABANDONED와 target attempt를 기존 suite로 검증합니다. 전체 API suite는 실제 전용 PG와 migration 환경에서 실행하며 skip 수를 별도로 보고합니다.
- [ ] `.venv/bin/python -m pytest -q`, `.venv/bin/python scripts/llmwiki validate`, `.venv/bin/python scripts/sync-agent-skills --check`를 실행합니다. lint는 변경 파일 기준과 기존 전체 위반을 구분해 보고합니다.
- [ ] 위키에 실제 구현된 책임과 순서를 반영하고, 기존 capacity 문서의 과거 검증 대기 문구는 최신 결과 문서로 연결합니다. 새로운 proof 없이 1,000명 PASS를 기록하지 않습니다.
- [ ] Chat capacity 도구에서 Task 1 지표를 loss 없이 수집하고, 보이지 않는 gauge를 0으로 처리하지 않도록 검사합니다. 새 운영 이벤트의 상한과 종료 시 count 0도 검사합니다.
- [ ] Task 2·3 구현을 선행 조건으로 만들지 않고 이력 계획 Task 5와 합쳐 단기 필수 시험 및 동일 `normal-1000-probe`를 통합 후보로 실행합니다. 1,000 logical calls·300 actors·15TPS·300초·동기화된 8턴 교체, API 1·Chat 1·worker 7×4와 기존 예산을 그대로 사용합니다. 계측에 근거해 조건부 정책을 추가했다면 같은 기준으로 다시 검증합니다.
- [ ] 결과를 구현 완료, 검증 완료, 실패·미확인 위험으로 나눕니다. 정상 오류·missed 시작 0, 서버 추가 p95 250ms를 포함한 기존 모든 threshold, 정본·재시도·drain 통과를 요구합니다. 실패가 남으면 원인과 다음 범위를 보고하고 timeout·허용 오류율·부하 패턴을 바꾸지 않습니다.

원격 적용은 별도 단계입니다. 기존 target/C2 호환 버전과 projector를 유지하고 기존 drain 제한을 지킵니다. scheduler 공정성은 모든 참여 API runner가 새 정책을 사용할 때만 검증된 것으로 취급합니다. 준비된 diff·시험 결과·중단/복구 절차를 제시한 뒤 사용자 최종 확인을 한 번 받습니다.
