# 라이프사이클 실행 차선 자기 경합 제거 구현과 `/end` 수용 재측정

[문제별 해결 계획](../plans/2026-09-12-lifecycle-lane-contention.md)의 Task 1–13을 두 저장소에 구현했다. Task 9는 코드가 이미 요구를 만족하는 무변경 경로로 판명되어 실행하지 않았고, 그 판단 근거를 아래에 남긴다. 계획이 약속한 결과는 한 컨테이너가 1,000명 혼합 부하를 견디게 만드는 것이었다.

**그 목표는 달성되지 않았다.** 관측자·바인딩·수신 영수증 상한이 만들던 503은 사라졌지만, `/end` 지연은 100명 probe에서 p95 11.609초(503 0건), 1,000명 paced 구간에서 p50 42.653초·503 33건으로 남았다. 계획 자신이 정한 규칙 — gate 6이 통과하지 않은 상태에서 1,000명 지원을 선언하지 않는다 — 에 따라 **1,000명 지원을 다시 선언하지 않는다.**

이번 실행에서 계획이 예상하지 못한 회귀도 하나 드러났다. 1,000명 실행의 초기화 구간이 92.229초에서 113.860초로 늘었고, 시작된 턴은 4,129건에서 3,970건으로 줄었다. 거절을 대기로 바꾼 변경이 설정 구간의 지연을 늘려, 사라진 거절이 벌어 준 시간보다 많은 벽시계를 다시 쓴 것으로 보인다. 이 항목이 이 계획의 가장 중요한 미해결 문제다.

원격 push·배포·실제 provider 요청은 하지 않았다. 프로세스나 레플리카도 늘리지 않았다.

## 소스

- Chat 분기: `codex/retire-session-head-shadow` at `0a71d7ab`
- API 분기: `codex/lifecycle-lane-contention-api` at `d7dc32f1aee12c1233a283c82c02c02269215315`
- API 작업 트리: `/tmp/rqc-api-origin-main` (`/Users/johnhuh619/projects/api-svc` 의 worktree)
- 동결 비교 기준: Chat `2b517429~` 이전 트리 / API `60d1e0a`, 실행 산출물 `/private/tmp/rqc-concurrency-a6-normal1000-20260910/`

| Task | 저장소 | 커밋 | 내용 |
|---|---|---|---|
| 1 | API | `78b18f8` | `BoundedBudget` 무제한 대기 허용 |
| 2 | API | `2ab4776` | REST 유한 차선을 거절 없이 대기시킴 |
| 3 | API | `d15dc18` | 실행 차선을 DB 연결 상한에서 유도하고 관측 poll 분할 |
| 4 | API | `d4c08fb` | 영수증 예약 슬롯 퇴역 |
| 5 | API | `4bcd478` | 바인딩 대기 수용 상한 제거 |
| 6 | API | `c8bb26f` | 원격 due가 이미 지났어도 로컬 재시도 백오프 유지 |
| 7 | API | `6f76e3c` | 완료를 20건 묶음으로 claim |
| 8 | API | `72dc200` | 완료 관측자 상한 제거 |
| 9 | — | 없음 | 이미 충족된 요구로 무변경 확정 |
| 10 | API | `d7dc32f` | 죽은 영수증·관측자·바인딩 배선 제거 |
| 10 | Chat | `2b517429` | 하네스의 같은 죽은 배선 제거 |
| 11 | Chat | `f5f69ecd` | inline 생성·provider 대기자 상한 퇴역 |
| 12 | Chat | `d217ea02` | 오래된 하네스 시험 기대값을 유도 규칙에 맞춤 |
| 12 | Chat | `b9f57db0` | fixture 허용 목록에 라이프사이클 차선 키 추가 |
| 13 | Chat | `0a71d7ab` | `/end` 수용 probe 추가 |

Task 13은 계획대로 두 커밋으로 나가지 않았다. probe와 시험을 한 커밋(`0a71d7ab`)에 넣었고, 대신 Task 12의 fixture 회귀 수정이 별도 커밋(`b9f57db0`)으로 생겼다.

## 출시 판정 정정

계획 말미의 표는 `/end` p95가 3초 이하로, 503이 0건으로 바뀐다고 적었다. 실측은 그 둘 중 하나만 만족한다.

| 영역 | 계획이 적은 완료 후 상태 | 실측 |
|---|---|---|
| 실행 차선 크기 | `pool + overflow` 에서 유도 | 반영. 단 하네스 절의 단서를 함께 읽어야 한다 |
| 정상 초과 흡수 | 무제한 대기, 거절은 물리 고갈 때만 | 반영. 이번 실행의 용량 거절 0건 |
| 종료 관측자 상한 | 상한 없음, per-execution 바이트 상한만 | 반영. `observer_capacity_full` 0건 |
| 바인딩 대기 상한 | 상한 없음 | 반영. 동결 증거의 59건이 0건 |
| 재시도 백오프 | `max(available_at, next_due)` | 반영 |
| 완료 소비 | 20건 묶음당 ACK 1회 | 반영 |
| 완료 판정 시점 | 알림과 적용이 같은 `required_turn_no` | Task 9 무변경. 이미 같은 기준이었다 |
| Chat 처리량 제한기 | 동시 실행 수와 RPM·TPM만 | 반영 |
| 죽은 전환 배선 | 코드·설정·환경·시험에서 제거 | 반영. API `app/`·`scripts/` 에서 0건 |
| `/end` p95 | 3초 이하, 503 0건 | **100명 p95 11.609초(503 0건) / 1,000명 paced p50 42.653초, 503 33건** |
| 1,000명 목표 | gate 6 통과 시 재선언 | **재선언하지 않는다** |

거절을 대기로 바꾸고 상한을 지운 부분은 계획대로 됐다. 달라진 것은 그 변경이 `/end` 지연을 3초 아래로 끌어내리지 못했다는 사실이다. 상한을 지운 만큼 요청이 즉시 503으로 떨어지지는 않게 됐지만, 그 요청이 기다리는 대상의 처리율은 그대로여서 대기가 43초까지 길어졌다.

## `/end` 수용 probe (100명)

산출물 `/private/tmp/rqc-end-probe-20260912123534/end-probe.json`, 게이트 8개 중 7개 통과.

| gate | 결과 |
|---|---|
| `end_p95_under_three_seconds` | **false** (11.609초) |
| `end_503_is_zero` | true |
| `observer_capacity_full_is_zero` | true |
| `capacity_queue_full_is_zero` | true |
| `capacity_wait_expired_is_zero` | true |
| `rest_lane_rejections_are_zero` | true |
| `chat_admission_rejections_are_zero` | true |
| `every_request_ended` | true |

지연은 p50 7.363초 / p90 10.308초 / p95 11.609초 / 최대 11.737초, 종료 100건 중 거절 0건이다. 동결 기준은 p95 45.024초에 `CHAT_SETTLEMENT_UNAVAILABLE` 435건이었으므로 503은 0으로 줄었고 p95는 3초 목표에 3.9배 못 미쳤다.

## 1,000명 재시험

`normal-1000-probe` (users 1000 / active 300 / rate 15 / duration 300, 네 전환 플래그 ON)를 새 트리에서 다시 돌렸다. 산출물 `/private/tmp/rqc-normal1000-probe-20260912x2/results/normal-1000-probe/report.json`, `passed: false`, `functional_passed: false`, `latency_passed: false`, `total_seconds: 969.435`.

| op | 동결 n / 실패 | 재시험 n / 실패 | 동결 p95 | 재시험 p95 |
|---|---|---|---|---|
| `opening` | 1410 / 110 | 1300 / **0** | 5028.998 | 1634.020 |
| `message` | 3482 / 59 | 3937 / **0** | 1707.831 | 1229.510 |
| `end` | 1727 / 435 | 1333 / **33** | 45023.718 | 45125.864 |
| `clip` | 3423 / 0 | 3937 / 0 | 161.281 | 184.034 |
| `history` | 824 / 0 | 993 / 0 | 153.774 | 103.342 |
| `final_history` | 1000 / 0 | 1000 / 0 | 37.647 | 33.886 |
| `call_start` | 1300 / 0 | 1300 / 0 | 96.864 | 129.963 |

동결의 `opening` 실패는 `CHAT_STREAM_CAPACITY_EXCEEDED` 108건과 `GENERATION_CAPACITY_EXCEEDED` 2건, `message` 실패는 `GENERATION_CAPACITY_EXCEEDED` 41건과 `ASSESSMENT_CAPACITY_EXCEEDED` 18건이었다. 재시험에서 이 용량 거절이 전부 0건이고, `end` 의 `CHAT_SETTLEMENT_UNAVAILABLE` 도 435건에서 33건으로 줄었다. 상한 제거 자체는 의도대로 작동했다.

`end` 를 구간별로 나누면 문제가 더 분명해진다. 재시험 paced 구간 종료 333건은 p50 42.653초 / p95 48.407초이고, cleanup 구간 1,000건은 p50 2.363초 / p95 2.515초다. 45.06–45.10초에서 끊긴 33건이 503이 됐으므로, 실패율 10%보다 나쁜 것은 **성공한 paced 종료도 대부분 43초를 기다렸다**는 사실이다. 동결 실행의 paced 종료는 반대였다. 727건 중 427건이 약 0.2초 만에 `observer_capacity_full` 로 즉시 거절됐고, 나머지가 45초 벽에 걸렸다. 즉 이번 변경은 빠른 실패를 긴 대기로 바꿨다.

## `/end` 가 45초 벽에 남은 이유

100명 probe의 DB 아카이브에서 종료 100건의 단계를 직접 재구성했다. 시간은 초 단위이고 C단계의 음수 최솟값은 Chat과 드라이버의 단조 시계 기원 차이다.

| 단계 | n | min | p50 | p95 | max |
|---|---|---|---|---|---|
| C 종료 디스패치 → Chat SUCCEEDED | 100 | −1.5 | 1.424 | 2.124 | 2.208 |
| D Chat SUCCEEDED → Chat `available_at` | 100 | 1.124 | **3.865** | 5.553 | 5.725 |
| E Chat `available_at` → API 반영 | 100 | 0.036 | 0.230 | 0.794 | 1.108 |
| F Chat SUCCEEDED → API 반영 | 100 | 1.239 | **3.949** | 6.261 | 6.356 |
| G 종료 디스패치 → API 반영 | 100 | 1.385 | 5.345 | 8.387 | 8.479 |

시간은 D단계에서 쌓인다. Chat이 종료 결과를 확정한 뒤 API가 그것을 관측할 수 있는 시점까지가 p50 3.865초이고, 그 뒤 실제 반영은 p50 0.230초에 불과하다. 100건 모두 `available_at − completed_at ≥ 1.12` 초였다. API의 `attempt_count` 는 83건이 3, 17건이 4였고, telemetry의 `lifecycle_completion` 155건 중 `deferred` 가 118건이었다(사유 `local_due_future` 72, `control_nonterminal` 46). 같은 구간에서 `rest_lanes.finalization` 를 1,442번 획득했는데 `lifecycle_execution` 이벤트는 200건뿐이라, 완료 소비 8건 중 7건은 실행 차선이 아니라 HTTP 대기 경로에서 소비된다.

여기에는 1초 양자화가 셋 겹쳐 있다.

1. Chat `src/relationship_quest_chat/adapters/storage/postgres/lifecycle.py:372` 의 `release_completions` 가 `available_at = _db_now_plus(1)` 로 다시 보이지 않게 만든다(`_db_now_plus` 는 `:975`). 연기될 때마다 1초가 다시 붙으므로, 대기 시간은 재시도 횟수에 1초를 곱한 만큼 늘어난다.
2. API `app/services/conversation/finalization_lifecycle.py:526-650` 의 `consume_completions` 는 `had_work` 가 거짓이면 `poll_seconds` 만큼 잔다. 아직 due가 아닌 묶음만 받은 경우가 그렇다(`_CompletionNotDue` 는 `:130` 에서 발생해 `:501` 에서 잡힌다). `call_finalization_poll_seconds` 기본값은 `app/config.py:135` 의 1.0이다.
3. API `app/services/conversation/finalization_worker.py:914-951` 의 `_observe_changes` 가 `poll_seconds` 마다 관측 중인 모든 run의 지문을 다시 읽는다. `/end` 대기자를 깨우는 것이 이 루프다.

`wake_completions()` 는 `finalization_worker.py:787` 에 정의되고 `wait_for_completion_change` 가 `:795` 에 있으며, 운영 호출자가 `app/services/conversation/run_event_consumer.py:59` 하나뿐이다. Chat이 단독으로 SUCCEEDED 완료를 publish하는 `/end` 경로에서는 호출되지 않는다. 그래서 `/end` 대기자는 위 3번의 1초 주기 관측에만 의존한다.

이 분해는 [남은 정리 지연의 증거와 폴링 가설](../../concurrency/cleanup-polling-hypothesis.md)이 다음 증거로 요구한 바로 그 항목을 채운다. 그 문서는 `per-call accepted-end, Chat completion commit, API completion commit, first HTTP observation` 타임스탬프를 재구성하기 전에는 폴링을 원인으로 단정하지 않는다고 적었다. 표의 C–G가 그 재구성이고, 결과는 폴링·재노출 주기가 지배적이라는 가설을 지지한다. 다만 D단계의 원인이 Chat 재노출인지 API 관측 주기인지는 아직 분리하지 못했다.

## 계획이 예상하지 못한 회귀: 초기화 구간

용량 거절이 사라진 대신 전체 벽시계가 늘었다. 실패로 끝나는 요청이 주던 빠른 반환을 대기가 대체했기 때문으로 보인다.

| 지표 | 동결 | 재시험 |
|---|---|---|
| `initialization_seconds` | 92.229 | **113.860** |
| `started_turns` | 4129 | **3970** |
| `missed_busy_starts` | 371 | **530** |
| `actual_started_tps` | 13.763 | **13.233** |
| `total_seconds` | 857.446 | 969.435 |
| `opening` 초기화 p95 | 413.337 | 555.008 |
| `call_start` 초기화 p95 | 38.842 | 67.635 |
| `message` p99 / max | — | 2519.447 / 11014.538 |

초기화는 `init_concurrency` 4로 1,000건의 `opening` 을 직렬 처리하는 구간이다. `opening` 한 건이 p50 기준 85밀리초 느려졌고, 1,000 / 4 × 0.085초가 약 21초이므로 늘어난 21.6초가 거의 전부 이 구간에서 나온다. `scheduler_lag` p95는 동결 1.09밀리초 / 재시험 1.808밀리초로 스케줄러는 여전히 병목이 아니다.

가설은 이렇다. 상한을 지우면서 설정 요청이 즉시 거절되는 대신 공유 자원 뒤에 줄을 서게 됐고, 그 자원이 지키는 경로에는 위의 1초 양자화가 걸려 있어 한 건당 비용이 오히려 커졌다. 다만 이번 실행에서 초기화 구간의 C–G 같은 단계 분해는 하지 않았으므로 확정이 아니다. 계획은 이 회귀를 예상하지 못했고, 다음 계획의 첫 측정 대상이다.

## 구현 편차

계획의 코드 조각과 실제 코드가 어긋난 곳은 세 가지이고, 모두 계획의 의도를 유지한 채 코드에 맞췄다.

1. `config["API_URLS"]` 는 레플리카 토폴로지가 아니면 존재하지 않는다(`scripts/capacity/runtime.py:387` 은 `api_http_replicas` 가 설정된 경우에만 넣는다). `_base_url(config)` 가 `config.get("API_URLS", [config["API_URL"]])[0]` 로 대체한다.
2. `read_telemetry()` 는 목록이 아니라 `events` / `errors` / `ok` / `health` 를 담은 사전을 돌려준다. `read_telemetry(...)["events"]` 로 읽는다.
3. `_wait_until_settled()` 는 `end` / `repeat_end` 행만 센다. 계획의 판본은 모든 성공 행을 셌는데, 준비 단계가 `call_start` 와 `opening` 행을 먼저 만들므로 `every_request_ended` gate가 도달 불가능해진다.

## Task 9를 실행하지 않은 근거

`/tmp/rqc-api-origin-main/app/services/conversation/run_state_projection.py:41-44` 의 준비 조건은 `control.applied_through_turn >= max(control.used_turns, control.cutoff_turn or 0, required_turn_no or 0)` 다. `required_turn_no` 는 `max` 의 추가 항목이라 기준을 낮출 수 없고 올리기만 한다. 같은 파일 `:81-83` 이 이미 `apply_state_snapshot` 을 거쳐 `advance_applied_cursor` 를 부르고 있다. API 전체 시험에서 바이트 단위로 동일한 무변경이었으므로, `APPLIED` 를 단언하는 시험도 넣지 않았다. 그 시험은 통과만 하고 아무것도 지키지 않는다.

## 하네스에서 새로 확인한 두 가지

**`normal-1000-single` 프로필은 부팅하지 않는다.** `api-seed.log` 에서 `pydantic_core.ValidationError: finite REST lane totals must fit CHAT_REST_HTTP_MAX_CONNECTIONS` 로 멈춘다(`app/config.py:442-444`, 기본값 `chat_rest_http_max_connections` 20 / `chat_rest_short_concurrency` 8 / `chat_history_lookup_concurrency` 8 / `chat_finalization_http_concurrency` 4). 이 프로필은 `api_finalization_http_slots` 를 16으로 올리지만, `CHAT_REST_HTTP_MAX_CONNECTIONS` 를 함께 올리는 경로(`scripts/capacity/replica_fixture.py:75`)는 레플리카 토폴로지에서만 탄다. 실패 산출물은 `/private/tmp/rqc-normal1000-single-20260912x1/launcher-failure.json` 에 보존했다. 프로필은 `d11a729a` 가 넣었다. 단일 컨테이너 1,000명 실행에는 같은 자원 배분 키를 가진 `normal-1000-probe` 를 써야 한다.

**증거가 실제로 돌린 차선 크기를 확인했다.** 앞선 작업 기록은 이 1,000명 실행이 옛 차선 크기(`call_finalization_concurrency` 4)로 돌아 새 산정식이 검증되지 않았다고 적었는데, 코드를 확인하니 틀렸다. `execution_budget()` 은 `finalization_worker.py:631-648` 에서 `execution_lane_slots(settings) = db_pool_size + db_max_overflow` 로 크기를 정하고, 하네스는 API의 `DB_POOL_SIZE` / `DB_MAX_OVERFLOW` 를 설정하지 않으므로 기본값 5 + 10 = **15**가 적용됐다. 즉 새 산정식은 15칸으로 실제로 돌았다. `api_finalization_slots` 4는 이제 완료 소비자 태스크 수(`finalization_worker.py:875`)만 정하고, `api_finalization_http_slots` 4는 REST 종료 차선을 정한다. 참조 배포가 의도한 8 / 16 조합은 `normal-1000-single` 이 부팅하지 않아 측정하지 못했다.

## 계획 문서의 대체 범위와 실행 순서

`docs/superpowers/plans/2026-09-10-completion-contention-remediation.md` 의 T1–T2 진행 중 범위만 이 계획이 대체했다. 그 문서의 T3–T7은 실행하지 않은 채로 두었고, 그 문서가 보존한 기존 FAIL 두 건도 gate가 모두 통과하기 전까지 PASS로 바꾸지 않았다. 문서 삭제는 하지 않았다.

실행 순서는 계획대로 지켰다. Task 1–3을 먼저 직렬로 넣고, Task 4·5를 Task 3 뒤에 각각 한 커밋으로, Task 6–9를 API 쪽 직렬 사슬로, Task 10을 Task 3·4·5 뒤에, Task 11을 Task 10 뒤에, Task 12를 Task 11 뒤에, Task 13을 마지막에 넣었다. 커밋 순서가 그 순서를 그대로 보여준다. Task 11 뒤에 `b9f57db0` 이 필요했던 이유는 Task 10·11이 하네스에서 `RQC_INLINE_GENERATION_MAX_WAITERS` 와 `RQC_PROVIDER_MAX_WAITERS` 방출을 지웠기 때문이다. 계획은 같은 이유로 Task 11을 Task 10 뒤에 두라고 적었는데, 그 순서 규칙이 `RQC_LIFECYCLE_MAX_CONCURRENCY` 의 허용 목록 누락까지는 잡지 못했다.

Self-Review 체크리스트는 계획 작성 시점에 이미 완료된 항목이다. 계획 본문의 미체크 `- [ ]` 상자 87개는 실행 중에도 체크하지 않았다. 이 보고서와 커밋 로그가 실제 실행의 근거다.

## 검증

- API 전체: `1522 passed, 87 skipped, 515 warnings in 143.28s`, 종료 코드 0
- Chat 전체: `3 failed, 3367 passed, 547 skipped, 1 warning in 135.11s`

Chat 실패 3건은 모두 이 계획 이전부터 있던 환경 문제다. `tests/architecture/test_hexagonal_boundaries.py::test_chat_environment_does_not_install_evaluation_distribution` 은 `.venv` 에 평가 배포판이 설치돼 있어 실패하고, `tests/capacity/test_reconciliation_fault.py` 의 두 건은 이름이 `api_test_` / `rqc_test_` 로 시작하는 일회용 DB가 없어 `dedicated disposable database guard failed` 로 실패한다. 이 계획은 그 셋을 고치지 않는다.

배선 제거는 API `app/` 과 `scripts/` 에서 `call_finalization_max_observers` / `chat_stream_max_binding_waiters` / `receipt_reserved` 를 찾아 0건임을 확인했다. `lane_sizing.py` 는 살아 있고 `execution_lane_slots(settings)` 이 실제 실행 차선을 정한다.

## 남은 일

아래는 근거가 확인됐지만 **사용자 승인 없이 구현하지 않았다.** 특히 늦은 지연 수정은 새 계획의 범위다.

1. Chat `release_completions` 의 재노출 시간을 1초 고정에서 소수 단위 감소 백오프로 바꾼다(`_db_now_plus` 는 현재 정수만 받는다). 이 항목만 클라이언트와 맞출 것이 없어 `/end` 계약을 건드리지 않는다.
2. API가 Chat 쪽 커밋 시점에 `wake_completions()` 를 부르게 하거나, 1초 poll을 줄이거나 없앤다. 지금 이 신호는 `run_event_consumer` 한 곳에서만 나온다.
3. `_observe_changes` 의 관측 주기를 올리거나 신호 기반으로 바꾼다. `/end` 대기자를 깨우는 유일한 루프다.
4. `normal-1000-single` 을 부팅하게 고쳐 참조 배포의 8 / 16 배분을 측정한다. 지금은 계획의 산정식을 참조 배포에서 검증한 적이 없다.
5. 초기화 구간 회귀를 C–G와 같은 방식으로 단계 분해한다. 이 계획의 최우선 미해결 항목이다.
6. 프로세스·레플리카 확장은 사용자 결정에 따라 이 작업 범위 밖이다. 한 컨테이너의 처리율을 올리는 변경만 다뤘다.

## 결론

이 계획이 겨냥한 자기 상한은 실제로 사라졌다. `observer_capacity_full` 394건, `capacity_queue_full` 373건, `capacity_wait_expired` 234건, `binding_wait_capacity_full` 59건이 모두 0건이 됐고 `CHAT_STREAM_CAPACITY_EXCEEDED` 108건도 0건이 됐다. 그래도 `/end` 는 1,000명에서 43초를 기다린다. 병목은 이제 거절 상한이 아니라, 완료 결과가 1초 단위로 다시 보이고 1초 단위로 관측되는 경로 그 자체다. 상한을 지운 것만으로는 그 경로의 처리율이 오르지 않는다.

**1,000명 지원을 선언하지 않는다.**
