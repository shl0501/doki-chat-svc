# Draft streaming client Q&A

이 문서는 Platform API proxy와 web/mobile client가 `POST /messages:stream`을 구현할 때 따르는
정본 Q&A다. 이 기능은 확정 결과를 바꾸지 않고, generation 중인 텍스트 초안을 먼저 보여 주기 위한
전송 경로를 추가한다. `POST /messages`와 `GET /events`의 기존 계약은 계속 제공한다.

## 클라이언트 구현 빠른 시작

신규 client는 `POST /v1/runs/{runId}/messages:stream`을 기본 경로로 사용한다. 전송 전에 logical
turn마다 `clientMessageId`를 한 번 생성하고, timeout이나 disconnect 뒤에도 같은 값을 재사용한다.
서버가 보내는 `draft_delta`는 임시 미리보기로 표시하고, `output_ready`가 오면 현재 draft를 확정
텍스트로 무조건 교체한다. `draft_reset` 또는 `failed`가 오면 draft를 저장하거나 대화 이력에 남기지
않는다.

### 최소 상태 모델

한 generation job을 처리하는 client reducer는 최소한 다음 상태를 유지한다.

```typescript
type GenerationUiState = {
  clientMessageId: string;
  generationJobId: string | null;
  lastDurableEventId: number | null;
  draftId: string | null;
  nextSeq: number;
  text: string;
  waitingForFinal: boolean;
  status: "submitting" | "drafting" | "waiting_final" | "ready" | "failed";
};
```

`lastDurableEventId`에는 `accepted`, `sentence`, `audio`, `video`, `output_ready`, `failed` frame의 숫자형
SSE `id`만 저장한다. SSE `id`가 없는 `draft_delta`와 `draft_reset`의 `seq`나 `draftId`를 재접속
cursor로 사용하지 않는다.

### 이벤트 처리표

| Event | Client 동작 |
|---|---|
| `accepted` | `generationJobId`와 숫자형 durable SSE `id`를 저장하고 generation이 접수됐다고 표시한다. |
| `draft_delta` | 같은 `draftId`의 정확히 기대한 `seq`만 `text`에 이어 붙인다. 첫 `seq`는 반드시 `0`이어야 한다. |
| `draft_reset` | draft text, `draftId`, 예상 `seq`를 모두 지우고 durable terminal event를 기다린다. |
| `sentence` | draft-aware UI에서는 text를 다시 append하지 않는다. 문장별 자막 또는 media 정렬 정보로만 사용한다. |
| `audio` | `audioRef`의 null 여부만 구분한다. non-null ref를 URL로 해석하거나 직접 fetch하지 않는다. |
| `video` | `videoRef`를 opaque ref로 media adapter에 전달하고, null이면 `presetRef`를 사용한다. |
| `output_ready` | `segments.map(segment => segment.text).join(" ")`으로 현재 draft를 무조건 교체하고 정본으로 저장한다. |
| `failed` | draft를 폐기하고 `errorCode`, `retryable`, user-safe `message`로 오류 상태를 표시한다. |

`output_ready`와 `failed`는 서로 배타적인 terminal event다. 하나의 generation job에서 둘 중 하나를
받으면 해당 stream 처리를 종료한다.

### 화면 반영 원칙

서버가 provider delta를 이미 작은 조각으로 전달하므로 client가 이를 문장이나 글자 단위로 다시
나누지 않는다. 네트워크에서 받은 text는 즉시 메모리 buffer에 붙이고, React나 web UI의 화면 갱신만
`requestAnimationFrame` 단위로 합칠 수 있다. 이 방법은 매 delta마다 무거운 component tree를 다시
렌더링하지 않으면서도 사용자가 보는 갱신을 한 프레임 이상 늦추지 않는다. 별도의 글자 타이핑
애니메이션이나 문장 완성 대기는 TTFT 개선 효과를 줄이므로 적용하지 않는다.

대사 text는 plain text로 렌더링한다. LLM text를 `innerHTML`에 직접 넣거나 신뢰되지 않은 markup으로
해석하지 않는다.

### Disconnect와 fallback 처리 순서

POST SSE가 terminal event 전에 끊기면 inline API는 commit 전 provider stream을 취소하고 현재
attempt를 retryable `CLIENT_DISCONNECTED`로 기록한다. client는 현재 draft를 버리고 다음 순서로
복구한다.

1. 같은 logical turn의 `clientMessageId`를 바꾸지 않고 POST stream을 재시도한다.
2. READY/`output_ready`가 disconnect와 경쟁해 먼저 commit됐다면 같은 ID 재시도가 그 성공을 replay한다.
3. 마지막 숫자형 durable SSE `id` 뒤의 committed terminal을 확인해야 하면
   `Last-Event-ID`를 넣어 `GET /v1/runs/{runId}/events`를 연다. worker가 새 terminal을 만들 때까지
   무기한 기다리는 경로가 아니다.
4. `output_ready` 또는 `failed`를 받으면 복구 stream을 종료한다.

`POST /messages:stream`이 job 생성 전에 `503 DRAFT_STREAM_UNAVAILABLE`을 반환한 경우에만 같은
request와 `clientMessageId`로 기존 `POST /messages → 202`를 호출한 뒤 `GET /events`를 연다. `401`,
`409`, `422`와 같은 인증·상태·validation 오류를 legacy POST로 자동 재전송하지 않는다.

### 최소 인수 조건

- 같은 logical turn의 재시도에서는 `clientMessageId`가 바뀌지 않아야 한다.
- 첫 delta의 `seq`가 `0`이 아니거나 중간 `seq`가 빠지면 draft를 폐기해야 한다.
- `draft_reset` 뒤에는 폐기한 draft에 text를 더 붙이지 않아야 한다.
- `sentence`와 `draft_delta`를 같은 대화 bubble에 중복 표시하지 않아야 한다.
- `output_ready`가 draft와 달라도 final text로 완전히 교체해야 한다.
- `failed` 뒤에는 draft text가 transcript나 local cache에 남지 않아야 한다.
- commit 전 disconnect 뒤에는 같은 `clientMessageId`로 POST를 재시도해야 한다.
- `audioRef=null`과 `videoRef=null`일 때 caption 및 preset fallback이 동작해야 한다.
- Platform proxy는 SSE buffering, compression/transformation, body aggregation을 적용하지 않아야 한다.

## POST /v1/runs/{runId}/messages:stream request

신규 client는 다음 요청으로 메시지를 접수하면서 HTTP response body를 SSE stream으로 읽는다.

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

정상 응답은 `202` JSON이 아니라 `200 OK`와 `Content-Type: text/event-stream`이다. 정상적인
이벤트 흐름은 다음과 같다.

```text
accepted(id 있음)
→ draft_delta*(SSE id 없음)
→ draft_reset?(SSE id 없음)
→ sentence*(id 있음)
→ output_ready(id 있음) 또는 failed(id 있음)
```

`accepted`, `sentence`, `output_ready`, `failed`는 durable generation event다.
이 이벤트에는 숫자형 SSE `id`가 있고 generation event 저장소에 기록된다. `draft_delta`와
`draft_reset`은 검증 전 초안의 ephemeral event이므로 SSE `id`가 없고, DB에 기록되지 않는다.

## Q1. 기존 `POST /messages`와 무엇이 다른가?

기존 `POST /v1/runs/{runId}/messages`는 같은 request body와 `clientMessageId` 의미론으로 메시지를
접수하고 `202 Accepted` JSON을 반환한다. 응답은 generation job의 `runId`, `generationJobId`,
`status`만 포함하며 dialogue를 기다리지 않는다. 기존 client는 그 뒤 `GET /v1/runs/{runId}/events`를
구독한다.

신규 `POST /v1/runs/{runId}/messages:stream`은 같은 body, 인증, 입력 safety, idempotency를 사용하지만
접수와 SSE 수신을 한 HTTP 요청으로 묶고 `200 text/event-stream`을 반환한다. 신규 client의 표준 순서는
다음과 같다.

```text
POST /v1/runs/{runId}/messages:stream → 200 SSE
  accepted → draft_delta* → draft_reset? → sentence* → output_ready|failed
```

구버전 client와 streaming route를 사용할 수 없는 경우에는 다음 기존 순서를 계속 사용한다.

```text
POST /v1/runs/{runId}/messages → 202
GET  /v1/runs/{runId}/events + Last-Event-ID
```

두 경로는 같은 `clientMessageId`를 같은 logical turn의 idempotency key로 취급한다. timeout이나
disconnect를 이유로 새 ID를 만들어 중복 turn을 만들지 않는다.

## Q2. SSE 자체를 포기한 것인가?

아니다. SSE frame 형식과 durable event의 의미는 유지한다. 달라지는 점은 최초 접수에 필요한 HTTP
method가 `POST`라는 사실이다. 신규 route는 `fetch` response body로 SSE를 전달하고, 기존 `GET /events`는
durable event replay를 계속 제공한다.

## Q3. 왜 native `EventSource`가 아니라 `fetch`를 사용하는가?

브라우저의 native `EventSource`는 POST request body를 보낼 수 없고 이 내부 계약에 필요한 POST 요청
구성을 표현할 수 없다. 따라서 client는 `fetch`로 JSON body를 보내고 response body reader로
streaming bytes를 읽는다. Platform proxy가 trusted service header를 주입하므로 browser가 internal
token을 직접 보내서는 안 된다.

`fetch`는 EventSource 객체를 대신 만드는 API가 아니다. client가 SSE wire format을 직접 파싱하되,
서버가 보내는 `event`, `data`, `id` 의미를 그대로 보존해야 한다.

응답 status와 media type을 먼저 검사해야 한다. `200`이고 Content-Type이 정확히
`text/event-stream`인 경우에만 `body`를 SSE parser에 넘긴다. 그 밖에는 문서화된
`{ "detail": { "error": { "code", "message", "retryable", ... } } }` envelope를 파싱한다.
`503 DRAFT_STREAM_UNAVAILABLE`일 때만 같은 `clientMessageId`를 body에 재사용해 legacy
`POST /messages`를 한 번 접수하고, 성공한 뒤 `GET /events`로 durable recovery를 연다. `401`이나
`422` 같은 인증·validation 오류는 이 fallback 조건에 해당하지 않으므로 그대로 실패시킨다.

다음은 response body를 확인하기 전에 dereference하지 않는 최소 wrapper다. `postLegacyThenGetEvents`도
같은 request object를 직렬화하므로 fallback이 새 idempotency key를 만들지 않는다.

```typescript
type MessageRequest = {
  userMessage: string;
  clientMessageId: string;
  ttsClientId?: string | null;
};

type ChatError = {
  code: string;
  message: string;
  retryable: boolean;
  runId?: string;
  turnUnchanged?: boolean;
  stage?: string;
};

type ChatErrorEnvelope = { detail: { error: ChatError } };

class ChatHttpError extends Error {
  constructor(readonly status: number, readonly body: unknown) {
    super(`chat-svc HTTP ${status}`);
  }
}

function contentType(response: Response): string {
  return (response.headers.get("content-type") ?? "")
    .split(";", 1)[0]
    .trim()
    .toLowerCase();
}

function isChatErrorEnvelope(body: unknown): body is ChatErrorEnvelope {
  if (!body || typeof body !== "object") return false;
  const detail = (body as { detail?: unknown }).detail;
  if (!detail || typeof detail !== "object") return false;
  const error = (detail as { error?: unknown }).error;
  if (!error || typeof error !== "object") return false;
  const value = error as Partial<ChatError>;
  return typeof value.code === "string"
    && typeof value.message === "string"
    && typeof value.retryable === "boolean";
}

async function readErrorEnvelope(response: Response): Promise<ChatErrorEnvelope> {
  const body: unknown = await response.json();
  if (!isChatErrorEnvelope(body)) throw new ChatHttpError(response.status, body);
  return body;
}

async function postLegacyThenGetEvents(
  runId: string,
  request: MessageRequest,
  lastDurableId: number | null,
): Promise<Response> {
  const legacy = await fetch(`/v1/runs/${runId}/messages`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(request),
  });
  if (legacy.status !== 202) {
    const error = await readErrorEnvelope(legacy);
    throw new ChatHttpError(legacy.status, error);
  }

  const headers: Record<string, string> = { Accept: "text/event-stream" };
  if (lastDurableId !== null) headers["Last-Event-ID"] = String(lastDurableId);
  return fetch(`/v1/runs/${runId}/events`, { headers });
}

async function* streamMessage(
  runId: string,
  request: MessageRequest,
  lastDurableId: number | null = null,
): AsyncGenerator<SseFrame> {
  const response = await fetch(`/v1/runs/${runId}/messages:stream`, {
    method: "POST",
    headers: { Accept: "text/event-stream", "Content-Type": "application/json" },
    body: JSON.stringify(request),
  });
  const mediaType = contentType(response);

  if (response.status === 200 && mediaType === "text/event-stream") {
    if (response.body === null) throw new ChatHttpError(200, "missing response body");
    yield* parseSseBody(response.body, reportIncompleteFrame);
    return;
  }

  const error = await readErrorEnvelope(response);
  if (response.status === 503 && error.detail.error.code === "DRAFT_STREAM_UNAVAILABLE") {
    const durable = await postLegacyThenGetEvents(runId, request, lastDurableId);
    if (durable.status !== 200 || contentType(durable) !== "text/event-stream") {
      const durableError = await readErrorEnvelope(durable);
      throw new ChatHttpError(durable.status, durableError);
    }
    if (durable.body === null) throw new ChatHttpError(200, "missing response body");
    yield* parseSseBody(durable.body, reportIncompleteFrame);
    return;
  }
  throw new ChatHttpError(response.status, error);
}
```

이 wrapper의 fallback은 `DRAFT_STREAM_UNAVAILABLE`라는 한 가지 code와 `503` status의 조합에만
걸린다. 따라서 auth/validation/state 오류를 legacy POST로 재전송하지 않는다. legacy POST가 성공하지
않으면 GET을 열지 않고 그 오류를 전달한다. `GET /events`도 `200 text/event-stream`인지 확인한 뒤에만
SSE parser를 호출한다.

## Q4. 한 network read와 한 delta는 같은가?

같지 않다. TCP, HTTP, proxy, runtime은 임의의 위치에서 bytes를 나누거나 합칠 수 있다. 한
`read()`에는 SSE frame의 앞부분만 들어올 수도 있고, 여러 frame이 한꺼번에 들어올 수도 있다.
그러므로 read 횟수나 read 결과 하나를 delta 하나로 취급하면 안 된다.

client는 `TextDecoder`를 streaming mode로 사용하고, 누적 buffer에서 CRLF와 standalone CR을 LF로
정규화한 뒤 빈 줄 (`\n\n`)로 끝나는 SSE frame을 반복해서 꺼낸다. 아직 빈 줄이 오지 않은 마지막
조각은 다음 read까지 buffer에 남긴다. frame을 꺼낸 뒤 `event:` 값을 event type으로, `data:` 값을
JSON payload로 해석한다.
프록시는 각 frame을 즉시 flush해야 하며, client는 flush가 read 경계와 일치한다고 가정하지 않는다.

```typescript
async function* parseSseBody(
  body: ReadableStream<Uint8Array>,
  onIncompleteFrame: (raw: string) => void = reportIncompleteFrame,
): AsyncGenerator<SseFrame> {
  const reader = body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  let pendingCR = false;

  const append = (chunk: string, eof: boolean): void => {
    const text = (pendingCR ? "\r" : "") + chunk;
    pendingCR = !eof && text.endsWith("\r");
    const complete = pendingCR ? text.slice(0, -1) : text;
    buffer += complete.replace(/\r\n?/g, "\n");
  };

  for (;;) {
    const { value, done } = await reader.read();
    append(decoder.decode(value, { stream: !done }), done);
    let boundary = buffer.indexOf("\n\n");
    while (boundary >= 0) {
      const frame = buffer.slice(0, boundary);
      buffer = buffer.slice(boundary + 2);
      yield parseSseFrame(frame);
      boundary = buffer.indexOf("\n\n");
    }
    if (done) break;
  }
  if (buffer.trim()) onIncompleteFrame(buffer);
}

function reportIncompleteFrame(raw: string): void {
  console.warn("discarding incomplete SSE frame", { length: raw.length });
}

```

파서 구현은 다음 두 concrete vector로 CR/LF 정규화와 EOF 동작을 고정한다.

```text
Vector A (CR/LF split and standalone CR)
chunks = [
  "event: draft_delta\r",
  "\ndata: {}\r\r",
]
expectedFrames = ["event: draft_delta\ndata: {}"]
incompleteEof = 0

Vector B (incomplete EOF; discard)
chunks = [
  "event: failed\r\n",
  "data: {}\r\n",
]
expectedFrames = []
incompleteEof = 1
```

`parseSseFrame`은 frame 안의 `event`, `data`, `id` line을 처리한다. 주석인 `: keepalive` frame은
UI event로 만들지 않는다. `data` JSON의 내부 줄바꿈을 임의로 합치거나, frame을 받기 전에 payload를
append하지 않는다. EOF에서 빈 줄 없이 남은 residual은 complete frame으로 dispatch하지 않고 길이만
report한 뒤 버린다. 이 예제는 read 경계에서 CR과 LF가 갈라지는 경우에도 `pendingCR`로 정규화한다.

## Q5. `draft_delta`의 `draftId`, `seq`, `text`를 어떻게 처리하는가?

`draftId`는 provider generation attempt마다 새로 만들어지는 초안 식별자다. 같은 `draftId` 안에서
`seq`는 `0`부터 1씩 증가한다. `text`는 토큰·단어·문장 단위라는 보장이 없는 조각이므로 문장 경계를
추론하지 않는다. 문자 offset은 계약에 포함하지 않으며, emoji에서 JavaScript UTF-16 길이를 서버
문자 수와 비교하지 않는다.

같은 `draftId`의 `seq`가 현재 기대하는 값과 정확히 일치할 때만 `text`를 이어 붙인다. 새
`draftId`의 첫 frame은 `seq === 0`이어야 하며, 이 경우 이전 초안을 버리고 새 초안을 시작한다.
처음부터 `seq > 0`이 오거나 중간 seq가 빠지면 현재 초안을 버리고 durable final을 기다린다.

다음 reducer는 client state의 최소 동작을 보여 준다.

```typescript
type DraftState = {
  draftId: string | null;
  nextSeq: number;
  text: string;
  waitingForFinal: boolean;
};

function applyDraftDelta(state: DraftState, event: DraftDelta): DraftState {
  if (state.waitingForFinal) return state;
  if (state.draftId !== event.draftId) {
    if (event.seq !== 0) return { ...state, text: "", waitingForFinal: true };
    return { draftId: event.draftId, nextSeq: 1, text: event.text, waitingForFinal: false };
  }
  if (event.seq !== state.nextSeq) {
    return { ...state, text: "", waitingForFinal: true };
  }
  return { ...state, nextSeq: state.nextSeq + 1, text: state.text + event.text };
}
```

`waitingForFinal`이 true가 되면 새 초안 조각을 임의로 이어 붙이지 않는다. `output_ready` 또는
`failed`를 받은 뒤 최종 상태로 전환한다.

## Q6. 왜 draft event에는 SSE `id`가 없는가?

draft event는 PostgreSQL `NOTIFY`와 API 인스턴스의 bounded in-memory queue를 통과하는 ephemeral
data다. 서버는 `draft_delta`와 `draft_reset`을 durable event table에 INSERT하지 않으므로, 이를
`Last-Event-ID` cursor로 재생할 수 없다. 존재하지 않는 DB event ID를 client가 재접속 cursor로 보내지
않도록 draft frame에는 SSE `id`를 붙이지 않는다.

순서와 gap은 `draftId + seq`로 판별한다. 마지막으로 본 숫자형 durable `id`만 `Last-Event-ID`에
사용한다.

## Q7. `draft_reset`을 받으면 어떤 UI state를 버리는가?

현재 초안 text, 초안의 `draftId`, 다음 seq 기대값을 신뢰하지 않는다. draft bubble, typing preview,
초안 전용 cursor와 draft 조각으로 계산한 typing 상태를 지우고 `waitingForFinal` 상태로 바꾼다.
`discardedDraftId`는 버린 draft를 식별할 뿐이며, 버린 text를 복구하라는 뜻이 아니다.

`reasonCode`는 다음 공개 값만 사용한다.

- `GENERATION_RETRY`는 새 provider generation attempt가 시작되었음을 의미한다.
- `WORKER_RECLAIMED`는 lease 만료 뒤 다른 worker가 job을 다시 처리했음을 의미한다.
- `STREAM_GAP`은 listener 장애, seq 유실 또는 subscriber queue overflow가 발생했음을 의미한다.
- `OUTPUT_REJECTED`는 최종 commit gate가 출력을 거부했음을 의미한다.

특히 `STREAM_GAP` 뒤에는 같은 draft에 새 조각을 덧붙이지 않는다. durable polling은 계속되고,
`output_ready` 또는 `failed`가 오면 그 결과로 UI를 갱신한다. `draft_reset` 자체에는 SSE `id`가 없다.

## Q8. `sentence`와 `draft_delta`를 모두 append해야 하는가?

아니다. draft-aware client는 `draft_delta`로 이미 표시한 text에 durable `sentence` text를 다시
append하지 않는다. `sentence`는 draft를 지원하지 않는 구버전 client와 durable 문장 계약을 위해
유지되는 확정 중간 이벤트다.

client는 draft preview와 durable sentence를 별도 상태로 관리하거나, draft preview를 유지한 채
sentence를 같은 대화 bubble에 두 번 넣지 않는 방식으로 구현한다. 문자열이 같다는 이유로 arbitrary
deduplication을 하지 말고, event 종류와 turn/job을 기준으로 reducer를 분리한다.

## Q9. `output_ready`와 draft가 다르면 무엇이 정답인가?

`output_ready`가 항상 정답이다. handler는 draft text를 비교·병합하지 않고 다음처럼 무조건 교체한다.

```typescript
const finalText = payload.segments.map(segment => segment.text).join(" ");
state.text = finalText;
state.draftId = null;
state.nextSeq = 0;
state.waitingForFinal = false;
```

`segments` 순서를 보존하고 각 segment의 text를 한 칸으로 join한다. draft가 일부만 도착했거나,
마지막 delta가 유실되었거나, provider retry로 text가 달라졌더라도 final을 draft 뒤에 붙이지 않는다.
최종 대화 transcript는 `output_ready`와 `GET /v1/runs/{runId}`의 canonical `messages`를 기준으로
한다.

## Q10. `failed`가 오면 이미 표시한 draft를 어떻게 처리하는가?

output_ready와 failed는 서로 배타적인 terminal branch다. 하나의 POST stream은 성공 branch 또는 failure
branch 중 하나만 가지며, 두 terminal event를 한 순서로 연달아 보내지 않는다. 아래 failed frame은
failure branch의 예시다.

draft는 확정된 대사가 아니므로 즉시 폐기한다. 해당 draft bubble을 지우고 `failed`의 stable failure
code, `retryable`, user-safe message로 오류 상태를 표시한다. draft text를 conversation history나
canonical transcript에 저장하지 않는다.

`failed`는 durable terminal event이고 숫자형 SSE `id`가 있다. 이미 `failed`를 받았다면 같은 job에
대해 다시 subscribe하지 말고 `GET /v1/runs/{runId}`로 reconcile한다. retryable 오류를 다시 시도할
때도 기존 오류 정책과 같은 `clientMessageId`를 사용하며, 새로운 ID로 별도 turn을 만들지 않는다.

wire payload는 다음과 같다. `id`가 숫자형이고 `data`에는 공통 `generationJobId`, `runId`, `turnNo`와
`errorCode`, `retryable`, `message`가 모두 있다. 이 frame을 받으면 이미 보인 draft를 폐기하고
user-safe message를 오류 상태에 표시한다.

```text
id: 43
event: failed
data: {"generationJobId":"gen_01","runId":"run_01","turnNo":1,"errorCode":"TEXT_GENERATION_FAILED","retryable":false,"message":"Character response generation failed. Please try again."}
```

## Q11. 연결이 끊기면 POST를 재시도하는가, GET으로 복구하는가?

commit 전 연결이 끊기면 inline API가 provider stream을 취소하고 그 attempt를
`CLIENT_DISCONNECTED`, `retryable=true`로 terminal 처리한다. client의 첫 조치는 새 ID로 turn을
만들거나 generation-worker terminal을 기다리는 것이 아니라 같은 `clientMessageId`로 POST stream을
재시도하는 것이다. READY/`output_ready`가 이미 원자 commit된 race에서는 성공이 이 cleanup보다
우선하며 같은 ID 재시도가 committed terminal을 replay한다.

마지막으로 받은 durable event의 숫자형 ID가 `lastDurableId`라면 다음처럼 보낸다.

```http
GET /v1/runs/{runId}/events
Accept: text/event-stream
Last-Event-ID: 41
```

GET recovery는 이미 commit된 durable event를 확인하는 보조 경로다. 끊긴 동안의 `draft_delta`나
`draft_reset`을 replay하지 않으며 `Last-Event-ID` 다음의 durable event만 돌려준다. pre-commit
disconnect attempt가 retryable failure로 끝났다면 GET을 무기한 열어 두지 않고 같은
`clientMessageId`로 POST retry한다. 일부 draft를 이어 붙이지 않고 `output_ready`에서 확정본으로
교체한다.

acceptance 자체의 응답이 유실되어 재접수가 정말 필요한 경우에는 같은 `clientMessageId`로만
reconcile/retry한다. 의미가 불명확한 상태에서 새 ID를 만들지 않는다. 구버전 경로는 언제나
`POST /v1/runs/{runId}/messages → 202` 후 `GET /v1/runs/{runId}/events + Last-Event-ID`를 사용한다.

## Q12. TTS/audio/video가 늦어도 text를 계속 표시하는가?

그렇다. text draft와 committed sentence는 TTS나 video presentation 완료를 기다리지 않고 표시한다.
`audio` event의 `audioRef`는 재생 완료가 아니라 voice channel에 utterance가 수락되었다는 opaque
marker다. voice-channel mode에서는 `tts:<idempotencyKey>` 형식이며 URL이 아니고 fetch할 수 없다.
`null`이면 caption-only fallback, TTS dispatch 실패 또는 미전송을 뜻한다.

`videoRef`도 opaque media reference이며 URL scheme이나 CDN을 client 계약으로 가정하지 않는다.
video rendering이 없으면 `videoRef`는 `null`이고 `presetRef`가 static-preset fallback을 제공한다.
`output_ready.audioRefs`에는 `segments`와 같은 순서로 정확히 하나씩 대응하는 항목이 있다. media가
늦거나 null이어도 text를 숨기거나 draft를 다시 append하지 않는다.

## Q13. proxy에서 buffering/compression을 어떻게 꺼야 하는가?

Platform proxy는 upstream POST request body를 chat-svc에 전달하고, response buffering, compression 또는
transformation, body aggregation을 끈 뒤 각 SSE frame을 받은 즉시 client로 flush한다. 응답은
`Cache-Control: no-cache, no-transform`과 `X-Accel-Buffering: no`를 유지한다.

POST stream의 upstream read/idle timeout은 inline provider generation부터 text terminal
`output_ready` 또는 `failed`까지 포함한다. assessment, TTS, video와 다른 presentation 완료는
포함하지 않는다. keepalive comment는 `: keepalive`이고 최대 10초 간격으로 전송된다. proxy가
keepalive를 제거하거나 timeout을 더 짧게 설정하면 정상 generation을 disconnect로 오인할 수 있다.

## Q14. PostgreSQL NOTIFY와 Redis는 client가 알아야 하는가?

알 필요가 없다. `LISTEN/NOTIFY는 서버 내부 구현`이며, 클라이언트가 데이터베이스 연결을 만들거나
Redis credential을 가져서는 안 된다. client가 아는 표면 계약은 HTTP endpoint, SSE frame, `draftId + seq`,
numeric durable `id`, `Last-Event-ID`뿐이다.

현재 선택한 lean architecture는 다음과 같다.

```text
provider text delta
  → inline chat-api
  → attached POST SSE의 process-local draft_delta

accepted/sentence/output_ready/failed
  → durable generation event INSERT
  → POST SSE 또는 기존 GET SSE
```

current inline mode는 POST를 받은 API replica가 provider와 process-local stream을 함께 소유하므로
replica 사이에서 draft를 전달하지 않는다. PostgreSQL notification channel과 subscriber hub는
명시적으로 worker mode로 rollback할 때만 사용하는 compatibility transport다. 어느 mode든 draft
gap은 폐기하고 durable final 또는 같은 `clientMessageId` retry로 수렴한다.

## Q15. `delta마다 INSERT`하지 않는 이유와 replay tradeoff는 무엇인가?

`delta마다 INSERT`하면 짧은 응답도 여러 transaction, WAL, index update, table churn, autovacuum이
발생한다. 고빈도 polling까지 결합하면 active SSE connection마다 불필요한 DB read가 늘고,
검증 전 text가 final commit 전까지 durable DB에 남는다. 그래서 `draft_delta`와 `draft_reset`은
PostgreSQL row로 저장하지 않고 `NOTIFY`의 ephemeral data plane으로 보낸다.

그 대가로 disconnect나 listener gap 동안의 draft는 replay할 수 없다. 이 손실은 의도된 tradeoff이며,
`output_ready`/`failed`와 canonical Run DTO를 durable recovery 경계로 유지한다. client는 draft replay를
기대하지 않고 final replacement를 구현해야 한다.

초기에 검토한 더 넓은 방향은 `generation_events`에 `draft_delta`까지 INSERT하고 기존
`GET /events`와 `Last-Event-ID`로 draft replay를 제공하는 방식이었다. 이 방식은 replay가 가능하고
구현 표면이 단순해 보이지만, write amplification과 polling 비용이 커지고 미검증 text를 저장한다.
현재의 lean 선택은 별도 Redis 없이 낮은 TTFT와 기존 durable final을 유지하는 대신, draft replay를
포기하는 방식이다. 장애 시 fallback도 delta DB 저장으로 바꾸지 않고 durable final만 제공한다.

## 서버·운영자가 알아야 하는 선택값

### PostgreSQL LISTEN/NOTIFY의 고정값

- 직렬화된 UTF-8 NOTIFY payload는 7,000 bytes 이하로 제한한다. 제한을 넘는 text는 worker emitter가
  Unicode 경계를 보존해 여러 `draft_delta`로 나누고 각 조각에 연속 seq를 부여한다.
- API 인스턴스마다 LISTEN 전용 PostgreSQL connection을 정확히 1개 추가한다. 이 connection은
  SQLAlchemy application pool과 별개로 유지한다.
- API의 local subscriber queue는 connection당 최대 128개 event를 보관한다. queue overflow는 오래된
  delta를 임의로 이어 붙이지 않고 `draft_reset(reasonCode=STREAM_GAP)`으로 전환한다.
- inline chat-api directly produces draft events for its attached POST stream. The PostgreSQL publisher
  remains a transport boundary for the explicit worker-mode rollback compatibility path; that worker holds
  no LISTEN connection and publishes from a short transaction.
- worker-mode rollback compatibility를 활성화할 때만 DB connection budget에
  `API replicas × 1` LISTEN connection을 기존 API/worker pool 총합에 추가한다. current inline
  API는 process-local stream을 사용하며 Redis service나 Redis migration이 필요하지 않다.

### Redis adapter로의 미래 이관

PostgreSQL publisher/subscriber는 transport 경계 뒤에 있으므로, endpoint와 SSE event 계약을 바꾸지
않고 adapter를 교체할 수 있다.

- `Redis Pub/Sub`은 현재와 같은 ephemeral draft semantics에 대응한다. draft를 저장하거나 replay하지
  않으며, API replica fan-out과 처리량을 높일 수 있다. 대신 Redis 배포, connection pool, 모니터링,
  장애 대응이라는 운영 의존성이 추가된다.
- `Redis Streams`는 draft replay가 실제 제품 요구가 될 때만 선택한다. replay cursor, retention/trim,
  consumer group, 중복 소비와 재처리 정책을 관리해야 하므로 현재 lean contract보다 운영·구현 복잡도가
  크다. durable final은 이미 generation event table이 담당하므로 지금 도입하지 않는다.
- Redis로 이관해도 client가 PostgreSQL 또는 Redis를 직접 연결하지 않는 원칙은 변하지 않는다.
  draft replay를 새로 제공하려면 cursor와 retention semantics를 별도 계약으로 정의한 뒤 rollout한다.

## 구현·장애 시 금지 사항

- `draft_delta`를 canonical transcript에 저장하거나 `sentence`와 합쳐서 두 번 표시하지 않는다.
- `draft_reset` 뒤에 gap을 무시하고 text를 계속 append하지 않는다.
- commit 전 inline disconnect 뒤에 새 `clientMessageId`를 만들거나 worker terminal을 무기한
  기다리지 않는다. 같은 ID로 POST retry한다.
- `audioRef`나 `videoRef`를 URL로 조합해 임의로 fetch하지 않는다.
- proxy에서 SSE response를 모아서 한 번에 보내거나 compression으로 frame flush를 지연하지 않는다.
- 내부 PostgreSQL/Redis credential, DSN, raw user text를 client response나 운영 로그에 넣지 않는다.
