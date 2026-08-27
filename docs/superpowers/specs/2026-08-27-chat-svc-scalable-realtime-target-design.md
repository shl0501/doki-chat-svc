# chat-svc 확장형 실시간 아키텍처 목표 설계

- 작성일: 2026-08-27
- 상태: 목표 설계 승인, 구현 보류
- 단기 적용 목표: 1,000개 활성 채팅 세션
- 장기 용량 목표: 10,000개 활성 채팅 세션
- 관련 서비스: `relationship-quest-chat`, `api-server`, `api-service`, `streaming-gateway`

## 1. 결정 요약

클라이언트 통신은 다음 역할 분리를 유지한다.

```text
클라이언트 → 서버 발화: HTTP POST
서버 → 클라이언트 대화 이벤트: SSE
영상·음성 송출: WebRTC
```

SSE를 WebSocket으로 변경하지 않는다. 현재 병목은 SSE 프로토콜이 아니라 PostgreSQL을
실시간 전달 경로로 사용하는 방식, 연결별 upstream 프록시, 고정된 worker 동시성,
assessment barrier, 단일 장애 도메인이다.

장기 목표 구조는 연결, 세션 조정, 생성, 평가, 미디어 전달을 독립 런타임으로 분리하고
durable Event Bus로 연결한다. 단기 1,000 세션 단계에서는 공개 HTTP/SSE 계약과 PostgreSQL
정본을 유지한 채 polling 제거, bounded buffering, 생성 보호, worker 확장을 먼저 적용한다.

## 2. 전제와 용량 모델

`동시 사용자`는 로그인 수가 아니라 실제로 세션에 진입해 채팅하는 사용자 수를 뜻한다.
평균 발화 간격을 15초로 가정한다.

| 단계 | 활성 세션 | 기준 발화량 | 시험 burst |
|---|---:|---:|---:|
| 단기 | 1,000 | 약 67 TPS | 150 TPS |
| 장기 | 10,000 | 약 667 TPS | 1,500 TPS |

평균 생성 시간이 15초이면 필요한 provider 동시 생성 수는 각각 약 1,000개와 10,000개다.
이 수치는 chat-svc 확장만으로 달성할 수 없다. AI provider의 RPM, TPM, 동시 요청 쿼터,
TTFT, 비용을 별도의 출시 조건으로 검증한다.

초기 SLO는 다음과 같이 둔다.

- 발화 접수 p95: 150ms 이하
- chat-svc 내부 interactive queue wait p95: 100ms 이하
- 첫 text delta p95: 1.5초 이하
- 확정 발화의 api-service 전달 p95: 100ms 이하
- SSE live event delivery lag p95: 100ms 이하
- interactive queue hard wait: 2초 이하

영상이 실제 재생되기 시작하는 시간은 api-service와 streaming-gateway 시간을 합쳐 별도
end-to-end SLO로 관리한다.

## 3. 현행 평가

현행은 데이터 정합성과 장애 후 복구를 우선한 초기 운영 설계다. 다음 기반은 유지한다.

- PostgreSQL generation job과 append-only generation event
- lease, `SKIP LOCKED`, CAS 기반 worker 복구
- `client_message_id` 기반 멱등성
- API와 generation worker의 프로세스 분리
- assessment outbox와 별도 worker
- durable SSE cursor와 재접속 복구
- provider, TTS, media adapter 경계

장기 목표와 충돌하는 부분은 다음과 같다.

1. api-server의 SSE 기본 동시 연결 상한은 프로세스당 100이다.
2. api-server는 클라이언트 연결마다 chat-svc upstream SSE를 하나 더 연다.
3. draft delta는 PostgreSQL `LISTEN/NOTIFY`로 보내고, durable event는 각 SSE 연결이
   0.25초마다 PostgreSQL을 조회한다.
4. draft delta publish도 짧은 PostgreSQL transaction과 `pg_notify`를 매번 사용한다.
5. generation worker 기본 동시 job은 프로세스당 8개다.
6. assessment worker는 batch를 claim하지만 실제 provider 호출은 순차 처리한다.
7. finalize는 assessment 진행 상태를 최대 10초 polling한 뒤 timeout될 수 있다.
8. api-server 운영 entrypoint가 `uvicorn --reload`를 사용한다.
9. 단일 EC2의 CPU, 네트워크, 디스크와 장애 도메인을 모든 컨테이너가 공유한다.

현행은 잘못된 설계가 아니라 100명 이하의 초기 전제에는 적합한 설계다. 1,000~10,000
활성 세션 목표에는 실시간 data plane과 실행 단위를 추가로 분리해야 한다.

## 4. 목표 서비스 경계

```text
Client
  ├─ POST /turns ───────────────▶ api-server / Command API
  ├─ GET /events (SSE) ─────────▶ SSE Gateway
  └─ WebRTC ────────────────────▶ api-service / streaming-gateway

Command API
  └─ durable turn.requested ────▶ Event Bus

Event Bus
  ├─▶ Session Coordinator
  ├─▶ Generation Workers
  ├─▶ Assessment Workers
  ├─▶ Delivery Workers ─────────▶ api-service
  └─▶ SSE Gateway ──────────────▶ Client

PostgreSQL: session, turn, 확정 문장, 최종 상태, outbox 정본
Redis: session lease, rate limit, 짧은 SSE replay window
```

### 4.1 api-server

- 사용자 인증, 상품 정책, 권한 확인, BFF 역할을 유지한다.
- 단기에는 기존 SSE URL을 유지하고 내부 relay를 사용할 수 있다.
- 장기에는 장시간 SSE 연결을 전용 Gateway로 라우팅하고 api-server 일반 API와 격리한다.

### 4.2 SSE Gateway

- SSE 연결, heartbeat, 권한 확인, bounded connection buffer를 담당한다.
- Event Bus event를 받아 DB polling 없이 client로 전달한다.
- `Last-Event-ID` 재접속 시 Redis replay window를 먼저 사용하고, 오래된 cursor는 PostgreSQL
  turn snapshot으로 복구한다.
- 느린 client가 buffer 상한을 넘으면 연결을 종료하고 재접속을 요구한다.
- business rule, LLM 호출, assessment를 수행하지 않는다.

### 4.3 Session Coordinator

- 같은 session의 turn 순서를 직렬화한다.
- client는 `output_ready` 또는 terminal failure 전까지 다음 입력을 잠근다.
- 서버도 client를 신뢰하지 않고 session당 active turn을 하나로 제한한다.
- 같은 `client_request_id` 재전송은 기존 turn을 반환하고, 다른 발화가 active turn과
  겹치면 `409 GENERATION_IN_PROGRESS`로 거절한다.
- 서로 다른 session은 완전히 병렬 처리한다.

### 4.4 Generation Workers

- provider token stream을 소비하고 draft delta를 발행한다.
- 답변 전체를 기다리지 않고 안정적으로 닫힌 문장부터 `utterance.ready`로 확정한다.
- provider/model별 bulkhead와 concurrency budget을 적용한다.
- first delta 이전 실패만 제한적으로 한 번 재시도한다.
- 일부 delta가 전달된 뒤에는 무음 재시작하지 않고 명시적 실패 또는 reset event를 발행한다.

### 4.5 Assessment Workers

- interactive generation과 별도 queue 및 concurrency budget을 사용한다.
- assessment가 늦거나 실패해도 사용자 turn의 `COMPLETED`를 되돌리지 않는다.
- settlement가 평가 결과를 필요로 하면 별도 `ASSESSMENT_PENDING` 상태와 product UX로
  표현하며 interactive response slot을 점유하지 않는다.

### 4.6 Delivery Workers

- 확정된 `utterance.ready`를 api-service에 전달한다.
- `utterance_id`를 멱등키로 사용한다.
- retry, TTL, session 종료 시 cancellation, playback ack를 관리한다.
- generation worker는 outbox에 확정 발화를 기록한 뒤 media 전달 책임에서 벗어난다.

## 5. SSE 결정

### 5.1 WebSocket으로 변경하지 않는 이유

- 대화 event는 server-to-client 단방향이다.
- client-to-server 사용자 발화는 멱등성과 일반 HTTP 관측성이 좋은 POST가 적합하다.
- 영상·음성의 양방향 실시간 transport는 이미 WebRTC가 담당한다.
- WebSocket은 재연결, 인증 갱신, load balancer stickiness, connection state, backpressure,
  mobile client 구현을 새로 설계하게 하지만 현재 DB polling과 generation capacity를
  해결하지 않는다.

WebSocket은 향후 하나의 full-duplex control channel에서 매우 높은 빈도의 client event를
주고받아야 한다는 별도 요구가 생길 때만 다시 검토한다.

### 5.2 단기 1,000 세션 SSE

공개 HTTP 계약을 유지하고 내부 구현만 개선한다.

1. durable generation event 저장 후 wake-up notification을 발행한다.
2. 정상 연결의 0.25초 polling을 제거한다.
3. DB 조회는 최초 연결, `Last-Event-ID` 복구, notification gap, 최종 snapshot 확인에만 쓴다.
4. draft delta를 20~50ms 단위로 coalesce한다.
5. subscriber queue를 bounded로 유지하고 overflow 시 `STREAM_GAP`으로 전환한다.
6. api-server stream cap과 upstream HTTP pool을 300, 1,000 순서로 단계적으로 올린다.
7. 운영 entrypoint에서 `--reload`를 제거한다.

PostgreSQL `LISTEN/NOTIFY`는 1,000 세션 시험의 중간 transport로 사용할 수 있다. 하지만
draft chunk당 transaction과 broadcast가 PostgreSQL에 집중되므로 10,000 세션 목표의 최종
transport로 보지 않는다.

### 5.3 장기 10,000 세션 SSE

- SSE Gateway를 api-server와 분리해 독립 replica/fleet로 운영한다.
- low-latency ephemeral delta와 durable consumer를 지원하는 Event Bus를 사용한다.
- 목표 구현은 NATS JetStream이고, 초기 adapter는 Redis Pub/Sub/Streams가 될 수 있다.
- event contract와 publisher/subscriber port는 broker에 독립적으로 유지한다.
- PostgreSQL은 실시간 fan-out이 아니라 durable replay와 정본 저장에 집중한다.

## 6. 이벤트와 저장 원칙

### 6.1 Ephemeral fast path

- `generation.delta`
- `generation.reset`
- transient progress event

이벤트를 20~50ms 단위로 coalesce하고 Event Bus와 짧은 Redis replay window에 둔다. 모든
token delta를 PostgreSQL row로 저장하지 않는다.

### 6.2 Durable path

- `turn.requested`
- `utterance.ready`
- `turn.completed`
- `turn.failed`
- `turn.cancelled` (session 종료, 운영 취소, timeout 같은 system cancellation에만 사용)
- `assessment.requested/completed/failed`
- `media.playback.ack`

상태 변경과 outbox insert를 같은 PostgreSQL transaction에 넣는다. publisher가 장애를
겪어도 outbox relay가 복구 후 재발행한다.

### 6.3 식별자

- `client_request_id`: client 재시도의 동일 turn 흡수
- `session_seq`: 같은 session의 event 순서와 stale event 차단
- `utterance_id`: api-service의 중복 media 생성 차단
- `event_id`: SSE durable cursor와 `Last-Event-ID`

## 7. 과부하와 실패 정책

### 7.1 우선순위

1. interactive generation과 media 선행 작업
2. durable completion/delivery
3. assessment와 분석

assessment backlog가 interactive provider slot을 소비하지 못하게 bulkhead를 분리한다.

### 7.2 부하 단계

- 0~70%: 기본 context와 model 사용
- 70~85%: assessment 소비율 축소
- 85~95%: 허용된 범위에서 context/output token 축소 및 빠른 model 전환
- 95% 이상: 기존 active stream을 보호하고 새 turn을 짧은 retry signal로 빠르게 실패

무제한 queue는 허용하지 않는다. 빠른 응답이 핵심이므로 긴 대기는 실패보다 나쁘다.

### 7.3 장애 동작

- worker 종료: durable event redelivery와 멱등키로 복구
- api-service 장애: Delivery Outbox retry, TTL 만료 media 폐기
- Redis 장애: live delivery 유지, 짧은 replay/rate-limit 기능 축소
- Event Bus 장애: PostgreSQL Outbox에 보관 후 복구 시 재발행
- PostgreSQL 장애: 새 turn을 빠르게 실패시키고 기존 WebRTC media 연결은 별도 유지
- client reconnect: `Last-Event-ID` 이후 durable event 재생 또는 최종 snapshot 동기화

## 8. 단계별 전환

### Phase 0. 계측과 안전화 — 3~5인주

- queue wait, provider TTFT, active SSE, delivery lag, DB pool wait, assessment lag 계측
- `uvicorn --reload` 제거
- generation queue/admission 상한
- provider concurrency budget 실제 적용
- finalize/assessment 결합 축소

### Phase 1. 1,000 활성 세션 — 7~11인주

- durable SSE polling 제거
- draft delta coalescing과 bounded buffer
- 100 → 300 → 1,000 연결 단계 부하 시험
- generation worker replica 및 provider bulkhead
- assessment worker 동시성/우선순위 분리
- notification adapter 경계와 durable replay 검증

1,000 단계의 시험 목표는 1,000 SSE, 67 TPS sustained, 150 TPS burst다. fake provider로
chat-svc/SSE 한계를 먼저 측정하고, 실제 provider 시험으로 quota와 비용을 별도 확인한다.

### Phase 2. 미디어 조기 전달 — 6~10인주

- 문장 단위 `utterance.ready`
- Delivery Outbox
- api-service 멱등 처리
- active turn lock과 `output_ready` 기반 unlock 수명주기
- playback ack와 TTL

### Phase 3. 10,000 활성 세션 — 6~9인주

- SSE Gateway fleet 분리
- RDS와 Redis 외부화
- Event Bus 고가용화
- generation/media fleet 수평 확장
- 10,000 SSE, 667 TPS sustained, 1,500 TPS burst 시험
- node 종료, broker 장애, DB failover 복구 시험

총 예상 공수는 22~35인주이며, provider quota와 api-service 계약의 불확실성을 포함한 오차
범위는 약 ±35%다.

## 9. 단일 EC2 배치 원칙

단기에는 API, SSE, generation, assessment, notification transport를 별도 container/process로
나누되 한 EC2에 둘 수 있다. 이 단계의 목적은 서비스 경계와 성능 특성 검증이다.

단일 EC2 배치를 10,000 세션의 가용성 보장 환경으로 간주하지 않는다. CPU, network,
disk와 장애 도메인이 공유되기 때문이다. 1,000 세션 단계에서도 실제 보장은 instance 크기,
provider quota, load test 결과를 통과한 범위로 제한한다.

## 10. 출시 게이트

1,000 세션 지원을 선언하기 전에 다음을 통과해야 한다.

- 1,000 SSE를 목표 시간 동안 유지
- 67 TPS sustained와 150 TPS burst에서 SLO 충족
- slow client와 reconnect storm에서 memory가 bounded
- DB polling query가 연결 수에 비례해 증가하지 않음
- provider quota와 비용 예산 확인
- assessment backlog가 interactive 응답에 영향을 주지 않음
- worker 종료와 notification 유실 후 durable final event 복구

10,000 세션 지원은 추가로 다중 node, 상태 외부화, node termination 복구를 통과한 뒤에만
선언한다.

## 11. 비목표

- 이 문서만으로 코드를 즉시 변경하지 않는다.
- SSE를 WebSocket으로 변경하지 않는다.
- chat-svc가 영상 frame을 처리하지 않는다.
- 단일 EC2에서 10,000 세션 가용성을 보장하지 않는다.
- load test 전에 SSE 상한을 10,000으로 단순 변경하지 않는다.
- generation worker 수만 늘려 provider quota 문제를 숨기지 않는다.
- 사용자 barge-in은 지원하지 않는다. active turn 동안 client 입력을 잠그고 서버도 중복
  발화를 거절한다.
