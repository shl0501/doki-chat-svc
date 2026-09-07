# 일반 대화 인라인 SSE 생성 1단계 설계

- 대체됨(2026-09-07 인덱스 감사): 부분 → `2026-09-04-generation-pipeline-simplification-design.md` — 결정 9·§19 'worker 경로 롤백용 존치'가 worker·이중 실행 모드 제거로 뒤집힘. 인라인 SSE는 운영 배포됨. 본문은 역사 기록으로 불변. 인덱스는 `README.md`.
- 작성일: 2026-08-28
- 상태: 설계 승인됨, 구현 계획 작성 전
- 대상 저장소: relationship-quest-chat, api-server, frontend
- 우선순위: 부하 시험보다 구현과 단일 사용자 실제 provider 검증을 먼저 수행

## 1. 결정 요약

일반 대화 생성은 generation worker가 PostgreSQL queue에서 가져가는 방식에서
chat-svc의 SSE 요청 수명에 결합된 비동기 생성 방식으로 전환한다.

~~~text
iOS
  -> API Server
     인증 / 공개 turn ledger / edge 연결 제한 / SSE 검증·정규화
  -> chat-svc
     멱등성 / 생성 admission / async provider stream / 최종 원자 커밋
  -> API Server의 bounded relay
  -> iOS

최종 text commit
  -> output_ready 즉시 전달
  -> assessment job + presentation outbox
  -> 관계 평가 / TTS / video 후처리
~~~

여기서 직접 스트리밍은 iOS가 LLM이나 chat-svc에 직접 접속한다는 뜻이 아니다.
iOS는 계속 API Server 하나만 구독한다. API Server는 공개 계약과 보안 경계를 소유하고,
chat-svc의 provider stream을 검증한 뒤 그대로 지연시키지 않는 얇은 relay가 된다.

이 단계의 핵심 결정은 다음과 같다.

1. provider draft는 chat-svc에서 API Server로 메모리상 전달하며 PostgreSQL에 쓰거나
   PostgreSQL NOTIFY로 전달하지 않는다.
2. provider 호출 동안 DB connection이나 transaction을 잡지 않는다.
3. 최종 검증을 통과한 text만 PostgreSQL에 원자적으로 커밋한다.
4. text commit 직후 output_ready를 보내며 assessment, TTS, video를 기다리지 않는다.
5. client가 최종 commit 전에 끊기면 provider 호출을 취소하고 대화를 커밋하지 않는다.
6. client_message_id 하나를 논리 turn으로 보고 동일 ID 재시도를 멱등하게 처리한다.
7. 생성 동시성과 대기자 수를 모두 제한한다. 초과 요청은 프로세스를 압박하지 않고
   Retry-After가 있는 명시적 오류로 돌려보낸다.
8. iOS는 draft를 화면에만 사용하며 draft를 직접 음성으로 발화하지 않는다.
9. 기존 worker 경로는 롤백용으로 남기고 실행 모드로 새 요청의 경로를 선택한다.
10. 이번 단계에서는 부하 시험과 “동시 100명 지원” 판정을 하지 않는다.

## 2. 선행 설계와의 관계

이 문서는 다음 두 설계를 폐기하지 않고, 일반 대화의 즉시 적용 단계를 구체화한다.

- 2026-08-27 Gemini Native Dialogue Streaming Design
- 2026-08-27 chat-svc 확장형 실시간 아키텍처 목표 설계

Gemini native adapter, provider capability 경계와 실제 token streaming 결정은 그대로
유지한다. 다만 inline 실행 모드에서는 Gemini 설계 5장의
DraftDeltaEmitter -> PostgreSQL NOTIFY -> API subscriber hub 경로를 사용하지 않는다.
worker 실행 모드에서만 그 경로를 롤백용으로 유지한다.

1,000~10,000 활성 세션을 위한 전용 SSE Gateway와 Event Bus 목표도 그대로 유효하다.
이번 문서는 현재 장애 원인을 먼저 줄이는 1단계이며, 전용 streaming data plane,
Redis/NATS, fleet 전체의 분산 admission을 도입하지 않는다.

## 3. 현행 구조와 문제 정의

### 3.1 현행 일반 대화 흐름

~~~text
iOS POST /messages:stream
  -> API Server turn admission
  -> chat-svc POST /v1/runs/{run_id}/messages:stream
  -> generation_jobs INSERT
  -> generation worker claim
  -> Gemini stream
  -> DraftDeltaEmitter
  -> 짧은 PostgreSQL transaction + pg_notify
  -> chat-svc API replica의 LISTEN connection
  -> process-local subscriber hub
  -> chat-svc SSE
  -> API Server의 frame별 DB 반영
  -> iOS

durable event
  -> generation_events
  -> SSE 연결별 0.25초 polling
~~~

PostgreSQL은 현재 다음 역할을 동시에 수행한다.

- generation job queue와 worker lease
- client_message_id 멱등성
- dialogue와 관계 상태의 정본 저장
- accepted, sentence, audio, video, output_ready, failed 이벤트의 durable replay
- draft delta의 wake-up transport
- SSE terminal 확인과 복구 조회
- assessment outbox

정본, 멱등성, lease, outbox는 PostgreSQL에 적합하다. 반면 생성 token마다 짧은
transaction을 열고 fan-out wake-up을 맡기는 것은 실시간 hot path에 불필요한 비용을
추가한다.

### 3.2 실제 병목

- generation worker 기본 동시 실행 수는 프로세스당 8이며, 그 이상은 DB queue에서
  provider 호출 순서를 기다린다.
- API Server는 기본적으로 프로세스당 SSE 100개, upstream HTTP connection 120개로
  제한한다.
- 하나의 사용자 SSE마다 API Server와 chat-svc 사이 upstream SSE도 하나 열린다.
- API Server는 현재 각 frame마다 DB session, turn lock과 commit을 수행한다.
- draft는 PostgreSQL NOTIFY를 거치고 durable event는 연결별 polling으로 찾는다.
- assessment worker는 batch를 claim해도 provider 호출은 순차 처리한다.
- prompt는 현재 chapter history를 모두 포함하므로 run이 길수록 provider 입력도 커진다.
- client disconnect 뒤 API Server가 background recovery를 계속하면 사용자가 보지 않는
  generation도 provider slot과 DB 작업을 계속 점유한다.

worker가 존재하는 것 자체가 문제는 아니다. 재시도 가능하고 사용자가 결과를 즉시
기다리지 않는 assessment, TTS, video, batch 작업에는 worker가 적합하다. 일반 대화만은
사용자가 같은 HTTP/SSE 요청에서 결과를 기다리고 disconnect가 곧 취소 의사이므로,
request-coupled 실행이 더 단순하고 빠르다.

### 3.3 현행 iOS 위험

현재 iOS는 POST SSE를 실제로 사용하고 있지만 다음 문제가 있다.

- client_message_id 기본값을 API 내부에서 만들고 caller가 재사용하지 않는다.
- parser가 LF-LF 구분자만 처리하고 CRLF와 최대 frame 크기를 다루지 않는다.
- draftId와 seq를 읽지 않아 중복, 누락, 순서 역전을 탐지하지 못한다.
- output_ready 없이 EOF가 와도 이미 표시한 draft를 성공처럼 남길 수 있다.
- Chat 화면의 주석과 실패 처리는 provisional draft가 이미 저장됐다고 가정한다.
- VideoCall 화면은 draft 문장을 voice-service로 직접 보내면서 tts_client_id도 서버에
  전달한다. 중복 발화가 가능하고 draft_reset으로 이미 발화한 음성을 되돌릴 수 없다.
- 일반 409를 legacy JSON fallback 조건으로 취급해 admission 또는 assessment
  backpressure를 우회할 수 있다.

## 4. 목표와 제외 범위

### 4.1 목표

- worker queue wait와 PostgreSQL draft hop을 일반 대화 TTFT에서 제거한다.
- API Server를 공개 경계로 유지하면서 frame별 DB transaction을 제거한다.
- 100명 이상의 burst가 들어와도 무제한 queue나 task 생성으로 프로세스가 무너지지
  않도록 bounded admission을 적용한다.
- disconnect, process crash, commit race에서도 중복 dialogue commit을 막는다.
- text 확정과 media 후처리를 분리해 output_ready 지연을 줄인다.
- 기존 endpoint와 event 이름을 유지해 단계적으로 배포하고 환경 변수 하나로 새 요청을
  worker 경로로 되돌릴 수 있게 한다.
- iOS가 terminal event를 기준으로 화면, retry와 음성 상태를 관리하게 한다.

### 4.2 제외 범위

- 부하 시험, 용량 인증과 “100명 동시 생성 지원” 선언
- SSE Gateway 또는 streaming-gateway로 public chat SSE 이전
- Redis, NATS나 PostgreSQL 기반 분산 semaphore
- 전체 저장소 계층의 async 전환
- assessment 모델, prompt 품질 또는 전체 history truncation 정책 변경
- legacy generation worker와 PostgreSQL draft NOTIFY 즉시 삭제
- assessor/final writer/user-final-message의 inline 전환
- WebSocket 전환

## 5. 검토한 접근법

### 5.1 기존 worker 경로만 확장

worker replica와 max_in_flight를 늘리고 PostgreSQL polling/NOTIFY를 튜닝하는 방식이다.
변경 폭은 작지만 queue wait, request와 무관한 background 생성, draft DB hop과
frame별 API Server DB write가 남는다. provider quota보다 worker 수가 커지면 장애가
provider 429와 재시도 폭증으로 이동할 뿐이다.

### 5.2 채택: API Server relay + chat-svc inline generation

현재 공개 경계를 유지하면서 가장 큰 지연과 부하 원인을 직접 제거한다. 기존 코드의
prompt compiler, validator, safety, repository와 provider adapter를 재사용할 수 있고,
전용 gateway를 먼저 운영해야 하는 부담도 없다.

단점은 한 client stream마다 API Server와 chat-svc 사이 연결이 하나 더 존재하고,
chat-svc process-local admission만으로는 fleet 전체 provider quota를 정확히 나눌 수
없다는 점이다. 현재 규모의 1단계에서는 replica별 예산을 보수적으로 설정해 수용한다.

### 5.3 향후: 전용 SSE Gateway와 Event Bus

연결 수가 API Server의 일반 API 자원과 충돌하거나 여러 소비자 fan-out이 필요해질 때
적합하다. 지금 도입하면 별도 배포, 인증 전달, replay store와 broker 운영이 먼저
필요하므로 구현 우선 단계에서는 선택하지 않는다.

## 6. 목표 컴포넌트 경계

### 6.1 iOS

- API Server의 POST SSE와 turn event GET만 호출한다.
- 하나의 사용자 전송 시점에 client_message_id를 만들고 terminal까지 보존한다.
- draft는 provisional UI로만 표시한다.
- output_ready 또는 failed만 성공/실패의 정본으로 처리한다.
- tts_client_id는 전달하지만 draft를 voice-service에 직접 보내지 않는다.

### 6.2 API Server

- 인증, character/run 해석, 공개 turn ledger와 소유권 검사를 담당한다.
- edge SSE connection cap을 적용한다.
- chat-svc HTTP status와 SSE frame을 검증하고 공개 payload로 정규화한다.
- accepted와 terminal에서만 ledger를 갱신한다.
- draft_delta, draft_reset, sentence마다 DB transaction을 열지 않는다.
- downstream disconnect 즉시 upstream을 닫는다.
- inline 요청을 client 없이 계속 처리하는 background recovery를 수행하지 않는다.

### 6.3 chat-svc

- client_message_id 멱등성과 run당 active turn 하나를 보장한다.
- process-local generation admission을 적용한다.
- provider native async stream을 요청 수명 안에서 소비한다.
- prompt compile, full output validation, safety와 dialogue commit을 소유한다.
- draft는 같은 SSE iterator로 직접 yield한다.
- terminal event와 후처리 outbox를 PostgreSQL에 원자적으로 기록한다.

### 6.4 Background workers

> 2026-09-03: presentation 단계는 제거되었다. 커밋 직후 in-process 발화로 대체. docs/superpowers/plans/2026-09-03-remove-presentation-worker.md 참조.

- generation worker는 execution_mode=worker인 job만 claim한다.
- assessment worker는 기존 durable assessment_jobs를 처리한다.
- presentation worker는 확정 text 이후 TTS와 video 작업을 처리한다.
- inline job의 provider text generation을 background worker가 이어받지 않는다.

## 7. 공개 HTTP와 SSE 계약

공개 endpoint는 유지한다.

~~~text
POST /api/v1/conversations/{character_ref}/messages:stream
GET  /api/v1/conversations/{character_ref}/turns/{turn_id}/events
~~~

POST body도 유지한다.

~~~json
{
  "message": "사용자 발화",
  "client_message_id": "client-generated UUID",
  "tts_client_id": "optional live voice channel"
}
~~~

성공한 POST는 X-Chat-Turn-Id를 반환한다. 생성 slot을 얻지 못한 요청은 SSE 200을 먼저
열지 않는다. chat-svc admission이 끝나고 durable accepted가 기록된 뒤에만 200과
accepted를 시작한다.

API Server ledger가 이미 만들어진 뒤 chat-svc에서 409 또는 429가 난 경우에도
X-Chat-Turn-Id를 반환한다. edge cap처럼 ledger 생성 전 거절에는 turn ID가 없을 수 있다.
SSE 응답은 text/event-stream, Cache-Control: no-cache, no-transform과
X-Accel-Buffering: no를 사용하고 ingress/proxy compression과 response buffering을
비활성화한다.

### 7.1 이벤트

| 이벤트 | durable id | 용도 |
|---|---|---|
| accepted | 있음 | 논리 turn, generation job과 현재 attempt 접수 |
| draft_delta | 없음 | 현재 attempt의 provisional 화면 text |
| draft_reset | 없음 | 해당 provisional draft 폐기 |
| sentence | 있음 | 기존 consumer 호환용 확정 segment |
| output_ready | 있음 | text 최종 commit을 뜻하는 성공 terminal |
| failed | 있음 | 현재 attempt의 실패 terminal |
| audio, video | 있음 | 후처리 호환 이벤트이며 POST SSE 완료 조건이 아님 |

accepted payload에는 generationJobId, attempt와 executionMode를 포함한다.
draft_delta에는 generationJobId, attempt, draftId, seq와 text를 포함하며 seq는 0부터
연속 증가한다. draft_reset에는 attempt, discardedDraftId와 reasonCode를 포함한다.
output_ready에는 generationJobId, attempt, turnNo와 확정 segments를 포함한다.
failed에는 generationJobId, attempt, errorCode와 retryable을 포함한다.

API Server는 허용된 event 이름과 필드만 새 JSON frame으로 인코딩한다. 내부 runId,
provider 원문 오류와 예상하지 못한 필드는 외부에 전달하지 않는다. malformed JSON,
잘못된 event ID, job/attempt 불일치나 frame 크기 초과는
UPSTREAM_PROTOCOL_ERROR로 처리한다. raw byte pass-through는 사용하지 않는다.

draft에는 SSE id를 붙이지 않는다. Last-Event-ID는 accepted, sentence,
output_ready와 failed 같은 durable event에서만 전진한다.

한 attempt에서는 accepted가 첫 business event이고 output_ready 또는 failed가 정확히
하나의 text terminal이다. sentence는 output_ready보다 먼저 온다. audio와 video는
text terminal 뒤 별도 후처리 event로 기록될 수 있지만 terminal 결과를 바꾸거나 닫힌
POST stream을 다시 열지 않는다.

inline POST stream은 output_ready 또는 failed를 전달한 직후 닫는다. 이후 후처리
event가 필요한 consumer는 turn event GET이나 기존 media API를 사용한다.

### 7.2 output_ready 의미 변경

inline 모드의 output_ready는 “검증된 character text가 dialogue 정본에 커밋됐다”는
뜻이다. TTS 파일, live voice dispatch, video 선택 또는 relationship assessment 완료를
뜻하지 않는다. 기존 consumer가 audioRefs나 videoRef의 즉시 존재를 요구하지 않도록
DTO와 문서를 함께 바꾼다.

worker rollback 모드는 기존 timing을 유지할 수 있지만, 새 iOS는 두 모드 모두
output_ready의 text만 terminal 조건으로 사용한다.

## 8. Admission과 멱등성

### 8.1 처리 순서

새 provider 호출이 필요한 POST는 다음 순서로 처리한다.

1. API Server가 인증, turn 소유권과 edge stream capacity를 확인한다.
2. chat-svc가 run과 client_message_id의 기존 generation job을 조회한다.
3. 이미 READY이면 provider slot 없이 기존 output_ready를 replay한다.
4. 현재 attempt가 active이면 409 GENERATION_IN_PROGRESS와 Retry-After를 반환한다.
5. non-retryable FAILED이면 provider slot 없이 기존 failed를 replay한다.
6. 관계 평가 backlog 정책을 확인한다.
7. bounded waiter에 진입해 process-local generation slot을 짧게 기다린다.
8. slot 획득 후 짧은 transaction에서 상태를 다시 확인하고 새 job을 만들거나
   retryable FAILED job을 다시 연다.
9. execution_mode, 증가한 attempt fence, lease와 accepted event를 같은 transaction에
   기록한다.
10. transaction commit 후 SSE 200과 accepted를 보낸다.

slot 대기 중에는 DB row lock이나 transaction을 유지하지 않는다. 2단계와 8단계 사이의
경쟁은 두 번째 transaction의 unique constraint, active-run index와 attempt fence로
해결한다. 경쟁에서 진 요청은 slot을 반환하고 기존 상태에 맞는 replay 또는 409를
반환한다.

### 8.2 동일 client_message_id

하나의 generation_jobs row가 논리 turn을 나타내고 attempts가 현재 실행 fence가 된다.

| 현재 상태 | 동일 ID POST 처리 |
|---|---|
| READY | 같은 output_ready replay |
| active | 409 + Retry-After |
| FAILED, retryable=true | 같은 row에서 attempt 증가 후 새 실행 |
| FAILED, retryable=false | 같은 failed replay |

과거 attempt event는 audit과 cursor 연속성을 위해 남긴다. 공개 POST와 GET은 현재 attempt
event만 terminal 판정에 사용한다. accepted의 attempt보다 작은 failed 또는 output_ready를
새 attempt의 terminal로 해석하지 않는다.

다른 client_message_id가 같은 run의 active turn과 겹쳐도
409 GENERATION_IN_PROGRESS를 반환한다. 같은 run의 dialogue 순서는 계속 직렬화한다.

동일 client_message_id를 다른 message text에 재사용하면
409 IDEMPOTENCY_KEY_REUSED를 반환한다. 자동 retry에서는 message 원문도 동일하게
보존한다. tts_client_id는 연결이 다시 만들어질 수 있으므로 retryable FAILED에서 새
attempt를 열 때만 최신 값으로 갱신할 수 있다.

FAILED job 뒤 다른 turn이 먼저 커밋돼 해당 job의 예약 turn_no가 더 이상
current_turn_no + 1이 아니면 과거 발화를 뒤늦게 삽입하지 않는다.
409 TURN_SUPERSEDED를 반환하고 자동 retry를 중단한다. 정상 iOS 흐름은 한 turn의
terminal 전 다음 입력을 잠그므로 이 상태는 비정상 재전송 방어선이다.

### 8.3 실행 모드

~~~text
GENERATION_EXECUTION_MODE=worker
GENERATION_EXECUTION_MODE=inline
~~~

환경 변수는 새 attempt의 실행 모드를 결정한다. attempt가 시작된 뒤에는 모드를 바꾸지
않는다. rollback 이후 retryable FAILED inline job을 동일 ID로 다시 시도할 때는 새
attempt가 worker 모드로 전환될 수 있다.

generation worker claim SQL은 execution_mode=worker를 반드시 포함한다. migration만
적용된 기존 row는 worker로 backfill한다. 모든 worker가 mode filter를 이해하기 전에는
inline flag를 켜지 않는다.

## 9. Inline 생성 수명

### 9.1 비동기 provider 경계

inline coordinator는 blocking complete_text_stream을 event loop에서 직접 호출하지
않는다. Gemini native adapter에 async streaming capability를 추가하고 provider async
iterator의 각 text chunk를 SSE event로 변환한다. 기존 동기 capability는 worker rollback
경로를 위해 유지한다.

단순히 동기 provider 호출을 무제한 thread로 넘기는 방식은 사용하지 않는다. 그런
thread는 downstream disconnect만으로 안전하게 중단되지 않고 process의 thread 수가 새
동시성 병목이 될 수 있다.

SSE response iterator가 provider iterator를 직접 소비해 자연스러운 backpressure를
만든다. 한 turn 전체를 담는 unbounded process-local queue나 subscriber hub는 만들지
않는다. 한 frame은 기존 공개 최대 frame 256 KiB보다 작아야 하며 draft chunk는 기존
7,000-byte 경계를 유지해 양 모드의 event 특성을 맞춘다.

### 9.2 DB 사용

provider 호출 전후의 짧은 operation만 DB를 사용한다.

- admission과 accepted 기록
- lease heartbeat
- 최종 dialogue commit과 terminal/outbox 기록
- 실패 또는 취소 상태 기록

provider stream을 기다리는 동안 DB connection을 checkout하지 않는다. lease는 짧은
독립 transaction으로 갱신하며 attempt fence가 달라지면 즉시 provider stream을
취소한다.

이번 단계에서 전체 repository를 async로 바꾸지는 않는다. 기존 동기 repository의 짧은
호출은 DB pool 크기와 맞춘 전용 bounded executor/capacity limiter에서 실행한다.
event loop에서 동기 DB I/O를 직접 실행하거나 호출마다 제한 없는 thread를 만들지 않는다.

### 9.3 검증과 최종 commit

provider가 정상 종료하면 다음 순서로 처리한다.

1. 전체 text를 현재 dialogue validator와 output safety policy로 검증한다.
2. 노출된 draft와 확정 text가 달라지거나 안전 대체문을 사용하면 draft_reset을 먼저
   보낸다.
3. 확정 text를 segment로 나눈다.
4. attempt fence와 run state_version을 확인하는 하나의 transaction을 시작한다.
5. user message와 character dialogue를 한 turn으로 append한다.
6. generation job을 READY로 바꾸고 committed turn/segments를 기록한다.
7. sentence event들과 output_ready event를 기록한다.
8. assessment_jobs와 presentation outbox를 같은 transaction에 기록한다.
9. commit이 성공한 뒤 sentence와 output_ready를 SSE로 보낸다.
10. generation slot을 즉시 반환한다.

inline 경로는 TEXT_COMMITTED와 PREPARING_TURN_OUTPUT에서 media를 기다리지 않고
GENERATING_TEXT에서 READY로 끝난다. presentation 상태는 generation job이 아니라 별도
outbox가 소유한다.

DB commit 여부가 불확실한 예외가 발생하면 failed를 먼저 쓰지 않는다. 짧은 재조회로
현재 attempt의 READY/output_ready를 확인한다. commit이 확인되면 output_ready가
승리하고, 확인되지 않을 때만 retryable failure로 끝낸다.

### 9.4 Draft의 보안 경계

draft_delta는 전체 validator와 output safety를 통과하기 전의 provisional text다.
따라서 화면 표시 외의 side effect에 사용할 수 없다.

- dialogue history에 저장하지 않는다.
- assessment 입력으로 사용하지 않는다.
- TTS나 video 요청에 사용하지 않는다.
- analytics에 원문을 기록하지 않는다.
- reset 또는 terminal 시 확정 segments로 교체한다.

이 선택은 TTFT를 얻는 대신 최종 검증에서 거부될 text가 잠시 화면에 보일 수 있다는
잔여 위험을 가진다. 이 위험을 허용할 수 없게 되면 token draft가 아니라 서버가
검증한 sentence만 노출하는 별도 정책으로 전환해야 한다.

## 10. Disconnect, 실패와 복구

### 10.1 최종 commit 전 disconnect

API Server는 downstream response가 닫히면 chat-svc upstream을 즉시 닫는다. chat-svc
response iterator의 cancellation은 provider async iterator까지 전파된다.

chat-svc는 다음 cleanup을 bounded, shielded operation으로 수행한다.

- provider stream close
- generation slot 반환
- 현재 attempt가 아직 미커밋이면 FAILED로 변경
- failed event에 CLIENT_DISCONNECTED와 retryable=true 기록
- lease 해제

dialogue, assessment job과 presentation outbox는 기록하지 않는다. draft는 client가
제거하며 동일 client_message_id로 다시 시도할 수 있다.

cleanup transaction도 완료하지 못하고 process가 죽으면 lease expiry가 orphan attempt를
retryable FAILED로 회수한다. lease가 만료되기 전 동일 ID POST는 active 409를 받고
Retry-After 뒤 재시도한다.

inline job을 generation worker가 claim하지 않으므로 만료 회수도 generation claim에
의존하지 않는다. admission transaction은 같은 run의 만료된 inline attempt를 먼저
INLINE_LEASE_EXPIRED, retryable=true로 CAS 전환한다. 선택적인 경량 API reaper도 같은
전이만 수행하며 provider 생성을 대신 시작하지 않는다.

### 10.2 최종 commit 후 disconnect

dialogue와 output_ready event가 이미 같은 transaction에 커밋됐다면 성공이 우선한다.
client가 event를 받지 못했어도 GET event recovery나 동일 ID POST가 기존 output_ready를
replay한다. 커밋된 turn을 CLIENT_DISCONNECTED 실패로 되돌리지 않는다.

### 10.3 Provider와 검증 실패

- provider timeout, transport 오류와 provider 429/5xx는 retryable failure로 분류한다.
- 잘못된 request/config, 반복되는 policy 거부와 명시적 non-retryable provider 오류는
  non-retryable failure로 분류한다.
- draft 노출 뒤 내부 retry가 필요하면 draft_reset(GENERATION_RETRY) 후 새 draftId를
  사용한다.
- 자동 retry는 전체 request deadline과 현재 connection 수명 안에서만 수행한다.
- client가 없는 background provider retry는 하지 않는다.

failed public payload에는 안정된 errorCode와 retryable만 노출한다. provider 응답 본문과
사용자/캐릭터 text는 로그나 public 오류에 넣지 않는다.

### 10.4 API Server recovery 변경

현행의 “client disconnect 뒤에도 background task가 GET events를 polling하며 generation을
끝까지 따라가는 방식”은 inline 모드에서 제거한다. API Server ledger는 disconnect를
한 번 기록할 수 있지만 provider 작업을 대신 기다리지 않는다.

복구의 주체는 동일 논리 turn을 가진 iOS의 짧은 GET과 POST retry다. API Server가
재시작돼도 turn ledger의 run binding과 client_message_id를 이용해 현재 chat-svc 상태를
조회할 수 있어야 한다.

### 10.5 Deadline, heartbeat와 graceful shutdown

provider 호출에는 model config의 timeout을 포함한 전체 generation deadline을 둔다.
provider가 한동안 text를 보내지 않아도 chat-svc는 DB를 쓰지 않는 SSE comment heartbeat를
주기적으로 보내고 API Server는 그대로 relay한다. ingress, API Server upstream과 iOS의
idle timeout은 heartbeat 간격보다 길어야 한다.

chat-svc 종료 시 readiness를 먼저 내리고 새 inline admission을 막는다. 진행 중인
request는 bounded grace 안에 끝낼 기회를 주고, 시간이 지나면 disconnect와 같은 규칙으로
provider를 취소하고 미커밋 attempt를 retryable failure로 만든다. API Server도 종료 시
새 stream을 막고 downstream close가 upstream close로 전파되게 한다.

## 11. 관계 평가 정책

assessment는 output_ready를 지연시키지 않는다. 새 dialogue commit transaction이
assessment_jobs를 만들고 기존 assessment worker가 turn 순서대로 반영한다.

다음 일반 대화 prompt는 최신 완료 relationship state와 현재까지 커밋된 dialogue
history를 사용한다. 직전 assessment가 아직 끝나지 않았더라도 제한적으로 다음 대화를
허용한다.

~~~text
pending assessment 0~1개: 새 일반 대화 허용
pending assessment 2개 이상: 409 ASSESSMENT_BACKLOG + Retry-After
~~~

따라서 새 turn 하나는 최대 한 turn 뒤처진 관계 상태로 생성될 수 있지만 backlog가
무제한으로 커지지는 않는다. 같은 run의 assessment projection은 엄격히 turn 순서대로
수행한다. final proposal, chapter 완료와 settlement는 필요한 모든 assessment가 끝날
때까지 기존 barrier를 유지한다.

ASSESSMENT_BACKLOG는 legacy JSON fallback 조건이 아니다. iOS는 같은
client_message_id를 유지하고 Retry-After 뒤 SSE POST를 다시 시도한다.

현재 assessment worker의 global 순차 provider 호출을 병렬화하는 작업은 첫 inline
구현 범위에 넣지 않는다. backlog가 실제로 발생하면 다음 성능 단계에서 서로 다른 run은
bounded concurrent로 처리하되 같은 run에는 하나의 assessment만 실행하도록 바꾼다.

## 12. Text와 presentation 분리

> 2026-09-03: presentation 단계는 제거되었다. 커밋 직후 in-process 발화로 대체. docs/superpowers/plans/2026-09-03-remove-presentation-worker.md 참조.

최종 text transaction은 다음 durable 작업을 함께 만든다.

- relationship assessment job
- live voice/TTS/video를 위한 presentation job

presentation worker는 확정된 segments만 읽는다. tts_client_id가 있으면 해당 server
voice channel로 발화를 보내고, 없으면 기존 audio artifact 정책을 수행한다. 어떤
경우에도 iOS가 draft를 voice-service로 중복 전송하지 않는다.

presentation job은 job_id 또는 turn identity를 멱등키로 사용한다. 재시도와 worker
reclaim이 같은 문장을 두 번 발화하거나 같은 media를 중복 생성하지 않게 기존
tts_idempotency_key와 downstream idempotency를 유지한다.

audio와 video event를 계속 durable하게 기록할 수 있지만 이미 끝난 POST SSE를 다시
열어 둘 이유는 없다.

- live voice는 tts_client_id side channel로 도착한다.
- 후속 clip은 현행 공개 follow-up API로 조회한다.
- 기존 GET events consumer는 audio/video event를 replay할 수 있다.

presentation 실패는 READY dialogue와 output_ready를 되돌리지 않는다. 별도 retry와
관측 대상으로 처리한다.

이 결정으로 text TTFT와 최종 응답 시간은 줄지만 첫 음성은 전체 text 검증과 commit을
기다린다. raw draft를 더 빨리 읽는 것보다 잘못된 대사의 중복·취소 불가능한 발화를
막는 쪽을 이번 단계의 우선순위로 둔다. live channel dispatch에는 짧은 TTL을 두어
이미 닫힌 통화 회선으로 오래 재시도하지 않는다.

## 13. 과부하와 backpressure

### 13.1 초기 보수적 기본값

부하 시험 전 첫 배포에서는 현재 provider 예산과 유사한 값을 사용한다.

~~~text
chat-svc process당 inline generation in-flight: 8
chat-svc process당 bounded waiter: 16
generation slot 대기 상한: 250ms
API Server process당 SSE 연결 상한: 100 유지
API Server upstream HTTP connection 상한: 120 유지
~~~

실제 환경 변수 이름과 validation은 구현 계획에서 확정하되, 값은 반드시 process 단위임을
문서화한다. 총 provider 동시 호출 상한은
chat-svc process 수 x process별 in-flight다. provider quota가 이보다 작으면 배포 설정을
더 낮춘다.

### 13.2 오류 구분

| 경계 | 응답 | 코드 | client 처리 |
|---|---:|---|---|
| API Server edge stream cap | 503 | CHAT_STREAM_CAPACITY_EXCEEDED | Retry-After 후 동일 ID retry |
| chat-svc generation slot | 429 | GENERATION_CAPACITY_EXCEEDED | Retry-After 후 동일 ID retry |
| 동일 run active turn | 409 | GENERATION_IN_PROGRESS | Retry-After 후 동일 ID 상태 확인/retry |
| assessment backlog | 409 | ASSESSMENT_BACKLOG | Retry-After 후 동일 ID retry |

API Server는 chat-svc의 429를 502로 바꾸지 않는다. Retry-After와 안정된 public error code를
보존한다. waiter 상한에 도달한 요청은 기다리지 않고 즉시 429를 받는다.

### 13.3 100명 이상 burst의 의미

이 구조는 100명 모두를 동시에 생성하는 구조가 아니다. 예를 들어 chat-svc 두
process에 in-flight 8을 두면 provider 호출은 최대 16개이고, 짧은 waiter를 넘은 요청은
429로 빠르게 빠진다. API Server의 101번째 연결도 현재 설정에서는 503을 받는다.

따라서 기대 결과는 다음과 같다.

- 무제한 DB queue가 쌓이지 않는다.
- 무제한 coroutine, thread와 provider request가 생성되지 않는다.
- 이미 처리 중인 stream의 TTFT와 안정성을 보호한다.
- 초과 사용자는 같은 ID로 backoff/jitter retry할 수 있다.

“터지지 않고 통제된 busy 응답을 준다”가 이번 단계의 목표다. 몇 명을 어떤 p95로
완주시키는지는 추후 부하 시험 전에는 보장하지 않는다.

### 13.4 느린 연결

API Server relay는 upstream frame 하나를 검증한 뒤 downstream에 yield하고 다음 frame을
읽는다. unbounded read-ahead buffer를 두지 않는다. frame 크기 상한과 전체 turn deadline을
적용한다. downstream이 닫히거나 write가 취소되면 upstream과 provider를 닫는다.

## 14. PostgreSQL 변경

PostgreSQL은 실시간 token transport에서 빠지지만 정본과 복구 역할은 유지한다.

### 14.1 generation_jobs

기존 논리 job row에 다음 정보를 추가하거나 명시적으로 저장한다.

- execution_mode: worker 또는 inline
- attempts: 현재 attempt/claim fence
- last_error_code
- last_error_retryable
- lease_expires_at
- committed_turn_no와 committed_segments

READY는 inline text terminal이다. inline job은 presentation이 끝날 때까지 active 상태로
남지 않는다. active-run unique index는 provider generation과 final commit 경합만 막는다.

worker claim index와 query는 execution_mode=worker를 포함한다. retryable FAILED row를
다시 열 때는 attempt를 증가시키고 이전 error field를 지운다.

### 14.2 generation_events

accepted, sentence, output_ready와 failed를 계속 저장한다. 모든 payload에 attempt를
포함해 과거 retry event와 현재 실행을 구분한다. draft_delta와 draft_reset은 inline
모드에서 저장하지 않는다.

### 14.3 presentation outbox

확정 text와 동일 transaction에서 생성되는 presentation job 저장소를 추가한다. 최소
필드는 job/turn identity, tts_client_id, status, attempts, retry time, lease와 error
classification이다. claim은 SKIP LOCKED와 lease fencing을 사용한다.

### 14.4 turn_outputs 의미

inline text terminal의 정본은 dialogue_turns, generation_jobs.committed_segments와
output_ready event다. 현재 media 결과까지 포함하는 turn_outputs는 presentation
projection으로 유지하며 presentation worker가 생성하거나 갱신한다.

따라서 inline READY job 직후에는 turn_outputs가 아직 없을 수 있다. READY이면 반드시
turn_outputs가 존재한다는 기존 조회/domain invariant를 제거하고, GET output_ready
replay는 committed_segments 또는 durable event를 사용한다. legacy worker는 기존처럼
presentation을 마친 뒤 turn_outputs를 기록할 수 있다.

### 14.5 Transaction 원칙

- admission transaction과 final transaction 사이에는 DB connection을 보유하지 않는다.
- accepted는 attempt 활성화와 같은 transaction이다.
- dialogue, READY, output_ready, assessment job과 presentation job은 하나의 final
  transaction이다.
- failed는 아직 READY가 아닌 같은 attempt에만 CAS로 기록할 수 있다.
- lease heartbeat와 cleanup은 각각 짧은 transaction이다.

## 15. API Server ledger와 relay

공개 turn ledger는 다음 정보만 durable하게 유지한다.

- member/character 소유권
- client_message_id와 X-Chat-Turn-Id
- chat-svc run/job binding
- 현재 attempt
- 마지막으로 본 durable event ID
- terminal 상태와 확정 reply 또는 failure code

DB write 시점은 admission binding, accepted와 terminal로 제한한다. sentence는
output_ready segments로 대체 가능하므로 ledger에 frame마다 반영하지 않는다.
draft_delta와 draft_reset은 절대 저장하지 않는다.

GET recovery는 ledger의 현재 attempt를 기준으로 chat-svc durable event를 요청한다.
과거 attempt terminal은 건너뛰고 현재 attempt의 output_ready 또는 failed만 public
terminal로 전달한다. cursor가 오래됐어도 READY job snapshot으로 최종 segments를
재구성할 수 있다.

API Server는 SSE event별 schema validator를 둔다. event name, required field,
generationJobId, attempt, monotonic durable id와 최대 frame 크기를 확인한 뒤 공개
payload를 다시 인코딩한다. validation은 메모리에서 수행하며 DB transaction을 요구하지
않는다.

accepted ledger write가 실패하면 client에 accepted를 노출하기 전에 upstream을 닫아
미커밋 generation을 취소한다. terminal ledger write가 실패했을 때 chat-svc의 이미
커밋된 output_ready를 되돌리지는 않는다. stream을 닫고 다음 GET 또는 동일 ID POST가
chat-svc 정본에서 terminal을 복구하게 한다.

## 16. iOS 상태 머신

### 16.1 요청 identity

Chat과 VideoCall view가 사용자 전송 시 client_message_id를 한 번 만들고 stream,
GET recovery와 모든 자동 POST retry에 같은 값을 전달한다. API helper의 기본 UUID
인자에 멱등성을 맡기지 않는다.

응답 header의 X-Chat-Turn-Id와 각 durable SSE id를 보관한다. accepted에서 현재
generationJobId와 attempt를 확정한다.

### 16.2 Parser

Foundation-only SSE decoder를 UI에서 분리한다.

- LF와 CRLF frame delimiter를 모두 처리한다.
- UTF-8 문자가 network chunk 경계에서 나뉘어도 보존한다.
- data 여러 줄을 SSE 규칙대로 결합한다.
- comment heartbeat와 알 수 없는 event를 안전하게 무시한다.
- 최대 frame 256 KiB를 넘으면 명시적 protocol failure로 종료한다.
- id를 64-bit non-negative 범위에서 검증한다.
- 종료 delimiter가 없는 마지막 frame은 버린다.

### 16.3 Draft 검증

- 새 draftId의 첫 delta는 seq=0이어야 한다.
- 같은 draftId의 정확한 다음 seq만 append한다.
- 이미 본 seq는 중복으로 무시한다.
- seq gap, reset 없는 draftId 교체나 attempt 불일치가 발생하면 provisional UI를
  지우고 terminal recovery만 기다린다.
- matching discardedDraftId의 draft_reset만 현재 draft를 지운다.
- output_ready가 오면 provisional text 전체를 확정 segments로 교체한다.

### 16.4 Terminal과 retry

SSE EOF 자체는 성공이 아니다. draft 문장이 하나 이상 보였어도 output_ready가 없으면
provisional UI를 모두 제거한다.

1. X-Chat-Turn-Id가 있으면 마지막 durable ID로 GET events를 짧게 확인한다.
2. output_ready를 찾으면 확정 UI를 반영하고 끝낸다.
3. retryable failed 또는 terminal 부재이면 Retry-After 또는 exponential backoff와
   jitter 뒤 같은 client_message_id로 POST한다.
4. 자동 transport retry는 유한하게 제한하고 소진되면 사용자가 다시 시도할 수 있는
   오류 UI를 표시한다.
5. non-retryable failed는 자동 retry하지 않는다.

404 또는 명시적 CHAT_STREAM_NOT_AVAILABLE만 기존 JSON API fallback 대상이다.
GENERATION_IN_PROGRESS, ASSESSMENT_BACKLOG, 429와 503은 fallback으로 우회하지 않는다.
비-200 응답 parser는 JSON error code와 Retry-After header를 함께 읽어 이 결정을
내려야 하며 status code 하나만으로 모든 409를 같은 오류로 취급하지 않는다.

### 16.5 음성

VideoCall의 draft_delta -> speakCompletedSentences/streamSpeech 경로를 제거한다.
draft는 자막 pacer에만 넣는다. 서버는 final commit 뒤 presentation job으로
tts_client_id channel에 확정 text를 한 번만 보낸다.

output_ready 뒤 음성이 아직 시작되지 않은 상태는 정상이다. 음성 실패가 text turn을
실패로 바꾸지 않는다.

## 17. 관측성

원문 message와 generated text 없이 다음 지표를 기록한다.

### chat-svc

- inline generation active, waiter와 admission rejection
- execution mode별 accepted/completed/failed
- provider/endpoint별 TTFT, total latency, chunk count와 provider 429
- disconnect cancellation과 provider close latency
- generation lease renewal failure와 expired lease recovery
- same-ID replay와 retry attempt 수
- final commit latency와 commit-race resolution
- assessment pending depth와 ASSESSMENT_BACKLOG 거절
- presentation outbox depth, age, retry와 permanent failure

### API Server

- active public streams와 edge capacity rejection
- upstream open/TTFT/terminal relay latency
- event type별 relay count
- malformed/oversized/job-attempt mismatch frame
- accepted/terminal ledger write latency
- downstream disconnect와 upstream close latency
- GET recovery 결과와 같은-ID POST retry

### iOS

- accepted, first draft와 output_ready까지의 client latency
- unexpected EOF, draft gap/reset, GET recovery와 retry 결과
- retryable status별 retry 횟수
- draft와 committed text 교체 여부

로그 correlation에는 public turn ID, generation job ID, attempt, run ID의 안전한 내부
식별자만 사용한다. 사용자 text, draft와 확정 대사는 넣지 않는다.

## 18. 검증 전략

이번 단계에서는 부하 시험을 의도적으로 제외한다.

### 18.1 chat-svc

- async provider fake로 accepted -> draft -> final commit -> output_ready 순서 검증
- draft event에서 repository와 PostgreSQL publisher가 호출되지 않는지 검증
- provider 대기 중 DB connection을 보유하지 않는지 검증
- in-flight/waiter 상한, 250ms timeout과 429 검증
- disconnect가 provider iterator를 취소하고 미커밋 job을 retryable failure로 만드는지
  검증
- disconnect와 final commit race에서 dialogue가 정확히 한 번만 기록되는지 검증
- READY/non-retryable/active/retryable 동일 ID 상태별 동작 검증
- execution_mode=inline job을 generation worker가 claim하지 않는지 검증
- output_ready가 assessment/presentation 완료보다 먼저 발생하는지 검증
- pending assessment 0~1 허용, 2 이상 409 검증
- lease expiry와 stale attempt fence 검증

### 18.2 API Server

- event schema whitelist와 내부 field 제거
- draft frame relay 중 DB session이 열리지 않는지 검증
- accepted/terminal만 ledger에 반영되는지 검증
- downstream cancel/ASGI send failure가 upstream close를 호출하는지 검증
- inline disconnect가 background recovery를 예약하지 않는지 검증
- chat-svc 429와 Retry-After를 보존하는지 검증
- edge 503, active/assessment 409를 서로 다른 code로 유지하는지 검증
- current attempt가 아닌 과거 terminal event를 무시하는지 검증

### 18.3 iOS

현재 별도 test target이 없으므로 pure parser/state machine을 위한 최소 unit test target을
추가한다.

- byte 단위 chunk, 한글 multi-byte split, LF/CRLF와 multi-line data
- 최대 frame 초과와 malformed id
- draftId/seq 정상, 중복, gap, reset과 attempt mismatch
- draft가 보인 뒤 EOF여도 성공 처리하지 않는지
- output_ready 전 provisional UI 제거와 확정 segments 교체
- 같은 client_message_id를 GET/POST retry에서 보존하는지
- 409/429/503 retry와 explicit unsupported fallback 구분
- VideoCall이 draft를 voice-service로 보내지 않는지

### 18.4 실제 provider smoke

테스트 환경의 한 run으로 다음만 수동 확인한다.

1. iOS -> API Server -> chat-svc -> Gemini native stream의 첫 draft가 도착한다.
2. output_ready가 text commit 직후 도착한다.
3. 확정 음성이 side channel로 한 번만 재생된다.
4. 중간 disconnect 시 dialogue가 추가되지 않고 같은 ID retry가 성공한다.
5. 실행 모드를 worker로 되돌리면 기존 경로가 동작한다.

이 smoke 결과로 동시 사용자 용량을 추정하거나 발표하지 않는다.

## 19. 단계적 배포와 롤백

### 단계 0: DB 호환 migration

- generation_jobs 실행 모드와 failure metadata 추가
- 기존 row를 worker로 backfill
- worker claim용 mode index 추가
- presentation outbox 추가
- inline feature는 계속 꺼 둔다.

### 단계 1: chat-svc dual mode

- 기존 worker가 execution_mode를 필터링하도록 먼저 배포한다.
- async provider capability와 inline coordinator를 배포한다.
- PostgreSQL draft listener는 worker 모드 롤백을 위해 유지한다.
- GENERATION_EXECUTION_MODE=worker로 시작한다.

### 단계 2: API Server

- event normalization과 frame별 DB write 제거를 배포한다.
- status/error mapping과 terminal-only ledger를 배포한다.
- inline disconnect의 background recovery를 mode-aware하게 끈다.
- 기존 worker SSE와도 호환되는지 contract test를 통과한다.

### 단계 3: iOS

- parser/state machine, 동일 ID retry와 terminal semantics를 배포한다.
- draft 직접 음성 발화를 제거한다.
- backend가 아직 worker 모드여도 동작하도록 event 이름은 유지한다.

### 단계 4: 수동 canary와 inline 활성화

- 단일 사용자 실제 provider smoke를 수행한다.
- 한 chat-svc 배포 단위 또는 제한된 환경에서 inline으로 전환한다.
- 오류율, provider 429, TTFT, cancellation, assessment와 presentation backlog를 확인한다.
- 이상이 없으면 새 일반 대화 attempt를 inline으로 전환한다.

### 롤백

GENERATION_EXECUTION_MODE=worker로 바꾸면 새 attempt는 기존 queue/worker 경로를 사용한다.
이미 진행 중인 inline request는 시작 시 고정된 mode로 끝내거나 disconnect로 취소한다.
READY job replay와 postprocessing은 mode와 무관하다.

rollback 기간에는 다음을 삭제하지 않는다.

- generation worker
- PostgreSQL draft NOTIFY publisher/listener
- 기존 GET durable event replay
- 동기 provider capability

legacy 제거는 inline 운영 안정화와 추후 부하 시험 뒤 별도 작업으로 한다.

## 20. 완료 조건과 잔여 위험

### 구현 완료 조건

- 일반 대화 inline 모드에서 provider draft가 PostgreSQL을 거치지 않는다.
- API Server가 draft마다 DB transaction을 열지 않는다.
- provider 호출이 request cancellation을 받고 DB connection 없이 실행된다.
- 최종 text, output_ready와 두 후처리 outbox가 원자적으로 기록된다.
- output_ready가 assessment, TTS와 video보다 먼저 도착한다.
- disconnect 전 commit은 없고 같은 ID retry가 가능하다.
- iOS는 output_ready 없는 EOF를 성공으로 처리하지 않고 draft를 발화하지 않는다.
- worker flag rollback과 양 모드 contract test가 통과한다.
- 단일 사용자 실제 provider smoke가 통과한다.

### 의도적으로 남는 위험

- API Server hop과 연결당 upstream SSE 하나는 남는다.
- process-local admission은 fleet 전체 quota를 완벽히 조정하지 않는다.
- 100개 기본 edge stream cap은 유지된다.
- prompt history 증가 비용은 별도 문제로 남는다.
- draft는 최종 검증 전 text라 잠시 잘못된 내용이 보일 수 있다.
- relationship state는 최대 한 turn 뒤처질 수 있다.
- global 순차 assessment worker 때문에 여러 run의 backlog가 생길 수 있다.
- 부하 시험 전에는 동시 사용자 수와 p95를 보장할 수 없다.

이 잔여 위험 중 connection scale이나 fleet quota가 실제 다음 병목으로 확인되면,
선행 확장형 실시간 목표 설계의 SSE Gateway와 Event Bus 단계로 이동한다.
