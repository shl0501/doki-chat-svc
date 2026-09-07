# Gemini Native Dialogue Streaming Design

- 대체됨(2026-09-07 인덱스 감사): 부분 → `2026-08-28-inline-sse-generation-design.md` — §5의 `DraftDeltaEmitter → PostgreSQL NOTIFY → hub` 홉 미사용. native 스트리밍 전환은 구현 완료. 본문은 역사 기록으로 불변. 인덱스는 `README.md`.

날짜: 2026-08-27
상태: 설계 승인됨, 구현 계획 작성 전
선행 구현: writer plain-text 출력과 PostgreSQL `LISTEN/NOTIFY` 기반 draft SSE

## 1. 목적

일반 dialogue writer를 Gemini OpenAI 호환 Chat Completions API에서 Gemini native
`streamGenerateContent` API로 전환한다. 외부 SSE 계약과 확정 데이터 경로는 유지하면서,
provider가 생성한 텍스트를 실제 생성 시점에 `draft_delta`로 전달하는 것이 목적이다.

이 작업은 provider별 최신 native API를 독립적인 adapter로 추가할 수 있는 경계도
정리한다. 모든 provider를 OpenAI 호환 형식에 맞추는 공통 adapter는 장기 기본값으로
사용하지 않는다.

## 2. 조사 결과와 문제 정의

2026-08-27 로컬 E2E에서 Platform API를 거친 SSE는 다음과 같이 동작했다.

| 지표 | 결과 |
|---|---:|
| HTTP 첫 `accepted` | 136ms |
| 첫 `draft_delta` | 3,740ms |
| `draft_delta` 수 | 4개 |
| `output_ready` | 4,000ms |

네 개의 draft가 3,740~3,741ms에 거의 동시에 도착했다. worker는 이미
`stream=True`와 `stream_options={"include_usage": True}`를 전달하고, provider callback을
곧바로 `DraftDeltaEmitter`에 넘긴다. 따라서 SSE, Platform API, PostgreSQL NOTIFY가 첫
텍스트를 문장 단위로 버퍼링한 것은 아니었다.

동일한 `gemini-3.6-flash`, 짧은 한국어 프롬프트, 최소 thinking 설정으로 provider
경계를 직접 비교했다.

| 호출 경로 | 첫 텍스트 | 후속 텍스트 | 완료 |
|---|---:|---|---:|
| OpenAI 호환 Chat Completions | 3,143ms | 나머지 2개 chunk가 3,144ms에 도착 | 3,144ms |
| native `streamGenerateContent` | 975ms | 1,033ms, 1,134ms에 순차 도착 | 1,164ms |

이 결과는 OpenAI 호환 호출이 스트림 객체를 반환하기 전에 응답을 대부분 생성했으며,
native API는 응답 생성 도중에 chunk를 전달했음을 보여준다. Google 공식 문서도 Gemini
API를 직접 사용할 수 있으면 native API를 권장하며, `streamGenerateContent`가 생성되는
응답 chunk를 SSE로 전송한다고 설명한다.

- <https://ai.google.dev/gemini-api/docs/openai>
- <https://ai.google.dev/api/generate-content>

## 3. 범위

### 포함 범위

- 일반 dialogue writer용 Gemini native text-streaming adapter를 추가한다.
- model config의 native endpoint 식별자를 추가한다.
- dialogue role이 요구하는 adapter capability를 bundle 출력 계약에 맞춰 검증한다.
- 새 model config와 content revision으로 신규 run을 native adapter에 연결한다.
- native chunk, usage, 종료 상태, safety 차단, transport 오류를 provider-neutral completion과
  예외로 변환한다.
- endpoint별 provider TTFT와 draft 전달 지연을 관측한다.
- 단위, 통합, 실제 provider canary와 브라우저 E2E를 추가한다.

### 제외 범위

- assessor, final writer, user-final-message를 이번 작업에서 native API로 전환하지 않는다.
- OpenAI, xAI 또는 향후 provider의 native adapter를 이번 작업에서 구현하지 않는다.
- 외부 SSE 이벤트 이름, payload, 재접속 계약을 변경하지 않는다.
- PostgreSQL NOTIFY를 Redis Pub/Sub으로 교체하지 않는다.
- 모델 자체나 prompt 품질을 변경하지 않는다.

## 4. 선택한 접근법

### 채택: Gemini native `streamGenerateContent` adapter

현재 provider-neutral port와 draft pipeline을 유지하고 Gemini 호출 경계만 native API로
교체한다. 실측으로 확인된 버퍼링 경계를 직접 제거하면서, client와 worker 계약에 미치는
영향이 가장 작다.

### 제외: OpenAI 호환 API 튜닝 유지

현재 코드에서 streaming 옵션은 이미 활성화되어 있다. 호환 endpoint가 response header와
chunk를 늦게 전달하는 동작을 애플리케이션 설정으로 통제할 근거가 없으므로 제외한다.

### 제외: Gemini Interactions API 즉시 도입

Interactions API는 최신 고수준 인터페이스이지만, interaction lifecycle과 event 유형을
새로 매핑해야 한다. 이번 목표는 plain-text dialogue TTFT 개선이므로 더 작은 native
`streamGenerateContent` 경계를 선택한다. 향후 Gemini 전 역할을 최신 API로 통합할 때 별도
설계로 검토한다.

## 5. 아키텍처와 데이터 흐름

외부 data flow는 다음과 같이 유지한다.

```text
Gemini native streamGenerateContent
  -> TextStreamingAuthorClient.on_text_delta
  -> DraftDeltaEmitter
  -> DraftEventPublisher
  -> PostgreSQL NOTIFY
  -> chat-api subscriber hub
  -> POST /messages:stream SSE draft_delta
  -> Platform API raw streaming proxy
  -> client

validated final text
  -> dialogue commit
  -> durable sentence/audio/video/output_ready
```

Gemini native adapter는 provider HTTP/SSE를 소비하고, 답변의 text part만 provider-neutral
`TextAuthorCompletion`과 `on_text_delta` callback으로 변환한다. worker, draft publisher,
chat-api SSE와 Platform API proxy는 변경하지 않는다.

## 6. Provider 확장 경계

### 6.1 Capability 기반 port

application은 provider endpoint가 아니라 필요한 기능에 의존한다.

```text
TextStreamingAuthorClient
  complete_text_stream(request, on_text_delta)

StructuredAuthorClient
  complete_structured(request)
```

dialogue bundle의 `responseSchemaVersion`이 plain text 계약이면
`TextStreamingAuthorClient`를 요구한다. 구조화 출력 계약이면 `StructuredAuthorClient`를
요구한다. 역할 조립 단계에서 필요한 capability가 없으면 provider 호출 전에 명시적으로
실패시킨다.

현재 `DialogueAuthorClient`가 두 capability를 모두 요구하는 교차 Protocol인 점은 완화한다.
새 native text adapter가 사용하지 않는 구조화 API까지 구현하도록 강제하지 않는다. 기존
JSON bundle은 기존 structured-capable adapter와 model config를 계속 핀한다.

### 6.2 Adapter registry

factory의 `(provider, endpoint)` registry를 유지하고 다음 조합을 추가한다.

```text
(google-gemini, generate-content) -> GeminiNativeTextAuthorClient
```

기존 조합은 유지한다.

```text
(google-gemini, openai-chat-completions) -> GeminiOpenAICompatibleAuthorClient
(openai, responses)                      -> OpenAIResponsesAuthorClient
(openai, openai-chat-completions)        -> OpenAICompatibleChatAuthorClient
(xai, openai-chat-completions)           -> OpenAICompatibleChatAuthorClient
```

향후 provider를 추가할 때는 provider의 최신 native API에 맞는 adapter와 registry entry를
추가한다. application port와 SSE 계약은 재사용하며, provider별 request/event/usage 변환은
각 adapter 내부에 둔다. 이번 작업에서는 별도의 동적 plugin framework나 범용 event DSL을
만들지 않는다.

## 7. Gemini Native Adapter 계약

### 요청 변환

- system message는 Gemini `systemInstruction`으로 변환한다.
- user와 assistant history는 Gemini `contents`의 `user`와 `model` role로 변환한다.
- `model`, `maxOutputTokens`, timeout과 최소 thinking 설정은 versioned model config에서
  읽는다.
- 이번 model config는 `gemini-3.6-flash`, `thinkingLevel=MINIMAL`, 최대 600 output token을
  사용한다.
- API key는 기존처럼 model config의 `apiKeyEnv`로만 해석하며 URL이나 로그에 기록하지
  않는다.

### 응답 변환

- candidate의 final-answer text part만 순서대로 이어 붙이고 즉시 `on_text_delta`에 넘긴다.
- thought 또는 thought summary part는 client draft에 보내지 않는다.
- 빈 text part는 무시한다.
- provider chunk 경계는 그대로 보존하며 임의의 글자, 단어 또는 문장 batching을 추가하지
  않는다. PostgreSQL payload 상한으로 인한 분할은 기존 `DraftDeltaEmitter`가 담당한다.
- usage와 provider response identifier가 있으면 provider-neutral completion에 보존한다.
- 첫 번째 비어 있지 않은 answer text part를 native provider TTFT로 기록한다.
- 정상 종료가 아니거나 최종 text가 비어 있으면 provider-neutral `AuthorClientError` 계열로
  변환한다.

## 8. 실패, 재시도와 최종 일관성

- native stream이 첫 draft 전에 실패하면 기존 worker retry를 사용한다.
- 일부 draft가 보인 뒤 실패하면 `draft_reset(GENERATION_RETRY)`를 발행하고 새 `draftId`로
  재시도한다.
- 동일한 generation attempt 안에서 OpenAI 호환 API로 자동 fallback하지 않는다. 서로 다른
  provider attempt의 text가 한 draft에 섞이거나 중복 생성되는 상황을 방지하기 위해서다.
- 출력 safety 또는 commit validation이 거부하면 기존처럼
  `draft_reset(OUTPUT_REJECTED)`를 발행하고 draft를 확정 기록에 사용하지 않는다.
- `output_ready`는 계속 durable 정본이다. client는 확정 segments로 draft를 교체한다.
- provider adapter 오류가 반복되어 worker의 최대 시도 횟수를 소진하면 기존 durable
  `failed` 이벤트를 기록한다.

## 9. 콘텐츠 전환과 롤백

새 versioned model config를 추가한다. endpoint는 `generate-content`이고, 기존 모델 이름,
thinking 수준, token 상한과 API key 환경 변수는 유지한다. 활성 plain-text dialogue bundle은
새 model config revision을 가리키도록 bump한다. 상위 chapter, quest와 pointer는 기존 content
revision 절차를 따른다.

배포 순서는 다음과 같다.

1. native endpoint와 양쪽 기존 endpoint를 모두 이해하는 코드를 먼저 배포한다.
2. 구 model config를 사용하는 회귀 테스트와 native canary를 실행한다.
3. 새 content revision을 publish하고 신규 run만 native endpoint로 전환한다.
4. endpoint별 TTFT, 오류율, `draft_reset`, validation 실패율을 관찰한다.

기존 run은 생성 시 핀된 content/model config를 계속 사용한다. 롤백할 때는 content pointer를
이전 revision으로 되돌려 신규 run을 OpenAI 호환 adapter로 복귀시킨다. 기존 native run은
핀된 config로 계속 처리할 수 있도록 native adapter 코드를 즉시 제거하지 않는다.

## 10. 관측성

다음 값을 원문 text 없이 기록한다.

- provider와 endpoint를 구분한 native provider TTFT를 기록한다.
- provider completion latency와 chunk 수를 기록한다.
- worker의 `generation.draft.first_published`를 유지한다.
- API의 `generation.draft.first_yielded`와 transport latency를 유지한다.
- `draft_reset` reason, provider 오류 종류와 validation 실패율을 유지한다.

provider TTFT, worker publish와 API yield를 분리하면 provider 생성, PostgreSQL transport,
SSE proxy 중 어느 경계가 지연을 만들었는지 판별할 수 있다.

## 11. 테스트와 승인 기준

### 자동 테스트

- fake native SSE stream으로 message role, system instruction, model 설정과 timeout 변환을
  검증한다.
- 여러 text chunk가 같은 순서와 내용으로 callback에 즉시 전달되는지 검증한다.
- thought, 빈 chunk, usage, 정상 종료, 비정상 종료, safety 차단과 빈 최종 응답을 검증한다.
- bundle 출력 계약과 adapter capability가 맞지 않으면 조립 시 실패하는지 검증한다.
- OpenAI 호환 Gemini, OpenAI Responses, assessor와 final writer 회귀 테스트를 실행한다.
- worker가 중간 stream 실패 시 draft reset 후 새 draft로 재시도하는 기존 통합 계약을
  유지하는지 검증한다.

### 실제 provider canary

동일한 대표 dialogue prompt set으로 native 경로를 30회 실행하고 다음 기준을 적용한다.

- 첫 `draft_delta` p95가 2,000ms 이하여야 한다.
- 응답이 2개 이상의 provider text chunk를 포함한 경우, 모든 chunk가 동일한 측정 시각에
  몰리지 않아야 한다.
- 모든 draft text를 순서대로 합친 값이 최종 adapter text와 정확히 같아야 한다.
- provider 오류, 빈 출력과 commit validation 실패가 발생하면 각 실패를 결과에 포함하고
  성공 표본에서 제외하지 않는다.

### E2E

fresh PostgreSQL에서 chat-svc, Platform API와 브라우저 client를 연결한다. 화면에서
`accepted -> draft_delta* -> sentence/audio/video -> output_ready` 순서, 첫 draft 시간,
chunk 수와 최종 치환을 확인한다. Platform API는 upstream SSE frame을 변형하거나 모으지
않아야 한다.

## 12. 후속 로드맵

이번 구현 이후 provider별 native 전환은 별도 설계와 배포 단위로 진행한다.

1. OpenAI 역할은 Responses API를 기본 native 경로로 정리한다.
2. xAI와 추가 provider는 각 provider의 최신 streaming/structured API adapter를 추가한다.
3. provider별 capability matrix와 canary 결과를 운영 문서에 기록한다.
4. Gemini assessor와 final writer의 최신 native structured API 전환은 dialogue 전환의
   안정성을 확인한 뒤 진행한다.

후속 전환에서도 application port, content pinning, endpoint별 adapter registry와 durable
SSE 최종 계약을 유지한다.
