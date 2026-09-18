# 인라인 생성 파이프라인 단일화 및 결과 동기화 설계

- 작성일: 2026-09-04
- 상태: 설계 승인됨, 1차 구현 계획 작성됨
- 대상 저장소: `relationship-quest-chat`, `api-svc`, `frontend`, `infra`, `deployments`
- 1차 구현 계획:
  `../plans/2026-09-04-ordered-turn-result-delivery.md`
- 선행 설계: `2026-08-28-inline-sse-generation-design.md`,
  `2026-08-27-settlement-only-finalize-design.md`,
  `2026-08-29-assessment-worker-concurrency-design.md`

## 1. 결정 요약

일반 대화 생성은 chat-svc API 프로세스의 인라인 SSE 실행만 사용한다. 운영에서 사용하지
않는 generation-worker와 worker/inline 이중 실행 모드는 제거한다.

확정된 생성 결과는 chat-svc의 대화 원장에 커밋하는 트랜잭션에서 terminal outbox에도
기록한다. 별도의 결과 전달 워커가 outbox를 claim하여 api-svc에 멱등하게 전달한다.
assessment는 사용자 응답 경로와 분리된 기존 assessment-worker에서 계속 처리한다.

```text
Client
  -> api-svc 공개 POST/SSE
     -> chat-svc API 인라인 생성
        -> provider stream
        -> dialogue + generation event + terminal outbox 원자 커밋
        -> SSE terminal 반환

terminal outbox
  -> turn-result-delivery-worker
     -> 서로 다른 사용자는 병렬 처리
     -> 같은 사용자는 event 생성 순서대로 직렬 처리
     -> api-svc ChatStreamTurn + ChattingHistory projection
        -> 마지막 턴이면 api-svc가 finalize 예약

assessment_jobs
  -> assessment-worker
     -> 평가 결과 커밋
```

장기 실행 역할은 다음 세 가지가 된다. admin API는 별도 운영 도구이므로 이 목록의 사용자
대화 data plane에는 포함하지 않는다.

1. chat-svc API는 인라인 생성과 chat-svc 정본 커밋을 담당한다.
2. turn-result-delivery-worker는 chat-svc의 확정 결과를 api-svc에 전달한다.
3. assessment-worker는 사용자 응답을 막지 않는 비동기 평가를 담당한다.

## 2. 문제 정의

현행 구현에는 인라인 생성으로 전환하기 전의 구조가 함께 남아 있다.

- `GenerationExecutionMode.WORKER`와 `INLINE`이 도메인, DB, SSE 계약과 api-svc 원장에
  전파되어 있다.
- 코드 기본 실행 모드는 worker이지만 운영 배포만 환경 변수로 inline을 강제한다.
- generation-worker 프로세스, claim SQL, rollout fence와 대규모 전용 테스트가 남아
  있지만 운영 배포에는 해당 역할이 없다.
- 제거된 presentation-worker의 `TEXT_COMMITTED`, `PREPARING_TURN_OUTPUT`,
  `presentation_jobs`, `turn_outputs`가 스키마에 남아 있다.
- 운영 배포의 정본인 `deploy/roles.yaml`에는 필요한 terminal delivery 역할이 없다.
- terminal delivery가 generation-worker의 동시성, 재시도와 자원 설정을 재사용한다.
- terminal delivery의 일시적 실패도 제한된 횟수 뒤 영구 중단될 수 있다.
- terminal delivery가 여러 row를 동시에 전송하지만 같은 사용자의 event 순서를 보존하지
  않는다.
- `ChattingHistory`가 원본 사건 시각이 아니라 projection 삽입 시각으로 정렬되므로,
  outbox 지연이나 재시도에 따라 대화와 통화 기록의 순서가 바뀔 수 있다.

이 상태에서는 실제 운영 경로를 이해하려면 사용하지 않는 rollback 경로까지 함께 추론해야
한다. 또한 배포 파일 하나를 보면 필요한 역할을 정확히 알 수 없으며, api-svc 장애가 길어질
경우 projection과 finalize가 영구적으로 누락될 수 있다.

## 3. 설계 원칙

### 3.1 실행 경로는 하나만 유지한다

일반 대화의 사용자 경험은 같은 요청에서 draft와 확정 응답을 받는 데 의존한다. 생성
프로세스 장애가 드물고, 커밋 전 장애에서는 다시 생성해도 된다는 제품 결정을 적용한다.
따라서 background generation을 운영 복구 수단으로 유지하지 않는다.

### 3.2 정본과 projection을 구분한다

- chat-svc는 chapter/run 상태, dialogue와 generation attempt의 정본을 소유한다.
- api-svc는 공개 요청의 사용자 소유권과 `client_message_id` 원장을 소유한다.
- api-svc의 `ChattingHistory`는 채팅, 사진, 통화와 레거시 기록을 합치는 사용자용
  타임라인 projection이다.

두 서비스에 상태가 있다는 이유만으로 중복 정본인 것은 아니다. 같은 사실을 독립적으로
수정할 수 있을 때만 중복 정본이다. api-svc projection은 chat-svc terminal event를
입력으로만 갱신하고 생성 결과를 독자적으로 수정하지 않는다.

### 3.3 실시간 전달과 상태 반영을 분리한다

SSE relay는 낮은 지연을 위한 전달 경로다. 결과 전달 outbox는 relay 또는 client 연결이
끊겨도 api-svc projection을 결국 갱신하기 위한 내구성 경로다. 두 경로는 동일한 terminal
결과를 전달할 수 있지만 책임이 다르므로 하나로 합치지 않는다.

### 3.4 비동기 작업은 사용자 응답 경로에서 분리한다

assessment는 느리거나 실패해도 이미 확정된 사용자 응답을 되돌리지 않는다. 따라서
assessment-worker는 독립 프로세스로 유지한다. 반면 일반 대화 generation은 사용자가
현재 결과를 기다리고 있으므로 인라인으로 처리한다.

### 3.5 단순화를 위한 재작성은 하지 않는다

물리 테이블 `generation_jobs`는 의미상 generation attempt 원장이 되지만, 이름을
바꾸기 위한 대규모 migration은 이번 범위에 포함하지 않는다. 사용하지 않는 필드와 상태는
제거하되, 이름만 개선하기 위한 위험한 변경은 별도 필요성이 생길 때 검토한다.

## 4. 컴포넌트 책임

### 4.1 api-svc 공개 API

api-svc는 다음 책임을 갖는다.

- 사용자 인증, 캐릭터와 채팅방 해석을 수행한다.
- `(member_id, client_message_id)`를 공개 요청 멱등키로 관리한다.
- client와 chat-svc 사이 SSE를 검증하고 전달한다.
- 연결 수와 upstream 연결 수에 bounded admission을 적용한다.
- terminal outbox가 전달한 결과를 `ChatStreamTurn`과 `ChattingHistory`에 한 트랜잭션으로
  반영한다.
- 마지막 대화 턴이 새로 반영되면 chat-svc finalize를 비동기로 예약한다.
- 명시적 통화 종료에서는 기존과 같이 chat-svc finalize를 직접 호출하고 결과를 사용한다.

SSE relay는 frame별 DB 쓰기나 relay 복구 작업을 수행하지 않는다. client disconnect는
upstream stream 종료 사유일 뿐, api-svc projection을 포기하는 사유가 아니다.

### 4.2 chat-svc 인라인 생성

chat-svc API는 다음 책임을 갖는다.

- run당 활성 generation attempt 하나만 허용한다.
- process-local provider 동시성과 대기자 수를 제한한다.
- provider 호출 중 DB connection과 transaction을 보유하지 않는다.
- lease heartbeat를 짧은 독립 트랜잭션으로 갱신한다.
- provisional draft는 메모리상 SSE로만 전달한다.
- 검증된 최종 dialogue, durable generation events와 terminal outbox를 원자적으로
  커밋한다.
- 커밋 전 disconnect 또는 실패는 retryable `FAILED`로 기록한다.

### 4.3 turn-result-delivery-worker

현재 `terminal-delivery-worker`는 `turn-result-delivery-worker`로 명명한다. 이 이름은
프로세스가 terminal 상태를 계산하는 것이 아니라 확정된 턴 결과를 플랫폼에 전달한다는
사실을 드러낸다.

이 워커는 다음 책임만 갖는다.

- 전달 가능한 outbox row를 claim한다.
- api-svc 내부 endpoint에 결과를 전송한다.
- 성공하면 row를 `DONE`으로 완료한다.
- retryable 실패에는 capped exponential backoff와 jitter를 적용한다.
- 인증이나 payload 계약 오류처럼 영구 실패인 경우 dead-letter 상태로 옮기고 경보한다.
- api-svc가 명시적으로 stale attempt라고 판정한 결과는 전달 완료로 종료한다.
- lease가 만료된 claim을 회수한다.
- 사용자별 outbox lane에서 가장 오래된 미완료 event 하나만 claim한다.
- 서로 다른 사용자의 lane은 설정된 동시성까지 병렬로 처리한다.

LLM, TTS, chapter 상태 변경과 finalize 실행은 담당하지 않는다.

### 4.4 assessment-worker

assessment-worker는 현재 책임과 run별 직렬성을 유지한다.

- 서로 다른 run은 제한된 동시성으로 처리한다.
- 같은 run의 평가 순서는 직렬화한다.
- lease와 claim fencing으로 중복 커밋을 막는다.
- 평가 backlog가 interactive generation slot을 소비하지 않게 한다.

turn-result-delivery-worker와 assessment-worker는 같은 이미지와 공용 DB adapter를 사용할
수 있지만, 프로세스와 배포 역할은 합치지 않는다. 두 작업은 장애 영향, 지연 요구와
확장 기준이 다르다.

## 5. generation attempt 상태 모델

worker queue를 제거한 뒤 generation attempt의 상태는 다음 세 가지로 제한한다.

```text
GENERATING -> READY
GENERATING -> FAILED(retryable=true|false)
FAILED(retryable=true) -> GENERATING   # 동일 client_message_id 재시도
```

- `PENDING`은 background worker가 claim하기 전의 상태이므로 제거한다.
- `TEXT_COMMITTED`와 `PREPARING_TURN_OUTPUT`은 제거된 presentation 단계의 상태이므로
  제거한다.
- `READY`는 dialogue와 terminal event가 원자적으로 커밋되었다는 뜻이다.
- `FAILED`는 해당 attempt가 끝났다는 뜻이며, `retryable`은 새 attempt를 열 수 있는지를
  나타낸다.

하나의 `generation_jobs` row는 하나의 논리 턴을 나타내고 `attempts` 값이 실행 fencing
token이 된다. 동일한 `(run_id, client_message_id)`와 동일한 사용자 발화만 같은 row를
재사용할 수 있다.

## 6. 정상 처리 흐름

1. client가 한 번 생성한 `client_message_id`와 사용자 발화를 api-svc에 전송한다.
2. api-svc가 공개 `ChatStreamTurn`을 생성하거나 기존 row를 멱등하게 조회한다.
3. chat-svc가 run의 만료된 활성 lease를 먼저 정리한다.
4. 기존 동일 ID가 `READY`이면 provider를 호출하지 않고 terminal을 replay한다.
5. 기존 동일 ID가 retryable `FAILED`이면 attempt를 증가시키고 다시 생성한다.
6. 살아 있는 다른 attempt가 있으면 `GENERATION_IN_PROGRESS`를 반환한다.
7. 생성 slot을 획득한 뒤 `GENERATING`, lease와 durable `accepted`를 커밋한다.
8. provider stream의 draft를 SSE로 전달하면서 lease를 주기적으로 갱신한다.
9. 최종 결과를 검증한 뒤 dialogue, assessment outbox, durable sentence,
   `output_ready`와 terminal delivery outbox를 한 트랜잭션으로 기록한다.
10. chat-svc는 `output_ready`를 SSE로 전달하고 요청을 종료한다.
11. 결과 전달 워커가 사용자별 순서를 지키며 api-svc projection을 갱신한다.
12. api-svc는 새 마지막 턴이면 finalize를 예약한다.

## 7. 장애와 재시도

### 7.1 chat-svc가 최종 커밋 전에 종료된다

DB에는 `GENERATING`과 lease가 남는다. 다음 generation admission은 해당 run의 만료된
lease를 정리하고 이전 attempt를 retryable `FAILED`로 닫는다.

- 동일 `client_message_id` 재시도는 attempt를 증가시키고 처음부터 다시 생성한다.
- 다른 `client_message_id` 요청도 만료된 이전 attempt 때문에 영구적으로 막히지 않는다.
- 서버는 client가 없는 상태에서 LLM 생성을 자동으로 이어서 실행하지 않는다.

주기적인 generation sweeper는 필수 구성 요소로 두지 않는다. 만료 상태가 사용자의 다음
요청을 막지 않는 것이 필수 조건이며, 사용되지 않는 run의 상태를 즉시 정리하는 것은 운영
편의 기능이다.

### 7.2 최종 커밋 뒤 SSE 전달 전에 종료된다

dialogue와 `output_ready`가 이미 `READY`로 커밋되어 있다. 동일 ID 재시도 또는 event
조회는 기존 terminal을 replay하며 provider를 다시 호출하지 않는다. 결과 전달 outbox도
같은 트랜잭션에 있으므로 api-svc projection은 별도로 완료된다.

### 7.3 결과 전달 워커가 api-svc 반영 뒤 종료된다

outbox row는 아직 `RUNNING`일 수 있다. lease가 만료되면 다른 worker가 다시 전달한다.
api-svc는 `(turn, generation_job_id, generation_attempt, event_id)`를 검증하고 이미 완료된
결과를 replay로 응답하므로 `ChattingHistory`가 중복 생성되지 않는다.

같은 사용자의 다음 outbox row는 앞 row가 `DONE` 또는 `DEAD`가 되기 전에는 claim되지
않는다. 따라서 앞 row의 lease가 회수되어 replay가 끝나기 전에 뒤 turn이 projection되는
일이 없다.

### 7.4 api-svc가 장시간 사용할 수 없다

네트워크 오류, 429와 5xx는 횟수 제한 없이 capped backoff로 재시도한다. jitter를
적용한 뒤의 최종 지연도 60초를 넘지 않게 하되 row를 횟수만으로 영구 실패로 전환하지
않는다.

api-svc 내부 endpoint는 HTTP status만이 아니라 기계가 판정할 수 있는 결과 코드를
반환한다. delivery worker는 다음 정책을 적용한다.

| 결과 | 처리 |
|---|---|
| `new`, `replay` | outbox를 `DONE`으로 완료한다. |
| 명시적인 stale/obsolete attempt | 이미 더 최신 결과가 있으므로 `DONE`으로 완료한다. |
| 404 unknown turn | 짧은 전파 지연을 고려해 제한된 유예 기간 동안 재시도한 뒤 dead letter로 전환한다. |
| 429, 5xx, network timeout | 횟수 제한 없이 capped backoff로 재시도한다. |
| 401, 403, malformed payload, contract violation | dead letter로 전환하고 즉시 경보한다. |

409 전체를 stale로 간주하지 않는다. api-svc가 `STALE_ATTEMPT`처럼 명확한 reason code를
반환한 경우에만 정상 종료하며, 다른 conflict는 계약 오류로 취급한다.

dead letter에는 최소한 event ID, client message ID, 오류 코드와 마지막 HTTP 응답 상태를
남긴다. HTTP 응답을 받지 못한 transport failure의 마지막 응답 상태는 `NULL`로 유지한다.
운영자가 원인을 해결한 뒤 같은 outbox row를 `PENDING`으로 되돌려 replay할 수 있어야 한다.

### 7.5 finalize 예약 프로세스가 종료된다

api-svc의 finalize 호출과 chat-svc finalize는 멱등성을 유지한다. process-local 예약이
유실되면 다음 `ensure_run`이 닫히지 않은 run을 확인하여 finalize를 다시 호출한다.
별도 durable finalize queue는 현재 장애 빈도와 복구 요구에는 도입하지 않는다.

## 8. 동시성 정책

### 8.1 같은 run

DB partial unique constraint로 활성 generation attempt를 하나만 허용한다. 두 API replica가
같은 run에 동시에 진입해도 하나만 `GENERATING`으로 전환할 수 있다. loser는 provider
slot을 반환하고 `GENERATION_IN_PROGRESS`를 응답한다.

### 8.2 서로 다른 run

서로 다른 run은 병렬로 처리한다. chat-svc API replica마다 provider semaphore와 bounded
waiter를 사용한다. provider 호출 중 DB connection은 점유하지 않는다.

### 8.3 fleet 전체 provider 한도

현재 단계에서는 Redis나 별도 분산 semaphore를 도입하지 않는다. replica 수와 replica당
동시성의 곱이 provider 예산을 넘지 않도록 배포 설정으로 제한한다.

다음 현상이 실제로 관측될 때만 전역 admission을 추가한다.

- 수평 확장으로 provider 429가 반복된다.
- replica별 사용량 편차 때문에 사용 가능한 quota가 있는데도 요청을 거절한다.
- provider가 계정 단위의 엄격한 동시 실행 제한을 제공한다.

### 8.4 결과 전달 워커의 keyed concurrency

결과 전달 워커는 global FIFO를 그대로 병렬 실행하지 않는다. `user_id`를 partition key로
사용하여 다음 규칙을 적용한다.

```text
user A: event 10 -> event 13 -> event 21   # 직렬 처리
user B: event 11 -> event 18               # 직렬 처리
user C: event 12                           # 직렬 처리

A, B, C lane은 서로 병렬 처리
```

`user_id`를 선택하는 이유는 다음과 같다.

- `ChattingRoom`은 사용자에게 귀속되므로 서로 다른 사용자의 history는 순서를 공유하지
  않는다.
- chat-svc가 api-svc의 `chatting_room_id`를 알아야 하는 서비스 간 결합을 만들지 않는다.
- 한 사용자가 여러 캐릭터와 동시에 대화하는 경우에는 필요 이상으로 직렬화되지만, 사람
  한 명이 만드는 terminal event 처리량은 작으므로 실질적인 병목이 되지 않는다.

claim transaction은 사용자별로 상태가 `DONE`이나 `DEAD`가 아닌 가장 오래된 row를 먼저
구한다. 그 head row가 실행 가능 시각에 도달한 `PENDING`일 때만 `RUNNING`으로 바꾼다.
head row가 살아 있는 `RUNNING`이거나 retry backoff 중이면 같은 사용자의 뒤 row는 claim하지
않는다.

PostgreSQL에는 `status = 'RUNNING'`인 row를 `user_id`당 하나만 허용하는 partial unique
index를 둔다. 후보 선택은 row lock과 `SKIP LOCKED`를 사용하고, partial unique index가
여러 worker replica 사이의 최종 방어선이 된다. claim version과 lease는 오래된 worker의
완료 쓰기를 차단한다.

한 batch는 서로 다른 사용자 lane의 head를 최대 `max_in_flight`개까지 가져온다. 후보는
`created_at, event_id` 순서로 선택하여 오래된 lane을 우선하되, 한 사용자가 batch 전체를
차지하지 못하게 한다.

처리량은 다음 값으로 제한된다.

```text
전체 전달 동시성
  = worker replica 수 * replica당 max_in_flight
  <= api-svc 내부 endpoint와 DB가 감당할 수 있는 동시성
```

worker는 사용자별 상태를 프로세스 메모리에 보관하지 않는다. PostgreSQL outbox의 상태,
순서와 partial unique index만 공유하므로 replica를 수평 확장해도 동일한 규칙을 적용한다.

queue snapshot 수집은 claim한 row의 lease 시간을 선점해서는 안 된다. claim 직후에는
delivery task와 lease heartbeat를 먼저 시작하며, telemetry query는 timeout이 있는 별도
best-effort 작업으로 실행한다. telemetry가 지연되거나 실패해도 delivery와 다음 poll이
멈추지 않아야 한다.

## 9. api-svc 원장과 projection

`ChatStreamTurn`은 삭제하지 않는다. 다음 항목을 계속 소유한다.

- 사용자와 캐릭터 소유권
- 공개 `client_message_id` 멱등성
- chat-svc run 및 generation job 결합
- 현재 generation attempt
- terminal event와 실패 정보

`generation_job_id`, `generation_attempt`, `last_event_id`, `terminal_event_id`는 stale attempt
차단, event 순서와 중복 terminal 적용 방어에 사용한다.

generation이 인라인으로 단일화된 뒤 `execution_mode`는 정보량이 없는 상수가 된다. producer와
consumer를 호환 순서로 배포한 뒤 SSE payload, terminal delivery DTO, `ChatStreamTurn`
column과 관련 인덱스에서 제거한다.

production 호출처가 없는 `ChatStreamLedger.unfinished()`와 `unfinished_worker()`도 제거한다.
relay는 복구 주체가 아니며 terminal outbox가 projection 복구를 담당한다.

`ChattingHistory`는 유지한다. 현재 사용자 화면은 여러 run과 chapter의 대화뿐 아니라 사진,
통화와 레거시 항목을 하나의 room timeline으로 조회한다. 이 projection을 제거하면 public
조회마다 여러 서비스의 데이터를 병합하고 페이지네이션해야 하므로 현재 범위보다 훨씬 큰
복잡성이 생긴다.

### 9.1 projection 순서는 삽입 시각과 분리한다

비동기 projection에서 DB insert 시각은 사용자에게 사건이 발생한 시각이 아니다. outbox가
지연된 상태에서 통화 시작이나 사진 event가 먼저 저장되면, 늦게 도착한 이전 채팅이 최신
항목처럼 보일 수 있다. worker의 사용자별 직렬화는 chat terminal끼리의 순서를 보장하지만,
api-svc가 직접 쓰는 다른 timeline event와의 순서까지 보장하지는 못한다.

`ChattingHistory`에 nullable `occurred_at`을 추가하여 다음 값을 저장한다.

- 사용자 메시지는 `ChatStreamTurn.created_at`을 사용한다.
- 캐릭터 응답 segment는 chat-svc terminal generation event의 `created_at`을 사용한다.
- 사진, 통화 시작과 종료는 각 사건이 api-svc에 접수된 시각을 사용한다.
- 기존 row는 `occurred_at`이 `NULL`일 수 있으며 조회 시 `created_at`으로 fallback한다.

`created_at`은 projection row가 실제로 저장된 감사 시각으로 유지한다. 사용자용 timeline은
`occurred_at, id` 순서로 조회한다. 같은 terminal의 여러 segment는 동일한 `occurred_at`을
가질 수 있으며, 한 트랜잭션에서 segment row를 원래 순서대로 insert하여 `id`가 안정적인
tie-breaker가 되게 한다.

페이지네이션 cursor도 단일 `id` 비교를 사용하지 않고 `(occurred_at, id)` 복합 cursor를
사용한다. 늦게 projection된 과거 event는 높은 `id`를 가지므로, 단일 ID cursor를 유지하면
페이지 경계에서 누락되거나 중복될 수 있다.

`ChattingRoom.last_chatting_id`는 마지막으로 commit된 row를 무조건 가리키지 않는다. 현재
pointer가 가리키는 row보다 `(occurred_at, id)`가 큰 row일 때만 갱신한다. outbox 재시도나
지연된 과거 event가 room preview를 과거 내용으로 되돌리지 못하게 한다.

## 10. 이벤트와 outbox

durable generation event는 다음 목적으로 유지한다.

- `accepted`는 논리 턴과 attempt 접수를 나타낸다.
- `sentence`는 확정된 문장 replay를 지원한다.
- `output_ready`와 `failed`는 attempt의 terminal 결과를 나타낸다.

`draft_delta`와 `draft_reset`은 provisional UI이므로 PostgreSQL에 저장하지 않는다.

terminal delivery outbox는 generation event의 일부 정보를 복제한 immutable delivery
snapshot을 저장한다. 이 중복은 전송 시점에 여러 도메인 테이블을 다시 조인하거나 이후
스키마 변경으로 과거 메시지 의미가 바뀌는 일을 막는다. 저장 용량이나 계약 변경 문제가
관측되기 전에는 정규화하지 않는다.

outbox는 terminal generation event와 같은 트랜잭션에서 생성되므로 기존 `created_at`을
terminal의 `occurred_at`으로 사용한다. delivery payload가 이 값을 api-svc 내부 endpoint까지
그대로 전달하며, worker가 전송을 시작하거나 api-svc가 projection한 시각으로 다시 계산하지
않는다. 같은 의미의 outbox column을 추가하지 않는다.

outbox의 최소 상태는 다음과 같다.

```text
PENDING -> RUNNING -> DONE
            |  |
            |  +-> DEAD        # 영구 계약 오류
            +----> PENDING     # retryable 실패 또는 lease 만료
```

claim version과 lease는 다중 replica에서 오래된 worker가 완료를 덮어쓰지 못하게 하므로
유지한다. HTTP client timeout보다 lease가 충분히 길다는 설정 검증도 추가한다.

## 11. 배포 계약

`deploy/roles.yaml`을 운영 역할의 유일한 정본으로 유지한다. 최소 역할은 다음과 같다.

```text
api
assessment-worker
turn-result-delivery-worker
```

- generation-worker 역할은 제거한다.
- turn-result-delivery-worker를 필수 역할로 추가한다.
- API와 worker가 동일한 DB migration 버전을 확인한 뒤 롤아웃한다.
- delivery worker는 LLM용 CPU와 메모리 profile을 사용하지 않는다.
- 두 worker는 CD의 API `.env` profile을 합치지 않고 infra가 제공하는 최소 환경변수와
  managed secret만 사용한다.
- Terraform은 worker service를 desired 0으로 생성하고, inventory/digest/check가 끝난 뒤
  deployments가 steady-state replica 수로 처음 기동한다.
- compose는 로컬 개발용임을 명시하고 기본 profile을 운영 역할과 맞춘다.
- CI는 필수 executable과 `roles.yaml`의 역할이 일치하는지 검사한다.

동일한 역할 목록을 두 파일에서 완전히 생성하는 도구는 이번 범위에 넣지 않는다. CI의 작은
계약 검사로 충분하며, compose의 개발 전용 service까지 운영 manifest로 강제하지 않는다.

`0003_ordered_terminal_delivery`의 사용자별 `RUNNING` unique index는 구형 global-batch
claimer와 동시에 사용할 수 없다. 운영 역할에는 구 delivery worker가 선언되어 있지 않지만,
임시 또는 수동으로 실행한 legacy process가 있다면 새 claim을 막고 `RUNNING=0`까지 drain한
뒤 migration을 적용한다. 인프라 생성 전 migration은 필수 역할 전체를 검증하는 일반
`deploy.sh`가 아니라, 기존 chat API ECS family와 network configuration을 빌린 pre-infra
RunTask로 새 immutable digest의 `alembic upgrade head`만 실행한다. 이후 infra apply와
inventory sync가 끝나고 CI가 같은 digest와 현재 역할 계약을 deployments manifest에
반영했는지 확인한 뒤 전체 역할을 배포한다.

## 12. 레거시 공개 API 전환

기존 비스트리밍 `POST /messages`는 일부 iOS fallback에서 실제로 사용된다. 따라서 worker
경로와 동시에 무조건 삭제하지 않는다.

1. stream endpoint의 성공률, fallback 사유와 client 버전을 계측한다.
2. stream을 지원하는 client에서는 일반 오류를 legacy fallback으로 우회하지 않게 한다.
3. 지원 중인 최소 client 버전에서 fallback 사용이 없어지면 endpoint를 deprecated로
   표시한다.
4. 한 릴리스 이상의 종료 기간 뒤 backend endpoint와 DTO를 제거한다.

이 endpoint를 유지하는 동안에도 chat-svc 내부 generation 실행은 인라인 공용 coordinator
하나를 사용해야 한다. 공개 응답 형식이 다르다는 이유로 두 번째 generation 엔진을 유지하지
않는다.

## 13. 제거·유지·보강 범위

### 13.1 제거한다

- generation-worker executable과 process loop를 제거한다.
- `GenerationExecutionMode`와 `GENERATION_EXECUTION_MODE`를 제거한다.
- worker claim SQL, worker 전용 index와 rollout fence를 제거한다.
- `PENDING`, `TEXT_COMMITTED`, `PREPARING_TURN_OUTPUT` generation 상태를 제거한다.
- `presentation_jobs`와 `turn_outputs` 테이블을 migration으로 제거한다.
- api-svc의 `execution_mode`, worker recovery query와 관련 index를 제거한다.
- generation-worker 전용 canary와 테스트를 제거하거나 인라인 공용 테스트로 전환한다.

### 13.2 유지한다

- chat-svc 인라인 SSE generation을 유지한다.
- `generation_jobs`를 멱등성과 attempt fencing 원장으로 유지한다.
- active-run unique constraint와 lease heartbeat를 유지한다.
- durable generation events와 SSE replay를 유지한다.
- terminal delivery outbox, claim version과 lease를 유지한다.
- terminal delivery의 사용자별 partition ordering을 유지한다.
- api-svc `ChatStreamTurn`과 `ChattingHistory` projection을 유지한다.
- assessment-worker의 독립 실행과 run별 직렬성을 유지한다.
- api-svc의 명시적 finalize orchestration을 유지한다.

### 13.3 보강한다

- 모든 새 generation admission이 해당 run의 만료 lease를 복구하게 한다.
- terminal delivery의 retryable 오류를 횟수 제한 없이 재시도하게 한다.
- 영구 delivery 오류에 dead letter, 경보와 운영 replay를 제공한다.
- 사용자별 oldest unfinished row만 claim하도록 delivery query와 DB 제약을 보강한다.
- `ChattingHistory.occurred_at`과 복합 pagination cursor를 추가한다.
- 지연된 projection이 `last_chatting_id`를 과거 row로 되돌리지 못하게 한다.
- terminal delivery 역할을 운영 배포와 readiness 검증에 추가한다.
- worker별 queue depth, oldest age, retry와 dead-letter 지표를 추가한다.
- stream endpoint의 client 버전별 fallback 비율을 계측한다.

## 14. 전환 순서

모든 DB 변경은 expand-contract 순서로 배포한다. 새 코드가 더 이상 읽거나 쓰지 않는 것을
운영에서 확인하기 전에 column, enum value나 table을 drop하지 않는다. 이전 application
artifact를 다시 배포하는 rollback 기간이 끝난 뒤 별도 migration에서 물리 스키마를
축소한다.

### 14.1 결과 전달 복구

1. 현재 terminal outbox backlog와 `FAILED` row를 조사한다.
2. retryable/permanent 실패 의미를 분리하고 replay 절차를 만든다.
3. delivery payload에 기존 outbox `created_at`을 `occurredAt`으로 전달한다.
4. 사용자별 head claim과 `RUNNING` partial unique index를 추가한다.
5. api-svc에 `ChattingHistory.occurred_at`, 복합 cursor와 조건부
   `last_chatting_id` 갱신을 먼저 배포한다.
6. turn-result-delivery-worker를 `deploy/roles.yaml`에 추가한다.
7. api-svc 멱등 적용, timeline 순서와 finalize 예약을 검증한다.
8. queue oldest age가 정상 범위에 들어온 것을 확인한다.

이 단계는 generation 단순화보다 먼저 배포한다. 현재 생성 결과의 platform 반영이 유실될
수 있는 운영 결함을 먼저 닫아야 한다.

### 14.2 presentation 잔재 제거

1. production DB의 `TEXT_COMMITTED`, `PREPARING_TURN_OUTPUT` row와 legacy table 사용량을
   확인한다.
2. 활성 row가 없다는 migration precondition을 둔다.
3. application 코드가 legacy 상태와 table을 읽고 쓰지 않도록 먼저 배포한다.
4. 직전 application 버전의 rollback 기간이 끝난 뒤 스키마 제약을 축소한다.
5. 같은 후속 migration에서 `presentation_jobs`와 `turn_outputs`를 drop한다.

### 14.3 generation 단일화

1. 공용 text generator와 관련 DTO를 worker package에서 application package로 옮긴다.
2. API endpoint가 인라인 coordinator만 호출하게 한다.
3. 만료된 run lease의 admission-time 복구 테스트를 추가한다.
4. generation-worker entrypoint, loop, claim repository와 설정을 제거한다.
5. `execution_mode`를 chat-svc 내부 상태와 이벤트에서 제거한다.

### 14.4 api-svc 계약 축소

1. api-svc가 `executionMode` 누락 payload도 inline으로 처리하게 배포한다.
2. chat-svc가 `executionMode` 전송을 중단한다.
3. 양쪽 서비스의 rollback 기간이 끝난 뒤 api-svc column, enum, index와 미사용 recovery
   method를 제거한다.

### 14.5 client fallback 종료

fallback 계측과 최소 지원 버전 조건을 충족한 뒤 별도 배포로 진행한다. generation 내부
단일화를 이 단계까지 미루지는 않는다.

## 15. 검증

### 15.1 generation 상태와 멱등성

- 같은 run의 서로 다른 두 요청 중 하나만 provider를 호출한다.
- 동일 ID와 동일 발화 재시도는 기존 `READY`를 replay한다.
- 동일 ID를 다른 발화에 사용하면 거절한다.
- retryable `FAILED` 재시도는 attempt가 정확히 하나 증가한다.
- 만료 lease가 있는 상태에서 다른 ID 요청이 run을 영구적으로 막지 않는다.
- 과거 attempt의 terminal은 현재 attempt를 완료시키지 않는다.

### 15.2 장애 주입

- provider 호출 중 chat-svc 프로세스를 종료한 뒤 동일 ID 재생성이 성공한다.
- 최종 DB commit 직후 SSE 전달 전에 종료해도 provider를 다시 호출하지 않는다.
- api-svc commit 직후 delivery worker를 종료해도 history가 중복되지 않는다.
- api-svc를 retry 제한보다 오래 중단해도 복구 후 outbox가 모두 비워진다.
- 잘못된 4xx payload는 dead letter와 경보로 남고 정상 row 처리를 막지 않는다.
- 같은 사용자의 첫 event가 retry 중이면 뒤 event가 먼저 projection되지 않는다.
- 첫 event가 `DEAD`로 종료되면 같은 사용자의 다음 event 처리가 계속된다.

### 15.3 동시성과 부하

- 서로 다른 run은 설정된 provider 동시성까지 병렬 실행된다.
- waiter 상한을 넘은 요청은 `Retry-After`가 있는 빠른 실패를 받는다.
- provider 대기 중 DB pool 점유가 증가하지 않는다.
- delivery backlog와 assessment backlog가 interactive provider slot을 소비하지 않는다.
- 서로 다른 사용자의 delivery는 `max_in_flight`까지 병렬 처리된다.
- 같은 사용자의 두 row는 여러 worker replica에서도 동시에 `RUNNING`이 되지 않는다.
- delivery worker 하나가 종료되면 lease 회수 뒤 같은 사용자 lane이 순서대로 재개된다.

### 15.4 projection 순서와 페이지네이션

- turn 2의 HTTP 응답을 인위적으로 먼저 완료해도 같은 사용자의 turn 1이 먼저 projection된다.
- 오래 지연된 채팅 terminal 뒤에 통화 event가 이미 저장되어 있어도 사용자 timeline은
  `occurred_at` 순서로 조회된다.
- 늦게 삽입된 과거 event가 `last_chatting_id`를 되돌리지 않는다.
- 동일 `occurred_at`의 여러 segment가 `id` 순서로 안정적으로 조회된다.
- 복합 cursor 전후 페이지에서 row가 누락되거나 중복되지 않는다.

### 15.5 배포 계약

- production 역할에 API, assessment-worker와 turn-result-delivery-worker가 모두 있다.
- generation-worker executable 또는 역할이 다시 추가되면 계약 검사가 실패한다.
- migration, API와 worker의 rollout 순서가 배포 전 검증된다.

## 16. 관측성

최소한 다음 지표를 제공한다.

- 인라인 generation active, waiter, rejection과 provider latency를 기록한다.
- 만료 generation lease 복구 건수를 기록한다.
- terminal outbox의 pending 개수와 oldest age를 기록한다.
- 처리 가능한 사용자 lane 수, active lane과 가장 오래 막힌 lane age를 기록한다.
- delivery 성공, retry, dead-letter와 api-svc 응답 코드를 기록한다.
- assessment pending 개수와 oldest age를 별도로 기록한다.
- api-svc projection 지연을 generation terminal 시각부터 history commit 시각까지 측정한다.
- finalize 예약, 성공, 실패와 `ensure_run` 복구 건수를 기록한다.

운영 경보는 단순 row 개수보다 oldest age를 우선한다. 트래픽 증가로 pending 개수가 잠깐
늘어나는 것은 정상일 수 있지만 가장 오래된 결과가 계속 남는 것은 consumer 장애를 뜻한다.

## 17. 비목표

- Redis, NATS, Kafka 또는 별도 generation queue를 도입하지 않는다.
- SSE를 WebSocket으로 변경하지 않는다.
- chat-svc와 api-svc의 DB를 합치지 않는다.
- api-svc의 복합 `ChattingHistory` projection을 제거하지 않는다.
- assessment를 인라인 generation 요청에 합치지 않는다.
- finalize를 chat-svc가 자율적으로 시작하도록 책임을 옮기지 않는다.
- generation 결과를 client 없이 background에서 자동 재생성하지 않는다.
- 미관상 이유만으로 `generation_jobs` 테이블 이름을 즉시 변경하지 않는다.
- 단일 작업에서 구형 client endpoint까지 강제로 제거하지 않는다.

## 18. 완료 조건

다음 조건을 모두 만족하면 단일화가 완료된 것으로 본다.

1. production에 generation-worker가 없고 코드에도 실행 가능한 worker 경로가 없다.
2. generation 상태가 `GENERATING`, `READY`, `FAILED`로 제한된다.
3. 만료된 generation attempt가 새 요청을 영구적으로 막지 않는다.
4. 모든 terminal event가 outbox를 통해 api-svc에 결국 반영된다.
5. api-svc 장기 장애 뒤에도 retryable terminal result가 유실되지 않는다.
6. 서로 다른 사용자의 projection은 병렬 처리되고 같은 사용자의 projection은 순서대로
   처리된다.
7. api-svc history 반영이 중복되지 않고 원본 사건 시각 순서로 조회된다.
8. 지연된 projection이 room preview와 pagination 순서를 훼손하지 않는다.
9. assessment 지연 또는 실패가 인라인 응답 완료를 막지 않는다.
10. api-svc가 finalize orchestration의 소유자로 남는다.
11. 운영 배포 선언만 읽어도 필요한 장기 실행 역할을 확인할 수 있다.
