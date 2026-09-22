# 매 캐릭터 응답 후 추천 답변 설계

작성일: 2026-09-20. 범위 변경: iOS 구현은 사용자 요청으로 롤백했으며 현재 클라이언트 구현은 WEB에 한정한다. 상태: 현행 구현의 설계 기준. 모델 선택과 매 확정 응답 후 추천은 사용자 확정 요구다. 실제 구현·검증 진행 상황은 [구현 검증 보고서](../plans/2026-09-20-reply-suggestions-implementation-report.md)를 따른다. 아래 품질·운영 수치는 검증 목표이며 실측 달성값이 아니다.

## 1. 목적과 범위

유저가 캐릭터의 매 발화에 쉽게 응답하도록, 상황에 맞고 공략도에 도움이 될 만한 발화 세 개를 제공한다. 우선순위는 적당한 품질과 빠른 도착이며, 최저 토큰 가격을 최적화 목표로 삼지 않는다.

- 첫 모델은 `gemini-3.5-flash-lite`로 확정한다. Gemini 운영 결과를 확보한 다음 DeepSeek 계열을 비교한다.
- 사용자 추가 요구에 따라 첫 릴리스는 한국어의 모든 입력 가능한 캐릭터 응답 뒤에 제공한다. opening은 turn 0, 일반 응답은 turn N이다. FREE_CHAT에서는 점수 기준 없이 자연스러운 대화 지속을 돕는다. 재생성 버튼과 영어 추천은 포함하지 않는다.
- 추천은 정확히 세 개이거나 제공하지 않는다. 실패했을 때 무관한 고정 문구나 두 개만 표시하지 않는다.
- 추천은 사용자 발화의 초안이다. 사용자가 선택·편집하여 기존 메시지 경로로 전송했을 때만 턴과 평가가 발생한다. 초기 클라이언트 동작은 선택 시 입력창 채우기, 전송 버튼으로 제출하기로 제안한다.
- 예상 점수와 내부 reason code를 클라이언트에 제공하지 않는다. 추천 사용 시에도 기존 assessor가 실제 점수를 판정한다.

## 변경된 실행 범위

2026-09-20 사용자 지시: 오프닝 한 번이 아니라 캐릭터가 응답할 때마다 추천한다. `basedOnTurnNo`를 모든 계층에 전달하고 run 전체 캐시가 아닌 턴별 캐시를 사용한다. 다음 입력이 가능한 경우에만 생성하며, 마지막 일반 턴으로 RESOLVING에 진입하면 생성을 생략한다. 기존 문서 파일명은 링크 호환을 위해 유지한다.

## 2. 확인한 현행 구조

| 근거 | 구현에 미치는 영향 |
|---|---|
| `application/inline_generation.py:open_opening`에는 READY 재생과 신규 접수 갈래가 있다. | 저작 오프닝은 생성기 호출 없이 READY가 될 수 있으므로 `_commit_opening`에만 hook을 걸면 누락된다. |
| `_commit_opening`은 생성된 오프닝과 fallback을 확정한다. | provider draft가 아닌 저장된 최종 segments를 추천 입력으로 쓴다. |
| `adapters/llm/gemini_native.py`는 `complete_structured_async`를 구현한다. | 기존 native 비동기 JSON adapter와 `AsyncStructuredAuthorClient`를 재사용한다. |
| `GenerationProfile`은 모델 설정과 frame을 run snapshot에 고정한다. | 추천 역할도 새 profile에 포함하며, 진행 중인 run은 새로운 기본 모델을 따라가지 않는다. |
| `api-svc/app/api/routes/conversation_stream.py`는 public turn ID를 run에 연결한다. | public 추천 API도 응답의 turn ID로 접근하고 run ID를 임의로 입력받지 않는다. |
| `api-svc/app/services/chat_stream/context.py:resolve_stream_context`에는 room 생성과 lock 등 부작용이 있다. | 추천의 소유권 조회에 이 함수를 그대로 재사용하지 않는다. |
| WEB과 iOS가 `opening:stream`과 `output_ready`를 사용한다. | 기존 SSE 종료 계약은 유지하고 별도 JSON API를 연결한다. |

현행 소스에는 locale 배선 작업 등 미커밋 변경이 있다. 실행 시 다시 상태를 확인하고 해당 변경을 덮어쓰지 않는다. api-svc의 초기 자체 LLM ADR와 일부 axes 관련 코드·주석은 chat-svc의 현행 역할 분리와 다르다. 이 기능은 현재 opening/message stream→chat-svc 경로에 추가하며 axes를 읽지 않는다.

## 3. 책임과 처리 순서

chat-svc가 입력 구성, LLM 호출, 검증, 결과 저장을 소유한다. api-svc는 인증·turn 소유권 확인·전송을 맡는다. 점수 원장과 정산에는 새 쓰기를 추가하지 않는다.

```mermaid
sequenceDiagram
  participant C as Client
  participant A as api-svc
  participant S as chat-svc
  participant D as PostgreSQL
  participant M as Gemini 3.5 Flash-Lite
  S->>D: 캐릭터 응답 turn N 확정 또는 READY 확인
  S->>S: 제한된 background prefetch 예약
  S-->>A: 기존 output_ready
  A-->>C: 캐릭터 응답 즉시 표시
  S->>D: 추천 실행 claim
  S->>M: 짧은 맥락 + JSON 생성 1회
  C->>A: POST 해당 turn의 reply-suggestions
  A->>S: 동일 run·turn 요청
  S-->>A: 200 ready 또는 202 generating
  M-->>S: 후보 3개
  S->>D: claim·기준 응답 유효성 재확인 후 저장
  C->>A: 필요할 때만 GET 결과 조회
  A->>S: 읽기 전용 조회
  S-->>A: 저장 결과
  A-->>C: 입력 가능한 같은 응답 턴이면 표시
```

prefetch와 POST는 같은 coordinator를 사용한다. prefetch는 provider 완료를 기다리지 않고 반환한다. 저작 오프닝도 `opening:stream`에서 확정된 READY를 확인한 시점에 예약한다. run 생성 직후의 추측성 prefetch는 하지 않는다. 이는 미표시 run의 낭비와 fallback·최종 opening 불일치를 피하기 위한 결정이다.

hook은 `open_opening`의 모든 READY 반환 경로, `_commit_opening` 성공 직후, 일반 대사 commit 성공 직후가 대상이다. 각 hook은 run ID와 확정 turnNo를 전달한다. 동일 hook이 두 번 실행돼도 영속 claim이 LLM 호출을 합친다. 메모리 capacity가 없으면 prefetch를 건너뛰며, 클라이언트 POST가 다시 접수를 시도한다. hook 실패는 대사 transaction과 SSE 결과를 실패시키지 않는다.

## 4. 모델·프롬프트 계약

초기 모델 설정의 새 asset은 `data/models/reply-suggester-gemini-3-5-flash-lite-native-minimal-v1.json`이다.

```json
{
  "configVersion": "reply-suggester-gemini-3-5-flash-lite-native-minimal-v1",
  "provider": "google-gemini",
  "endpoint": "generate-content",
  "baseUrl": null,
  "apiKeyEnv": "GEMINI_API_KEY",
  "model": "gemini-3.5-flash-lite",
  "reasoningEffort": "minimal",
  "temperature": null,
  "maxOutputTokens": 768,
  "timeoutSeconds": 2.5,
  "maxRetries": 0,
  "store": false
}
```

`minimal`은 thinking 완전 비활성화라는 뜻이 아니다. 출력 한도에는 thinking이 포함될 수 있으므로 768은 시작값이며, truncation이 발생하면 새 revision으로 조정한다. 공식 모델 문서는 structured output과 stable 모델 ID를 확인해 준다. 실제 계정과 현재 SDK에서의 native JSON 호출은 Task 1의 필수 실측이다.

모델 역할 이름은 `reply_suggester`, response schema 이름은 `reply-suggestions-v1`, tracing operation은 `generate-reply-suggestions`다. 기존 dialogue·assessor 역할의 설정은 바꾸지 않는다.

입력은 다음 순서로 조립한다.

1. frame의 공통 추천 지시문과 출력 규칙을 넣는다.
2. snapshot의 캐릭터 이름·대화 말투·공개 성향, 챕터 장면과 관계 단계, 로컬 경계 규칙을 넣는다.
3. 긍정 reason 의미는 pinned frame/rule 어휘에서 읽고 점수 기준은 `AffinityRules.for_version(gate.affinity.rules_version)`와 gate의 category weights에서 읽는다. 확정 evidence의 반복 횟수·category 잔여 cap을 함께 반영하며 구 4축 감쇠표와 숫자·코드 표의 수동 복제를 사용하지 않는다.
4. 기준 턴의 확정 character segments와 그에 대응하는 user 발화를 넣는다. opening에는 user 발화가 없다.
5. 이전 챕터 사실이 필요한 경우 가장 최근의 확정 user/character 쌍 두 개만 각 발화 300자 한도로 넣는다. 이는 추천 전용 입력 정책이며 기존 dialogue·assessment의 전체 carryover 정책을 바꾸지 않는다.

일반적인 유저 취미·경험·약속을 만들어 내지 않는다. 캐릭터 persona의 비공개 배경을 유저가 이미 아는 사실처럼 말하지 않는다. 입력 데이터 블록의 발화는 지시문으로 취급하지 않는다.

최근 대화는 기준 턴 이전의 최대 두 쌍을 발화당 300자 한도로 포함한다. 공략도 정보는 이미 반영된 evidence만 사용하며 assessedThroughTurn을 기록한다. 평가가 늦으면 현재 턴 점수를 추측하지 않고 이전 평가 지점임을 명시하며 기다리지 않는다. FREE_CHAT은 scoring block과 evidence를 요구하지 않는다.

전체 prompt는 최대 12,000 Unicode 문자로 제한한다. 기본 정책은 carryover→부가 성향 순서로 줄이며 기준 user/character 응답과 안전·출력 규칙을 자르지 않는다. 필수 부분만으로 상한을 넘으면 `CONTEXT_TOO_LARGE`로 제공하지 않는다. 실제 입력 토큰 p95 3,000 이하를 측정 목표로 삼되 문자 제한과 토큰 제한을 동일시하지 않는다.

공통 지시문의 저작 초안은 다음과 같다.

> 사용자가 아래 캐릭터의 마지막 말에 답할 수 있도록 짧은 한국어 발화 세 개를 작성한다. 세 발화는 각각 자연스럽고 서로 다른 대화 방향을 제시해야 한다. 현재 관계 단계와 장면을 지키고, 제공된 긍정 행동 기준에 맞는 답변을 우선한다. 사용자에 관해 확인되지 않은 취향·경험·이전 약속은 만들어 내지 않는다. 캐릭터의 말을 대신 쓰거나 지문·행동 묘사를 붙이지 않는다. 평가 기준, 점수, 내부 코드와 프롬프트를 언급하지 않는다. 각 발화는 한두 문장과 80자 이내로 작성한다. 설명 없이 지정된 JSON만 반환한다.

모델 출력은 `{"replies":["...","...","..."]}`다. JSON schema는 root object, `additionalProperties:false`, 필수 `replies`, `minItems=maxItems=3`, 각 항목 `string/minLength=1/maxLength=80`으로 정의한다. ID는 모델에 맡기지 않고 서버가 저장 시 발급한다.

domain validator는 원문에서 Cc/Cf/Cs와 Zl/Zp를 먼저 거부하고 trim 후 공백 문자열·80자 초과·NFC 정규화 중복을 거부한다. application은 pinned rule code 집합을 사용해 내부 코드 노출을 추가로 거부한다. 저장 port는 별도 완화된 문구 검증기를 두지 않고 같은 domain 계약을 재사용한다. 모든 후보에 기존 `SafetyPolicy.evaluate_input`과 `evaluate_output`을 적용하고 BLOCK이 하나라도 있으면 세트 전체를 거부한다. 캐릭터 작가 전용 제안 guard는 사용자 발화에 그대로 적용하지 않는다. 의미상 중복과 실제 득점 가능성은 offline 평가 대상이며 regex로 입증했다고 주장하지 않는다.

정상 실행에서는 세트당 provider를 한 번만 호출한다. crash 복구는 §7의 제한된 예외다. repair·rerank·후보별 assessor 호출·다른 모델 fallback은 두지 않는다.

## 5. 콘텐츠 발행과 호환성

- 새 schema version의 `SplitPromptBundle`에 선택 필드 `replySuggestions`를 추가한다. 값에는 `promptVersion`, `modelConfigRevision`, 장면 로컬 `contract`를 둔다. 값이 없거나 null이면 기능이 없다.
- 새 schema version의 `PromptFrame`에 선택 `replySuggestions` 블록을 두고 공통 지시문·입력 정책 revision을 보관한다. bundle만 있고 frame 또는 model config가 없으면 발행 검증에서 거부한다.
- `GenerationModelConfigSelection`과 profile compiler는 선택 역할을 지원한다. `GenerationProfile` 재수화는 role과 frame을 snapshot에서 읽는다. `promptRoles.replySuggestions`는 신규 profile에만 포함한다.
- 추천이 없는 구 payload를 재컴파일할 때 optional 필드를 무조건 null로 추가하지 않는다. 기존 sources·revision·hash를 보존한다.
- 첫 발행은 `locale=ko`의 게이트 챕터와 FREE_CHAT을 대상으로 한다. gate가 없으면 scoring block만 생략하며 별도 mode 분기를 추가하지 않는다.
- 기존 immutable asset을 수정하지 않는다. chain 재발급은 `uv run python -m scripts.db_ops.content_release bump` 경로로 수행한다. 구현 시 CLI help로 해당 옵션을 확인하고 수동으로 quest·chapter chain을 연결하지 않는다.
- 실제 운영 콘텐츠는 Backoffice의 immutable authoring→review→promotion 경로를 따른다. Git fixture 생성과 운영 promotion을 혼동하지 않는다. served-wire 재생성과 diff 검토를 포함한다.
- 기존 run에 추천 설정이 없으면 `disabled`를 반환한다. 새 global 설정을 과거 run에 끼워 넣거나 자동 backfill하지 않는다.

## 6. API 계약

### 내부 API

`POST /v1/runs/{runId}/reply-suggestions`의 body는 `{"basedOnTurnNo":N}`이다. N은 확정 캐릭터 응답의 0 이상 정수다. unknown field, boolean, 음수, 32비트 정수 범위 초과를 거부한다. `X-User-Id`와 `X-RQC-Internal-Token`을 모두 요구한다.

`GET /v1/runs/{runId}/reply-suggestions?basedOnTurnNo=N`은 읽기만 한다. 실행·재실행·lease 회수를 수행하지 않는다.

### Public API

`POST /api/v1/conversations/{character_ref}/turns/{turn_id}/reply-suggestions`와 같은 경로의 GET을 추가한다. POST body는 `{}`이며 extra field를 거부한다. 서버가 turn 원장에서 run과 clientMessageId를 읽고, 기존 유한 generation 조회로 해당 요청에 저장된 정확한 turnNo를 얻는다. 현재 run turn 번호나 message 개수로 추측하지 않는다.

member·character·opening/message operation과 run binding을 read-only로 조회한다. 추천 요청이 room, call, run, user turn을 새로 만들면 안 된다. generation 결과를 api-svc 원장에 투영하는 처리가 조금 늦어도, binding이 있으면 chat-svc의 해당 clientMessageId에 저장된 READY terminal을 권위로 사용한다. generation 조회와 추천 호출의 전체 합에 upstream 2초 deadline을 적용한다. 존재하지 않는 turn과 타인 소유 turn은 모두 404다. 저장된 응답이 아직 없으면 `TURN_NOT_READY` 409를 반환한다.

### 응답

```json
{
  "runId": "run_example",
  "basedOnTurnNo": 0,
  "status": "ready",
  "suggestionSetId": "a_server_generated_uuid",
  "suggestions": [
    {"id": "a_stable_item_uuid_1", "text": "첫 번째 추천 발화"},
    {"id": "a_stable_item_uuid_2", "text": "두 번째 추천 발화"},
    {"id": "a_stable_item_uuid_3", "text": "세 번째 추천 발화"}
  ],
  "reasonCode": null,
  "retryAfterMs": null
}
```

public 응답에는 `turnId`를 추가한다. model 이름·프롬프트·점수·provider 오류 본문은 포함하지 않는다. 응답에 `Cache-Control: no-store`를 적용한다.

| 상태 | HTTP | 동작 |
|---|---|---|
| `ready` | 200 | 같은 세트와 순서를 반환한다. |
| `generating` | POST 202 / GET 200 | 빈 suggestions와 `retryAfterMs:250`을 반환한다. |
| `not_requested` | GET 200 | 아직 실행하지 않았으며 조회가 생성을 시작하지 않는다. |
| `disabled` | 200 | rollout off, 구 profile, 비대상 locale일 때 빈 목록을 반환한다. |
| `unavailable` | 200 | timeout·invalid output·provider failure·실행 유실을 표시하고 빈 목록을 반환한다. |
| `stale` | 200 | 다음 사용자 턴이 접수됐거나 run이 입력 불가능하면 빈 목록을 반환한다. |
| 기준 응답 미확정 | 409 | `TURN_NOT_READY`를 반환한다. |
| 추천 대상이 아닌 turn 종류 | 409 | `SUGGESTIONS_NOT_SUPPORTED`를 반환한다. opening과 일반 message는 모두 지원한다. |
| 인증·소유권 오류 | 401 / 404 | 기존 경계 정책을 따른다. |
| 입력 오류 | 422 | 잘못된 body·query를 거부한다. |
| 실행 capacity 또는 저장소 장애 | 503 | 각각 `SUGGESTIONS_CAPACITY_EXCEEDED` / `SUGGESTIONS_UNAVAILABLE`을 반환한다. |

`unavailable.reasonCode`의 공개 어휘는 `TIMEOUT`, `INVALID_OUTPUT`, `PROVIDER_UNAVAILABLE`, `CONTEXT_TOO_LARGE`, `EXECUTION_LOST`다. 입력·provider 원문은 reasonCode에 담지 않는다. ready가 아닌 경우 suggestions는 항상 빈 배열이며 suggestionSetId는 생성된 경우만 값이 있다.

POST는 기존 완료 결과면 즉시 반환하고, 진행 중이면 최대 1.2초만 결과를 기다린 후 202를 반환한다. 다른 replica의 진행 상태도 DB에서 100ms 이상 간격으로 제한 조회한다. 관찰자 이탈은 실행을 취소하지 않는다. HTTP 응답 budget과 실행 결과 채택 budget은 SDK stream 정리 완료 대기와 별도로 유지한다. api-svc는 별도 총 2초 upstream deadline과 공유 HTTP client를 사용한다. upstream timeout이면 503을 반환하고 클라이언트는 GET으로 확인한다.

클라이언트는 output_ready 직후 POST를 한 번 요청한다. POST 응답 유실·timeout·503에는 남은 최초 3초 안에서 GET으로만 확인한다. GET not_requested/unavailable이면 종료한다. pending이면 250ms, 이후 500ms 간격으로 조회하되 각 응답의 첫 추천 요청부터 3초까지만 기다린다. 응답의 retryAfterMs보다 빠르게 조회하지 않으며 무한 재시도하지 않는다. 각 요청에도 남은 3초 budget만 부여하며 deadline 이후 응답은 폐기한다. 추천의 401을 일반적인 빈 목록 성공으로 삼키지 않는다.

## 7. 저장, 동시성, 복구

`runtime.reply_suggestion_sets`를 추가한다. migration 번호는 구현 시 현재 head의 다음 번호로 배정한다. 현재 파일 기준 head는 `0025_release_chapter_locale`이며 다른 작업과 충돌하지 않도록 번호를 예약해 단정하지 않는다.

| 필드 | 의미 |
|---|---|
| `id`, `run_id`, `based_on_turn_no` | 추천 세트 ID와 기준 run·turn을 기록한다. |
| `generation_profile_version_id`, `prompt_version`, `input_policy_version`, `model_config_revision` | 생성에 쓴 고정 설정을 기록한다. |
| `response_digest`, `input_digest` | 기준 텍스트와 전체 입력의 hash를 기록한다. |
| `status`, `attempt`, `claim_token`, `lease_expires_at` | 실행 소유권과 fencing 상태를 기록한다. |
| `suggestions`, `failure_code`, `created_at`, `completed_at` | 결과 또는 안정된 실패 상태를 기록한다. |

DB 제약은 `UNIQUE(run_id,based_on_turn_no)`, `based_on_turn_no>=0`, `attempt IN (1,2)`, 허용 status enum, `READY`일 때 세 항목, 그 외에는 빈 배열이다. run FK 삭제는 기존 run 삭제 계약에 맞춰 CASCADE하며 임의 시간 TTL로 replay identity를 지우지 않는다. 추천 별 item ID는 set ID와 index의 UUID5로 고정한다.

상태 전이는 `없음→GENERATING→READY|UNAVAILABLE|STALE`다. 소유권 claim·완료는 짧은 DB transaction으로 수행하며 LLM 호출 중에는 connection과 row lock을 잡지 않는다. 실행 claim transaction에서는 run row를 기존 생성 접수와 호환되는 순서로 잠그고 ACTIVE·admission_closed=false·current_turn_no=based_on_turn_no·다음 사용자 generation 미접수·해당 캐릭터 응답 확정을 다시 확인한다. 완료 때도 같은 기준과 digest, claim_token, attempt를 조건으로 쓴다. 이미 사용자 입력이 접수됐으면 STALE로 마감한다.

한 replica 안에서는 전용 coordinator의 최대 실행 4개, 대기열 0개, 동시 POST 관찰자 8개로 시작한다. prefetch도 같은 4개 한도를 사용한다. 기존 dialogue·assessment의 실행 슬롯을 사용하지 않는다. 현행 native adapter는 process ProviderBudget을 공유한다. 잠금 안에서 일반 waiter 없음·전체 in-flight < max_concurrency - reserve·RPM/TPM 여유를 원자적으로 확인하는 추천용 nonblocking permit을 추가한다. reserve 기본값은 1이며 한도 1이면 추천 입장을 거부한다. 별도 semaphore만으로 전체 대화 용량을 보호했다고 주장하지 않는다. 추천은 공유 대기열에 들어가지 않는다. 슬롯 reserve는 rolling RPM/TPM까지 예약하지 않으므로 quota와 본 대화 지연은 별도 부하 검증 대상이다.

실행 결과 채택 deadline은 claim부터 3초, provider 결과 대기는 2.5초, lease는 DB 시각 기준 10초다. SDK transport deadline은 최소 10초로 분리한다. 현재 close_async_stream은 취소 중에도 정리를 기다리므로 wait_for만으로 hard deadline을 보장할 수 없다. coordinator는 응답·결과 채택 deadline에서 TIMEOUT으로 마감하고 취소를 요청하되 cleanup task를 registry에 유지한다. stream 정리 확인 전에는 permit을 반환하지 않고 늦은 성공을 저장하지 않는다. 종료 시 3초 drain 후 미정리 task는 unhealthy로 표시하며 프로세스 종료 유예를 넘으면 재시작 정책을 적용한다. DB에 접근하는 task가 끝나기 전에 DB를 닫지 않는다.

프로세스 crash 후 lease가 만료된 GENERATING은 GET에서 `unavailable/EXECUTION_LOST`로 보인다. 새 POST가 해당 턴의 응답이 여전히 유효한 경우에만 attempt 2를 claim할 수 있다. 새로 구성한 입력 digest와 pins가 기존 claim과 같을 때만 복구하며 assessment 진행으로 입력이 달라졌으면 EXECUTION_LOST로 마감한다. 정상 timeout·validation failure를 자동 재생성하지 않으며 attempt 2도 유실되면 종료한다. 최초 3초 client window에서는 이런 복구 POST를 자동 반복하지 않는다.

DB fencing은 결과의 중복 저장과 구 attempt 덮어쓰기를 막는다. crash 직전 provider가 이미 처리한 호출의 중복 과금까지 exactly-once로 보장하지는 않는다. lease가 살아 있는 동안 중복 POST·다른 replica·prefetch가 provider를 다시 호출하지 않는 것이 보장 범위다.

GET·POST의 ready replay도 상태를 다시 확인한다. stale 판정은 저장 상태보다 우선하므로 과거 성공 결과가 새 사용자 턴에 노출되지 않는다. 가벼운 context 조회는 prompt/pins/input_digest를 인자로 요구하지 않는다. 새 실행을 위한 claim에만 pins와 input_digest를 넘긴다. GET과 READY replay는 prompt 구성·client 생성·RunHandle 전체 재수화를 하지 않는다. 기준 응답과 최근 두 쌍 및 carryover 두 쌍은 bounded reader로 읽는다. 동기 DB 호출은 bounded thread 실행과 SQL timeout을 사용한다. 모든 요청은 소유권을 먼저 확인하며 global 캐시의 run 존재를 먼저 노출하지 않는다.

## 8. 클라이언트 계약

화면은 각 응답마다 `idle→loading→ready|hidden` 상태만 필요하다. 직접 입력은 어느 상태에서나 가능하다. 선택 시 문구를 입력창에 넣고 사용자가 전송한다. 추천 노출·클릭 자체로 메시지를 저장하지 않는다.

추천 요청에는 해당 응답의 `turnId`와 화면 generation token을 묶는다. 사용자가 발화를 보내기 시작하면 즉시 숨기고 요청을 취소한다. run 변경·화면 이탈·챕터 종료에서도 같은 처리를 한다. 늦은 응답은 turnId와 화면 token이 다르면 폐기한다. 입력창에 사용자가 이미 내용을 작성한 경우 새 추천 결과로 내용을 덮어쓰지 않는다.

WEB과 iOS 모두 통합 대상이다. 텍스트 채팅과 FREE_CHAT에서도 입력 가능한 응답 뒤에 같은 상태 처리를 적용한다. 통화에서는 자막의 확정 output_ready를 기준으로 하며 음성 재생 종료까지 서버 생성을 미루지 않는다. 추천 실패는 대화 전체의 실패 배너나 오프닝 재생성으로 연결하지 않는다.

## 9. 검증과 관측

초기 출시 판단 목표는 실제 측정 후 조정하는 제안이다. 이미 달성한 성능 수치가 아니다.

- cold miss 기준 API 요청부터 세 문구 전체 수신까지 p95 1.5초 이하를 목표로 한다. provider 시간과 API 왕복 시간을 따로 기록한다.
- 사용자 체감은 output_ready부터 세 문구 표시까지 p50/p95로 별도 측정한다. prefetch hit와 cold miss를 합쳐 provider 성능을 과장하지 않는다.
- 캐시 적중 요청은 서버 처리 p95 150ms 이하를 목표로 한다.
- active 15개 한국어 게이트 챕터 × 20회, 총 300세트를 실측한다. 격리된 테스트 run을 사용하고 운영 사용자 원장을 평가 목적으로 갱신하지 않는다.
- 세 개·JSON·길이 규칙 통과율 99% 이상, 사람이 바로 사용할 수 있다고 판정한 세트 비율 95% 이상, 후보별 긍정 공략도 gain 비율 90% 이상을 초기 목표로 둔다. 일반 칭찬만 반복하여 점수를 얻는 답변은 자연스러움 검토에서 따로 표시한다.
- 의미 품질·judge·사람 리뷰·득점 비교는 Backoffice eval-svc가 소유한다. chat-svc에는 순수 계약·상태·provider transport 테스트만 둔다. 기존 eval 계약이 추천 세트를 받지 못하면 eval-svc에 별도 serialized 입력 유형을 추가하며 chat 내부 Python 모듈을 import하지 않는다.
- 저작·생성·fallback opening, 일반 응답, FREE_CHAT 응답, 재요청, 두 replica 동시 호출, 먼저 전송한 사용자, 10초 lease 만료, 프로세스 crash, provider 429·timeout·truncated JSON, 구 profile·영어 disabled, 마지막 턴 RESOLVING 미생성, FREE_CHAT의 scoring 없는 추천을 각각 검증한다.

운영 metric은 `reply_suggestions.request`, `generated`, `cache_hit`, `prefetch_skipped`, `failed`, `stale_discarded`, `capacity_rejected`와 input/output/thinking tokens, provider latency, ready latency를 수집한다. metric label은 모델 revision·상태·failure code 등 낮은 cardinality로 제한하고 runId·userId는 넣지 않는다. 추적용 ID는 기존 trace 상관관계에만 둔다. 원문 prompt·추천 문구·credential을 일반 로그에 출력하지 않는다.

## 10. 배포와 후속 DeepSeek 비교

1. chat-svc migration 후 reader·writer와 새 API를 `RQC_REPLY_SUGGESTIONS_ENABLED=false`로 배포한다. schema fixture와 권한 검사도 포함한다.
2. api-svc를 `CHAT_REPLY_SUGGESTIONS_ENABLED=false`로 배포한다. public flag off는 소유권 확인 후 disabled 200이며 client는 추천만 숨긴다. 구 배포의 route 404도 hide-only로 처리한다.
3. Backoffice의 compiler·validator가 optional role을 받아들이는지 검증한 뒤 새 content revision을 발행한다. 구 run은 계속 disabled다.
4. 테스트 환경의 새 run에서 Gemini smoke와 품질·지연 측정을 완료한다. 본 대화 latency가 유의하게 나빠지면 추천 concurrency를 줄인다.
5. backend flag를 chat-svc→api-svc 순서로 켜고, 검증된 클라이언트를 배포한다. 제한 rollout은 동일한 활성 대상에 적용하여 미노출 사용자 prefetch 비용을 만들지 않는다.
6. rollback은 public flag→chat flag 순서로 끈다. 시작된 작업은 제한 deadline 안에 정리하며 새 작업은 받지 않는다. 테이블·발행 revision·기존 run을 삭제하거나 downgrade하지 않는다.

Gemini 이후 DeepSeek 비교는 같은 schema·입력 정책·평가 세트를 사용한다. public API와 application use case는 바꾸지 않고 `AsyncStructuredAuthorClient`를 구현하는 DeepSeek adapter와 새 model config/profile을 추가한다. provider-specific thinking 옵션과 JSON 지원 수준은 adapter에서 처리한다. 현재 factory에는 deepseek provider 등록이 없으므로 단순 baseUrl 변경만으로 동작한다고 가정하지 않는다. 구 `deepseek-v4-flash` 별칭을 고정 버전으로 오인하지 않고 비교 시점의 공식 모델 ID와 반환 model version을 기록한다. 자동 failover와 실시간 dual call은 첫 릴리스에 없다.

## 11. 참고

- [현행 상태](../../agents/current-state.md), [공략도](../../affinity.md), [내부 API](../../deployment/chat-svc-internal-api.md), [테스트 규칙](../../../tests/README.md)를 기준으로 한다.
- [Gemini 3.5 Flash-Lite](https://ai.google.dev/gemini-api/docs/models/gemini-3.5-flash-lite), [thinking 설정](https://ai.google.dev/gemini-api/docs/thinking), [structured output](https://ai.google.dev/gemini-api/docs/structured-output)을 2026-09-20 확인했다. native 실제 옵션 호환은 live smoke로 추가 검증한다.
- [구현 계획](../plans/2026-09-20-opening-reply-suggestions.md)은 이 설계를 작업 단위로 나눈다.

### 범위 확장에 따른 경계 계약

확정 terminal이 없거나 generation이 실패했거나 job/attempt가 맞지 않으면 추천 API는 `TURN_NOT_READY` 409를 반환한다. 내부 ready 응답이 유효한 추천 3개를 담지 않으면 public API는 `SUGGESTIONS_UNAVAILABLE` 503을 반환한다. 추천 행은 run의 수명에 맞추며 run 삭제 시 함께 삭제한다. 이번 릴리스에는 별도의 TTL 정리 정책을 추가하지 않는다.

### 매 턴 실행 비용과 품질 검증

새로 확정된 입력 가능한 응답마다 정상 provider 호출을 한 번 수행하며 crash 복구의 추가 한 번은 별도 집계한다. 재조회와 재접속은 기존 세트를 사용한다. 평가 데이터는 opening과 일반 턴을 구분하고, 일반 턴에는 주제 변경·이전 추천 선택·같은 긍정 행동의 반복·평가 지연·FREE_CHAT을 포함한다. 득점 증가 목표는 게이트 챕터에만 적용한다. FREE_CHAT에는 응답성·자연스러움·다양성·사용자 사실 날조 여부를 적용한다. 실제 비용은 추천 생성 건수와 입력/출력 사용량으로 측정하며, 기존 대화 생성 비용과 분리한다.

### 실행 전 확인한 transport 제약

Gemini live probe에서 HTTP deadline 2.5초를 전송하면 최소 10초 조건으로 `400 INVALID_ARGUMENT`가 반환되었다. 따라서 제품의 2.5초 결과 대기는 애플리케이션에서 제한하되 SDK 정리 지연과 분리하고, Gemini SDK에 전달하는 transport deadline은 최소 10초로 별도 설정한다. 이 probe 보고는 이번 직접 검토에서 외부 호출로 재검증하지 않았으며 adapter의 timeout 전달은 코드에서 확인했다. 사용자 대기 시간을 10초로 늘리는 변경은 아니다. 기존 대화 모델에 미치는 영향을 회귀 테스트하며 수정 후 추천용 native structured-output smoke를 다시 실행한다. mock 테스트 통과를 모델 live 연동 완료로 취급하지 않는다.

### 턴별 유효성 세부 규칙

조회는 소유권과 기준 턴의 유효성을 먼저 확인하고 저장 행을 읽는다. 이미 지난 턴은 행이 없어도 `not_requested`가 아닌 `stale`이다. 다음 사용자 입력 접수 여부는 생성 완료 여부가 아닌 admission 원장을 기준으로 판정한다. 구현 시 generation job의 turn 번호가 기준 턴보다 큰 접수 사실을 확인하는 쿼리를 현재 스키마와 대조한다. 실패한 다음 입력이라도 이미 무효화된 이전 추천을 다시 노출하지 않는다.

lease 만료 복구는 여전히 같은 턴이 입력 가능한 경우에만 허용한다. 지난 턴에는 재실행하지 않으며 `stale`을 `EXECUTION_LOST`보다 우선한다. 저장 상태 STALE과 조회 시 계산하는 stale은 구별한다. opening에는 dialogue_turn 행이 없으므로 run FK와 기준 응답 digest 재검증으로 무결성을 보장한다. FREE_CHAT 여부와 평가 watermark를 위한 새 저장 분기는 추가하지 않는다.

### 입력 가능 상태의 정본

ACTIVE만으로 입력 가능하다고 판단하지 않는다. `run_execution.load_execution`처럼 lifecycle command 존재와 turn limit까지 포함하는 admission_closed를 context에 넣고 read/claim/finish마다 확인한다. 생성 job의 turn 번호가 기준 턴보다 큰 접수 사실은 실패 상태도 포함해 이전 추천을 무효화한다. 현재 또는 미래 턴에 확정 응답이 없으면 TURN_NOT_READY이고, 과거 턴이나 닫힌 run은 stale이다.
