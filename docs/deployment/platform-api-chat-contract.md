# Platform API → chat-svc contract

## Attempt-aware inline SSE

The existing POST stream and GET replay paths remain. Durable `accepted`, `sentence`,
`output_ready`, and `failed` carry the current attempt; accepted also carries execution mode.
Inline `draft_delta` and `draft_reset` are id-less, memory-only provisional UI data and must never
be persisted, logged as text, assessed, spoken, or rendered.

Admission errors happen before SSE 200 and preserve `Retry-After: 1` for
`GENERATION_CAPACITY_EXCEEDED`, `GENERATION_IN_PROGRESS`, and `ASSESSMENT_BACKLOG`.
`IDEMPOTENCY_KEY_REUSED` and `TURN_SUPERSEDED` are non-retryable. `output_ready` closes POST after
the atomic text commit. 확정 텍스트는 커밋 직후 voice-service로 발화되고, 음성은 streaming-gateway
회선으로 앱에 직접 전달된다. SSE carries text events only. Production uses
`GENERATION_EXECUTION_MODE=inline`; worker mode is retained only as an explicit rollback compatibility
switch.

Current production-equivalent procedures start chat-api in inline mode and do not start
chat-generation-worker.

inline POST sequence:
accepted → draft_delta* → draft_reset? → sentence* → output_ready | failed
POST closes immediately after output_ready or failed.
voice is dispatched to the gateway right after commit; SSE carries text events only

Before commit, disconnect cancels and closes the provider stream and records CLIENT_DISCONNECTED with retryable=true; no dialogue, assessment job, or presentation job is committed.
After the atomic READY/output_ready commit, committed success wins the cleanup race and is replayed; cleanup must not overwrite it with CLIENT_DISCONNECTED.

The POST read/idle timeout covers provider generation through output_ready or failed and excludes assessment, TTS, video, and other presentation completion.

Exact SSE payloads (the HTTP adapter also adds `runId` to durable events):

```text
accepted      {generationJobId,runId,turnNo,attempt,executionMode,status}
draft_delta   {generationJobId,turnNo,attempt,draftId,seq,text}
draft_reset   {generationJobId,turnNo,attempt,discardedDraftId,reasonCode}
sentence      {generationJobId,runId,turnNo,attempt,segment}
output_ready  {generationJobId,runId,turnNo,attempt,segments}
failed        {generationJobId,runId,turnNo,attempt,errorCode,retryable}
```

Provider timeout, transport, 429, and 5xx failures are retryable. Permanent request/configuration,
refusal, invalid-output, and policy failures are not. POST closes at current-attempt
`output_ready`/`failed`; old-attempt terminal events remain audit data but are not publicly replayed
or used to close a retry.
The stable public provider codes are retryable `PROVIDER_TIMEOUT`, `PROVIDER_RATE_LIMITED`, and
`PROVIDER_UNAVAILABLE`, plus permanent `PROVIDER_UNCONFIGURED`,
`PROVIDER_REQUEST_REJECTED`, and `DIALOGUE_RESPONSE_INVALID`. Voice dispatch is best-effort after
commit: failures are logged and never change the text terminal.

```text
PROVIDER_UNCONFIGURED retryable=false
PROVIDER_REQUEST_REJECTED retryable=false
PROVIDER_TIMEOUT retryable=true
PROVIDER_RATE_LIMITED retryable=true
PROVIDER_UNAVAILABLE retryable=true
CLIENT_DISCONNECTED retryable=true
INLINE_LEASE_EXPIRED retryable=true
```

Deployment environment:

```dotenv
GENERATION_EXECUTION_MODE=inline
RQC_INLINE_GENERATION_MAX_IN_FLIGHT=8
RQC_INLINE_GENERATION_MAX_WAITERS=16
RQC_INLINE_GENERATION_WAIT_TIMEOUT_SECONDS=0.25
RQC_INLINE_DB_MAX_CONCURRENCY=8
RQC_VOICE_LIVE_CHANNEL_TTL_SECONDS=30
```

The generation/provider lease must be longer than the provider deadline. Voice live-channel
dispatch uses `RQC_VOICE_LIVE_CHANNEL_TTL_SECONDS` (default 30) so a closed call is not retried
for long. Operations expose mode counts, retryable generation failures, assessment queue depth
and age, and process-local inline active/waiter/rejection counters without message or generated
text. An explicit rollback may change only new attempts to `worker`; the retained generation-worker
executable and Compose service exist for that rollback compatibility path but are not part of current
production-equivalent startup. Durable GET replay remains available in either mode.
The explicit `assessmentBacklogDepth` count includes every assessment job beyond its run's
`assessed_through_turn` cursor, including leased `RUNNING` jobs, `FAILED` gaps and `DONE` results
awaiting projection. `ABANDONED` runs are excluded because their cursor intentionally stops;
their terminal failures remain visible in `assessment.failed`.

## Canonical generation history batch

`POST /v1/generation-results:batchGet` is the read-only internal hydration endpoint for message
history pages. It uses the same `X-User-Id` and `X-RQC-Internal-Token` trust boundary as the other
`/v1/*` routes. The body never carries an owner:

```json
{"references":[{"runId":"run-id","clientMessageId":"message-id","generationJobId":"job-id","attempt":1,"terminalEventId":42,"executionMode":"inline"}]}
```

The request contains 1–20 unique exact references and is limited to 64 KiB. Identifier strings are
1–128 characters. `attempt` is a strict positive 32-bit integer, `terminalEventId` is a strict
positive 64-bit integer, and `executionMode` is `inline` or `worker`. Unknown fields and boolean
integers are rejected.

A successful response is `{"results":[...]}` in request order. Every result is the existing point
read body (`runId`, `clientMessageId`, `generationJobId`, `turnNo`, `attempt`, `executionMode`,
`status`, `userMessage`, and `terminal`) for the exact READY attempt and latest matching
`output_ready` terminal. The item limit is 48 KiB and the response limit is 1 MiB, measured from
compact UTF-8 JSON. The service returns no partial prefix and does not start, retry, reconcile, or
otherwise mutate generation work.

Malformed requests return 422. Missing and foreign references both return 404
`CANONICAL_RESULTS_UNAVAILABLE`; an existing but inexact reference returns 409
`CANONICAL_RESULTS_CONFLICT`; byte limits return 413 `CANONICAL_RESULTS_TOO_LARGE`. Admission,
deadline, and temporary database failures return retryable 503 errors. Error bodies do not include
stored payloads or owner details. The executor admits two database calls and eight bounded waiters;
an HTTP cancellation does not release a running database slot until its synchronous future ends.

Deployment defaults are:

```dotenv
RQC_CANONICAL_READ_MAX_CONCURRENCY=2
RQC_CANONICAL_READ_MAX_WAITERS=8
RQC_CANONICAL_READ_WAIT_TIMEOUT_SECONDS=0.25
```

## Durable lifecycle transport

Platform API는 public call identity, authorization, 명시적 종료 의도와 최종 business effect를
소유한다. Chat은 이미 접수한 generation/assessment를 cutoff까지 반영하고 run을 결정적으로
완료한다. Platform은 먼저 자기 DB에 명령을 영속화한 뒤 Chat에 보낸다. Chat의 `202`는 durable
접수일 뿐 public 완료가 아니다.

`GET /v1/runs/{runId}/lifecycle-status`는 full transcript 대신 정확히
`runId/characterUid/chapterUid/status/turnLimit/usedTurns/remainingTurns`만 반환한다. Platform이
평소와 같은 `X-User-Id`와 `X-RQC-Internal-Token`을 보내며, 새 명령 admission flag가 꺼져 있어도
조회할 수 있다. response는 16 KiB 이하이고 FREE_CHAT의 두 turn-limit 필드는 `null`이다.

`POST /v1/runs/{runId}/lifecycle` body와 `202` response는 다음과 같다. UUID와 run identity는
Platform의 영속 call intent와 정확히 일치해야 하고 logical retry는 같은 operation ID와 body를
재사용한다.

```json
{"operationId":"op_01","clientActionId":"action_01","commandKind":"FINALIZE","characterUid":"c6fca6ba-406f-4ec2-a3dd-9677f7215dfe","chapterUid":"74d2ca6b-83b0-4cc4-94c2-5d61e0962166"}
```

```json
{"operationId":"op_01","runId":"run_01","commandKind":"FINALIZE","state":"PENDING"}
```

`commandKind`는 유한 정산용 `FINALIZE` 또는 정산 없는 close용
`CLOSE_WITHOUT_SETTLEMENT`다. state는 `PENDING | WAITING_ASSESSMENT | SUCCEEDED | FAILED`이며,
어느 `202` state도 Platform의 public 완료를 뜻하지 않는다. exact replay는 같은 명령을 돌려주고
변경 replay/같은 run의 두 번째 명령은 409, foreign/missing run은 동일한 nonleaking 404다.

Platform completion consumer는 member identity 없이 internal token으로
`POST /internal/lifecycle-completions:claim`에 `{"limit":20}` 이하를 보내고 120초 lease의 compact
결과를 받는다. 각 결과의 `operationId`, UUID `claimToken`, `resultVersion: 1`, SHA-256
`resultDigest`, owner/run/character/chapter identity와 typed result를 자기 intent와 대조한다.
result는 `SETTLED | CLOSED`와 `COMPLETED | ABANDONED` 조합이며 dialogue/history를 담지 않는다.
SETTLED의 `settlement`는 `outcome`·`reasonCodes`·`affinityScore`·`affinityTarget` 넷이다. 점수·목표는
`/finalize` 응답의 같은 칸과 같은 저장값이고, 공략도로 판정하지 않은 계약이면 `null`이다.
business effect와 dedupe/후속 ACK identity를 한 transaction에 commit한 뒤에만
`POST /internal/lifecycle-completions:ack`으로 최대 20개 exact token/version/digest를 ACK한다.
응답 유실 뒤 claim/ACK가 반복되어도 effect는 한 번뿐이어야 한다.

Chat lifecycle HTTP body는 최대 64 KiB이며 1초 안에 읽는다. lifecycle executor는 DB call 2개,
대기자 8개, queue wait 0.25초, 실행 deadline 2.5초로 제한된다. result 하나는 16 KiB,
claim response는 384 KiB, 미ACK backlog는 전역 10,000개가 상한이다. Chat background drain은
한 iteration에 command 하나만 claim하고 durable waiting 동안 executor를 반납한다.
capacity/backlog 503은 `Retry-After: 1`을 보존한다.

Rollout은 Chat `0014_lifecycle_commands`, lifecycle endpoint/drain과 Platform completion consumer를
먼저 flag off로 배포한다. Chat `RQC_LIFECYCLE_COMMANDS_ENABLED=true` 뒤 Platform
`CHAT_LIFECYCLE_COMMANDS_ENABLED=true` 순서로 새 명령을 연다. Rollback은 Platform flag부터
false로 바꿔 새 의도를 막고 Chat flag로 새 command insert를 막는다. 두 flag는 이미 접수된
명령, exact replay, status read, completion claim/apply/ACK를 중단하지 않는다. unacknowledged가
0이 될 때까지 lifecycle-capable 양쪽 image를 유지한다. 일반 application rollback에서
`0014_lifecycle_commands` table을 남기며, ACK되지 않은 행이 있으면 migration downgrade는
거부된다.

전제: Platform API가 OAuth 로그인과 browser session 검증을 끝낸 뒤 chat-svc를 호출한다.
chat-svc `/v1/*`는 public/browser API가 아니며 Platform API가 public DTO와 internal DTO 사이의
adapter를 소유한다.

## 신뢰 경계

Platform API는 외부 요청의 identity/service headers를 제거한 뒤 다음 값을 직접 기록한다.

| Header | 규칙 |
|---|---|
| `X-User-Id` | Platform이 앱 token/JWT를 검증한 뒤 전달하는 member ID. 토큰 자체가 아니며 trim 후 1~128자 |
| `X-RQC-Internal-Token` | 배포 secret. browser/OAuth token과 다르며 constant-time 비교 |
| `X-Request-Id` | 최대 128자 correlation ID. 없으면 chat-svc가 생성해 응답에 반환 |
| `Idempotency-Key` | chapter session POST에 필수. 동일 logical retry에서 재사용 |

OAuth access/refresh token, 이메일, 프로필은 전달하거나 chat DB에 저장하지 않는다. Platform user와
chat DB 사이에 FK도 만들지 않는다. production에서 user ID와 internal token 중 하나라도 유효하지
않으면 401이다. `/live`, `/ready`, `/health`는 internal probe용으로 identity middleware를 우회한다.

## 호출 순서

```text
GET  /v1/characters/{characterUid}
GET  /v1/me/characters/{characterUid}/journey
POST /v1/me/characters/{characterUid}/chapters/{chapterUid}/session
GET  /v1/runs/{runId}
신규 client:
POST /v1/runs/{runId}/opening:stream → 200 SSE (turnNo 0)
POST /v1/runs/{runId}/messages:stream → 200 SSE
  accepted → draft_delta* → draft_reset? → sentence* → output_ready|failed

disconnect recovery / 구버전 client:
POST /v1/runs/{runId}/messages    → 202
GET  /v1/runs/{runId}/events      + Last-Event-ID
POST /v1/runs/{runId}/finalize    → synchronous Turn result

자유 통화(FREE_CHAT, `turnLimit: null`):
session(background) → opening → messages… → end
POST /v1/runs/{runId}/end         → synchronous Run DTO
```

Every `characterUid` and `chapterUid` supplied in a path, query, or request body must be a
canonical lowercase-hyphenated UUID string. Uppercase, unhyphenated, braced, non-string, slug, and fallback
spellings receive `422`. A chapter UID that is valid but does not belong to the selected character
receives `400 CHAPTER_NOT_IN_CHARACTER`.

Run DTO와 턴 결과 DTO는 챕터 공략도를 `affinity`(점수·목표·카테고리 합계·직전 턴)로, 그 턴의 칩을
`reaction`(`category`·`turnTotal`·표시명 `label`)으로 함께 싣는다. 게이트가 없는 자유 통화는 두 값이
비어 있고(`affinity`는 `null`), 정산 응답에는 `settlement.affinityScore`·`affinityTarget`·
`affinityCategoryTotals`가 더해진다. Platform은 이 필드들을 그대로 전달한다.

## 캐릭터 카탈로그 UID

`GET /v1/characters/{characterUid}`와 `GET /v1/characters`의 v4 퀘스트 응답은 다음과 같이
캐릭터와 각 챕터의 UID를 포함한다.

```json
{
  "characterUid": "b505a441-2f48-4616-9c87-d6a16589d7b5",
  "characterSlug": null,
  "name": "한소민",
  "tagline": "표현이 크고 밝은 인디 밴드 키보디스트",
  "chapters": [
    {
      "chapterUid": "495aea8d-fd46-474b-a1b3-62d718020e03",
      "chapterSlug": null,
      "chapterRevision": "han-somin-first-meeting-cafe-v3",
      "number": 1,
      "title": "친해지기",
      "goal": "서로의 관심사와 대화 리듬을 확인하며 다음 약속의 계기를 만든다",
      "turnLimit": 10,
      "entryStage": "STRANGER",
      "kernelReady": true
    }
  ]
}
```

`characterUid`와 `chapters[].chapterUid`의 발급 정본은 platform admin이며, chat-svc는 퀘스트
v4에 기입된 값을 카탈로그로 그대로 서빙한다. 활성 퀘스트에는 두 필드가 반드시 존재한다.
api-server의 UID 검증 코드가 배포된 뒤에는 UID가 없는 카탈로그 응답으로 캐릭터를
활성화하거나 챕터를 재동기화하려는 요청이 거부된다.

`characterSlug`와 `chapterSlug`는 nullable 표시 메타데이터다. 생략, 중복, 변경은
정렬·검색·프롬프트·게이트·세션·캐시에 영향을 주지 않으며 호출자는 이를 정체성으로 쓰지 않는다.

챕터 선택(카드 3장)은 GET /v1/characters/{characterUid}의 chapters[].goal을 표시한다. GET /v1/characters 전체 목록은 챕터 선택 계약이 아니다. 전체 목록은 비권장이다. journey는 잠금·진행만
다룬다. 세션 안 목표는 `chapter.goalSummary`다. 두 필드는 같은 문구, 다른 이름이다. 목표 전용
엔드포인트는 없다.

첫 마디(`turnNo: 0`)의 정본은 **챕터 콘텐츠**다. 핀된 챕터 정의에 저작된 `opening`
(`{ "text" }`)이 있으면 create가 그것을 pin하고 `messages`는
`{ "turnNo": 0, "role": "character", "text": "<저작 문장>" }`으로 시작한다. 이때
`POST /v1/runs/{runId}/opening:stream`은 이미 준비된 턴을 **`output_ready` 한 프레임**으로
돌려준다(`source=pinned`, `accepted` 없음, `executionMode` 포함). 저작된 오프닝이
없으면 create는 `"messages": []`를 주고 같은 엔드포인트가 오프닝 프롬프트 블록으로 turn 0을
생성한다(`accepted → … → output_ready`, `source=generated`); 번들에도 프레임에도 오프닝 블록이
없으면 run insert 전에 세션 생성을 거부한다. 런타임 flag는 없다 — 챕터마다 콘텐츠가 정하고,
콘텐츠 릴리스는 그 뒤에 만들어진 run에만 적용된다. `turnNo: 0`은 turn 예산과 assessment 밖이라
create 직후 `turn.used`는 0이다. 오프닝이 pin되면 재개·replay는 같은 line을 돌려준다. 카탈로그
`GET /v1/characters`에는 오프닝이 없다. 오프닝이 아직 없을 때 일반 message는 허용되지만, 첫 일반
turn이 commit되면 오프닝 창은 닫혀 늦은 요청은 `409 OPENING_WINDOW_CLOSED`다. 생성 오프닝이
safety·provider 실패로 넘어졌을 때의 결정적 폴백 문구는 `안녕하세요, 반가워요.`
(`source=fallback`)다.

session body는 `{meetingContext?, carryoverFromRunId?, voiceId?, locale?, background?}`다.
`background`는 자유 통화 전용이다 — 카탈로그 `chapters[].backgrounds` 중 하나를 이 통화에
pin하고, 생략하면 챕터 기본 배경이다. 게이트 있는 챕터에 실어 보내면 400이다. `meetingContext`는
`CHANCE_ENCOUNTER | ARRANGED_INTRODUCTION`이며 챕터 1만 의미가 있다. `BLIND_DATE`는 400이다.
`voiceId`는 이 run의 음성 채널이 쓸 voice-service의 영구 Voice UUID다 — 세트 이름("1-ai" 등)이
아니다. 캐릭터→Voice 매핑의 정본은 Platform api-svc(`character.voice_id` → `character_voice` 묶음 →
`character_voice_language`, 캐릭터·언어당 하나, api-svc ADR-0025)이고, api-svc가 세션을 열 때 계정 콘텐츠 언어
(`member.content_locale`, ADR-0023)로 그 언어의 Voice UUID를 골라 싣고 같은 언어를 `locale`로 함께 싣는다.
그 언어의 Voice가 없으면 api-svc가 세션을 열기 전에 통화를 409로 거절하므로 여기까지 오지 않는다.
chat-svc와 voice-service는 이 연결 정보를 갖지 않고 사용자별 오버라이드도 없다. chat-svc는 검증 없이
run(`chapter_runs.voice_id`)에 pin하고 발화 접수의 `voice_id`로 그대로 나른다. voice-service는 Voice
이름도 구 세트 별칭도 받지 않는다. `voiceId`가 없는 것은 api-svc의 매핑 조회가 인프라 실패로 죽은
경우뿐이고 그 run의 발화는 자막 폴백이다(음성 없음). 2026-09-08 이전 이름 `voiceSet`은 더 읽지
않는다 — 그 이름으로 보내면 무시되어 음성 없는 run이 된다.
열린 run이 있으면 전체 transcript를 가진 같은 Run DTO를 반환하고, 없으면 새 run을 만든다. 응답의
create/resume 구분 필드는 선택 정보이며 클라이언트는 이에 의존하지 않는다. locked/PASSED/다른 open
session 충돌은 `409 CHAPTER_NOT_AVAILABLE`, idempotency key 누락은 400이다.

journey의 카드 상태는 `LOCKED | AVAILABLE | IN_PROGRESS | PASSED | FAILED`다. HOLD와 FAIL은
`latestOutcome`으로 구분한다. 자유 통화 챕터(`turnLimit: null`)도 같은 카드 목록에 있고 같은
session endpoint로 연다 — 해금 여부를 엔진이 따로 말해 주지는 않는다. 그 판단은 제품 상태라
Platform 것이다(ADR-0017).

자유 통화는 재개하지 않는다 — **접속마다 새 run**이고, 끊기를 못 받은 ACTIVE 통화는 다음
접속이 자동으로 닫는다(자동 닫기는 `/end`와 같은 전이라 그 전사도 계보에 남는다). 게이트
챕터를 여는 것도 열린 통화를 먼저 끊는다 — 열린 run 가드가 소유자×캐릭터 단위라 통화가 살아
있으면 게이트 run 을 시작할 수 없기 때문이다. 통화의 종료 명령은
`POST /v1/runs/{runId}/end`(정산 없음, 멱등)이고 `/finalize`는 400이다. 반대로 게이트 있는
run에 `/end`를 부르면 400이다 — 두 명령을 가르는 것은 `mode` 라벨이 아니라 계약의 게이트
표 부재다.

`POST /messages`의 `clientMessageId`는 필수다. 202 `status`는 해당 job의 공개 상태다:
`GENERATING | READY | FAILED`. 첫 접수는 `GENERATING`, 같은 키 재요청은 그 job의 현재 공개 상태다.
finalize의 `clientActionId` 역시 logical retry 동안 같은 값을 써야 한다. timeout을 이유로 새 값을
발급하면 중복 provider call이나 충돌을 만들 수 있다. run ownership 위반은 존재 여부를 노출하지 않는
오류로 취급한다.

`POST /messages`와 `POST /finalize`의 `ttsClientId`(optional)는 앱이 스트리밍 게이트웨이에 연 음성 채널
id다. Platform은 검증 없이 pass-through 한다(그대로 전달). chat-svc가 tts-svc에 넘겨 캐릭터 대사가 그
채널로 커밋 직후 발송된다. 음성은 streaming-gateway 회선으로 앱에 직접 도착하며 SSE `audio`/`video`
event는 없다. 발화 수락 표시 `tts:<idempotencyKey>`는 URL이 아니다. 이 값은 **capability**다 — 채널
id를 아는 쪽이 그 채널로 소리를 낼 수 있고, Platform도 chat-svc도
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

성공 응답은 `200 OK`와 `text/event-stream`이다. inline POST 정상 순서는 `accepted →
draft_delta* → draft_reset? → sentence* → output_ready|failed`이며 terminal 직후 닫힌다.
`draft_delta`와 `draft_reset`은 ephemeral event이고 SSE `id`가 없다. `accepted`, `sentence`,
`output_ready`, `failed`는 durable event이고
숫자형 SSE `id`를 갖는다. draft 순서와 누락은 `draftId + seq`로 판별하며, 숫자형 durable id만
`Last-Event-ID`에 넣는다.

`draft_reset` 또는 `STREAM_GAP`을 받으면 Platform/client adapter는 현재 draft를 버리고 durable final을
기다린다. `output_ready`는 `segments.map(segment => segment.text).join(" ")` 결과로 draft를 무조건
교체하며, draft-aware client는 `sentence`를 text에 중복 append하지 않는다. `failed`는 draft를 폐기하고
stable error code, retryability, user-safe message를 표시한다.

최종 commit 전 연결이 끊기면 Platform은 upstream을 닫고 chat-svc는 provider를 취소한 뒤 현재
attempt를 retryable `CLIENT_DISCONNECTED`로 기록한다. dialogue와 assessment/presentation job은
커밋하지 않는다. READY와 `output_ready`가 이미 원자 커밋됐다면 성공이 cleanup race에서 이기며,
실패로 덮어쓰지 않는다. 같은 `clientMessageId`의 POST retry 또는 GET recovery는 커밋된 terminal을
replay한다. GET recovery는 draft event를 replay하지 않고 현재 attempt의 durable event만 복구한다.

## SSE proxy

Platform proxy는 신규 client의 upstream `POST /v1/runs/{runId}/messages:stream` request body를 전달한
뒤 response buffering, compression/transformation, body aggregation을 끈다. 각 SSE frame과 keepalive
comment를 즉시 flush하며 `Cache-Control: no-cache, no-transform`과 `X-Accel-Buffering: no`를
보존한다. `fetch` client는 network read가 frame과 같다고 가정하지 않고 빈 줄 경계로 frame을 파싱한다.

기존 `POST /v1/runs/{runId}/messages`는 JSON `202` compatibility route로 유지한다. 기존 client는
그 POST에 SSE `Accept` header를 붙이지 않고, 다음 GET SSE에 연결한다.

Inline POST ordering is the inline POST sequence above. Voice is dispatched after commit;
SSE carries text events only.
`GET /v1/runs/{runId}/events` remains the durable text-event recovery route.
Both streaming routes relay `: keepalive` comments without treating them as business events.

스트림 시작 후 error 이벤트는 보내지 않는다. 이미 `output_ready`/`failed`를 본 뒤에는 재구독하지
않는다. 그 이후 cursor면 durable GET stream은 keepalive로 남을 수 있다.

POST stream의 upstream read/idle timeout은 provider generation과 text terminal까지만 포함하며
assessment/TTS/VOD presentation 완료는 제외한다. GET `/events`와 `POST /finalize`는 각자의 기존
장기 timeout 정책을 유지하고, JSON `POST /messages`는 짧게 끝나는 `202` route다.

## assessment_ready 칩 중계

`assessment_ready` 칩은 `POST /v1/runs/{runId}/messages:stream`이 아니라 durable replay
스트림(`GET /v1/runs/{runId}/events`)에만 실린다. 칩은 그 턴의 assessment가 끝난 뒤 저장소에
남으므로 POST 스트림에는 오지 않는다. POST 스트림은 `output_ready`/`failed`에서 닫히고
저장소를 다시 읽지 않는다.

Platform은 이 이벤트를 relay 화이트리스트에 넣고 공개 계약 모양으로 정규화해 앱으로 흘리며,
동시에 그 점수를 자기 원장(`member_character.affinity_score`)에 반영한다. 경계를 넘는 값은
`(runId, turnNo)`가 멱등키인 절대 점수다.

칩은 종단 프레임(`output_ready` 또는 `failed`) 뒤에 도착할 수 있다. Platform은 종단을 앱에
전달한 뒤에도 `chat_stream_assessment_grace_seconds`(기본 20초, chat-svc
`ASSESSMENT_GRACE_SECONDS`와 같은 값) 동안 upstream을 읽으며, 칩이 오면 그 프레임을 흘리고
곧바로 연결을 닫는다. 유예가 지나면 칩 없이 닫는다. 종단 뒤에 오는 다른 이벤트는 예전처럼
거부한다.

칩 프레임에는 `attempt`가 없다. Platform은 자기 중계 상태의 `attempt`로 채워 앱에 내보낸다.
칩이 지금 중계 중인 시도에 속한다는 뜻이며, 일시 프레임이 `state.attempt`를 채우는 것과 같은
규칙이다.

## 오류 전달

chat-svc envelope의 `error.code`, `error.retryable`, HTTP status, `X-Request-Id`를 Platform 로그와
응답 adapter가 보존한다. 권장 매핑은 입력 400/422, 인증 401, 상태 충돌 409, provider upstream
502, 준비 안 됨/일시 장애 503이다. raw user message, user ID, internal token, provider key, DSN은
로그에 남기지 않는다.

## Related documents

- [chat-svc Internal API](chat-svc-internal-api.md)
- [Docker deployment contract](chat-svc-docker.md)
- [Incident runbook](../runbooks/chat-svc-incidents.md)
`opening:stream`의 success terminal frame은 turn 0 canonical line의 출처를 `source`로 밝힌다:
정확히 `generated | fallback | pinned`. output safety를 통과한 생성 텍스트는 `generated`,
deterministic fallback은 `fallback`, 챕터의 저작 오프닝은 `pinned`다. Platform은 이 세 값을
그대로 전달한다. `pinned` 스트림은 `accepted` 없이 `output_ready` 하나이고, 소리는 프레임에 없다 —
저작 오프닝을 처음 커밋한 요청과, 준비된 첫 마디를 **새 `ttsClientId`**(다음 통화)로 다시 연 요청이 다른 턴과
똑같이 voice 채널로 발화를 보내고, voice-svc가 run의 `voice_id`와 문장으로 발행된 오프닝 자산을 찾아 합성 대신
흘린다(같은 회선의 재요청·회선 없는 요청은 텍스트만 재전송한다).
Platform은 `audioUrl`을 덧붙이지 않는다. (2026-09-17 이전에는 프레임의 `openingAssetId`(그 전 `audioRef`)를
Platform이 voice-svc에 물어 CDN mp3 주소로 풀었다 — 폐지. 일반 턴 `audio` 이벤트의 `audioRef`는 별개다.)
