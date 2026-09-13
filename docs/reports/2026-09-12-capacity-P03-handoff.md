# P03 인계: foreground/background 자원 분리

작성일 2026-09-12. 이 문서는 P03의 완료 보고이며 성능 판정이 아니다. 처리량 개선은 아직 판정하지 않는다.

## 저장소

| 저장소 | 경로 | P03 시작 SHA |
|---|---|---|
| Chat | `/Users/johnhuh619/.codex/worktrees/160d/relationship-quest-chat` | `b93d835b` (P02) |
| API | `/private/tmp/rqc-completion-progress-api-20260912` | `1c12058` (P02) |

Chat 런타임 코드는 P03에서 바뀌지 않았다.

## 만든 것

`app/services/common/db_work_budget.py`가 하나의 pool을 두 몫으로 나눈다.

```python
DbWorkRole = Literal["foreground", "background"]

async with db_work_slot(role): ...
async with db_work_session(role, session_factory) as db: ...
```

- permit은 session을 열기 **전에** 받고 rollback·close·drain이 끝난 **뒤** 돌려준다. 취소된 본문이 permit만 반납하고 checkout을 남기지 않는다.
- permit은 task가 아니라 session에 속한다. 기존 session을 넘겨받은 helper는 permit을 다시 얻지 않고, 자기 session을 여는 child task는 부모 permit을 물려받지 않는다.
- 기존 engine의 pool/overflow는 그대로다. 별도 engine을 만들지 않고 DB 총 연결 상한을 중복 계산하지 않는다. 역할 간 미사용 permit 대여는 넣지 않았다.
- 대기가 계약이다. 새 503 상한을 만들지 않았고 기존 permit 대기·취소 의미를 따른다.

### 초기 배치

```
P = db_pool_size + db_max_overflow = 15
combined:  background = DB_BACKGROUND_MAX_CONNECTIONS = 4,  foreground = 11
http:      foreground = 15, background = 0
control:   background = 15, foreground = 0
```

`B=4`는 측정으로 증명된 최적값이 아니라 기존 4개 완료 소비자가 DB 단계에서 함께 진행할 수 있게 하는 최초 배치 정책이다. `docs/api-capacity.md`에 고정했고 P05 결과를 보고 몰래 늘리지 않는다. 혼합 프로세스는 `1 <= B < P`를 설정 단계에서 검증한다.

### 역할을 정하는 방법 — 계획과 다른 점

계획은 각 caller가 역할을 명시하는 그림이었다. 실제 코드에는 `_session(...)` caller만 60곳이 넘고, 같은 helper(`retrieval`, `persist_terminal_attempt`)를 요청 경로와 복구 loop가 함께 쓴다. 호출부마다 역할을 손으로 붙이면 **한 helper가 어느 쪽인지 호출자마다 달라지는 문제**를 풀 수 없고, 빠뜨린 경로가 조용히 무제한 통과한다.

그래서 역할은 **실행 문맥**이 정한다. 기본값은 foreground이고, 고정 loop만 진입점에서 한 번 `adopt_role("background")`를 선언한다: `FinalizationWorker._run`, `consume_completions`, `consume_completion_acks`, `consume_events`, `consume_event_acks`, `consume_recovery`. 그 결과 `/end` 요청의 DB 조회는 foreground, 같은 코드를 부르는 정산 worker는 background가 된다. 계획이 요구한 분류가 그대로 나온다.

**이것은 ContextVar로 permit을 생략하는 구현이 아니다.** 모든 session이 예외 없이 permit을 받는다. ContextVar는 어느 쪽 몫에서 받을지만 고른다. 명시적 `role=` 인자도 남겨두었다.

### checkout 진입점 목록

| 진입점 | 역할 |
|---|---|
| `app/db/session.py: get_db` | foreground (명시) |
| `finalization_worker._session(factory)` | 실행 문맥 (고정 loop에서 background) |
| `conversation_stream`의 12개 session(`resolve_context`·`admit_turn`·`admit_opening`·`bind_run_lookup`·`bind_run_commit`·`bound_admission`·`prepare_dispatch`·`record_accepted`·binding wait 조회·unbound 삭제·retry 취소·events 조회) | foreground |
| `internal_chat_stream`, `conversation_voice` | foreground |
| `character/chat_svc`의 7개 session | 실행 문맥 |
| `observability/events` | 실행 문맥 (기록 워커이므로 실질 background) |

`tests/test_db_work_budget.py::test_every_application_checkout_goes_through_a_role`가 `app/` 전체를 훑어 `AsyncSessionLocal()` 직접 호출이 허용된 두 모듈 밖에 남아 있지 않음을 강제한다. 미분류 경로가 다시 생기면 이 시험이 깨진다.

### 기존 예산과의 관계

`execution_budget`은 원격 HTTP까지 감싸던 DB 크기 기반 예산이었다. 이제 DB 단계는 새 budget이, 원격 HTTP는 기존 REST lane이, worker 수명은 고정 task 수가 관리한다. `capacity_scope` 같은 관측용 ContextVar는 permit이 아니므로 그대로 두었다. 원래 session factory identity도 wake lookup에 그대로 쓰며 취소 shielding과 drain을 지우지 않았다.

고정 loop 수를 DB 연결 수의 강제 최소값으로 보던 설정 검증(`2 * CALL_FINALIZATION_CONCURRENCY + 4 <= P`)은 삭제하고, 혼합 프로세스가 양쪽에 몫을 남기는지 검증으로 대체했다. loop는 DB 단계에서만 연결을 잡기 때문이다.

## 검증과 실제 결과

```bash
cd /private/tmp/rqc-completion-progress-api-20260912
FINALIZATION_TEST_DATABASE_URL=<일회용 loopback DSN> .venv/bin/python -m pytest \
    tests/test_db_work_budget.py tests/test_db_capacity.py tests/test_control_role_budget.py \
    tests/test_shared_capacity.py tests/integration/test_db_capacity_postgres.py -q   # 93 passed
.venv/bin/python scripts/llmwiki validate                                              # passed
.venv/bin/python scripts/sync-agent-skills --check                                     # synchronized
```

전체 시험은 `1,690 passed, 38 skipped, 0 failed`이다.

신규 회귀 시험은 수정 전 실패한다(`db_work_budget` 모듈이 없어 import 단계에서 실패). 포화는 시간 지연이 아니라 `asyncio.Barrier`/`Event`와 실제 연결 점유로 만든다.

### 실제 PostgreSQL 시험 (skip 아님)

| 시험 | 결과 |
|---|---|
| background 몫을 전부 점유한 상태 | foreground가 5초 안에 연결을 얻는다 |
| foreground 몫을 전부 점유한 상태 | background 한 건이 진행한다 |
| HTTP 응답을 event로 기다리는 background 작업 | DB permit 0, pool checked-out 0 |
| SQL 수행 중 취소 | drain 뒤 permit 0, checked-out 0 |

단위 시험은 permit 대기 취소, commit 오류, 중첩/동시 child task의 계산(max observed F/B와 합계 P), 단일 역할 프로세스에서 반대 역할 작업이 거절되지 않는 것을 확인한다.

## 구현 중 고친 것

`asyncio.Semaphore`는 event loop에 묶인다. 프로세스 수명 동안 하나의 budget 객체를 쓰면 loop가 바뀔 때 죽은 loop의 waiter가 남는다. 운영에서는 loop가 하나지만 시험은 시험마다 새 loop를 쓰고, 실제로 전체 시험에서 worker가 정리되지 않고 남는 실패 7건이 났다. budget이 실행 중인 loop를 확인하고 loop가 바뀌면 semaphore와 counter를 새로 만들도록 고쳤다.

## 후속 작업에 넘기는 것

- **P05:** `capacity_snapshot`의 `db_work` 필드가 역할별 limit·active·waiting·max_observed를 보고한다. 측정에서 두 몫의 max_observed 합이 P를 넘지 않는지, 어느 쪽이 대기했는지 확인해야 한다. `DB_BACKGROUND_MAX_CONNECTIONS=4`를 manifest에 기록한다.
- 역할 배분을 바꿔 목표를 통과시키지 않는다. 바꿔야 한다면 근거와 함께 별도로 기록한다.

## 남은 위험

- 중첩 session은 역할별 permit을 각각 소비한다. 한 역할의 몫보다 깊은 중첩이 생기면 교착이 가능하다. 현재 코드에는 그런 경로가 없지만(대부분 순차적으로 열고 닫는다) 새 코드가 session을 잡은 채 같은 역할의 다른 session을 열면 위험이 생긴다.
- 역할이 실행 문맥을 따르므로, 배경 작업을 요청 문맥에서 직접 await하면 foreground 몫을 쓴다. 의도된 동작이지만(그 대기는 요청의 일부다) 배경 처리량으로 오해하면 안 된다.
- `B=4`·`F=11`은 정책값이다. 포화 시 어느 쪽이 먼저 막히는지는 P05 측정 전까지 알 수 없다.
- 단일 역할 프로세스에서 반대 역할 작업은 남은 역할의 semaphore로 넘어간다. 이 fallback은 거절을 막지만 두 역할의 격리를 제공하지 않는다. http/control 전용 프로세스에는 격리할 상대가 없으므로 의도한 동작이다.

## 되돌리기

설정(`DB_BACKGROUND_MAX_CONNECTIONS`), 호출부, budget 모듈을 함께 되돌린다. pool 총량과 기존 오류 계약은 그대로 유지된다. 다른 서비스까지 session framework로 바꾸지 않았다.

