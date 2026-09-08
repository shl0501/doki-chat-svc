# PostgreSQL NOTIFY Draft Delta Streaming Design Decision (PR2)

- 대체됨(2026-09-07 인덱스 감사): → `2026-08-28-inline-sse-generation-design.md` 결정 1 — inline 실행 모드는 NOTIFY 경로를 쓰지 않는다(08-28은 이 경로를 08-27 gemini 문서에 귀속). 구현은 됐고 worker 롤백 모드에서만 기동, 은퇴 선언은 없음(`README.md` open). 본문은 역사 기록으로 불변. 인덱스는 `README.md`.

날짜: 2026-08-26
상태: 설계 합의 완료, 구현 계획 작성 전 사용자 리뷰 필요
선행 조건: PR1 writer plain-text 경로(Task 1-9, commit `4744296`)

## 1. 배경과 목표

현재 chat-svc는 비동기 generation job과 durable SSE를 제공한다.

```text
POST /v1/runs/{run_id}/messages → 202 {generationJobId}
GET  /v1/runs/{run_id}/events   → accepted/sentence/audio/video/output_ready/failed
```

`GET /events`는 PostgreSQL의 generation event를 `Last-Event-ID` 다음부터 조회하고,
이벤트가 없으면 0.25초마다 다시 폴링한다. 현재 첫 `sentence`는 LLM 생성과 최종
commit이 끝난 뒤에 기록되므로, 클라이언트가 첫 텍스트를 보기까지 오래 걸린다.

PR2의 목표는 다음과 같다.

- provider가 내보낸 첫 text delta를 최종 commit 전에 클라이언트에 전달한다.
- 2~3문장인 짧은 응답에서도 ChatGPT와 유사하게 delta가 도착하는 즉시 표시한다.
- delta마다 durable DB row를 생성하지 않는다.
- 기존 최종 이벤트와 재접속 복구 계약은 유지한다.
- 나중에 PostgreSQL transport를 Redis Pub/Sub으로 교체할 수 있게 경계를 분리한다.

## 2. 결정 요약

PR2는 PostgreSQL `LISTEN/NOTIFY`를 검증 전 draft의 실시간 data plane으로 사용한다.
기존 generation event table은 확정 상태와 최종 결과를 위한 durable control plane으로
유지한다.

```text
provider text delta
  → generation worker
  → DraftEventPublisher
  → PostgreSQL NOTIFY
  → API 인스턴스의 LISTEN 연결 1개
  → 인메모리 subscriber hub
  → POST SSE의 draft_delta

accepted/sentence/audio/video/output_ready/failed
  → generation_events INSERT
  → POST SSE 또는 기존 GET SSE
```

핵심 결정은 다음과 같다.

- `draft_delta`와 `draft_reset`은 PostgreSQL row로 저장하지 않는다.
- `accepted`, `sentence`, `audio`, `video`, `output_ready`, `failed`는 지금처럼 DB에
  저장한다.
- 신규 클라이언트는 `POST /messages:stream`으로 메시지를 접수하면서 SSE를 받는다.
- 기존 `POST /messages`와 `GET /events`는 변경하지 않고 호환성과 durable 복구에
  사용한다.
- PostgreSQL 구현은 `DraftEventPublisher` 경계 뒤에 두어 Redis로 교체할 수 있게 한다.

PostgreSQL `LISTEN/NOTIFY`도 경량 publish/subscribe이지만, 별도 Redis 인프라를
도입하지 않고 현재 PostgreSQL을 transport로 재사용한다는 의미에서 선택한다.

## 3. HTTP 연결 계약

### 3.1 신규 최초 연결

신규 클라이언트는 다음 endpoint를 사용한다.

```http
POST /v1/runs/{run_id}/messages:stream
Accept: text/event-stream
Content-Type: application/json

{
  "userMessage": "오늘은 뭐 했어?",
  "clientMessageId": "client-msg-123",
  "ttsClientId": null
}
```

요청 body, 인증, 입력 safety, idempotency 의미론은 기존 `POST /messages`와 같다.
성공 응답은 202 JSON이 아니라 200 `text/event-stream`이다. 브라우저의 native
`EventSource`는 POST를 지원하지 않으므로 클라이언트는 `fetch`와 streaming body
reader로 SSE frame을 파싱한다.

서버는 다음 순서로 요청을 처리한다.

1. run 소유권과 요청 형식을 검증한다.
2. API 프로세스의 subscriber hub에 해당 `runId` queue를 먼저 등록한다.
3. 기존 message intake를 호출하여 generation job과 durable `accepted`를 만든다.
4. 저장된 `accepted`를 숫자형 SSE ID와 함께 먼저 전달하고 durable polling을 시작한다.
5. 반환된 `generationJobId`와 일치하는 live event만 queue에서 전달한다.
6. 처리 실패 시 queue를 해제하고 일반 HTTP 오류를 반환한다.

subscriber를 enqueue보다 먼저 등록하므로, 빠른 worker가 job을 즉시 claim하더라도 첫
delta를 잃지 않는다. job ID를 알기 전 queue에 들어온 이벤트는 보관하고, intake가
반환된 뒤 job ID로 필터링한다.

### 3.2 재접속과 구버전 클라이언트

연결이 끊기면 generation을 취소하지 않는다. 클라이언트는 신규 POST를 반복하지 않고
기존 endpoint에 재접속한다.

```http
GET /v1/runs/{run_id}/events
Last-Event-ID: 41
Accept: text/event-stream
```

GET SSE는 durable event만 재생한다. 연결이 끊긴 동안의 draft delta는 복구하지 않지만,
최종 `sentence`, `audio`, `video`, `output_ready`, `failed`는 복구한다. 따라서 재접속한
화면은 일부 draft를 이어 붙이지 않고, `output_ready`가 올 때까지 대기한 뒤 확정본으로
교체한다.

구버전 클라이언트는 기존 `POST /messages`와 `GET /events`를 계속 사용한다. 서버는
이 endpoint의 계약을 변경하지 않으며, 구버전 클라이언트는 draft를 받지 않고 현재와
동일하게 확정 이벤트만 받는다.

## 4. SSE 이벤트 계약

### 4.1 durable event와 ephemeral event의 ID

- DB에 저장된 이벤트는 현재와 동일한 숫자형 SSE `id`를 사용한다.
- `draft_delta`와 `draft_reset`에는 SSE `id`를 넣지 않는다.
- 클라이언트는 마지막 숫자형 durable ID만 `Last-Event-ID`로 사용한다.
- draft의 순서와 유실 여부는 SSE ID가 아니라 `draftId + seq`로 판별한다.

ephemeral event에 durable cursor처럼 보이는 ID를 붙이지 않음으로써, GET 재접속 시
존재하지 않는 DB event ID를 보내는 문제를 방지한다.

### 4.2 `draft_delta`

한 provider text delta 또는 NOTIFY 크기 제한에 맞게 분할된 delta 조각을 나타낸다.
delta 크기는 토큰, 글자, 단어, 문장 경계와 일치하지 않는다. 빈 문자열은 발행하지
않는다.

```text
event: draft_delta
data: {
  "generationJobId": "gen_123",
  "runId": "run_123",
  "turnNo": 3,
  "draftId": "draft_7f...",
  "seq": 0,
  "text": "안녕"
}
```

- `draftId`는 provider 생성 시도마다 새로 만든다.
- `seq`는 `draftId` 안에서 0부터 1씩 증가한다.
- 클라이언트는 같은 `draftId`의 text를 seq 순서대로 이어 붙인다.
- HTTP read 한 번에 여러 SSE frame이 들어올 수 있으므로, read 단위가 아니라 SSE
  frame 단위로 파싱한다.
- 첫 수신 seq가 0보다 크거나 중간 seq가 빠지면 현재 draft를 폐기하고 durable 최종
  이벤트를 기다린다.

문자 offset은 계약에 포함하지 않는다. Python의 Unicode code point 길이와
JavaScript의 UTF-16 code unit 길이가 emoji 등에서 다르기 때문이다.

### 4.3 `draft_reset`

현재 draft를 더 이상 신뢰할 수 없음을 나타낸다.

```text
event: draft_reset
data: {
  "generationJobId": "gen_123",
  "runId": "run_123",
  "turnNo": 3,
  "discardedDraftId": "draft_7f...",
  "reasonCode": "GENERATION_RETRY"
}
```

공개 `reasonCode`는 다음 값만 사용한다.

- `GENERATION_RETRY`는 provider 실패 등으로 새 생성 시도를 시작했음을 의미한다.
- `WORKER_RECLAIMED`는 lease 만료 후 다른 worker가 job을 다시 처리했음을 의미한다.
- `STREAM_GAP`은 listener 장애, seq 유실 또는 subscriber queue overflow가 발생했음을
  의미한다.
- `OUTPUT_REJECTED`는 최종 commit gate가 출력을 거부했음을 의미한다.

새 `draftId`의 seq 0이 도착하면 클라이언트는 이전 draft를 지우고 새 draft를 시작한다.
`STREAM_GAP` 이후에는 같은 draft의 delta를 더 붙이지 않고 terminal event를 기다린다.

### 4.4 최종 이벤트

- `output_ready`가 최종 확정본이다. 클라이언트는 화면의 draft를
  `output_ready.segments`로 항상 교체한다.
- `failed`가 도착하면 현재 draft를 폐기하고 오류 상태를 표시한다.
- draft를 지원하는 클라이언트는 텍스트 표시를 위해 `sentence`를 중복 append하지
  않는다. `sentence`는 구버전 클라이언트와 durable 문장 계약을 위해 유지한다.

정상 경로는 다음과 같다.

```text
accepted(id 있음)
→ draft_delta(draftId=A, seq=0..N, id 없음)
→ sentence × 2~3(id 있음)
→ audio/video(id 있음)
→ output_ready(id 있음)
```

## 5. 서버 구성 요소와 데이터 흐름

### 5.1 transport 경계

generation worker는 PostgreSQL 세부 구현을 직접 알지 않는다. worker 내부의
`DraftDeltaEmitter`가 `draftId`와 다음 seq를 소유하고 payload 제한에 맞게 text를
분할한 뒤, 다음 역할의 port를 호출한다.

```text
DraftEventPublisher.publish(event)
```

PR2의 adapter는 PostgreSQL NOTIFY를 사용한다. 향후 Redis로 이관할 때 worker와 HTTP
계약은 유지하고 publisher와 subscriber adapter만 교체한다.

### 5.2 PostgreSQL publisher

- 모든 draft event는 하나의 고정 channel을 사용한다.
- payload에는 event type, job ID, run ID, turn 번호, draft ID, seq, text를 넣는다.
- `NOTIFY`는 transaction commit 이후 전달되므로, publish는 autocommit 또는 매우 짧은
  독립 transaction으로 실행한다.
- 직렬화된 UTF-8 JSON payload는 안전 여유를 포함해 7,000 bytes 이하로 제한한다.
- payload가 제한을 넘으면 `DraftDeltaEmitter`가 text를 Unicode 문자 경계를 보존하여
  나누고 각 조각에 연속된 seq를 부여한다. publisher는 완성된 event의 seq를 변경하지
  않는다.
- 원문 text를 운영 로그에 남기지 않는다.

channel을 run마다 만들지 않는 이유는 동적인 LISTEN 등록과 해제, connection churn을
피하기 위해서이다.

### 5.3 API listener hub

- API 인스턴스마다 PostgreSQL LISTEN 전용 연결을 정확히 1개 둔다.
- listener는 애플리케이션 lifespan에서 시작하고, 연결이 끊기면 backoff를 적용해
  재연결한다.
- 수신 payload를 검증한 뒤 `runId`에 등록된 bounded subscriber queue로 전달한다.
- API replica는 모두 같은 channel을 수신하지만, 각 인스턴스는 자신의 로컬 SSE
  subscriber에게만 전달한다.
- subscriber가 없는 event는 저장하지 않고 버린다.

subscriber queue는 연결당 최대 128개 event를 보관한다. queue가 가득 차면 오래된
delta를 억지로 이어 붙이지 않고 해당 stream을 `STREAM_GAP` 상태로 전환한다. 이후
draft 전송을 중단하되 durable terminal event 전달은 계속한다.

### 5.4 durable event 조회

신규 POST SSE도 draft 이외의 이벤트는 기존 generation event 저장소에서 읽는다.
현재 0.25초 polling 주기는 유지하며 0.05초로 낮추지 않는다. 첫 delta는 NOTIFY가
담당하므로 DB polling 주기를 줄여 TTFT를 개선할 필요가 없다.

POST SSE는 subscriber queue와 durable polling을 함께 기다리되, 대기 중인 draft를
먼저 전달한다. terminal event가 확인되면 해당 job의 draft 수신을 중단하고 늦게 도착한
NOTIFY를 버린 뒤 terminal을 전달하고 연결을 닫는다. 따라서 `output_ready` 또는
`failed` 뒤에 `draft_delta`가 전달되지 않는다. 이 과정에서 유실된 마지막 draft 조각은
`output_ready`의 확정본으로 대체되므로 최종 화면의 정확성에는 영향을 주지 않는다.

최종 이벤트 저장과 NOTIFY 전달은 하나의 분산 transaction으로 묶지 않는다.
draft transport 장애가 발생해도 worker는 generation, dialogue commit,
`output_ready` 또는 `failed` 기록을 계속 수행한다.

## 6. 장애 및 수명주기 계약

- 클라이언트 disconnect는 generation job을 취소하지 않는다.
- worker의 NOTIFY 실패는 generation job을 실패시키지 않는다.
- API listener 장애가 발생하면 현재 subscriber에게 `draft_reset(STREAM_GAP)`을
  전달하고 durable final 대기 상태로 전환한다.
- API 프로세스가 종료되면 연결된 draft는 유실되지만, 클라이언트는 GET SSE로
  최종 결과를 복구한다.
- 동일한 `clientMessageId`를 POST stream으로 다시 접수하여 draft를 복구하지 않는다.
  초기 POST 연결이 끊어졌다면 GET recovery를 사용한다.
- 명시적인 generation cancel API는 PR2 범위에 포함하지 않는다.

listener를 시작하지 못한 API 인스턴스는 `/messages:stream` 요청에 503
`DRAFT_STREAM_UNAVAILABLE`을 반환한다. 기존 `POST /messages`와 `GET /events`는
PostgreSQL repository가 정상인 한 계속 제공한다.

## 7. 검토한 대안과 트레이드오프

### 7.1 기존 SSE 재사용 + delta INSERT 단순화안

개발 공수를 줄이기 위해 다음 안을 검토했다.

```text
provider delta
→ generation_events INSERT(draft_delta)
→ GET /events polling
→ SSE
```

이 안은 현재 repository, event ID, Last-Event-ID를 재사용하며 draft replay도
지원한다. 그러나 다음 비용 때문에 PR2 채택안에서 제외한다.

- 응답 하나마다 수십 건의 transaction, WAL, index 갱신이 발생한다.
- 생성량에 비례해 table churn과 autovacuum 부담이 증가한다.
- 0.05초 polling은 활성 SSE 연결당 초당 20회의 조회를 만든다.
- polling 간격만큼 TTFT가 늘고 delta가 한꺼번에 보일 수 있다.
- 검증 전 텍스트가 terminal 시점까지 DB에 저장된다.

현재 동시 generation 수가 작으면 당장 장애가 날 정도는 아닐 수 있지만, 불필요한
write amplification을 핵심 data plane으로 고정하지 않는다. 이 안은 장애 시 fallback
구현으로도 사용하지 않는다. 장애 시에는 durable final만 제공한다.

### 7.2 PostgreSQL NOTIFY 채택안

NOTIFY도 delta마다 PostgreSQL command와 transaction commit이 필요하다. 따라서
무제한 규모의 메시지 broker로 보지 않는다. 다만 durable row, index 갱신, row 삭제,
autovacuum이 없으며 현재 응답 길이와 동시 실행 수에서는 별도 인프라 없이 낮은 TTFT를
제공할 수 있다.

추가 구현 비용은 publisher port, listener lifecycle, subscriber registry,
backpressure 처리, 신규 POST SSE 계약이다. 이 비용을 수용하는 대신 delta DB write와
고빈도 polling을 제거한다.

### 7.3 Redis Pub/Sub

Redis Pub/Sub은 draft의 ephemeral 의미론과 가장 잘 맞고 replica fan-out과 처리량도
PostgreSQL NOTIFY보다 낫다. 그러나 Redis 배포, 연결 관리, 모니터링이라는 운영
의존성이 새로 생긴다. PR2에서는 PostgreSQL NOTIFY로 계약과 부하를 먼저 검증하고,
규모가 커지면 같은 transport 경계에서 Redis Pub/Sub으로 교체한다.

### 7.4 Redis Streams

Redis Streams는 delta replay와 cursor를 제공하지만, consumer group, trim, retention,
중복 소비를 관리해야 한다. durable 최종 복구는 이미 generation event table이
담당하므로, 여러 독립 consumer가 draft를 재처리해야 하는 요구가 생기기 전에는
사용하지 않는다.

| 항목 | delta INSERT | PostgreSQL NOTIFY | Redis Pub/Sub | Redis Streams |
|---|---|---|---|---|
| draft 저장 | terminal 전까지 저장한다 | 저장하지 않는다 | 저장하지 않는다 | trim 전까지 저장한다 |
| draft replay | 지원한다 | 지원하지 않는다 | 지원하지 않는다 | 지원한다 |
| PostgreSQL 부하 | write와 poll이 크다 | command와 notify 전달이 발생한다 | final event만 사용한다 | final event만 사용한다 |
| 신규 인프라 | 필요하지 않다 | 필요하지 않다 | Redis가 필요하다 | Redis가 필요하다 |
| 구현 공수 | 가장 작다 | 중간이다 | 중간이며 운영 작업이 추가된다 | 가장 크다 |
| 확장성 | 낮다 | 현재 규모에 적합하다 | 높다 | 높지만 관리가 복잡하다 |

## 8. Redis 이관 기준

다음 중 하나가 관측되면 PostgreSQL adapter를 Redis Pub/Sub adapter로 교체한다.

- `pg_notification_queue_usage()`가 지속적으로 증가한다.
- NOTIFY publish 또는 provider first delta부터 SSE yield까지의 p95가 제품 목표를
  지속적으로 초과한다.
- API replica 수 증가로 모든 replica가 모든 NOTIFY를 수신하는 비용이 유의미해진다.
- generation 동시 실행 수를 올릴 때 PostgreSQL command 처리량이 병목이 된다.
- 다른 기능에서도 Redis가 도입되어 추가 운영 비용이 사실상 사라진다.

Redis 이관 시 클라이언트의 endpoint와 SSE event 계약은 변경하지 않는다.

## 9. 측정과 검증

서버는 다음 시각과 수량을 측정한다.

- message accepted 시각을 기록한다.
- worker claim 시각을 기록한다.
- provider first text delta 시각을 기록한다.
- first NOTIFY publish 완료 시각을 기록한다.
- API first NOTIFY 수신 시각을 기록한다.
- first `draft_delta` SSE yield 시각을 기록한다.
- `output_ready` 시각을 기록한다.
- publish 실패, listener reconnect, seq gap, queue overflow 횟수를 기록한다.
- PostgreSQL notification queue 사용률을 기록한다.

핵심 지표는 end-to-end TTFT와 provider first delta부터 SSE first delta까지의 p50,
p95, p99이다.

테스트는 다음 계약을 검증한다.

- subscriber 등록이 job enqueue보다 먼저 완료된다.
- provider delta가 같은 순서의 `draft_delta` SSE frame을 만든다.
- draft event에는 SSE ID가 없고 durable event에는 숫자형 ID가 있다.
- 7,000-byte 제한을 넘는 payload가 Unicode를 깨뜨리지 않고 분할된다.
- listener가 하나의 API 프로세스에서 연결 수와 무관하게 1개만 생성된다.
- 다른 run과 job의 event가 subscriber에게 전달되지 않는다.
- seq gap, queue overflow, listener reconnect가 draft를 폐기하고 final 대기로 전환한다.
- terminal event 뒤에는 같은 job의 draft가 전달되지 않는다.
- disconnect 이후 GET SSE가 `output_ready` 또는 `failed`를 복구한다.
- NOTIFY publish 실패가 최종 generation을 실패시키지 않는다.
- 구버전 POST와 GET SSE 계약이 변경되지 않는다.
- PostgreSQL integration test가 실제 LISTEN/NOTIFY 전달과 순서를 검증한다.

## 10. 범위 제외

- Redis adapter 구현은 PR2에 포함하지 않는다.
- draft delta의 durable replay는 지원하지 않는다.
- output safety 소형 모델 도입은 포함하지 않는다.
- generation cancel API는 포함하지 않는다.
- TTS와 VOD 계약은 변경하지 않는다.
- provider delta를 문장이나 고정 글자 수로 재분할하지 않는다. PostgreSQL payload 제한을
  넘을 때만 기술적으로 분할한다.
