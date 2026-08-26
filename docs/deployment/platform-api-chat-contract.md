# Platform API → chat-svc contract

전제: Platform API가 OAuth 로그인과 browser session 검증을 끝낸 뒤 chat-svc를 호출한다.
chat-svc `/v1/*`는 public/browser API가 아니며 Platform API가 public DTO와 internal DTO 사이의
adapter를 소유한다.

## 신뢰 경계

Platform API는 외부 요청의 identity/service headers를 제거한 뒤 다음 값을 직접 기록한다.

| Header | 규칙 |
|---|---|
| `X-User-Id` | Platform이 발급한 opaque stable ID, trim 후 1~128자 |
| `X-RQC-Internal-Token` | 배포 secret. browser/OAuth token과 다르며 constant-time 비교 |
| `X-Request-Id` | 최대 128자 correlation ID. 없으면 chat-svc가 생성해 응답에 반환 |
| `Idempotency-Key` | chapter session POST에 필수. 동일 logical retry에서 재사용 |

OAuth access/refresh token, 이메일, 프로필은 전달하거나 chat DB에 저장하지 않는다. Platform user와
chat DB 사이에 FK도 만들지 않는다. production에서 user ID와 internal token 중 하나라도 유효하지
않으면 401이다. `/live`, `/ready`, `/health`는 internal probe용으로 identity middleware를 우회한다.

## 호출 순서

```text
GET  /v1/characters/{characterId}
GET  /v1/me/characters/{characterId}/journey
POST /v1/me/characters/{characterId}/chapters/{chapterId}/session
GET  /v1/runs/{runId}
신규 client:
POST /v1/runs/{runId}/messages:stream → 200 SSE
  accepted → draft_delta* → sentence/audio/video → output_ready|failed

disconnect recovery / 구버전 client:
POST /v1/runs/{runId}/messages    → 202
GET  /v1/runs/{runId}/events      + Last-Event-ID
POST /v1/runs/{runId}/finalize    → synchronous Turn result
```

챕터 선택(카드 3장)은 GET /v1/characters/{characterId}의 chapters[].goal을 표시한다. GET /v1/characters 전체 목록은 챕터 선택 계약이 아니다. 전체 목록은 비권장이다. journey는 잠금·진행만
다룬다. 세션 안 목표는 `chapter.goalSummary`다. 두 필드는 같은 문구, 다른 이름이다. 목표 전용
엔드포인트는 없다.

새 run의 `messages`는 `{ "turnNo": 0, "role": "character", "text": "안녕하세요, 반가워요." }`로
시작한다. `turnNo: 0`은 예산 밖이라 create 직후 `turn.used`는 0이다. 재개는 같은 pin을 돌려준다.
카탈로그 `GET /v1/characters`에는 오프닝이 없다.

session body는 `{meetingContext?, carryoverFromRunId?}`다. `meetingContext`는
`CHANCE_ENCOUNTER | ARRANGED_INTRODUCTION`이며 챕터 1만 의미가 있다. `BLIND_DATE`는 400이다.
열린 run이 있으면 전체 transcript를 가진 같은 Run DTO를 반환하고, 없으면 새 run을 만든다. 응답의
create/resume 구분 필드는 선택 정보이며 클라이언트는 이에 의존하지 않는다. locked/PASSED/다른 open
session 충돌은 `409 CHAPTER_NOT_AVAILABLE`, idempotency key 누락은 400이다.

journey의 카드 상태는 `LOCKED | AVAILABLE | IN_PROGRESS | PASSED | FAILED`다. HOLD와 FAIL은
`latestOutcome`으로 구분한다. 모든 chapter PASS 후
`capabilities.freeChat.unlocked=true`가 되지만 이 release에는 자유 채팅 endpoint가 없다.

`POST /messages`의 `clientMessageId`는 필수다. 202 `status`는 해당 job의 공개 상태다:
`GENERATING | READY | FAILED`. 첫 접수는 `GENERATING`, 같은 키 재요청은 그 job의 현재 공개 상태다.
finalize의 `clientActionId` 역시 logical retry 동안 같은 값을 써야 한다. timeout을 이유로 새 값을
발급하면 중복 provider call이나 충돌을 만들 수 있다. run ownership 위반은 존재 여부를 노출하지 않는
오류로 취급한다.

`POST /messages`와 `POST /finalize`의 `ttsClientId`(optional)는 앱이 스트리밍 게이트웨이에 연 음성 채널
id다. Platform은 검증 없이 pass-through 한다(그대로 전달). chat-svc가 tts-svc에 넘겨 캐릭터 대사가 그
채널로 문장 단위로 발송되고, SSE `audio.audioRef`는 URL이 아니라 `tts:<idempotencyKey>` 수락 표시다.
이 값은 **capability**다 — 채널 id를 아는 쪽이 그 채널로 소리를 낼 수 있고, Platform도 chat-svc도
사용자↔채널 소유 관계를 모른다. 따라서 로그·에러 응답·클라이언트 공유 화면에 남기지 말고 다른
사용자에게 노출하지 않는다. 소유자 확인(발급한 채널이 인증된 사용자의 것인지)은 tts-svc/GW의 몫이다.

## 신규 POST /v1/runs/{runId}/messages:stream SSE

신규 client는 기존 `POST /messages`와 같은 request body, 인증, safety, idempotency를 사용하면서 다음
endpoint에 연결한다.

```http
POST /v1/runs/{runId}/messages:stream
Accept: text/event-stream
Content-Type: application/json

{
  "userMessage": "오늘은 뭐 했어?",
  "clientMessageId": "client-msg-123",
  "ttsClientId": null
}
```

성공 응답은 `200 OK`와 `text/event-stream`이다. 정상 순서는 `accepted → draft_delta* →
sentence/audio/video → output_ready|failed`다. `draft_delta`와 `draft_reset`은 ephemeral event이고
SSE `id`가 없다. `accepted`, `sentence`, `audio`, `video`, `output_ready`, `failed`는 durable event이고
숫자형 SSE `id`를 갖는다. draft 순서와 누락은 `draftId + seq`로 판별하며, 숫자형 durable id만
`Last-Event-ID`에 넣는다.

`draft_reset` 또는 `STREAM_GAP`을 받으면 Platform/client adapter는 현재 draft를 버리고 durable final을
기다린다. `output_ready`는 `segments.map(segment => segment.text).join(" ")` 결과로 draft를 무조건
교체하며, draft-aware client는 `sentence`를 text에 중복 append하지 않는다. `failed`는 draft를 폐기하고
stable error code, retryability, user-safe message를 표시한다.

연결이 끊겨도 generation은 취소되지 않는다. Platform은 `GET /v1/runs/{runId}/events`에 재접속하고
마지막 숫자형 durable id를 `Last-Event-ID`로 보낸다. GET recovery는 draft event를 replay하지 않고
`sentence`, `audio`, `video`, `output_ready`, `failed`만 복구한다. stream 요청이 애매하게 접수되었을
때도 같은 `clientMessageId`를 재사용하며 새 ID를 만들지 않는다.

## SSE proxy

Platform proxy는 신규 client의 upstream `POST /v1/runs/{runId}/messages:stream` request body를 전달한
뒤 response buffering, compression/transformation, body aggregation을 끈다. 각 SSE frame과 keepalive
comment를 즉시 flush하며 `Cache-Control: no-cache, no-transform`과 `X-Accel-Buffering: no`를
보존한다. `fetch` client는 network read가 frame과 같다고 가정하지 않고 빈 줄 경계로 frame을 파싱한다.

기존 `POST /v1/runs/{runId}/messages`는 JSON `202` compatibility route로 유지한다. 기존 client는
그 POST에 SSE `Accept` header를 붙이지 않고, 다음 GET SSE에 연결한다.

```text
: keepalive
event: accepted
event: draft_delta    (POST /messages:stream only, no SSE id)
event: draft_reset    (POST /messages:stream only, no SSE id)
event: sentence       (0..N, persist 이후)
event: audio
event: video
event: output_ready | failed
```

스트림 시작 후 error 이벤트는 보내지 않는다. 이미 `output_ready`/`failed`를 본 뒤에는 재구독하지
않는다. 그 이후 cursor면 durable GET stream은 keepalive로 남을 수 있다.

POST stream과 GET `/events`의 upstream read/idle timeout은 provider timeout뿐 아니라 TTS/VOD
presentation 완료까지 포함하는 장기 streaming 정책을 사용한다. POST `/messages`는 여전히 짧게
끝나는 `202` route이고, `POST /finalize`도 기존 장기 timeout 정책을 따른다.

## 오류 전달

chat-svc envelope의 `error.code`, `error.retryable`, HTTP status, `X-Request-Id`를 Platform 로그와
응답 adapter가 보존한다. 권장 매핑은 입력 400/422, 인증 401, 상태 충돌 409, provider upstream
502, 준비 안 됨/일시 장애 503이다. raw user message, user ID, internal token, provider key, DSN은
로그에 남기지 않는다.

## Related documents

- [chat-svc Internal API](chat-svc-internal-api.md)
- [Docker deployment contract](chat-svc-docker.md)
- [Incident runbook](../runbooks/chat-svc-incidents.md)
