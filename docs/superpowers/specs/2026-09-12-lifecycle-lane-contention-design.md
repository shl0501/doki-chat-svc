# 라이프사이클 실행 차선의 자기 경합 제거 설계

작성일: 2026-09-12. 상태: 코드와 저장된 부하 증거를 대조한 설계안이다. 이 문서의 변경은 아직 구현하거나 부하로 검증하지 않았다.

기준 소스는 Chat `codex/retire-session-head-shadow`(`a1a91b6c`)와 API `origin/main`(`60d1e0a`)이다. 증거 실행은 API `ca88c211`, Chat `30ccddab`으로 기록된 `normal-1000-probe`이고, 원시 기록은 `/private/tmp/rqc-concurrency-a6-normal1000-20260910/`에 보존되어 있다. 같은 결론을 뒷받침하는 이전 분석은 [종료·오프닝 503 생성 경로](../reports/normal1000-final-2-2026-09-10/rejection-paths.md)와 [완료 경합 보완 계획](../plans/2026-09-10-completion-contention-remediation.md)이다.

## 1. 결론

채팅 로직 자체가 병목이 아니다. 대화 생성과 평가는 관측 구간에서 정상 범위에 있었고, DB 획득 지연도 병목이 아니었다. 한 프로세스가 1,000명 부하를 견디지 못한 직접 원인은 **라이프사이클 실행을 감싼 자체 제한기가 자기 작업을 거절하면서 만든 순환**이다.

구체적으로 세 가지가 겹쳤다. 실행 예산은 슬롯 4개와 대기 4개로 포화된 상태에서 추가 호출을 즉시 거절했고, 종료 관측자는 128개 상한에서 즉시 503을 반환했으며, 생성 대기 재시도는 스스로의 백오프를 지워 같은 run을 계속 다시 집어 들었다. 이 순환이 실행 슬롯·DB 세션·chat-svc 왕복을 소비했기 때문에 정작 진전시켜야 할 정산이 45초 상한까지 밀렸다.

제한기가 보호하려던 물리 자원은 같은 시점에 여유가 있었다. 그래서 처방은 제한을 조금 느슨하게 푸는 것이 아니라, **거절을 대기로 바꾸고 각 차선의 크기를 그것이 지키는 물리 자원에서 유도하는 것**이다.

## 2. 관측된 사실

| 항목 | 관측값 | 해석 |
|---|---|---|
| 프로필 | `normal-1000-probe`, 논리 통화 1,000개, 활성 actor 300명, 15 action/s, 300초, worker 7 + 서버 1 | 실제 동시 SSE 1,000이 아니라 계획된 혼합 부하다. |
| 종료 관측자 보유 시간 | 완료 2,553건, p50 1,039 ms, p90 15,884 ms, p95 40,922 ms, p99 44,999 ms, 최대 45,097 ms | 종료 대기의 95%가 45초 상한 근처까지 눌러앉았다. |
| 종료 관측자 거절 | `observer_capacity_full` 394건, 관측 active 최대 128 | 상한 도달 시점의 즉시 503이 394건 발생했다. |
| 공용 실행 예산 | `capacity_queue_full` 373건, `capacity_wait_expired` 234건, 이벤트에 active=4·waiting=4 기록 | 예산이 포화 상태에서 새 작업을 거절했다. 같은 예산의 완료는 19,927건이고, 이는 소비자 열 개가 반복해서 잡은 누적치라 시도 수로 나눠 읽지 않는다. |
| 완료 소비 결과 | `generation_pending` 지연 2,693건, 성공 1,300건 | 완료 시도의 약 67%가 진전 없이 되돌아갔다. |
| 실행 시도 결과 | 성공 1,300건, 지연 1,300건, 합계 2,600건 | 시도 하나가 성공하거나 지연으로 끝났다. 실행 슬롯은 이 시도 전체를 감싼다. |
| REST 차선 | `rest_lanes.finalization` 24,255건 완료, 거절 0건. `rest_lanes.history` 2,154건 완료, 거절 0건 | HTTP 차선 분할은 이번 실패의 원인이 아니다. |
| DB·생성 경로 | Chat `db.pool_checkout` 94,673건, `provider.admitted` 3,423건, `capacity.wait` 전부 PASS | DB 획득과 provider 호출은 정상 통과했다. |
| 초기 분석의 종료 실패 | 종료 503 351건 = 1초 미만 294건 + 약 45초 57건, 관측자 거절 294건 | 별도 실행에서도 같은 두 갈래가 확인됐다. |

## 3. 병목의 구조

```mermaid
flowchart TD
    Client[사용자 종료 요청] --> End[API end_call]
    End --> Intent[run 종료 의도 커밋]
    Intent --> Observer[관측자 대기, 상한 128]
    Observer -->|상한 초과| Fast503[즉시 503]
    Observer -->|자리 확보| Wait[45초 상한 대기]
    Intent --> Loop[고정 소비 루프 11개]
    Loop --> Budget[공용 실행 예산, 슬롯 4·대기 4]
    Budget -->|포화| Reject[대기열 초과·대기 만료 거절]
    Budget -->|자리 확보| Claim[run claim]
    Claim --> Remote[chat-svc finalize]
    Remote -->|생성 미완| Defer[GENERATION_PENDING 지연]
    Defer -->|available_at = now| Claim
    Remote -->|생성 완료| Apply[정산 적용]
    Apply --> Notify[관측자 알림]
    Notify --> Wait
```

### 3.1 관측자 상한이 정상 부하를 즉시 거절한다

`FinalizationWorker.observe()`는 관측자 수가 `call_finalization_max_observers`(기본 128)에 닿으면 `CapacityExceeded`를 던지고, `wait_for_call_end()`가 이를 잡아 현재 상태를 그대로 돌려준다. 호출부인 `end_call()`은 완료되지 않은 상태를 받으면 `CHAT_SETTLEMENT_UNAVAILABLE` 503을 만든다.

관측자는 DB 연결이나 스레드를 붙잡지 않는다. 진행 중인 run의 지문을 폴링하는 동안 이벤트를 기다릴 뿐이다. 그런데도 상한이 있어서, 실제 자원이 남아 있는데도 394건을 즉시 거절했다. 이것이 사용자가 지적한 격벽의 전형적인 형태다.

### 3.2 실행 예산이 긴 작업에 점유된 채 거절한다

`finalization_worker._execution_budget()`은 프로세스 전체가 공유하는 `BoundedBudget`을 `call_finalization_concurrency`(프로필 4) 크기로 만들고, `max_waiters`도 같은 4, `wait_seconds`는 `chat_rest_wait_seconds`(0.25초)로 둔다. 이 예산을 다음 열 개 고정 소비자가 나눠 쓴다.

| 소비자 | 위치 | 예산 사용 |
|---|---|---|
| `run_one_due` 루프 4개 | `finalization_worker._consume()` | 시도 전체를 감싼다. |
| `consume_completions` 4개 | `finalization_lifecycle.consume_completions()` | 묶음 하나를 감싼다. |
| `consume_recovery` | `event_driven_recovery.consume_recovery()` | `permit()`을 두 번 순차로 잡는다. |
| `consume_events` | `run_event_consumer.consume_events()` | `receipt_permit()`을 잡는다. |

`attempt_timeout_seconds()`는 `chat_svc_turn_timeout_seconds`(45초)를 여러 번 더해 약 146초를 만든다. 슬롯 4개는 동시 시도 4개가 아니라 **최대 146초까지 유지될 수 있는 시도 4개**다. 대기 열은 4개뿐이고 대기 시간은 0.25초라서, 소비자가 조금만 겹쳐도 나머지는 즉시 거절된다.

예산을 쓰는 고정 소비 태스크는 열 개다. `_consume` 네 개, `consume_completions` 네 개, `consume_recovery` 하나, `consume_events` 하나이며 관측자 폴링 루프는 예산을 쓰지 않는다. 슬롯 4개와 대기 4자리를 합쳐 동시에 여덟 건까지 받고, 아홉 번째 동시 요청부터 즉시 거절된다. 실행 시도 2,600건을 처리하는 동안 예산 획득이 19,927회, 거절이 607회(대기열 초과 373, 대기 만료 234)였다는 관측값이 이 구조와 맞물린다.

### 3.3 재시도 백오프가 스스로 취소된다

`finalization.record_retry()`는 다음 두 줄로 `available_at`을 정한다.

```python
row.available_at = now + timedelta(seconds=delay)
if normal_wait and next_due is not None and row.request_version == claim.claimed_version:
    row.available_at = max(now, _utc(next_due))
```

`GENERATION_PENDING`은 `normal_wait`이므로 `delay`가 1초로 계산되지만, `next_due`가 과거이면 `max(now, next_due)`가 `now`가 되어 1초 백오프가 사라진다. `claim_due()`는 `order_by(Run.available_at, Run.run_id)`로 전역 순서를 쓰므로, 이 run이 곧바로 1순위로 다시 뽑힌다. 관측된 2,693건의 `GENERATION_PENDING` 지연이 이 경로이고, 이 순환이 실행 슬롯과 DB 세션과 chat-svc 왕복을 소비한다.

### 3.4 완료 소비가 한 건씩 처리되고 실행 슬롯이 오래 열린다

`consume_completions()`는 `transport.claim_completions(limit=1)`로 매 회 한 건만 가져온다. 전송 계층의 기본값은 20이다(`chat_svc_lifecycle.claim_completions(limit=20)`). 묶음마다 예산 획득, 미결 ACK 조회, 원격 claim, 적용, ACK 전송을 다시 지불하므로, 소비자 하나의 처리량이 왕복 한 번당 한 건으로 묶인다.

또 하나 겹치는 비용이 있다. `run_one_due()`는 실행 슬롯을 잡은 채 그 안에서 chat-svc 왕복까지 수행한다. 슬롯 하나가 `attempt_timeout_seconds()`(약 146초)까지 열려 있을 수 있는 시도 전체를 감싸므로, 열 개 소비자가 나눠 쓸 수 있는 자리는 실제 동시 작업 수가 아니라 길게 열린 시도 네 개다. 그래서 유휴 폴링이 오래 열린 시도 뒤에 밀리고, 그 대기열이 `capacity_queue_full` 373건과 `capacity_wait_expired` 234건으로 나타났다.

HTTP 차선은 이 중첩과 무관하다. 원격 호출은 `chat_svc_lifecycle._request()`가 `capacity_scope("finalization")` 표시자와 `get_budgets().permit()`을 직접 감싸며 슬롯을 한 번만 잡는다. `rest_lanes.finalization`이 24,255건을 처리하면서 거절을 한 건도 내지 않은 이유가 여기 있다.

### 3.5 알림 조건과 적용 조건이 어긋난다

`apply_completion()`은 `_unfinished_reference_due(db, row.run_id, required_turn_no=result.cutoffTurn)`로 미완료 참조를 판정한다. 반면 `wake_ready_completion()`은 같은 함수를 `required_turn_no` 없이 부른다. 두 판정이 서로 다른 답을 낼 수 있으므로, 깨운 뒤에도 적용이 다시 지연되는 왕복이 생긴다.

## 4. 배제한 원인

같은 실행의 증거로 다음을 원인에서 제외한다.

- DB 획득 지연은 원인이 아니다. `db_acquisition_ms` 149,626건이 모두 PASS였고, Chat의 pool checkout 94,673건도 정상 통과했다.
- 이벤트 루프 정체는 원인이 아니다. `capacity.loop_lag`는 864건만 기록됐다.
- 생성·평가 로직은 원인이 아니다. 메시지 경로의 생성·평가 실패는 소수였고 지연도 상한 안에 있었다.
- `/finalize`의 provider 호출은 원인이 아니다. 정산 경로는 provider를 부르지 않는다.
- 전역 쓰기 직렬화는 원인이 아니다. PostgreSQL에서 `begin_write()`는 사실상 무동작이고, `lock_pair()`는 통화 쌍 단위다.
- HTTP 차선 분할은 이번 실패의 원인이 아니다. `rest_lanes.finalization`과 `rest_lanes.history`는 거절을 내지 않았다. 다만 실행 슬롯 하나가 chat-svc 왕복을 포함한 시도 전체를 감싸는 결합은 3.4에서 지적한 대로 남아 있다.

## 5. 설계

### 5.1 원칙

1. 경계는 그것이 지키는 물리 자원의 크기에서 유도한다. 값을 손으로 고르지 않는다.
2. 정상 범위의 초과는 거절이 아니라 대기로 흡수한다. 거절은 물리 자원이 실제로 고갈됐을 때만 남긴다.
3. 같은 물리 자원을 두 번 세지 않는다. 중첩 permit을 두지 않는다.
4. 유한성은 대기열이 아니라 요청 수명에 둔다. 종료 요청은 기존 45초 상한을 그대로 유지한다.
5. 전환 도구로 끝난 플래그와 중복 경로는 같은 작업에서 지운다.

### 5.2 실행 차선의 크기를 물리 자원에서 유도한다

프로세스 공용 실행 예산은 하나로 두고, 그 크기를 이 예산이 지키는 물리 자원에서 계산한다. 지키는 자원은 API 프로세스의 DB 연결이다. 연결 상한은 `api_pool + api_overflow = 5 + 10 = 15`로 고정되어 있고, 이 불변식은 `scripts/capacity/profiles.py:101`이 이미 검사한다. 그래서 실행 차선을 4에서 15로 올린다.

| 차선 | 지키는 자원 | 현재 | 바꿀 값 |
|---|---|---|---|
| `lifecycle_execution` | API 프로세스의 DB 연결 | 4 | 15 |
| `rest_lanes.finalization` | chat-svc로 나가는 HTTP 연결 | 4 | 바꾸지 않는다 |

HTTP 차선은 바꾸지 않는다. `rest_lanes.finalization`은 이번 실행에서 24,255건을 완료하고 한 건도 거절하지 않았으므로 병목이 아니었다. 이 차선을 함께 키우면 chat-svc 쪽 DB 예산을 넘길 위험만 커진다.

다만 실행 차선을 15로 올리면 거절이 HTTP 차선으로 옮겨 갈 수 있다. 관측된 거절 0건은 실행 차선이 4였기 때문에 성립한 값이다. 실행 차선이 15가 되면 최대 열다섯 시도가 동시에 chat-svc 왕복을 시도하고, HTTP 차선은 그중 네 개만 통과시킨 뒤 나머지를 0.25초 만에 만료시킨다. 그래서 실행 차선과 함께 HTTP 차선의 `max_waiters`와 `wait_seconds`도 없앤다. HTTP 차선이 지키는 물리 자원은 연결 상한이고, 차선 합계(8 + 8 + 4)가 이미 그 상한 20과 같으므로 대기를 거절로 끊을 이유가 없다.

`max_waiters`와 `wait_seconds`는 없애 대기 무제한 모드로 만든다. 상한은 슬롯 수가 아니라 호출자의 수명이 지킨다. 종료 요청은 45초, 정산 시도는 `attempt_timeout_seconds()`, 고정 소비 루프는 취소 시점으로 묶인다.

차선 크기는 고정 소비자 수 이상이어야 한다. 소비자 수는 `2 × call_finalization_concurrency + 2`이고 현재 프로필에서 `2 × 4 + 2 = 10`이다. 15가 10보다 크므로 정상 가동에서는 대기가 생기지 않는다. 이 조건이 설정에서 깨지지 않도록 `2 × call_finalization_concurrency + 2`가 DB 연결 상한을 넘지 않는지도 검증에 넣는다.

### 5.3 거절 없는 대기 모드를 `BoundedBudget`에 추가한다

`max_waiters=None`이면 대기 수를 세지 않고, `wait_seconds=None`이면 `asyncio.timeout`을 걸지 않는다. 생성자 검증은 지금 `max_waiters`가 정수이고 `wait_seconds`가 유한한 양수일 것을 요구하므로, `None`을 허용하도록 함께 고친다. 기존 호출부는 값을 그대로 넘기므로 동작이 변하지 않는다. 대기 중인 호출자 수는 계속 세어 관측값으로 남기고, 취소·오류 경로에서 슬롯을 반환하는 규칙도 그대로 유지한다.

이 모드는 실행 예산과 `CapacityBudgets`의 REST 차선 모두에 적용한다. 한쪽만 바꾸면 5.2에서 지적한 대로 거절이 다른 차선으로 옮겨 간다.

### 5.4 관측자 상한을 제거한다

`observe()`에서 `call_finalization_max_observers` 검사와 `observer_capacity_full` 거절을 지운다. 관측자는 `observations` 사전에 run별로 하나만 만들고 참조 수를 세므로, 같은 run을 여러 요청이 기다려도 상태는 하나다. 대기 자체는 요청의 45초 상한이 끝낸다.

폴링 읽기도 함께 나눈다. `_observe_changes()`는 지금 관측 중인 모든 run ID를 한 `IN` 목록에 담아 한 문장으로 조회한다. 관측자가 128개를 넘으면 문장 하나가 지나치게 커지므로 200개 단위로 나눠 조회한다.

`call_finalization_max_observers` 설정과 이를 쓰는 기동·예산 계산도 함께 정리한다.

### 5.5 재시도 백오프를 복구한다

`record_retry()`의 두 번째 줄을 다음으로 바꾼다.

```python
if normal_wait and next_due is not None and row.request_version == claim.claimed_version:
    row.available_at = max(row.available_at, _utc(next_due))
```

`next_due`가 과거여도 최소 1초 백오프가 남는다. 정산 시각이 미래면 그 시각까지 밀린다는 기존 의미는 유지된다.

### 5.6 완료 소비를 묶음으로 처리한다

`consume_completions()`가 `claim_completions(limit=20)`으로 한 번에 가져오고, 묶음당 미결 ACK 조회와 ACK 전송을 한 번만 수행한다. `apply_completion`은 이벤트별로 유지한다. 예산은 기존대로 묶음 전체를 감싼다.

### 5.7 알림 판정을 적용 판정과 맞춘다

`wake_ready_completion()`이 `required_turn_no`를 받아 `_unfinished_reference_due()`에 넘기고, 영수증 경로는 `result.cutoffTurn`을 전달한다.

### 5.8 Chat 수명주기 실행기를 설정 검증 안으로 넣는다

Chat `adapters/http/app.py`의 `_new_lifecycle_runner()`는 `lifecycle_max_concurrency`(기본 2)를 `max_waiters=8`, `wait_timeout=0.25`초로 감싼다. 이 값은 부하 하네스가 한 번도 넘기지 않아 기본값 2로 돌았고, `getattr` 대체값이 씌워져 있어 이름이 바뀌어도 조용히 2로 떨어진다. `getattr` 대체값을 지워 실제 설정을 읽게 하고, 프로필이 이 값을 명시하도록 한다.

그리고 `lifecycle_max_concurrency + inline_db_max_concurrency <= db_pool_size + db_max_overflow` 관계를 설정 검증에 넣는다. 지금은 `inline_db_max_concurrency`만 검사한다(`config.py:344-347`). DB 연결이 실제 상한이므로 두 실행기가 합쳐 그 상한을 넘지 못하게 한다. 이번 실행에서 Chat 쪽 거절은 관측되지 않았으므로, 이 변경은 측정된 병목의 수정이 아니라 회귀 방지다.

### 5.9 중복 경로와 죽은 설정을 지운다

다음을 같은 작업에서 제거한다.

- `ReceiptReservedBudget` 클래스와 `chat_receipt_reserved_slot_enabled` 설정, 그리고 `finalization_worker._execution_budget()`의 선택 분기. 이 클래스만 대상으로 하는 `tests/test_receipt_reserved_slot.py`도 함께 지운다.
- `app/config.py:449`의 `CHAT_RECEIPT_RESERVED_SLOT_ENABLED requires at least 2 control slots` 검증. 플래그가 사라지면 검사할 대상도 없다.
- `app/config.py:451`의 `CALL_FINALIZATION_CONCURRENCY must fit finalization HTTP reserve` 검증. 실행 차선과 HTTP 차선이 서로 다른 자원을 가리키게 되므로 이 부등식은 성립하지 않는다.
- `BoundedBudget.receipt_permit()`의 분기. 단일 예산에서는 `permit()`과 같다.

`run_one_due()` 안의 `capacity_scope("finalization")` 호출은 지우지 않는다. 이 호출은 슬롯을 잡는 permit이 아니라 `current_capacity_purpose()`로 읽히는 ContextVar 표시자이고, HTTP 차선은 `chat_svc_lifecycle._request()`가 `get_budgets().permit()`으로 한 번만 잡는다. 표시자를 지우면 원격 호출의 목적이 항상 `"end"`로 떨어져 원격 거절 텔레메트리에서 session과 check 구분이 사라진다.

`receipt_permit()`을 지우면 호출부도 함께 고친다. `run_event_consumer.consume_events()`가 `receipt_permit()`을 부르므로 `permit()`으로 바꾸고, 이 클래스를 매개변수로 도는 `tests/test_internal_capacity.py`와 `tests/test_control_role_budget.py`도 단일 예산 기준으로 고친다.

`call_finalization_concurrency`는 고정 소비자 루프의 개수로만 남기고, 실행 차선 크기는 5.2의 유도값을 쓴다. `call_finalization_max_observers` 설정과 이를 기동·계산에 쓰는 자리도 5.4와 함께 지운다(`scripts/capacity/api_server.py:151`). 프로필과 시험의 기대값도 함께 고친다(`scripts/capacity/runtime.py:233`, `tests/capacity/test_normal1000_profile.py`, `tests/capacity/test_api_environment.py`, `tests/capacity/test_fleet_load.py`).

영수증 예약에 딸린 부하 하네스 배선도 함께 정리한다. `scripts/capacity/runtime.py:215`가 넘기는 `CHAT_RECEIPT_RESERVED_SLOT_ENABLED`와 `runtime.py:238-241`의 `CALL_FINALIZATION_RESERVED_*` 네 키, 그리고 `scripts/capacity/api_server.py`의 허용 목록에 있는 같은 이름들을 지운다. 이 키들을 읽는 앱 설정이 없으므로 지워도 동작은 변하지 않는다.

## 6. 예산 산정식

차선 크기는 세 측정값으로 정한다. 도착률 `a`(초당 작업 수), 작업당 단계 수 `s`, 단계 하나의 보유 시간 `h`(초), 목표 이용률 `u`다.

```
slots = ceil(a * s * h / u)
```

측정값을 넣으면 산정 슬롯은 1~2에 머문다.

| 차선 | 도착률 | 단계 수 | 단계 보유 시간 | 목표 이용률 | 산정 슬롯 |
|---|---|---|---|---|---|
| `lifecycle_execution` | 약 4.3/s | 2 | 50 ms(DB) | 0.7 | 1 |
| `rest_lanes.finalization` | 약 4.3/s | 1 | 21 ms(HTTP) | 0.7 | 1 |

아래 행은 비교용이다. 5.2에서 HTTP 차선은 바꾸지 않으므로 산정식의 대상은 실행 차선 하나다.

산정 슬롯이 1~2라는 사실은 현재 상한 4가 산정보다 이미 크다는 뜻이고, 곧 **상한의 크기 자체가 이번 실패를 만든 것은 아니라는** 뜻이다. 실패를 만든 것은 거절과 대기 만료라는 방식이었다. 그래서 처방의 중심은 상한을 산정값에 맞춰 좁히거나 넓히는 것이 아니라, 거절을 대기로 바꾸고 상한을 물리 자원까지 열어 두는 것이다.

이 식의 `h`는 보호 대상 단계 하나의 보유 시간이다. 실행 슬롯은 실제로 `run_one_due()`의 시도 전체를 감싸므로 산정값은 필요한 슬롯 수의 하한으로 읽는다. 실효 상한은 산정값이 아니라 물리 자원 크기(15)다. 산정값이 목표 이용률 가정에 의존하기 때문에도 물리 상한이 필요하다. 가정이 틀려도 연결 풀을 넘겨 잡지는 않는다.

## 7. 검증

단계별 시험은 계획 문서에 실행 단위로 적는다. 여기에는 완료 기준만 적는다.

1. 거절 없는 대기 모드에서 대기열이 차도 `capacity_queue_full`이 발생하지 않고, 취소·오류 시 슬롯이 반환된다.
2. 관측자 상한이 사라진 뒤 128을 넘는 동시 종료 대기가 503 없이 유지된다.
3. `next_due`가 과거여도 `available_at`이 최소 백오프만큼 미래로 밀린다.
4. 완료 묶음이 `limit=20`으로 처리되고 묶음당 ACK가 한 번만 나간다.
5. `wake_ready_completion`과 `apply_completion`이 같은 `required_turn_no`로 판정한다.
6. 같은 `normal-1000-probe`를 다시 실행해 다음을 확인한다. 종료 p95 3초 이하, 종료 503 0건, `observer_capacity_full` 0건, `capacity_queue_full` 0건, `capacity_wait_expired` 0건, REST 차선 거절 0건, `generation_pending` 지연이 시도 대비 감소, `http_admission_wait`와 `http_pool_wait` 전부 PASS, `functional_passed` true.
7. 예산 산정식이 실행 차선의 필요 슬롯 하한을 실제로 만들어 내고, 실효 상한이 물리 자원 크기와 같아지는지 단위 시험으로 고정한다.

6번이 통과하기 전에는 1,000명 목표를 다시 선언하지 않는다.

## 8. 위험과 완화

- 거절을 없애면 대기가 무한히 쌓일 수 있다. 요청 수명 상한을 그대로 두어 완화한다. 종료는 45초, 정산 시도는 `attempt_timeout_seconds()`, 소비 루프는 취소다.
- 실행 차선을 DB 연결 상한 15까지 열면 API가 프로세스의 DB 연결을 전부 점유할 수 있다. 차선 크기가 곧 연결 상한이라 넘길 수는 없지만, 여유를 남기려면 값을 산정식과 여유 계수로 다시 계산해야 한다. 그 재계산은 부하 재실행 결과를 보고 정한다.
- 중복 경로 삭제가 롤백 호환을 깨뜨릴 수 있다. 삭제는 설정 기본값 변경과 분리된 커밋으로 두고, 각 삭제마다 옛 경로를 쓰는 시험이 없는지 확인한다.
- 재시도 백오프 복구가 정산 지연을 늘릴 수 있다. `next_due`가 미래일 때의 기존 의미를 바꾸지 않으므로, 늘어나는 것은 최소 1초뿐이다.
- 묶음 크기를 20으로 키우면 한 묶음의 실패 반경이 커진다. `apply_completion`은 이벤트별로 유지하고, 실패한 이벤트는 기존 재시도 경로로 되돌린다.
- 실행 차선이 15가 되면 동시에 chat-svc로 나가는 정산 요청도 늘어난다. HTTP 차선은 4를 유지하므로 나머지 시도는 HTTP 슬롯을 기다리며 실행 슬롯과 DB 세션을 쥔다. 대기가 거절이 아니므로 503은 늘지 않지만, 재실행에서 `http_admission_wait`가 커지면 실행 차선을 낮추거나 시도 도중 실행 슬롯을 놓는 후속 변경이 필요하다. 이 판단은 재실행 관측값으로 한다.

## 9. 범위 밖

- 프로세스·레플리카 증설과 오토스케일링은 인프라 결정이므로 이 설계에 넣지 않는다.
- `/end` 계약 변경(202 접수와 상태 조회)은 넣지 않는다. iOS 수정이 필요하고, 이번 목표는 같은 계약으로 지연을 낮추는 것이다.
- broker나 외부 worker 플랫폼 도입은 넣지 않는다.
- Chat의 생성 알고리즘·평가·정본 구조 재작성은 넣지 않는다.
- 운영 provider quota 확인과 실제 음성 경로 검증은 여전히 출시 자격의 미검증 조건으로 남는다.

## 10. 확인이 필요한 항목

- `attempt_timeout_seconds()`가 약 146초라는 값은 현재 설정 조합에서 계산한 값이다. 이 상한을 관측된 정산 시간에 맞춰 줄일지는 별도 판단이 필요하다.
- 활성 run이 여러 개인 기존 이상 데이터의 이관 방식은 이 설계가 다루지 않는다.
- `relay`와 `run_events`의 전역 순서 의존 여부는 아직 확인하지 않았다. 소비자가 전역 순서에 의존하지 않는다면 `run_id` 파티셔닝을 추가할 수 있지만, 이번 범위는 아니다.
