# 세션 시작 캐릭터 오프닝 생성 설계

- 대체됨(2026-09-07 인덱스 감사): → 현행 authored opening(`docs/deployment/chat-svc-internal-api.md`, 스펙 없음) — 플래그 `RQC_GENERATED_SESSION_OPENING_ENABLED` 폐지, 첫 마디 정본은 챕터 콘텐츠 `opening{text,audioRef}`, migration 0017은 baseline 재작성으로 소멸. `opening:stream`은 생존. 본문은 역사 기록으로 불변. 인덱스는 `README.md`.
- 작성일: 2026-08-29
- 상태: 구현 준비 완료 — 백엔드 범위, iOS 제외
- 대상: `relationship-quest-chat`(chat-svc), `api-server`
- 선행: 2026-08-15 chapter-opening-line, 2026-08-19 prompt-code-separation, 2026-08-28 inline-sse-generation
- 구현 계획:
  - chat-svc: `docs/superpowers/plans/2026-08-29-generated-session-opening-chat-svc.md`
  - api-server: `../../../../api-server/docs/superpowers/plans/2026-08-29-generated-session-opening-api-server.md`

## 1. 결론

LLM으로 생성하는 방향이 맞다. 고정 문구만으로는 페르소나, 현재 장면, 관계 단계,
이전 챕터 기억을 반영할 수 없고 모든 캐릭터가 같은 말로 시작한다. 다만 세션 생성
요청 자체에서 LLM을 기다리게 하면 지연, 재시도, TTS 채널 연결 순서가 한 요청에
엉킨다. 따라서 다음 두 단계로 분리한다.

1. 세션 생성은 run만 만들고 즉시 반환한다.
2. 별도 `opening:stream` 요청이 오프닝을 생성하고 `opening_dialogue`에 고정한다.

이번 검토에서 초기안의 핵심 문제를 다음처럼 바로잡았다.

- 오프닝 지시문을 파이썬 상수로 두지 않는다. 현재 규율인 “문장은 콘텐츠,
  라벨·순서·파생표는 코드”에 맞춰 `prompt_frame` 새 revision에 둔다.
- run당 오프닝 작업은 하나뿐이므로 `generation_jobs(run_id) WHERE turn_no=0`
  부분 유일 인덱스를 추가한다.
- api-server는 빈 `user_message`나 client id 접두사로 작업 종류를 추론하지 않는다.
  ledger에 `operation_kind=message|opening`을 영속화한다.
- `start_call`은 계속 비동기 reset만 시작한다. 여기서 `ensure_run`을 기다리면 기존의
  “통화 시작을 정산으로 막지 않는다”는 성질이 깨진다. run 확보는 오프닝 endpoint가
  담당한다.
- 기존 대사 validator는 1~2문장 제약을 검사하지 않는다. 오프닝 전용 validator가
  기존 형식·관계 규칙을 재사용한 뒤 문장 수를 결정적으로 검사한다.
- 일반 턴이 이미 커밋된 run에 오프닝을 뒤늦게 끼워 넣지 않는다. 일반 메시지는 이번
  단계에서도 허용하지만, 첫 일반 턴이 생기면 그 run의 오프닝 생성 창은 닫힌다.
- 이미 pin된 구 run replay도 platform history 끝에 인사말을 붙이지 않는다. 같은 run의
  completed message가 있으면 SSE/ledger만 완료하고 history insert는 생략한다.
- v9 pointer publish 뒤에는 구 chat-svc binary가 active pointer뿐 아니라 persisted v9 run
  pin도 읽지 못한다. 일반 롤백은 플래그 OFF로 끝내고, feature rollback build도 v2 parser
  호환성은 유지한다.

## 2. 목표와 성공 기준

새 챕터 세션에서 유저가 말하기 전에 캐릭터가 먼저 한 줄을 말한다. 오프닝은
페르소나, 장면, 만남 맥락, 관계 프로필, 성공한 이전 챕터 아카이브를 받은 LLM이 쓴다.

성공 기준은 다음과 같다.

- 기능 플래그가 켜진 새 run은 `opening_dialogue=NULL`, `messages=[]`로 즉시 생성된다.
- 오프닝 완료 뒤 Run DTO의 `messages[0]`은 `turnNo: 0` 캐릭터 대사다.
- `turn.used`는 0이고 `dialogue_turns`와 평가 상태는 변하지 않는다.
- 같은 run에서는 LLM 오프닝을 두 번 만들지 않는다.
- 프롬프트와 저장소 어디에도 가짜 유저 발화를 만들지 않는다.
- 최종 오프닝은 기존 대사 형식·관계 규칙과 1~2문장 제약을 모두 통과한다.
- 오프닝은 기존 TTS/VOD presentation outbox를 타며, 이후 일반 대사 이력의 첫
  assistant 메시지가 된다.
- api-server 재연결과 worker 복구도 오프닝 작업임을 잃지 않는다.
- 일반 턴이 먼저 커밋된 run의 생성 요청은 `OPENING_WINDOW_CLOSED`로 끝나며 과거
  transcript 앞에 오프닝을 삽입하지 않는다.

중요한 범위 경계가 하나 있다. iOS가 이번 범위에 없으므로 백엔드 구현만 배포해도
화면이 자동으로 이 endpoint를 호출하지 않는다. 운영 활성화는 iOS 후속과 함께 한다.

## 3. 범위

### 포함

- chat-svc의 versioned 오프닝 프롬프트와 LLM 생성 경로.
- `ChapterRuntime.pin_opening`과 `commit_opening_text`.
- turn 0 generation singleton, 재시도, replay, permanent-failure fallback.
- inline/worker 실행 모드와 presentation/TTS/VOD.
- `POST /v1/runs/{runId}/opening:stream`.
- 일반 대사 및 presentation 이력에 오프닝 포함.
- `RQC_GENERATED_SESSION_OPENING_ENABLED` 롤아웃 플래그.
- api-server의 공개 `POST /api/v1/conversations/{characterRef}/opening:stream`.
- api-server의 `CHAT_OPENING_STREAM_ENABLED` 독립 admission flag.
- api-server ledger의 operation kind, SSE 검증, 이력 저장, worker 복구.

### 제외

- iOS의 `loadGreetingIfNeeded()` 및 음성 연결 뒤 호출 순서.
- 오프닝 전 일반 메시지를 강제로 막는 `OPENING_REQUIRED`.
- `voice-service`와 `streaming-gateway` 프로토콜 변경.
- 오프닝을 `dialogue_turns`에 넣거나 턴 예산을 차감하는 변경.
- 오프닝 평가와 관계 점수 반영.
- 이미 pin된 구 run의 텍스트 백필 또는 재생성.
- replay 때 TTS를 다시 발송하는 별도 “다시 말하기” 기능.

## 4. 현재 구조와 유지할 불변식

현재 세션 생성은 `CHAPTER_OPENING_LINE`을 `chapter_runs.opening_dialogue`에 바로
쓴다. 이 값은 Run DTO에서 turn 0 캐릭터 줄로 보이지만 generation job, SSE, TTS,
평가를 타지 않는다.

일반 비동기 생성은 다음 전제를 가진다.

- `DialoguePromptInput.current_user_message`는 비어 있을 수 없다.
- `generation_jobs.turn_no = current_turn_no + 1`이다.
- `commit_generation_text`는 dialogue turn을 정확히 하나 추가하고 assessment를 enqueue한다.
- run당 active generation job은 하나다.
- `presentation_jobs`가 TTS/VOD를 수행하고 `turn_outputs`는 `(run_id, turn_no)`로 유일하다.

오프닝은 이 전제를 억지로 우회하지 않고 별도 경로를 사용한다. 특히 다음 불변식을
유지한다.

- `opening_dialogue`는 transcript 쌍이 아니다.
- `current_turn_no`, `dialogue_turns`, `assessed_through_turn`, turn budget은 불변이다.
- 일반 생성과 오프닝 생성은 동일한 active-job 슬롯을 공유한다.
- 오프닝의 저장 식별자는 `turn_no == 0`이며, 일반 턴은 계속 양수다.

## 5. 전체 흐름

```text
POST /session
  -> feature flag OFF: 기존 고정 opening pin
  -> feature flag ON : opening_dialogue=NULL, messages=[]

POST /runs/{runId}/opening:stream
  -> turn_no=0 singleton generation job
  -> OpeningPromptInput 컴파일 (인월드 유저 발화 없음)
  -> LLM + 기존 대사 validator + output safety
  -> opening_dialogue CAS pin
  -> sentence/output_ready + presentation outbox

GET /runs/{runId}
  -> messages[0] = turnNo 0 character
  -> turn.used = 0

POST /runs/{runId}/messages:stream
  -> 일반 turn 1 이상
  -> prompt history 맨 앞에 opening assistant 메시지
```

세션 생성과 생성 스트림을 나누는 이유는 세 가지다.

- 세션 생성 latency를 provider latency와 분리한다.
- 음성 회선이 준비된 뒤 `ttsClientId`를 오프닝 요청에 실을 수 있다.
- 생성 실패와 reconnect를 기존 durable SSE 규칙으로 처리할 수 있다.

이번 단계에서는 `opening_dialogue is NULL`이어도 일반 메시지를 허용한다. iOS가 아직
오프닝 endpoint를 호출하지 않기 때문이다. 오프닝 작업이 실제로 진행 중일 때만 기존
active-job 제약으로 일반 생성 요청이 `GENERATION_IN_PROGRESS`가 된다. 단, 일반 턴이
먼저 커밋되면 그 run에서는 이후 오프닝 요청을 `OPENING_WINDOW_CLOSED`로 거부한다.
“먼저 말하기”를 나중에 transcript 앞에 소급 삽입하는 것보다 오프닝 없이 계속하는 편이
시간 순서를 보존한다.

## 6. 프롬프트와 콘텐츠 revision

### 6.1 코드에 문장을 추가하지 않는다

`domain/prompting/frame.py`의 `prompt-frame-v2`에
`writer.openingTurnBlock`을 추가한다. 기존 `prompt-frame-v1`은 계속 읽을 수 있고
`WriterFrame.opening_turn_block`은 구 revision에서 `None`이다. 오프닝 컴파일은 이
필드가 없는 frame을 명시적으로 거부한다.

새 `split-frame-r5-v9`는 `split-frame-r5-v8`의 기존 필드를 byte-identical하게
복사하고 다음 필드만 추가한다.

```json
{
  "openingTurnBlock": "[SESSION_OPENING_TURN]\n사용자는 아직 이 세션에서 말하지 않았다. 사용자의 말·행동·생각을 만들어 내지 않는다.\n현재 장면과 CURRENT_CHAPTER_RELATIONSHIP_PROFILE의 관계 단계에 맞춰 {character_name}이 먼저 건네는 실제 대사 한 턴만 쓴다.\n1~2문장의 자연스러운 구어체로 시작하고, 이전 챕터가 있으면 모르는 사람처럼 다시 인사하지 않는다.\n챕터 결과를 결론내리거나 다음 약속·데이트를 먼저 제안하지 않는다.\nspeech_level과 안전 경계를 지킨다."
}
```

현재 active 15개 챕터는 `split-frame-r5-v9`로 재발급한다. 기존 dialogue,
assessment, final wire는 byte-identical하므로 다음 명령에서
`--keep-prompt-versions`를 사용한다.

```bash
uv run relationship-quest-content bump \
  --data-dir data \
  --frame split-frame-r5-v9 \
  --keep-prompt-versions \
  --write
```

이 변경은 새 frame과 bundle/chapter/quest/pointer revision을 publish해야 한다.
“콘텐츠 publish를 피하기 위해 코드에 지시문을 둔다”는 선택은 하지 않는다.

### 6.2 입력과 컴파일

`OpeningPromptInput`은 다음 값만 가진다.

- `chapter_id`
- `scene_key`
- `meeting_context`
- `prior_chapter_transcripts`
- `user_display_name`

현재 run history와 `current_user_message` 필드는 없다. 컴파일 순서는 기존 dialogue의
persona/관계/출력 계약을 재사용하되 다음 차이를 둔다.

- current-user ChatMessage를 붙이지 않는다.
- user-trigger를 전제로 한 `loopApplicationRules`와 `normalTurnBlock`을 붙이지 않는다.
- 마지막 USER 메시지는 인월드 발화가 아니라 코드 라벨
  `[CURRENT_BEAT / WRITE_SESSION_OPENING]`과 콘텐츠의 `openingTurnBlock`을 조립한
  서비스 지시다.

오프닝 prompt version은 코드가 다음처럼 조립한다.

```text
{dialoguePromptVersion}+session-opening-v1+{promptFrameRevision}
```

문구는 frame revision, 조립 순서는 `session-opening-v1`이 식별한다. 둘 중 하나가
바뀌면 같은 문자열이 다른 wire를 가리키지 않도록 해당 revision을 올린다.

`ChapterModelPipeline`에는 `generate_opening`, `stream_opening`,
`_prepare_opening`을 추가한다. `OpeningDialogueValidator`는 기존
`CharacterDialogueValidator`의 형식·speech level·최종 제안 금지 검증을 먼저 실행한 뒤
오프닝 전용 tokenizer로 비어 있지 않은 문장 단위가 1개 또는 2개인지 검사한다. tokenizer는
`. ! ? … ~`와 newline 경계를 인식하고 TTS의 짧은 조각 merge를 사용하지 않는다. 위반
코드는 `OPENING_SENTENCE_COUNT_INVALID`다. ch2+처럼 현재 장면 자체가 데이트인 경우에는
일반 대사와 같이 `future_signal_required=True`를 사용해 현재 활동 언급을 다음 약속으로
오판하지 않는다.

structured dialogue bundle은 기존 one-shot repair를 재사용한다. plain-text bundle은
현재 일반 대사와 같은 저지연 계약대로 한 번 생성한 뒤 검증하며, invalid면 repair를
추가로 호출하지 않고 fallback으로 전환한다. 따라서 failure classifier는
`SplitOutputValidationError`와 `SplitOutputInvalidAfterRepair`를 모두 opening fallback으로
분류한다. serving 경로에는 managed opening mirror가 없으므로
`DialogueManagedPromptVerifier`를 잘못 호출하지 않는다. prompt hash, dialogue model
config, frame revision/digest는 `GeneratedDialogue.compiled_prompt`에 남기고 기존 provider
trace 경계를 유지한다.

### 6.3 이후 일반 대사의 이력

`history_with_opening(snapshot)`은 opening이 있으면 assistant 메시지로 먼저 넣고
그 뒤 `dialogue_turns`를 user/assistant 쌍으로 잇는다. 다음 두 호출부가 반드시 이
함수를 사용한다.

- `PipelineTextGenerator`의 일반 생성 경로.
- `TurnIntake.send_message`의 동기/legacy 생성 경로.

presentation용 history도 공용 helper로 옮긴다. turn 0 자체를 렌더할 때는 opening을
history에서 제외하고, turn 1 이상을 렌더할 때는 opening을 첫 character 메시지로
포함한다.

## 7. 저장, 멱등성, 동시성

### 7.1 런타임 전이

```text
ChapterRuntime.pin_opening(snapshot, dialogue) -> ChapterSnapshot
```

- dialogue를 trim한 결과가 비면 거부한다.
- 현재 값이 `None`이면 pin한다.
- 같은 값이면 no-op이다.
- 다른 값이면 `ChapterRuntimeViolation`이다.
- dialogue turn의 유무와 관계없이 turn/cursor/status는 바꾸지 않는다.

### 7.2 turn 0 generation singleton

오프닝 job은 기존 `generation_jobs`를 사용한다.

- `turn_no = 0`
- `user_text = ""`
- `purpose` 컬럼은 추가하지 않는다.
- 일반 retry의 `current_turn_no + 1` 비교와 assessment backlog 검사는 적용하지 않는다.

`0017_opening_gen_singleton` revision
(`0017_opening_generation_singleton.py`)이 다음 부분 유일 인덱스를 추가한다.

```sql
CREATE UNIQUE INDEX uq_generation_jobs_opening_run
ON runtime.generation_jobs (run_id)
WHERE turn_no = 0;
```

`OpeningWindowClosed(ChapterRepositoryError)`를 추가하고 HTTP에서는
`409 OPENING_WINDOW_CLOSED`, `retryable=false`로 매핑한다.

`start_opening_attempt`은 `chapter_runs` 행을 잠근 뒤 다음 순서로 처리한다.

먼저 요청한 `(run_id, client_message_id)`가 이미 일반 turn job을 가리키면 singleton
replay보다 앞서 `IDEMPOTENCY_KEY_REUSED`를 낸다. 같은 turn 0 job이거나 아직 쓰이지 않은
key일 때만 아래 상태 수렴을 진행한다.

1. opening이 이미 pin되어 있고 turn 0 job도 있으면 요청의 client id가 달라도 singleton
   상태를 replay한다.
2. opening이 이미 pin되어 있고 job이 없으면 provider를 부르지 않고 READY turn 0 job,
   accepted/sentence/output_ready 이벤트, presentation job을 원자적으로 만든다.
   `source=pinned`이다.
3. opening이 없고 run이 더 이상 ACTIVE가 아니거나 `current_turn_no > 0`이면 기존 FAILED
   turn 0 job이 있더라도 `OPENING_WINDOW_CLOSED`다.
4. opening이 없고 turn 0 job이 READY가 아닌 기존 상태면 active/failed/retry 규칙으로
   같은 singleton을 처리한다. retryable FAILED는 `current_turn_no == 0`일 때만 재시도한다.
5. opening이 없고 다른 active generation이 있으면 `GENERATION_IN_PROGRESS`다.
6. 그 외에는 turn 0 active job을 만든다.

첫 요청의 `ttsClientId`가 presentation job을 소유한다. READY replay는 텍스트와 기존
이벤트만 돌려주며 TTS를 다시 발송하지 않는다.

비동기 일반 생성은 기존 active-run index 때문에 active opening과 경합하지 못한다.
generation job을 만들지 않는 동기/legacy `TurnIntake.send_message`도 provider 호출 전에
active turn 0 job을 조회해 `GenerationInProgress`를 낸다. 반대 순서의 극소 race는 기존
run state-version CAS가 두 결과의 동시 커밋을 막는다.

### 7.3 커밋

`commit_opening_text`는 `commit_generation_text`와 분리한다. 한 트랜잭션에서 다음을
수행한다.

- job claim fencing 확인.
- `chapter_runs.state_version` CAS.
- `opening_dialogue`만 갱신하고 state version 증가.
- job을 READY, `committed_turn_no=0`, committed segments로 갱신.
- presentation job insert.
- sentence와 output_ready durable event insert.
- output_ready에 `source=generated|fallback|pinned` 추가.

dialogue row와 assessment job은 만들지 않는다. 이미 값이 있는 synthetic pinned 경로는
run 값을 갱신하지 않고 `source=pinned` READY 이벤트만 만든다. flag OFF에서 발견한 빈
run은 같은 commit 경로로 fixed text를 pin하고 `source=pinned`가 된다.

## 8. 실패 정책

오프닝은 모든 오류를 같은 폴백으로 숨기지 않는다. 분류는 다음과 같다.

| 조건 | 결과 | pin |
|---|---|---|
| 정상 생성·검증 | `output_ready`, `source=generated` | 생성문 |
| 출력 safety BLOCK 또는 safety 평가 실패 | `output_ready`, `source=fallback` | `CHAPTER_OPENING_LINE` |
| plain-text 검증 실패 또는 structured repair 뒤에도 invalid | `output_ready`, `source=fallback` | `CHAPTER_OPENING_LINE` |
| provider 설정 누락 또는 영구 4xx | `output_ready`, `source=fallback` | `CHAPTER_OPENING_LINE` |
| timeout, 429, 5xx, 일시 네트워크 오류 | `failed`, `retryable=true` | 없음 |
| commit 전 client disconnect | `failed`, `CLIENT_DISCONNECTED`, `retryable=true` | 없음 |
| stale claim/lease fencing loss | winner/recovery 상태를 그대로 두고 worker 종료 | 없음 |
| repository/content/programming invariant 오류 | `failed`, `retryable=false` + alert | 없음 |

오프닝 safety fallback은 일반 대사의 `SAFE_BOUNDARY_RESPONSE`를 사용하지 않는다.
대화 중 거절 문구는 세션 첫 인사로 부자연스럽기 때문이다. inline과 worker는 같은
failure classifier를 사용해야 한다. structured repair 성공, 검증/safety fallback처럼
최종 canonical text가 이미 노출된 draft와 달라질 수 있으면 `draft_reset`으로 폐기하고
sentence/TTS에는 canonical segment만 보낸다.
worker는 fallback/fatal 분류를 generic provider retry loop에 다시 넣지 않는다. timeout,
429, 5xx 같은 retryable provider 오류만 bounded worker retry 대상이다.
`StaleGenerationClaim`처럼 현재 worker가 더 이상 상태를 쓸 권한이 없는 경우에는 failed로
덮지 않는다. 그 밖의 repository invariant는 claim이 아직 유효할 때만 bounded
`OPENING_INVARIANT_FAILED`로 terminalize하고, 그것도 실패하면 원 오류와 함께 alert한다.

fallback은 사용자 응답 방식이지 장애 은닉 방식이 아니다. 기존 bounded operational
event 체계로 `session_opening.completed(source, executionMode, latencyMs)`,
`session_opening.failed(failureKind, retryable)`, `session_opening.window_closed`를 남긴다.
provider unconfigured/permanent 4xx, safety evaluator exception, fallback rate 상승은 alert
대상이다. 대사 원문과 유저 식별 정보는 metric label이나 오류 로그에 넣지 않는다.

## 9. chat-svc 계약

### 9.1 롤아웃 플래그

`RQC_GENERATED_SESSION_OPENING_ENABLED`를 추가하고 최초 운영 기본값은 `false`로 둔다.

- `false`: 기존처럼 세션 create에서 고정 문구를 pin한다. opening endpoint는 이를
  `source=pinned`로 replay하고 필요하면 첫 presentation을 만든다. 과거 ON 상태에서
  생성됐지만 아직 opening이 비어 있는 run도 provider를 호출하지 않고
  `CHAPTER_OPENING_LINE`을 `source=pinned`로 커밋한다.
- `true`: 새 run은 빈 opening으로 시작하고 endpoint가 LLM 생성한다.

플래그는 create뿐 아니라 inline/worker opening execution에도 주입한다. 그래야 OFF가
실제 provider kill switch가 된다. 이 플래그 덕분에 parser/content/storage/API를 먼저
배포하고 iOS 준비 뒤 생성 동작만 활성화할 수 있다.

### 9.2 `POST /v1/runs/{runId}/opening:stream`

요청 본문:

```json
{
  "clientMessageId": "open-7f05a6",
  "ttsClientId": "optional-voice-channel"
}
```

- `clientMessageId`: 필수, trim 후 1~128자.
- `ttsClientId`: 선택, 일반 스트림과 같은 제약.
- `userMessage`: 존재하지 않는다.
- text-only beta에서 `ttsClientId`를 보내면 기존 `TTS_DISABLED`다.
- `GENERATION_EXECUTION_MODE`의 inline/worker를 모두 지원한다.
- 입력 safety는 실행하지 않고 출력 safety만 실행한다.
- opening이 아직 없지만 일반 턴이 이미 있으면
  `409 OPENING_WINDOW_CLOSED`, `retryable=false`다.

모든 business event의 `turnNo`는 0이다.

```text
accepted -> draft_delta* -> draft_reset? -> sentence* -> output_ready | failed
```

현재 `DraftDelta`/`DraftReset`은 양수 turn만 허용하므로 domain validation을 non-negative로
넓혀 turn 0 encode/decode를 허용한다. `rqc-draft-event-v1` wire shape는 바뀌지 않는
backward-compatible 확장이고 음수와 bool은 계속 거부한다. 일반 message가 turn 0을
사용할 수 있게 되는 것은 아니다. chat-svc route와 api-server의 operation-aware validator가
message는 계속 양수, opening만 0으로 제한한다.

오프닝 `output_ready`는 `source=generated|fallback|pinned`를 필수로 가진다. 기존 일반
대사 event에는 이 필드를 추가하지 않는다. `GET /v1/runs/{runId}/events`는 작업 종류와
무관하게 같은 durable event log를 재생한다.

## 10. api-server 계약

### 10.1 ledger

`033_chat_stream_operation` migration이 `chat_stream_turn.operation_kind`를 추가한다.

- 값: `message | opening`
- NOT NULL, 기존 행과 server default는 `message`
- `user_message`는 스키마 호환상 opening에 빈 문자열을 저장하지만 분기 근거로 쓰지 않는다.
- ledger idempotency identity에는 operation kind도 포함한다.
- late-opening history guard 조회용
  `(chat_svc_run_id, operation_kind, status)` index를 함께 만든다.

이 값은 POST relay, GET events, background worker recovery, terminal history persistence에
공통으로 사용한다.

### 10.2 공개 endpoint

```text
POST /api/v1/conversations/{characterRef}/opening:stream
```

본문은 선택적 `tts_client_id`만 가진다. 흐름은 다음과 같다.

공개 opening POST는 기존 `CHAT_STREAM_ENABLED`와 새
`CHAT_OPENING_STREAM_ENABLED`가 모두 true일 때만 열린다. 새 flag의 기본값은 false다.
이 flag는 opening admission만 막으며 기존 message POST와 이미 accepted된 turn의 공용
GET/recovery에는 적용하지 않는다.

1. 기존 대화 스트림과 같은 인증·character/room 해석.
2. `chat_svc.ensure_run` 호출. 진행 중인 reset이 있으면 여기서 기다린다.
3. run id로 안정적인 ledger key 생성.
4. `operation_kind=opening`, `user_message=""`로 admit/bind.
5. chat-svc `opening:stream`으로 중계.

키는 길이 상한을 지키기 위해 raw run id를 붙이지 않는다.

```text
opening:{sha256(runId).hexdigest()}
```

총 72자로 `String(128)` 안에 들어가며 같은 run에서 항상 같다.
`runId`는 opaque server identifier이므로 blank 검사는 trim으로 하되 hash에는 원문을 넣어
서로 다른 식별자를 정규화로 합치지 않는다.

`start_call`은 수정하지 않는다. 현재처럼 background reset만 시작하고 즉시 반환한다.
오프닝 endpoint의 `ensure_run`이 reset 완료 뒤 새 run을 확보한다.

chat-svc의 `OPENING_WINDOW_CLOSED`는 api-server의 trusted upstream error 목록에 넣어
같은 409/non-retryable 계약으로 전달한다. 이 경우 ledger는 남을 수 있지만 chatting
history는 만들지 않으며 같은 run의 재호출도 계속 같은 결정으로 수렴한다.

### 10.3 SSE와 history

`RelayContractState`가 operation kind를 가진다.

- `message`: 모든 event의 `turnNo > 0`.
- `opening`: 모든 event의 `turnNo == 0`.
- opening `output_ready`: `source`가 세 허용값 중 하나여야 한다.
- message `output_ready`: 기존 계약 그대로이며 source가 없어야 한다.

terminal persistence는 operation kind가 opening이면 user history row를 만들지 않고
character row만 만든다. 단, 같은 `chat_svc_run_id`에 이미 COMPLETED message operation이
있으면 pinned/generated opening을 room history 끝에 뒤늦게 붙이지 않고 opening ledger만
COMPLETED로 만든다. 이전 run의 room history는 이 판단에 포함하지 않는다.

normalized와 legacy terminal path는 모두 turn row 다음에 `chatting_room` row를
`FOR UPDATE`로 잠근 뒤 위 검사를 하고 history/`last_chatting_id`를 갱신한다. opening과
첫 message의 terminal persistence가 경합해도 결과는 “opening 뒤 message” 또는 “message만”
중 하나이며 “message 뒤 opening”은 될 수 없다. worker recovery도 DB의 operation kind로
같은 검증과 저장을 반복한다. 따라서 빈 문자열, client id 접두사, event 모양을 보고 작업
종류를 추측하지 않는다.

## 11. 배포 순서와 롤백

### 배포 순서

1. chat-svc `0017` migration 적용.
2. prompt-frame-v2를 읽고 opening endpoint를 지원하는 chat-svc 코드 배포. 플래그는 OFF.
3. api-server `033` migration 적용.
4. api-server opening relay를 `CHAT_OPENING_STREAM_ENABLED=false`로 배포.
5. 두 service의 compatibility fleet가 준비된 뒤 `split-frame-r5-v9`와 bump 산출물을
   publish하고 drift 0 확인.
6. 비운영/제한된 canary에서 API flag를 켜 backend pinned replay와 chat-svc flag ON의 LLM
   생성을 확인한 뒤 운영 API flag는 다시 OFF로 유지.
7. 후속 iOS는 API 404에서 기존 create DTO의 fixed greeting으로 폴백할 수 있게 먼저 배포.
8. chat-svc 플래그는 OFF인 채 API opening flag를 ON해 pinned 경로를 canary.
9. 최소 지원 버전/강제 업데이트 등으로 모든 지원 클라이언트가 opening endpoint를 호출함이
   보장된 뒤에만 chat-svc 생성 플래그를 단계적으로 ON.

코드가 prompt-frame-v2를 읽기 전에 v9 pointer를 publish하면 안 된다. 반대로 플래그를
켜기 전에 v9 콘텐츠와 turn 0 storage/API가 모두 준비되어야 한다.

### 롤백

1. api-server `CHAT_OPENING_STREAM_ENABLED=false`로 새 public opening admission을 막고,
   chat-svc 플래그도 OFF로 내려 새 세션을 고정 opening으로 되돌린다. 이미 accepted된
   opening의 GET/recovery는 operation-aware 코드로 계속 drain한다.
2. 보통은 여기서 멈추고 prompt-frame-v2 호환 chat-svc 코드는 유지한다.
3. v9 콘텐츠 자체가 문제면 새 코드를 실행한 상태에서 5개 active quest pointer를 Task 7
   직전의 v8 quest revision으로 되돌려 publish하고 `driftCount=0` 및 fixed-opening smoke를
   확인한다. 이는 새 v9 pin을 막을 뿐 이미 pin된 run을 바꾸지 않는다.
4. api-server feature code를 되돌려야 해도 unfinished opening ledger가 drain될 때까지
   operation-aware recovery/persistence는 유지한다. 완전한 pre-033 binary rollback은
   pending/streaming opening row가 없음을 확인한 뒤에만 하고, operation column/index는
   남긴다. opening row가 하나라도 생긴 뒤 migration downgrade를 하면 작업 종류 이력이
   소실되므로 금지한다.
5. feature code를 롤백하더라도 `prompt-frame-v2` parser와 v1/v2 공존 모델은 남긴
   compatibility rollback build를 사용한다. persisted run pin은 수정하지 않는다.
6. 완전한 pre-v2 binary는 v9 pointer publish 뒤 생성된 run이 하나도 없음을 DB로 증명한
   경우에만 가능하다. 하나라도 있거나 판단할 수 없으면 금지한다. 신규 migration은 이전
   feature-off 코드와 호환되므로 즉시 downgrade하지 않는다.

이미 생성된 `opening_dialogue`는 해당 run에 남고 replay된다.
아직 비어 있는 기존 run은 다음 opening 요청에서 provider 없이 fixed/pinned로 수렴한다.

## 12. 검증 기준

chat-svc:

- 플래그 OFF는 기존 create DTO를 유지하고, ON은 빈 DTO를 만든다.
- OFF 전환 뒤 남은 빈 run도 provider call 0회로 fixed/pinned READY가 된다.
- opening 성공 뒤 turn 0 한 줄만 생기며 turn budget과 assessment는 불변이다.
- 같은 run의 동시 요청은 turn 0 job 하나와 LLM 호출 하나만 만든다.
- 기존 pin run은 provider 호출 없이 `source=pinned` READY replay다.
- permanent failure/safety block은 fallback READY, retryable failure는 pin 없는 FAILED다.
- inline/worker가 같은 결과를 만든다.
- presentation turn 0 TTS/VOD가 동작하고 다음 일반 turn history에 opening이 포함된다.
- active opening과 일반 generation 경합은 하나만 이긴다.
- 일반 턴이 먼저 커밋되면 opening retry는 409로 닫히고 transcript를 바꾸지 않는다.
- 3문장 출력은 검증/repair 또는 fallback 경로로 들어가며 READY 생성문으로 pin되지 않는다.
- prompt frame v1은 계속 읽히고 v9 normal dialogue prompt hash는 v8과 같다.

api-server:

- opening admission flag 기본값 false는 message POST/기존 GET recovery에 영향을 주지 않는다.
- endpoint가 run을 확보하고 72자 deterministic key로 opening ledger를 만든다.
- message stream은 계속 `turnNo > 0`, opening stream만 0을 허용한다.
- opening source를 보존하고 잘못된 source/turnNo를 거부한다.
- output_ready는 character history만 저장한다.
- 같은 run의 message history가 이미 있으면 late opening은 ledger만 완료하고 history
  끝에 추가하지 않는다. 다른 run의 기존 room history는 정상 opening 저장을 막지 않는다.
- worker reconnect가 operation kind를 보존해 같은 terminal 결과를 저장한다.
- 같은 run의 동시 opening 요청은 ledger 행 하나로 합쳐진다.
- late opening의 trusted 409를 보존하고 history를 만들지 않는다.
- `start_call` latency와 background reset 동작은 바뀌지 않는다.

## 13. iOS 후속

iOS는 음성 회선의 `ttsClientId`를 얻은 뒤, 첫 유저 발화 입력을 활성화하기 전에 공개
`opening:stream`을 연다. 완료된 run 재개에서는 같은 endpoint가 pinned replay를 받는다.
API 404에서는 create DTO의 기존 fixed greeting을 사용해야 한다. 이 호출이 “일부 채택”된
것만으로는 부족하다. global chat-svc flag가 ON이면 endpoint를 모르는 구 client가 빈
`messages`를 받기 때문이다. 최소 지원 버전 또는 동등한 capability gate로 모든 지원
session-start client가 호출함을 보장한 뒤에만
`RQC_GENERATED_SESSION_OPENING_ENABLED=true`를 운영에서 켠다. `OPENING_REQUIRED`는 그
후속 단계다.
