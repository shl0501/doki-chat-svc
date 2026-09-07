# chat-svc 비동기 턴 출력 오케스트레이션 설계

- 날짜: 2026-08-14
- 상태: 대체됨(2026-09-07 인덱스 감사) → `2026-08-28-inline-sse-generation-design.md`(202+`GET /events` 단일 수송 → 인라인 POST SSE), `2026-09-04-generation-pipeline-simplification-design.md`(5상태 기계·presentation 단계 제거). 본문은 역사 기록으로 불변. 인덱스는 `README.md`.

## 목표

사용자 메시지 HTTP 요청에서 긴 LLM·TTS·립싱크 처리를 분리하면서도, 사용자는 한 턴의
텍스트·음성·영상이 준비된 뒤 자연스럽게 다음 입력으로 진행하는 챕터 채팅 UX를 제공한다.

## 범위와 경계

chat-svc는 챕터 대화의 출력 오케스트레이터다. 사용자 입력, 텍스트 생성, TTS 결과,
영상/립싱크 결과, fallback 결정, 최종 턴 출력 이벤트의 정합성을 소유한다.

`tts-svc`는 텍스트 segment를 음성 asset으로 변환하고, `media-svc`는 영상 preset과
오디오 입력을 받아 립싱크 video asset을 생성한다. 두 서비스의 모델·렌더링·저장
구현은 chat-svc 범위 밖이다. Platform API는 인증·권한·프록시와 브라우저 전달을 담당하며,
출력 조합 순서를 결정하지 않는다.

## 사용자 경험

1. 사용자는 메시지를 전송하면 자신의 말풍선을 즉시 본다.
2. 클라이언트는 `GENERATING` 상태에서 입력을 비활성화하고 캐릭터 생성 중 표시를 한다.
3. chat-svc가 텍스트·음성·영상 참조를 갖춘 최종 턴 출력을 SSE로 전달한다.
4. 클라이언트는 해당 출력의 텍스트·음성·영상을 함께 표시/재생한다.
5. `READY` 이벤트 이후에만 입력을 다시 활성화한다.
6. TTS 실패는 텍스트 fallback, media 실패는 정적 preset fallback으로 완료 처리한다.

## 상태 모델

run당 활성 generation job은 정확히 하나다.

```text
PENDING
  → GENERATING_TEXT
  → TEXT_COMMITTED
  → PREPARING_TURN_OUTPUT
  → READY
  ↘ FAILED
```

- `PENDING`: 사용자 입력과 job이 같은 DB 트랜잭션으로 기록됐고 worker를 기다린다.
- `GENERATING_TEXT`: generation worker가 LLM 대화 출력을 생성한다.
- `TEXT_COMMITTED`: canonical user/character turn이 run transcript에 CAS로 반영되고 assessment
  outbox가 enqueue됐다. presentation 작업은 아직 완료되지 않았으므로 다음 사용자 입력은 막는다.
- `PREPARING_TURN_OUTPUT`: TTS 요청/결과 수집, media 립싱크 요청/결과 수집, fallback
  결정을 수행한다. 이 이름은 영상 합성만 뜻하지 않는다.
- `READY`: text, audio 참조 또는 text fallback, video 참조 또는 정적 preset fallback을
  포함한 하나의 turn output이 영속됐다.
- `FAILED`: 재시도 소진 또는 복구 불가능한 chat generation 실패다. 사용자 입력은 재시도
  안내를 통해서만 다시 허용된다.

## 영속 모델

### generation_jobs

PostgreSQL outbox/job 테이블이다.

- `job_id`, `run_id`, `turn_no`, `client_message_id`, `status`
- 입력 텍스트와 생성에 필요한 immutable context reference
- `attempts`, `available_at`, `lease_expires_at`, `created_at`, `updated_at`
- `(run_id, client_message_id)` unique constraint로 전송 재시도 멱등성을 보장한다.
- 활성 상태(`PENDING`, `GENERATING_TEXT`, `PREPARING_TURN_OUTPUT`)는 run당 하나만 허용한다.

사용자 메시지·generation job·run의 `GENERATING` 표시를 하나의 짧은 DB 트랜잭션에서
기록한다. 어떤 provider 호출도 이 트랜잭션 안에서 수행하지 않는다. 텍스트 생성 성공 뒤에는
기존 canonical turn commit과 assessment enqueue를 하나의 별도 짧은 트랜잭션에서 수행하고,
그 결과 turn number를 generation job에 기록한다.

### generation_events

SSE 재연결을 위한 append-only 이벤트 로그다.

- 단조 증가 `event_id`, `job_id`, `run_id`, `turn_no`, `event_type`, `payload`, `created_at`
- `output_ready` payload는 `turnOutputId`, ordered text segments, audio refs 또는 fallback,
  `videoRef` 또는 `presetRef`, correlation ID를 포함한다.
- `failed` payload는 안정적 error code, retryable 여부, 사용자에게 안전한 메시지를 포함한다.
- Platform API는 `Last-Event-ID` 또는 cursor를 이용해 누락분부터 재생한다.

초기 구현은 PostgreSQL poll로 새 이벤트를 읽는다. 대규모 fan-out이 필요해질 때만 Redis
pub/sub를 wake-up 최적화로 추가한다. PostgreSQL 이벤트 로그가 정본이며 Redis는 정본이 아니다.

## API 계약

### 메시지 접수

`POST /v1/runs/{runId}/messages`는 더 이상 LLM 완료를 기다리지 않는다.

요청 body는 기존 `userMessage`, `clientMessageId`를 유지한다. 응답은 HTTP `202`이다.

```json
{
  "runId": "run_01",
  "generationJobId": "gen_01",
  "status": "GENERATING"
}
```

같은 `clientMessageId` 재요청은 같은 job을 반환한다. 해당 run에 활성 job이 있으면 다른
메시지는 `409 GENERATION_IN_PROGRESS`를 반환한다. `POST /finalize`도 활성 generation job이
있으면 같은 원칙으로 거부한다.

### 출력 구독

`GET /v1/runs/{runId}/events`는 소유자에게만 SSE를 제공한다.

- `accepted`: job 접수/재구독 확인
- `output_ready`: text, audio/video 참조와 fallback 정보를 포함한 최종 턴 출력
- `failed`: 생성 실패
- keep-alive comment: 연결 유지를 위해 최대 10초마다 전송

각 event는 SSE `id`에 영속 `event_id`를 사용한다. `Last-Event-ID`를 받은 경우 그 다음
이벤트부터 재생한다. 재연결 뒤에는 `GET /v1/runs/{runId}`로 현재 상태도 조정한다.

## worker와 외부 서비스 계약

`generation-worker`는 기존 assessment worker와 별도 Compose service·별도 확장 단위다.
job claim은 lease와 `FOR UPDATE SKIP LOCKED`를 사용한다. LLM, TTS, media 호출은 모두
DB 트랜잭션 밖에서 수행한다.

```text
generation-worker
  → LLM: canonical text segments
  → run transcript CAS commit + assessment outbox enqueue
  → tts-svc: segment text + voice configuration
  ← audioRef | retryable/non-retryable failure
  → media-svc: runId, turnNo, videoPresetId, audioSegments 또는 turnAudioRef
  ← videoRef | mediaJobId then completion | failure
```

텍스트 projection은 presentation보다 먼저 수행한다. worker가 projection 뒤에 종료되면 lease를
회수한 worker는 job에 기록된 turn number와 client message ID로 이미 commit된 canonical turn을
읽어 TTS/media 단계만 재개한다. LLM 텍스트를 다시 생성하거나 assessment job을 중복 enqueue하지
않는다.

`mediaJobId` 방식일 경우 generation worker는 completion callback, durable completion event,
또는 polling adapter 중 media 팀이 제공하는 방식으로 결과를 기다린다. 이 선택은 adapter
내부 구현이며 chat-svc 상태/공개 API를 바꾸지 않는다.

TTS 및 media의 provider 동시성은 공유 전역 limiter로 관리한다. 이 limiter는 session 정본이
아니며 provider 계정·모델별 슬롯/토큰 예산을 제한한다. 대화 generation 슬롯은 assessment보다
우선한다.

## 실패와 fallback

- LLM 생성 실패: 제한 재시도 후 job `FAILED`, `failed` SSE event. 입력은 명시적 재시도
  UX에서만 재개한다.
- TTS 실패: 제한 재시도 후 해당 text segment를 `audio: null`, `audioFallback: true`로 확정한다.
- Media 실패: 제한 재시도 후 `videoRef` 대신 정적 `presetRef`를 확정한다.
- worker 종료: lease 만료 후 다른 generation worker가 job을 회수한다.
- 외부 서비스 중복 응답: `job_id`·segment index·turn number 멱등 키로 output을 한 번만 확정한다.

## 동시성·순서 보장

- 동일 run의 generation은 하나만 활성화해 사용자 입력과 캐릭터 출력 순서를 보장한다.
- canonical transcript/assessment는 `TEXT_COMMITTED`에서 진행되고, 사용자에게 보이는 최종
  출력은 `READY`의 `output_ready` event에서만 전달된다. 따라서 게임 상태와 presentation
  준비의 장애 경계가 분리된다.
- generation worker는 전역 provider limiter를 획득한 뒤 호출한다. limiter가 포화되면 job은
  `PENDING` 상태로 남고 API 프로세스는 점유되지 않는다.
- job과 event의 정본은 PostgreSQL이다. API/worker 컨테이너 수를 늘려도 lease·unique constraint·CAS로
  중복 실행과 출력 순서 역전을 방지한다.
- assessment는 text turn이 영속된 뒤 기존 outbox로 enqueue한다. assessment backlog는 사용자 turn
  output을 막지 않으며, finalize barrier에서만 필요한 평가 완료를 기다린다.

## 관측성

각 job에 request/correlation ID를 연결하고 다음을 기록·측정한다.

- job 상태별 대기·실행 시간과 p95/p99
- provider limiter 대기 시간, 거부/재시도/429 비율
- TTS/media fallback 비율
- generation event 재연결·replay 비율
- run당 활성 generation 충돌(`409`) 비율

## 비목표

- TTS 합성, 립싱크 렌더링, 영상 저장/CDN 구현
- Platform API의 브라우저 인증·음성 재생 UI 구현
- provider quota 수치 결정; 이는 실제 RPM, TPM, p95 latency와 비용을 바탕으로 운영 시 정한다.
