# Concurrency Redesign Verification and Rollout Plan

> 실행 상태(2026-09-10): [통합 상태와 최신 검증 근거](../reports/2026-09-10-concurrency-integration-status.md)를 따른다. 아래 체크리스트는 전체 gate 기준이며, 구현 일부가 통합됐다는 이유로 미실행 부하·출시 검증을 완료로 표시하지 않는다.


> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox syntax. 기존 실패와 원본 evidence를 보존한다.

**Goal:** 프로세스·fleet의 연결 수용량과 역압의 실행 자원 격리를 각각 검증하고, 정합성·복구·용량·제품 출시를 별도 판정한다.

**Architecture:** 동일 코드·동일 예산 비교와 one-factor 실험을 수행한다. 정본은 별도 DB 복원 감사로 확인하고, 실제 iOS·음성 경로는 별도 출시 gate로 둔다.

**Tech Stack:** 기존 capacity harness, PostgreSQL, Python, pytest, 운영 telemetry를 사용한다.

**Spec:** [재설계](../specs/2026-09-09-concurrency-redesign.md)와 Chat/API 구현 계획을 함께 읽는다.

## Global Constraints

- `normal1000-03`의 요청 실패 292건·예정 시작 누락 32건과 FAIL 판정을 유지한다.
- 기존 normal 기준인 요청 실패 0, 예정 시작 누락 0, 요청별 server-added p95 ≤250ms를 유지한다.
- PG 결제 연동은 범위에 없다. 실제 원격 반영은 사용자 최종 확인을 한 번 받은 뒤 수행한다.
- 원본 요청·개인정보·접속정보·DB backup은 저장소에 넣지 않는다. synthetic fixture와 비식별 집계만 기록한다.
- DB due_age는 `available_at` 기반 나이이며 순수 queue/HTTP 대기로 이름을 바꾸지 않는다.

## V0. 격리 통합과 검증 기준 고정

**Files:** Chat `tests/fixtures/postgres-schema.sql`, `tests/test_fresh_migration_path.py`, `tests/test_canary_reset.py`, `tests/test_chat_svc_contract_docs.py` 및 신규 검증 manifest를 다룬다.

- [ ] `using-git-worktrees` 스킬로 현재 docs worktree와 별개인 Chat 통합 사본을 만든다. 기준은 재조회한 main과 감사 `24fb459`다. API는 감사 `d5c5260` 기준의 별도 worktree를 만든다. 보호 대상 `35c7`와 두 기존 tmp 사본을 변경하지 않는다.
- [ ] [대조 보고서](../reports/2026-09-09-concurrency-redesign-baseline.md)의 4개 시험 병합 충돌을 해결한다. main의 schema snapshot 검증 방향을 유지하고 lifecycle 0014를 snapshot에 반영한다. 삭제된 정적 pin 테스트를 무조건 복원하지 않는다.
- [ ] `git diff`에서 제품 구현·migration·계약이 보존됐는지 검토한다. Chat 0014·API 066을 disposable PostgreSQL에 적용하고 기존 lifecycle/history/inline/admission 회귀를 재실행한다. 기존 보고서의 test count를 새 실행 결과로 재사용하지 않는다.
- [ ] 구현 전 통합 baseline에서 high100과 normal1000 조건을 재현한다. 이전 결과가 재현되지 않아도 지우지 않고 코드·환경 차이를 기록한다.
- [ ] manifest에 repo SHA·dirty 여부·schema head·DB version·모델 지연 설정·pool/replica/provider 예산·driver SHA·threshold version·seed hash를 기록한다.

현재 문서 HEAD는 오래된 제품 기준이다. 문서 파일만 제품 통합 사본으로 옮기고 현재 HEAD 자체를 제품 통합 완료로 취급하지 않는다.

## V-CAP. 프로세스 상한·실측 한계·fleet 용량 gate

V0 다음에 기본값·실제 test manifest·운영 설정을 구분하는 조사를 시작한다. C7/A0 전후 단일 process 시험을 수행하고 A5/A6/C8 후 multi-process·replica·장애 시험을 완성한다. V-BP의 역압 격리와 서로 대체하지 않는 필수 gate다.

**Files:** 새 `scripts/capacity/connection_capacity.py`, `tests/capacity/test_connection_capacity_evidence.py`와 비식별 JSON 결과 schema를 만든다. 구현 전에 endpoint가 실제 long-lived SSE인지 확인하고 logical call 개수를 connection 수로 대체하지 않는다.

**CLI 계약:** `--observers`, `--workers`, `--replicas`, `--profile idle|heartbeat|stream|mixed`, `--resource-mode fixed|provisioned`, `--fault none|replica-loss|drain|reconnect-burst`, `--duration`, `--manifest`를 구현한다. 이 CLI는 아직 존재하지 않는다. 새 실험은 기존 driver의 PASS를 재사용하지 않는다.

| 단계 | 실험 | 판정·기록 |
|---|---|---|
| 설정 상한 | 기본/기존 시험 cap에서 스트림·준비·종료 요청을 각각 채운다. | 정확한 cap·phase·process의 거절을 확인한다. CPU/RSS 포화로 해석하지 않는다. |
| 단일 process | 25/50/100/200/400/800/1,000 실제 동시 observer를 단계적으로 연다. | idle·heartbeat·stream·mixed 각각 peak/유지 연결 수·지연·CPU/RSS/FD를 기록한다. |
| 조정된 cap | disposable 환경에서 app cap·HTTP pool·FD를 명시적으로 조정한다. | 무엇을 늘렸는지 manifest에 기록한다. fixed-budget 결과와 섞지 않는다. |
| 같은 pod의 worker | 1/2/4 worker를 같은 pod CPU/RSS budget으로 비교한다. | process별 편차와 pod 총량을 확인한다. linear scaling을 가정하지 않는다. |
| replica | 1/2/4 replica를 fixed 총량과 provisioned 총량으로 각각 비교한다. | 유효 처리량·최대 process 점유·poll·DB/provider 합계를 구분한다. |
| 장기 연결 편향 | 먼저 한 replica에 연결을 유지하고 scale-out한다. | 기존 연결 잔류·새 연결 분포·최대/평균 점유 k를 기록한다. |
| replica loss | 목표 부하에서 replica 하나를 제거한다. | 끊긴 연결·새 접수·정본 보존·동일 key 재연결·남은 프로세스 cap을 확인한다. |
| surge/drain | rollout 중 새 replica 준비와 기존 replica drain을 겹친다. | 최대 자원 총량과 최소 잔여 서비스 용량 모두 예산에 맞아야 한다. |
| 재접속 집중 | 기존 연결을 동시에 해제하고 같은 identity로 재연결한다. | 중복 생성 0·유한 대기·새 정상 사용자 지연·회복 시간을 측정한다. |

프로세스마다 `preparing, binding, active_sse, end_observers, generation_in_flight, rejection_reason, upstream_pool_wait, fd_count, queued_bytes, event_loop_lag, CPU, RSS`를 기록한다. HTTP protocol과 upstream 연결 재사용 방식도 manifest에 포함한다. 한 process가 cap을 넘는데 fleet 평균만 여유로운 경우를 실패 원인으로 식별한다.

`C_validated`는 각 workload profile에서 기존 해당 gate와 자원 예산을 통과한 최대 실측값이다. 후보 운용값은 그 70%이며 재검증한다. 단일 과정이 없거나 1,000개를 실제로 열지 못하면 관측한 값까지만 보고한다. 1,000명 서비스 승인을 idle connection 유지 시험으로 내리지 않는다.

- [ ] 실제 peak 동시 SSE S와 생성 TPS·시작/종료 burst를 별도로 명시한다. 기존 logical 1,000/active 300/15 TPS 회귀는 그대로 유지한다.
- [ ] 프로세스 운용 cap C·worker P·분산 편차 k에 대해 `(R-1)*P*C/k >= S`를 만족하는 replica 후보를 계산하고 실제 loss 시험한다. C/k가 미측정이면 replica 수 산정을 완료로 표시하지 않는다.
- [ ] 정상 연결 목표에서는 오류·예정 시작 누락 0, 기존 지연 gate, 절대 RSS/FD/pool/provider 예산을 모두 만족해야 한다. cap만 높여 오류를 queue 지연으로 옮기면 실패다.
- [ ] 장애 시험에서 실제 연결 단절은 기록하고 정상 PASS로 재분류하지 않는다. 회복 deadline은 시험 전에 기존 generation lease 만료 + bounded sweep 최악 간격 + bounded apply/retry 예산으로 계산해 manifest에 초 단위로 고정한다. 기한 내 정본·재연결이 회복되고 신규 정상 요청 지연이 안정화되어야 한다.
- [ ] 연결 수 기준 확장 신호가 CPU-only보다 앞서 위험을 감지하는지 replay로 확인한다. autoscale 기동시간보다 빠른 burst에는 사전 용량을 확보한다.
- [ ] fixed 실험의 DB 73/80·provider 48/64 계획 예산은 유지한다. provisioned 실험은 늘린 자원과 비용을 별도 보고하고 승인 전 원격 적용하지 않는다.

## V-BP. 첫 구현 전후 역압·수명 분리 gate

V0 다음, C7/A0 구현 전후에 같은 시나리오를 수행한다. 조회·outbox 최적화가 먼저 완료될 필요는 없다. 기준 코드에서의 실패도 원인 자료로 보존한다. 실패가 재현되지 않으면 역압이 기존 FAIL의 주원인이라고 결론 내리지 않는다.

**Files:** 새 `scripts/capacity/backpressure.py`, `tests/capacity/test_backpressure_evidence.py`를 만든다. 독립 subprocess·TCP client/proxy를 사용하고 mock ASGI 차단 시험을 별도로 둔다.

**CLI 계약:** `--hop api-client|chat-api`, `--slow-percent 0|1|10|50|100`, `--mode no-read|trickle|disconnect|blocked-send`, `--duration`, `--seed`, `--manifest`를 구현한다. blocked-send는 코드 경계 시험, no-read/trickle은 TCP 시험이다. 새 CLI는 아직 존재하지 않는다.

| 상황 | 고정 조건·관측 | 성공 oracle |
|---|---|---|
| accepted 뒤 다음 frame을 읽지 않는다. | provider 입력·지연·수락 job 수를 고정한다. | producer가 모델 종료·정본 commit까지 진행해야 한다. |
| draft 중간에서 읽기를 멈춘다. | socket send를 실제 막을 만큼 합성 출력과 시간을 확보한다. | blocked send·buffer high-water 증거가 있고, generation/renewal이 계속되어야 한다. |
| 1byte씩 늦게 읽는다. | 전체 전송량·generation 수를 고정한다. | write마다 조금 진행하더라도 oldest frame age 한도로 observer가 종료되어야 한다. |
| 구독자 0명이다. | 수락 직후 모든 observer를 해제한다. | terminal 또는 실제 실행 오류가 남고 CLIENT_DISCONNECTED만으로 생성이 실패하지 않아야 한다. |
| 같은 job의 한 구독자만 느리다. | 정상 구독자와 느린 구독자를 동시에 붙인다. | 느린 구독만 분리되고 정상 구독·생성이 계속되어야 한다. |
| lease 기간보다 긴 send 차단이다. | provider는 정상 동작한다. | lease가 독립 갱신되며 transport 때문에 attempt가 만료되지 않아야 한다. |
| API terminal 적용 DB가 늦다. | Chat DB/provider는 정상으로 유지한다. | API public terminal은 보류되지만 Chat 정본과 실행 자리 반환은 진행되어야 한다. |
| accept handoff에서 cancel/crash한다. | commit 전·commit 후 등록 전·등록 후 응답 전을 각각 차단한다. | request cancel은 수락 작업을 버리지 않고, process crash는 영속 fencing으로 추적되어야 한다. |
| 같은 요청으로 다른 replica에 재연결한다. | 원 producer가 살아 있는 상태와 사라진 상태를 나눈다. | generation을 중복 시작하지 않고 정본 또는 명시적 pending/failure를 반환해야 한다. |

실제 TCP 시험은 짧은 메시지 하나가 kernel buffer에 들어갔다는 이유로 역압 재현 성공이라고 판정하지 않는다. 송신 wait 시간·buffer 크기·수신 byte rate를 기록하고, sender 차단이 관측되지 않으면 `NOT_EXERCISED`로 남긴다. controlled 큰 합성 출력 시험과 실제 제품 크기 시험을 분리해 보고한다.

새 격리 기준 `backpressure-isolation-v1`은 기존 normal 기준에 추가하며 과거 FAIL을 재분류하지 않는다. 동일 후보 코드·동일 offered generation 부하에서 0% slow를 기준으로 1/10/50% slow를 각각 3회 비교한다.

- [ ] 정상 수신자 집단의 요청 실패·예정 시작 누락은 0이어야 한다. 강제로 느리게 만든 집단의 예상 disconnect와 일반 오류는 별도 집계하며 전체 normal PASS라고 부르지 않는다.
- [ ] 정상 집단의 server-added p95는 기존 250ms 이하이며, 0% slow 대비 증가가 `max(25ms, 기준 p95의 10%)` 이하여야 한다. 모델·부하·코드·seed는 동일하게 유지한다.
- [ ] 동일 수락 작업량에서 canonical terminal 처리량은 0% slow의 95% 이상이어야 한다. forced disconnect로 생성 요청 수를 줄여 개선시키지 않는다. p95 실행 자리 보유시간 증가도 `max(25ms, 기준의 10%)` 이하로 제한한다.
- [ ] 100% slow에는 정상 집단 지연을 계산하지 않는다. canonical 처리량·lease·queue 상한·완료 registry 정리로 판정한다.
- [ ] 구독 queue bytes/count는 설정 cap을 넘지 않고 최대 frame 한 개를 읽는 임시 메모리까지 총량에 포함한다. producer의 대기 원인에 subscriber send/drain이 없어야 한다.
- [ ] 수락 결과 유실·중복 모델 실행·stale commit·완료 object retention은 0이어야 한다. ACK는 iOS 수신과 독립이며 `/end`는 socket drain을 기다리지 않아야 한다.

위 10%/25ms/95%는 초기 설계의 추가 회귀 한도이며 입증된 제품 SLO가 아니다. 계측 오차로 수정이 필요하면 이유·새 버전·원래 실패를 함께 남기고 두 기준을 모두 보고한다. threshold 조정으로 250ms 기존 normal gate를 완화하지 않는다.

## V1. 인과 관계를 구분하는 계측

**Files:** Chat `scripts/capacity/telemetry.py`, `operational_evidence.py`, API/Chat DB·HTTP/permit 계측, 새 `tests/capacity/test_redesign_metrics.py`를 수정·생성한다.

- [ ] 하나의 synthetic operation에 아래 구간을 기록하고 구간 이름·포함 관계를 테스트한다. payload·개인정보 대신 테스트용 operation ID와 route/role/stage를 사용한다.

```text
request_observed → prep_wait_begin → prep_acquired → admission_commit
model_begin → model_actual_close → canonical_commit
event_claim → api_apply_commit → ack_commit
execution_registered → provider_read → model_actual_close → canonical_commit → execution_released
subscriber_attached → frame_enqueued → socket_send_begin/end → subscriber_detached
public_terminal_sent (API 송신 완료이며 iOS 수신 확인이 아니다)
db_acquire_begin/end; sql_begin/end; lock_request/acquired/released
```

- [ ] pool acquisition, SQL execution, lock wait/hold, JSON serialization, prompt bytes/token, provider actual duration, output wait를 별도 histogram으로 만든다. 중첩 구간을 합산해 전체 지연으로 보고하지 않는다.
- [ ] draft TTFT, canonical commit, API apply, socket 송신 완료, 실제 iOS 수신을 별도 시각으로 기록한다. trace에서 가장 느린 hop을 구분하고 SSE 송신 완료를 사용자 수신으로 대체하지 않는다.
- [ ] SQL fingerprint별 SELECT 수·rows·buffer·실행시간과 active/DONE 크기를 기록한다. controlled fixture의 `EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON)`은 읽기 query에 실행한다. raw bind 값은 저장하지 않는다.
- [ ] check/claim/empty poll/ACK의 횟수·슬롯 시간을 유효 turn당 정규화한다. lifecycle·generation·assessment·projector를 별도 분모로 측정한다.
- [ ] 계측 자체의 overhead를 telemetry off/on으로 비교한 뒤 모든 비교 실행에 같은 설정을 사용한다.

## V2. 정합성·복구 필수 매트릭스

각 시험은 실제 PostgreSQL과 독립 서비스 프로세스를 사용한다. mock과 in-memory 시험은 보충 자료다. 아래는 입력·장애 위치·필수 oracle이다.

| 시험 | 주입 방법 | 필수 결과 |
|---|---|---|
| admission/end race | 같은 run에 generation과 end를 barrier로 동시에 보낸다. | commit 순서에 맞는 수락·거절만 발생하고 수락 결과가 cutoff에 포함되어야 한다. |
| duplicate acceptance | 동일 key를 20개 concurrent connection으로 재전송한다. | run/job/reservation은 하나이며 다른 fingerprint는 충돌이어야 한다. |
| commit 전 process loss | 정본·event commit 직전에 SIGKILL한다. | 둘 다 rollback되고 lease 복구가 올바른 attempt로 진행되어야 한다. |
| commit 후 process loss | commit 직후 SSE/HTTP 응답 전에 SIGKILL한다. | 재시작 consumer가 같은 정본을 발견하고 새 생성을 중복 실행하지 않아야 한다. |
| apply 전·후 process loss | API transaction 직전과 직후 각각 SIGKILL한다. | 이전은 재반영, 이후는 ACK만 재시도해야 한다. |
| DB 연결 소실 | 준비·commit·ACK 중 disposable DB 연결을 차단한다. | unknown commit은 정본 조회로 해소하고 임의 성공·중복을 만들지 않아야 한다. |
| stale attempt/lease | 오래된 generation commit 및 event ACK/release를 새 claim 뒤에 보낸다. | 새 owner의 작업·credit·ACK를 바꾸지 못해야 한다. |
| 평가 역순·gap | turn n+1 raw를 먼저 완료시키고 n을 지연한다. | cursor가 gap을 넘지 않고 종료는 기다려야 한다. |
| 전달 순서 역전 | completion을 먼저, generation receipt를 뒤에 보낸다. | public end200은 generation 반영 뒤에만 나와야 한다. |
| 늦은 낮은 ID | event insert transaction 둘의 commit 순서를 역전한다. | global high-water 누락 없이 둘 다 처리되어야 한다. |
| 신호 소실 | NOTIFY를 무시하고 poller를 재시작한다. | indexed due sweep만으로 모두 회복해야 한다. |
| 느린 소비자 | V-BP의 hop별 no-read/trickle을 실행한다. | output queue가 유한하고 subscriber 없이 정본·lease가 진행되어야 한다. |
| 영구 오류·poison | owner/digest/schema 불일치 이벤트를 넣는다. | 제품 효과 없이 격리하고 신규 admission에 정해진 역압이 걸려야 한다. |
| mixed version rollback | dual-write 중 consumer flag를 끄고 직전 호환 바이너리로 전환한다. | 이미 수락한 event/command가 drain되고 구 바이너리 downgrade는 차단되어야 한다. |
| retention/replay | ACK·cold 이동 후 아주 늦은 동일 키를 재전송한다. | 같은 정본을 반환하며 새 run/settlement/history 효과를 만들지 않아야 한다. |

- [ ] 각 행에 최소 한 개 실패 주입 테스트를 연결한다. timeout만으로 SIGKILL·DB outage·TCP backpressure를 대체하지 않는다.
- [ ] 종료 후 DB를 별도 disposable 인스턴스에 복원한다. accepted job/attempt 집합, canonical result, API receipt, history, cutoff, assessment cursor, settlement effect, ACK를 key로 join해 차집합이 0인지 검사한다.
- [ ] 정상 drain 후 미ACK·고아·중복·불일치·active credit·완료 registry를 검사한다. 실패 주입 중에는 pending이 합법적일 수 있으므로 복구 deadline 후에 판정한다.

## V3. 구조별 같은 TPS 실험

각 축은 다른 축을 고정하고 baseline/각 구현 묶음/최종 코드에 동일 입력을 재생한다. fixture는 합성 데이터만 사용한다. 단일 실행의 작은 차이를 개선으로 확정하지 않고 같은 코드·seed 조합을 3회 실행한다.

| 변경 축 | 값 | 고정 조건과 확인 목표 |
|---|---|---|
| 한 run의 턴 수 | FREE 10/100/1,000턴으로 사전 생성한다. | active actor·15 TPS·provider 지연·replica를 고정한다. 제어 SQL/rows는 일정해야 하며 전체 prompt bytes 증가는 별도 표시한다. |
| 사용자별 과거 통화 | 0/10/100/1,000개를 준비한다. | 세션 생성률·TPS를 고정한다. head 선택 query rows와 pair lock 보유시간이 전체 이력에 비례하지 않아야 한다. |
| 완료 데이터 | DONE/ACK 0/10만/100만 행을 준비한다. | active backlog를 동일하게 유지한다. active stats·claim plan이 완료 데이터 전체 scan에 의존하지 않아야 한다. |
| replica | API/control/assessment/projector 각각 1/2/4개를 시험한다. | 먼저 fleet 총 DB/provider/실행 budget을 고정한다. 실제 획득 연결·empty poll·claim 충돌과 유효 처리량을 비교한다. |
| 시작·종료 집중 | 300개 교체를 60/20/5초에 배치한다. | 총 시작·종료·메시지 수와 15 TPS를 고정한다. 시작만·종료만·둘을 겹친 경우를 각각 실행한다. |
| provider 지연 | 고정 지연과 긴 tail을 각각 사용한다. | 나머지 부하를 고정한다. provider occupancy와 DB/output occupancy를 분리한다. |

기존 driver는 users/active-users/rate/duration/turns-per-call을 지원한다. 과거 이력·DONE·교체 burst·독립 role 실험은 새 `scripts/capacity/redesign_matrix.py`에 명시적 옵션을 추가하고 기존 driver를 호출하도록 만든다. 옵션은 `--axis turns|past-calls|completed|replicas|turnover`, `--value`, `--seed`, `--manifest`로 고정한다. 이 CLI는 아직 구현하지 않았다.

구조 검증의 새 기준은 성능 release gate와 별도로 다음처럼 사전에 고정한다.

- [ ] 최소 상태 read는 단일 SELECT이며 전사·평가·event payload를 읽지 않는다.
- [ ] session 선택은 현재 head와 필요한 indexed predecessor metadata만 읽고 과거 run 본문을 hydration하지 않는다.
- [ ] lifecycle 전역 capacity 잠금 이후 content·snapshot·run 진행 호출이 0회여야 한다.
- [ ] 정상 receipt 성공 경로는 full run GET과 reconciliation check가 0회여야 한다. manifest 보충 조회가 필요하면 그 수를 별도로 보고한다.
- [ ] active stats/claim의 EXPLAIN에는 DONE 전체 집계를 위한 scan이 없어야 한다. 전체 context read의 비용 증가는 실패로 숨기거나 제외하지 않는다.

## V4. 용량과 RSS 판정

다음 기존 workload를 변경 없이 먼저 실행한다. harness의 seed·runtime 환경은 기존 `scripts/capacity/runtime.py`와 api_server 설정을 사용하되 disposable 서비스로 한정한다.

```bash
uv run python scripts/capacity/driver.py --name redesign-high100 --users 100 --active-users 100 --duration 120 --rate 6.67
uv run python scripts/capacity/driver.py --name redesign-normal1000 --users 1000 --active-users 300 --duration 300 --rate 15
```

위 명령만으로 환경이 구성되지는 않는다. V0에서 seed·가짜 provider·API/Chat worker와 disposable PostgreSQL을 준비한 뒤 실행한다. baseline과 후보는 기존 turns-per-call/history/clip 설정도 동일하게 고정한다.

| 판정 | 기준 |
|---|---|
| 기존 normal gate | 실패 0, 예정 시작 누락 0, server-added p95 ≤250ms와 기존 harness 전체 정합성·지연·RSS gate를 모두 만족해야 한다. |
| 종료 | 기존 전체 end timeout 기준을 유지한다. paced end/opening p95·p99를 따로 보고하고 초기 제품 목표 후보 end p95 ≤3초를 추가 지표로 둔다. 이 후보를 기존 FAIL 재분류에 사용하지 않는다. |
| overload | admission cap을 넘겨 유한 거절·상한 준수·회복을 검사한다. 의도적 거절은 이 실행에서만 허용하며 normal PASS와 분리한다. |
| fleet budget | 기존 비교는 계획 DB 73/80·provider 48/64 범위와 실제 사용량을 모두 기록한다. replica/surge/drain을 빠뜨리면 실패다. |
| RSS | 기존 v2 판정·절대 예산을 유지한다. 완료 객체 무제한 보존은 절대량과 관계없이 차단한다. |

- [ ] 동일 최종 코드로 최소 30분 soak를 3회 수행한다. warmup 5분 이후 RSS 절대량·MiB/min 기울기·completed turn 수·registry/caches 크기를 함께 기록한다.
- [ ] GC 직후 snapshot과 idle drain 후 plateau를 비교한다. 작은 연속 증가만으로 나머지 필수 시험을 중단하지 않는다.
- [ ] 추가 memory 원인 분석은 최대 45분으로 제한한다. 절대 예산 초과·완료 객체 retention이 있으면 출시 차단하고, 단기 기울기만 불확실하면 다른 검증을 완료한 뒤 장기 위험으로 보고한다. 이 시간 제한이 장기 안정성 PASS를 뜻하지 않는다.

## V5. 실제 제품 검증과 출시 차단

- [ ] 100명 제한 출시 후보는 로컬 정합성·부하 gate뿐 아니라 실제 iOS opening·stream·오류 retry·end200·nullable settlement·재접속·history를 검증한다. 결제 경로는 추가하지 않는다.
- [ ] streaming-gateway·voice-service의 실제 연결 방식과 codec/발화 빈도/통화 길이를 코드·계약으로 확인한다. 오래된 API ADR의 영상 재생 문구와 다르면 최신 계약 문서에 차이를 기록한다.
- [ ] 1,000 logical/300 active/15 TPS와 별도로 1,000 active/50 TPS 후보를 실행한다. 실제 WebRTC 연결 1,000개·발화 수요·오프닝·종료·TTS/외부 모델 한도를 각각 명시한 환경에서 검증한다.
- [ ] 어떤 단계든 수락 결과 유실, 중복 제품 효과, 잘못된 owner/attempt/cutoff, stale ACK 성공, 복구 불능, 완료 객체 무제한 보존, normal 오류·누락은 해당 출시를 차단한다.
- [ ] iOS가 disconnect 후 같은 key·attempt 조회를 사용하고 임시 draft를 정본으로 교체하는지 검증한다. 전송 중단을 새 turn 생성으로 바꾸거나 end 이후 음성을 재생하면 활성화를 차단한다.
- [ ] 실제 provider·iOS·음성 시험이 미실행이면 로컬 구조 검증만 완료로 표시한다. 1,000명 출시 승인을 내리지 않는다.

## V6. 원격 반영을 위한 한 번의 최종 검토

다음 자료를 모두 준비한 후 원격 반영 확인을 요청한다. 실제 실행 전 main이 바뀌면 차이를 먼저 대조한다.

- [ ] API/Chat 정확한 SHA·migration head·호환 matrix·각 flag 기본값·surge 포함 자원표를 작성한다. C_validated/C_operating·process 분산 k·한 replica 손실 시 용량과 fixed/provisioned 결과를 함께 제시한다.
- [ ] ownership version·schema 추가 → 호환 실행 owner/observer/consumer 배치 → iOS disconnect 검증 → 수명 분리 활성화 → shadow/backfill 대조 → event 소비 → 정상 check 제거 → retention 순서를 명시한다.
- [ ] 기존 admission을 잠깐 닫는 counter backfill 시간과 rollback 바이너리를 지정한다. 모든 수락 작업을 drain할 때까지 consumer·projector를 유지한다.
- [ ] 무중단 backfill 중단·재시작, 새 admission flag off, 미완료가 있을 때 downgrade 거부를 검증한다.
- [ ] 구현 완료·검증 완료·FAIL·미확인 위험을 별도 표로 보고한다. 원본 실패 evidence는 링크하고 삭제하지 않는다.

현재 이 계획은 작성만 완료했다. 위 checkbox를 통과한 것으로 표시하거나 기존 실행 수치를 새 검증 결과로 인용하지 않는다.
