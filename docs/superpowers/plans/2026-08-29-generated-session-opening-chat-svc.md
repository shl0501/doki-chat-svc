# Generated Session Opening — chat-svc Implementation Plan

> **실행자 지침:** 구현할 때 `superpowers:test-driven-development`를 먼저 사용하고,
> 각 task가 끝날 때 검증 결과를 확인한다. 이 계획을 별도 세션에서 실행한다면
> `superpowers:executing-plans`, 현재 세션에서 독립 task를 나눈다면
> `superpowers:subagent-driven-development`를 사용한다.

**Goal:** chat-svc가 유저 발화 없이 LLM으로 캐릭터의 세션 오프닝을 생성하고,
turn 0 `opening_dialogue`로 한 번만 고정하며, inline/worker SSE와 presentation을 모두
지원한다.

**Architecture:** 오프닝 문구는 `prompt-frame-v2`의 authored field가 소유한다.
오프닝은 기존 `generation_jobs`의 `turn_no=0` singleton이며 전용
`commit_opening_text`가 `opening_dialogue`만 갱신한다. 기존 pin run은 synthetic READY
job으로 replay한다. 운영 전환은 create와 두 executor를 함께 제어하는
`RQC_GENERATED_SESSION_OPENING_ENABLED` kill switch로 한다.

**Tech Stack:** Python 3.12, FastAPI, Pydantic v2, SQLAlchemy Core, Alembic,
PostgreSQL, pytest, 기존 provider/TTS/VOD adapters.

**Spec:** `docs/superpowers/specs/2026-08-29-generated-session-opening-design.md`

## 구현 전 고정 규칙

- 오프닝을 `dialogue_turns`에 넣지 않는다.
- `userMessage` 또는 인월드 가짜 유저 발화를 만들지 않는다.
- turn budget과 assessment를 건드리지 않는다.
- 오프닝 지시문을 `application/` 또는 `domain/prompting/split.py` 상수로 두지 않는다.
- `turn_no=0`이 오프닝의 저장 식별자다. 일반 generation은 계속 양수다.
- `source`는 오프닝 `output_ready`에만 존재하며 `generated|fallback|pinned` 중 하나다.
- 기존 pin run은 provider 호출 없이 replay하고 첫 요청에서만 presentation을 만든다.
- `opening_dialogue is NULL`만으로 일반 메시지를 거부하지 않는다.
- 일반 턴이 먼저 커밋되면 오프닝 생성 창은 닫힌다. 뒤늦게 transcript 앞에 삽입하지
  않고 `OPENING_WINDOW_CLOSED`를 반환한다.
- 최종 generated opening은 기존 dialogue validator와 1~2문장 전용 validator를 모두
  통과해야 한다.
- 기능 플래그 기본값은 `false`다. iOS 후속 전 운영에서 켜지 않는다.
- 기존 active content를 v9로 옮기는 Task 7은 compatibility 코드 배포 뒤 별도
  content rollout로 수행한다.
- 계획 실행 중 커밋은 사용자가 승인했을 때만 한다. 각 task의 메시지는 권장안이다.

## 파일 지도

Prompt/content:

- Modify: `src/relationship_quest_chat/domain/chapter_output_contracts.py`
- Modify: `src/relationship_quest_chat/domain/prompting/frame.py`
- Modify: `src/relationship_quest_chat/domain/prompting/split.py`
- Modify: `src/relationship_quest_chat/ports/prompt_compiler.py`
- Modify: `src/relationship_quest_chat/application/chapter_generation.py`
- Create: `data/prompt_frames/split-frame-r5-v9.json`
- Modify via bump: `data/split_prompt_bundles/`, `data/chapter_definitions/`,
  `data/quests/`, `data/pointers/content-pointers-v1.json`

Runtime/storage:

- Modify: `src/relationship_quest_chat/application/chapter_runtime.py`
- Modify: `src/relationship_quest_chat/application/run_support.py`
- Modify: `src/relationship_quest_chat/domain/turn_output.py`
- Modify: `src/relationship_quest_chat/ports/chapter_run_repository.py`
- Modify: `src/relationship_quest_chat/application/turn_intake.py`
- Modify: `src/relationship_quest_chat/application/errors.py`
- Modify: `src/relationship_quest_chat/adapters/http/http_errors.py`
- Modify: `src/relationship_quest_chat/adapters/storage/in_memory.py`
- Modify: `src/relationship_quest_chat/adapters/storage/postgres/schema.py`
- Modify: `src/relationship_quest_chat/adapters/storage/postgres/repository.py`
- Modify: `src/relationship_quest_chat/application/errors.py`
- Modify: `src/relationship_quest_chat/adapters/http/http_errors.py`
- Create: `migrations/versions/0017_opening_generation_singleton.py`

Generation/HTTP:

- Modify: `src/relationship_quest_chat/domain/draft_stream.py`
- Modify: `src/relationship_quest_chat/chat_generation_worker/dialogue.py`
- Modify: `src/relationship_quest_chat/chat_generation_worker/loop.py`
- Modify: `src/relationship_quest_chat/presentation_worker/loop.py`
- Modify: `src/relationship_quest_chat/application/inline_generation.py`
- Create: `src/relationship_quest_chat/application/generation_failure.py`
- Modify: `src/relationship_quest_chat/application/turn_intake.py`
- Modify: `src/relationship_quest_chat/application/assembly.py`
- Modify: `src/relationship_quest_chat/application/run_handle.py`
- Modify: `src/relationship_quest_chat/application/journey.py`
- Modify: `src/relationship_quest_chat/chat_generation_worker/__main__.py`
- Modify: `src/relationship_quest_chat/operations/canary.py`
- Modify: `src/relationship_quest_chat/adapters/http/service.py`
- Modify: `src/relationship_quest_chat/adapters/http/app.py`
- Modify: `src/relationship_quest_chat/config.py`

Tests/docs:

- Create: `tests/test_session_opening_prompt.py`
- Create: `tests/test_session_opening_repository.py`
- Create: `tests/test_session_opening_generation.py`
- Create: `tests/test_session_opening_migration_postgres.py`
- Modify: `tests/test_prompt_frame.py`
- Modify: `tests/test_split_output_contracts.py`
- Modify: `tests/test_draft_stream.py`
- Modify: `tests/test_presentation_worker.py`
- Modify: `tests/test_http_exception_system.py`
- Modify: `tests/test_chat_svc_contract_docs.py`
- Modify: `docs/deployment/chat-svc-internal-api.md`
- Modify: `docs/deployment/chat-svc-internal-api.html`
- Modify: `docs/deployment/platform-api-chat-contract.md`
- Modify: `README.md`

---

### Task 1: prompt-frame-v2와 오프닝 컴파일 경로 추가

**Dependencies:** 없음. 기존 active bundle은 계속 `split-frame-r5-v8`을 가리킨다.

**Files:**

- Modify: `src/relationship_quest_chat/domain/chapter_output_contracts.py`
- Modify: `src/relationship_quest_chat/domain/prompting/frame.py`
- Modify: `src/relationship_quest_chat/domain/prompting/split.py`
- Modify: `src/relationship_quest_chat/ports/prompt_compiler.py`
- Modify: `src/relationship_quest_chat/application/chapter_generation.py`
- Create: `data/prompt_frames/split-frame-r5-v9.json`
- Test: `tests/test_prompt_frame.py`
- Test: `tests/test_split_output_contracts.py`
- Create: `tests/test_session_opening_prompt.py`

- [ ] **Step 1: prompt frame 호환성 실패 테스트 작성**

`tests/test_prompt_frame.py`에 다음 계약을 고정한다.

- `prompt-frame-v1`의 네 기존 revision이 그대로 파싱되고
  `writer.opening_turn_block is None`이다.
- `prompt-frame-v2`에서 `openingTurnBlock`이 필수다.
- v2 field의 `{character_name}`은 필수이며 다른 placeholder는 거부한다.
- v1에 `openingTurnBlock`을 넣거나 v2에서 빼면 exact-field 오류가 난다.

Run:

```bash
uv run pytest -q tests/test_prompt_frame.py
```

Expected: 새 v2 테스트가 unsupported schema 또는 unknown field로 실패한다.

- [ ] **Step 2: frame parser와 v9 authored content 구현**

`frame.py`에 다음 상수와 모델을 추가한다.

```python
PROMPT_FRAME_SCHEMA_VERSION = "prompt-frame-v1"
PROMPT_FRAME_SCHEMA_VERSION_V2 = "prompt-frame-v2"
PROMPT_FRAME_SCHEMA_VERSIONS = frozenset(
    {PROMPT_FRAME_SCHEMA_VERSION, PROMPT_FRAME_SCHEMA_VERSION_V2}
)
```

`WriterFrame.opening_turn_block: str | None`을 추가한다. parser는 schema별 exact
field 집합을 사용하고 v1에서는 `None`, v2에서는 검증된 authored text를 넣는다.
`PLACEHOLDERS["writer.openingTurnBlock"]`은 required/allowed 모두
`frozenset({"character_name"})`이다.

`split-frame-r5-v9.json`은 v8 전체를 복사하고 다음 세 항목만 바꾼다.

- `schemaVersion`: `prompt-frame-v2`
- `promptFrameRevision`: `split-frame-r5-v9`
- `writer.openingTurnBlock`: 설계 §6.1의 정확한 문구

기존 v8의 다른 field 값은 byte-identical해야 한다.

- [ ] **Step 3: 오프닝 prompt 실패 테스트 작성**

`tests/test_session_opening_prompt.py`에 다음 테스트를 만든다.

- `OpeningPromptInput`은 blank chapter/scene/name을 기존 규칙대로 거부한다.
- `compile_opening` 결과에는 인월드 current-user message가 없다.
- 마지막 USER message는 `[CURRENT_BEAT / WRITE_SESSION_OPENING]`과 v9의
  `openingTurnBlock`이다.
- `loopApplicationRules`와 `normalTurnBlock`은 opening wire에 없다.
- prior archive, meeting context, persona, relationship profile은 포함된다.
- prompt version은
  `{dialoguePromptVersion}+session-opening-v1+split-frame-r5-v9`다.
- v8 frame으로 `compile_opening`을 호출하면 `opening prompt frame is unavailable`로
  실패한다.
- 기존 `compile_dialogue`의 frozen prompt hash는 변하지 않는다.

`tests/test_split_output_contracts.py`에는 `OpeningDialogueValidator`가 다음을 보장하는
테스트를 추가한다.

- 1문장과 2문장은 기존 dialogue 형식·speech-level 검증 뒤 통과한다.
- 3문장은 `OPENING_SENTENCE_COUNT_INVALID`다.
- punctuation 뒤 공백이 없어도 세고 `. ! ? … ~`와 newline을 경계로 인식한다. TTS의
  짧은 fragment merge 때문에 3문장이 2문장으로 축약되어서는 안 된다.
- blank, JSON envelope, speaker label, 금지된 다음 약속은 기존 bounded code로 실패한다.
- ch2+의 현재 데이트 활동 언급은 `future_signal_required=True`에서 허용되지만 미래
  약속 제안은 계속 거부된다.

Run:

```bash
uv run pytest -q \
  tests/test_session_opening_prompt.py \
  tests/test_split_output_contracts.py \
  tests/test_modular_split_prompting.py
```

Expected: `OpeningPromptInput`과 `compile_opening`이 없어 실패한다.

- [ ] **Step 4: compiler와 pipeline 구현**

`split.py`에 frozen `OpeningPromptInput`과
`SESSION_OPENING_COMPILER_VERSION = "session-opening-v1"`을 추가한다.
`SplitPromptCompiler.compile_opening`은 기존 modular context와 dialogue role의
contract/output schema/model config를 재사용하되 user-trigger blocks와 current-user
message를 넣지 않는다.

`ports/prompt_compiler.py`에 같은 signature의 `compile_opening`을 추가한다.
`application/chapter_generation.py`에는 다음 세 메서드를 구현한다.

```text
generate_opening(persona, prompt_input, on_sentence, on_text_delta)
stream_opening(persona, prompt_input)
_prepare_opening(persona, prompt_input)
```

`OpeningDialogueValidator`는 주입받은 `CharacterDialogueValidator`의 `validate` 또는
`validate_text`를 먼저 호출한 뒤 전용 pure helper가 `. ! ? … ~`와 newline 기준으로 센
비어 있지 않은 문장 개수가 1~2인지 검사한다. `segment_dialogue`는 짧은 TTS fragment를
merge하므로 validator의 문장 수 계산에는 사용하지 않는다. 3개 이상이면
`OPENING_SENTENCE_COUNT_INVALID`를 낸다. pipeline은 ch2+에 일반 dialogue와 같은
`future_signal_required` 값을 전달한다.

세 메서드는 dialogue client를 재사용하고 operation name은 `generate-session-opening`과
structured one-shot repair의 `generate-session-opening.repair`를 사용한다. plain-text
경로는 기존 dialogue 계약처럼 한 번만 호출하고 validation error를 caller에 전달한다.
`DialogueManagedPromptVerifier.verify_dialogue`는 호출하지 않는다.

- [ ] **Step 5: focused tests 통과 확인**

```bash
uv run pytest -q \
  tests/test_prompt_frame.py \
  tests/test_split_output_contracts.py \
  tests/test_session_opening_prompt.py \
  tests/test_modular_split_prompting.py \
  tests/test_split_generation.py
```

Expected: PASS. 기존 dialogue prompt snapshot에는 diff가 없어야 한다.

- [ ] **Step 6: 승인된 경우 커밋**

권장 메시지: `feat(prompt): add versioned session opening compiler`

---

### Task 2: opening pin과 공용 history projection 추가

**Dependencies:** Task 1.

**Files:**

- Modify: `src/relationship_quest_chat/application/chapter_runtime.py`
- Modify: `src/relationship_quest_chat/application/run_support.py`
- Modify: `src/relationship_quest_chat/application/turn_intake.py`
- Modify: `src/relationship_quest_chat/chat_generation_worker/dialogue.py`
- Modify: `src/relationship_quest_chat/chat_generation_worker/loop.py`
- Modify: `src/relationship_quest_chat/presentation_worker/loop.py`
- Test: `tests/test_session_opening_generation.py`
- Test: `tests/test_presentation_worker.py`

- [ ] **Step 1: runtime/history 실패 테스트 작성**

다음 테스트를 `tests/test_session_opening_generation.py`에 추가한다.

- `pin_opening`은 `None`에 trim된 문장을 넣고 같은 문장은 no-op한다.
- blank 또는 다른 두 번째 문장은 `ChapterRuntimeViolation`이다.
- pin 전후 status, turn no, dialogue turns, assessment cursor, axes가 같다.
- `history_with_opening`은 assistant opening 뒤 기존 user/assistant 쌍을 잇는다.
- opening이 없으면 기존 `history_from_turns`와 같다.

`tests/test_presentation_worker.py`에는 다음을 추가한다.

- turn 0 렌더 history는 빈 tuple이다.
- turn 1 렌더 history의 첫 항목은 opening character line이다.

Run:

```bash
uv run pytest -q \
  tests/test_session_opening_generation.py \
  tests/test_presentation_worker.py
```

Expected: 새 symbols가 없어 실패한다.

- [ ] **Step 2: runtime과 prompt history 구현**

`ChapterRuntime.pin_opening`은 `dataclasses.replace`로 opening만 바꾼다.
`run_support.py`에 다음 두 helper를 둔다.

```text
history_with_opening(snapshot) -> tuple[ChatMessage, ...]
chapter_session_history(snapshot, *, generated_text) -> tuple[dict[str, str], ...]
```

`PipelineTextGenerator.stream`과 `generate`, `TurnIntake.send_message`가
`history_with_opening`을 사용하게 바꾼다. `chapter_session_history`는 기존 worker-local
구현을 옮긴 뒤 generation worker와 presentation worker 양쪽에서 사용한다.

- [ ] **Step 3: focused regression 통과 확인**

```bash
uv run pytest -q \
  tests/test_session_opening_generation.py \
  tests/test_presentation_worker.py \
  tests/test_chat_generation_worker.py \
  tests/test_poc_live_generation.py
```

Expected: PASS.

- [ ] **Step 4: 승인된 경우 커밋**

권장 메시지: `feat(runtime): pin opening outside dialogue turns`

---

### Task 3: turn 0 singleton storage와 전용 커밋 추가

**Dependencies:** Task 2.

**Files:**

- Modify: `src/relationship_quest_chat/domain/turn_output.py`
- Modify: `src/relationship_quest_chat/ports/chapter_run_repository.py`
- Modify: `src/relationship_quest_chat/application/turn_intake.py`
- Modify: `src/relationship_quest_chat/application/errors.py`
- Modify: `src/relationship_quest_chat/adapters/http/http_errors.py`
- Modify: `src/relationship_quest_chat/adapters/storage/in_memory.py`
- Modify: `src/relationship_quest_chat/adapters/storage/postgres/schema.py`
- Modify: `src/relationship_quest_chat/adapters/storage/postgres/repository.py`
- Create: `migrations/versions/0017_opening_generation_singleton.py`
- Create: `tests/test_session_opening_repository.py`
- Create: `tests/test_session_opening_migration_postgres.py`
- Modify: `tests/test_split_run_repository_contract.py`
- Modify: `tests/test_http_exception_system.py`

- [ ] **Step 1: migration과 repository 실패 테스트 작성**

다음 계약을 memory와 PostgreSQL repository 공통 suite에 넣는다.

- 빈 opening run의 첫 요청은 `turn_no=0`, `user_text=""`, attempts 1이다.
- 같은 run의 다른 client id 동시 요청도 opening job 하나만 만든다.
- 요청 client id가 일반 job에 이미 쓰였으면 turn 0 singleton 존재 여부와 관계없이
  `IdempotencyKeyReused`다.
- opening active 중 일반 `start_generation_attempt`은 `GenerationInProgress`다.
- 일반 active 중 새 opening은 `GenerationInProgress`다.
- retryable FAILED opening은 같은 job/turn 0에서 attempts만 증가한다.
- retry에는 assessment backlog와 `current_turn_no + 1` 검사를 적용하지 않는다.
- opening이 없고 일반 턴이 하나라도 커밋된 run은 기존 retryable FAILED job이 있어도
  `OpeningWindowClosed`이며 job attempts/state가 바뀌지 않는다.
- opening이 없는 non-ACTIVE/RESOLVING/terminal run도 current turn이 0이어도
  `OpeningWindowClosed`다.
- pin된 opening은 일반 턴이 이미 있어도 READY replay할 수 있다.
- 이미 pin된 run은 provider 작업 없이 READY, `source=pinned`이고 presentation job이 하나다.
- `commit_opening_text` 뒤 opening만 바뀌고 dialogue/assessment/turn budget은 그대로다.
- generated/fallback/pinned source가 output_ready에 남는다.
- stale state version과 stale claim은 기존 fencing 오류를 낸다.

Migration test는 revision/down revision과 다음 index를 검사한다.

```text
revision = 0017_opening_gen_singleton
down_revision = 0016_inline_generation
index = uq_generation_jobs_opening_run
predicate = turn_no = 0
```

Run:

```bash
uv run pytest -q \
  tests/test_session_opening_repository.py \
  tests/test_session_opening_migration_postgres.py
```

Expected: repository methods와 migration이 없어 실패한다.

- [ ] **Step 2: domain과 port 계약 추가**

`domain/turn_output.py`에 다음을 추가한다.

```python
class OpeningSource(StrEnum):
    GENERATED = "generated"
    FALLBACK = "fallback"
    PINNED = "pinned"
```

`ports/chapter_run_repository.py`에는 `OpeningWindowClosed(ChapterRepositoryError)`를
추가한다. `application/errors.py`가 이를 bounded application error로 re-export하고
`http_errors.py`는 `409 OPENING_WINDOW_CLOSED`, `retryable=false`로 매핑한다. typed HTTP
exception table 테스트가 이 매핑과 route-local catch 부재를 고정한다.

문장 segmentation 중복을 없애기 위해
`character_text_segments(text: str) -> tuple[TextSegment, ...]`를 추가하고 기존
`PipelineTextGenerator`도 이 helper를 사용한다.

Repository port에 다음 메서드를 추가한다.

```text
opening_generation_job(run_id)
enqueue_opening_attempt(run_id, client_message_id, tts_client_id)
start_opening_attempt(run_id, client_message_id, execution_mode, tts_client_id, lease_seconds)
commit_opening_text(job_id, before, after, expected_state_version, claim_attempt, segments, source)
```

- [ ] **Step 3: PostgreSQL migration/schema 구현**

`0017` upgrade는 부분 유일 index를 만들고 downgrade는 그 index만 제거한다.
`schema.py`에도 같은 `postgresql_where=sa.text("turn_no = 0")` index를 선언한다.
새 column이나 기존 row backfill은 없다.

- [ ] **Step 4: 두 adapter 구현**

`start_opening_attempt`은 run row lock 뒤 다음 우선순위로 구현한다.

1. requested client id가 기존 일반 job을 가리키면 `IdempotencyKeyReused`.
2. pin된 opening의 기존 READY replay 또는 synthetic READY 생성.
3. opening이 없고 run status가 ACTIVE가 아니거나 `current_turn_no > 0`이면
   `OpeningWindowClosed`.
4. 기존 turn 0 active/FAILED/READY 상태 처리. retryable FAILED는 turn 0일 때만 재시도.
5. 다른 active generation 검사와 새 turn 0 insert.

동시 insert의 부분 유일 충돌은 winner를 다시 읽어 replay로 반환한다.

동기/legacy `TurnIntake.send_message`는 provider 호출 전에 `opening_generation_job`을 읽고
turn 0 job이 active면 `GenerationInProgress`를 낸다. 비동기 path는 기존 active-run
index가 같은 규칙을 보장한다. 검사와 opening start가 반대 순서로 경합하는 경우에는
기존 state-version CAS가 둘의 동시 커밋을 막는다.

`commit_opening_text`는 job lock/fencing과 run CAS 뒤 opening column만 쓰며 다음을
같은 transaction에서 insert한다.

- READY job state와 committed turn/segments.
- 한 개의 `presentation_jobs` row.
- segments 수만큼 sentence event.
- `turnNo=0`, `segments`, `source`를 가진 output_ready event.

source는 세 enum을 모두 허용한다. `pinned` commit은 Task 6의 OFF kill-switch가 빈 run을
fixed text로 수렴시킬 때 사용하고, 이미 값이 있는 synthetic replay는 run CAS/update 없이
별도 READY branch를 사용한다. assessment enqueue와 dialogue append helper는 호출하지
않는다.

- [ ] **Step 5: memory/PG 계약 통과 확인**

```bash
uv run pytest -q \
  tests/test_session_opening_repository.py \
  tests/test_session_opening_migration_postgres.py \
  tests/test_split_run_repository_contract.py \
  tests/test_split_run_repository_postgres.py \
  tests/test_http_exception_system.py
```

Expected: 로컬 기본 suite PASS. PostgreSQL 환경에서는 같은 test가 실제 index 경합을
통과한다.

- [ ] **Step 6: 승인된 경우 커밋**

권장 메시지: `feat(storage): add singleton opening generation job`

---

### Task 4: inline/worker 생성과 failure policy 연결

**Dependencies:** Task 1, Task 3.

**Files:**

- Create: `src/relationship_quest_chat/application/generation_failure.py`
- Modify: `src/relationship_quest_chat/domain/draft_stream.py`
- Modify: `src/relationship_quest_chat/chat_generation_worker/dialogue.py`
- Modify: `src/relationship_quest_chat/chat_generation_worker/loop.py`
- Modify: `src/relationship_quest_chat/application/inline_generation.py`
- Modify: `src/relationship_quest_chat/presentation_worker/loop.py`
- Modify: `tests/test_inline_generation.py`
- Modify: `tests/test_chat_generation_worker.py`
- Modify: `tests/test_draft_stream.py`
- Modify: `tests/test_presentation_worker.py`
- Modify: `tests/test_session_opening_generation.py`
- Modify: `tests/test_chat_svc_observability.py`

- [ ] **Step 1: execution-mode 실패 테스트 작성**

scripted provider로 다음 matrix를 inline과 worker에 각각 고정한다.

- 성공: generated line pin, `source=generated`, assessment 0건, presentation 1건.
- 기존 pin: provider call 0회, `source=pinned`.
- plain-text 3문장/형식 invalid는 두 번째 provider call 없이 `CHAPTER_OPENING_LINE`,
  `source=fallback`이며 이미 보낸 draft가 있으면 terminal 전에 `draft_reset`이 온다.
- structured validator-after-repair 실패도 같은 fallback.
- structured one-shot repair 성공은 repaired canonical text를 commit하고 이미 publish한 첫
  draft를 `OUTPUT_REJECTED` reset한다.
- safety BLOCK과 safety evaluator exception: 동일 fallback.
- provider permanent 4xx와 `ProviderUnconfigured`: provider call 1회 뒤 동일 fallback.
- timeout, 429, 5xx: FAILED retryable true, opening 없음.
- disconnect 전 commit: `CLIENT_DISCONNECTED`, opening 없음.
- stale claim/lease loss: winner 상태를 덮지 않고 worker 종료.
- 그 밖의 repository/content/programming invariant: fallback으로 숨기지 않고 claim이
  유효하면 `OPENING_INVARIANT_FAILED`, non-retryable FAILED와 alert.
- worker reclaim과 inline replay는 문장을 중복 커밋하지 않는다.
- presentation worker turn 0은 TTS/VOD를 호출하고 media history는 비어 있다.
- draft event v1이 turn 0 delta/reset을 round-trip하고 음수·bool은 계속 거부한다.
- generated/fallback/pinned/failed/window-closed가 bounded operational event로 구분되며
  event field에 dialogue 원문이나 user id를 넣지 않는다.

Run:

```bash
uv run pytest -q \
  tests/test_session_opening_generation.py \
  tests/test_inline_generation.py \
  tests/test_chat_generation_worker.py \
  tests/test_draft_stream.py \
  tests/test_presentation_worker.py \
  tests/test_chat_svc_observability.py
```

Expected: opening execution APIs가 없어 실패한다.

- [ ] **Step 2: draft turn 0 호환성 구현**

`DraftDelta`와 `DraftReset`의 `turn_no` 검사를 positive에서 non-negative integer로
넓힌다. encode/decode shape와 `DRAFT_EVENT_SCHEMA_VERSION`은 유지한다. 일반 message의
양수 제약은 HTTP/SSE operation contract에 남아 있으므로 domain wire 확장이 그 계약을
약화하지 않는다.

- [ ] **Step 3: 공용 failure classifier 구현**

`generation_failure.py`는 provider/output validation 실패를 순수하게 분류하되 repository,
content, programming invariant를 fallback 대상으로 섞지 않는다.

```text
TimeoutError, 429, 5xx, retryable AuthorClientError -> retryable failure
ProviderUnconfigured, permanent 4xx, SplitOutputValidationError,
SplitOutputInvalidAfterRepair -> fallback
그 밖의 repository/content/programming 오류 -> fatal failure
```

inline과 worker가 같은 함수를 호출하게 하고 기존 `_provider_failure`의 중복 분기를
이 파일로 이동한다. safety 결과는 classifier 밖에서 opening fallback으로 처리한다.

- [ ] **Step 4: PipelineTextGenerator opening API 구현**

`stream_opening(job)`과 `generate_opening(job, on_sentence, on_text_delta)`를 추가한다.
둘 다 persisted run과 archives를 기존 `_prepare`로 읽고 `OpeningPromptInput`을 만들어
`ChapterModelPipeline.stream_opening` 또는 `generate_opening`을 호출한다.
`GeneratedTurnText` docstring은 “commit_dialogue가 받을 snapshot”이 아니라
“operation-specific commit이 받을 snapshot”으로 일반화하고
`draft_reconciliation_required`를 추가한다. opening의 structured repair 성공이면 이 값이
true다.

- [ ] **Step 5: inline과 worker commit branch 구현**

`InlineGenerationService.open_opening`은 pending assessment 검사를 하지 않고
`start_opening_attempt`을 호출한다. session event loop는 `job.turn_no == 0`이면
`stream_opening`, `pin_opening`, `commit_opening_text`를 사용한다.

`GenerationWorker`도 turn 0에서 같은 분기를 사용한다. 새 worker job은 기존처럼 text
commit 뒤 presentation outbox가 처리하므로 generation worker가 직접 TTS를 보내지 않는다.
fallback도 `commit_opening_text`를 통해 READY가 된다. structured repair 성공이나
validation/safety fallback처럼 published draft와 canonical text가 달라질 수 있으면 inline은
`draft_reset`을 emit하고 worker는 `DraftResetReason.OUTPUT_REJECTED`를 기록한다. sentence
event/TTS에는 검증 전 초안을 보내지 않고 canonical segment만 사용한다.

worker opening branch는 기존 `_generate_text`의 “모든 exception을 max_attempts까지 재시도”
루프를 그대로 타지 않는다. classifier가 fallback 또는 fatal로 정한 오류는 즉시 루프를
끝내고 각각 fixed commit/non-retryable failure로 간다. retryable provider 오류만 bounded
worker retry를 사용하고 모두 소진되면 job을 `retryable=true`로 실패시킨다. structured
one-shot repair의 두 provider call은 이 worker retry와 별개다.

`StaleGenerationClaim`/lease fencing loss는 기존 winner-preserving branch로 보내고
`fail_generation`을 호출하지 않는다. 그 밖의 fatal 오류는 현재 claim으로
`OPENING_INVARIANT_FAILED`, retryable false를 기록한다. fatal 상태 기록 자체가 repository
오류로 실패하면 재시도나 fallback을 만들지 않고 두 오류를 alert/log한다.

두 executor constructor에는 fail-closed
`generated_session_opening_enabled: bool = False`를 둔다. false인 opening job은 snapshot을
로드하되 dialogue provider와 output safety를 호출하지 않고 `CHAPTER_OPENING_LINE`을
`source=pinned`로 전용 commit한다. 이 Task의 generated-path 테스트는 true를 명시한다.
Task 6에서 runtime setting을 모든 실제 assembly에 연결한다.

두 mode 모두 기존 `emit_operational_event`로 다음 bounded event를 낸다.

```text
session_opening.completed: source, executionMode, latencyMs
session_opening.failed: failureKind, retryable, executionMode, latencyMs
session_opening.window_closed: executionMode
```

provider unconfigured/permanent 4xx와 safety evaluator exception은 fallback 결과와 함께
별도 failureKind를 남긴다. dialogue text와 user id는 field로 넣지 않는다.

- [ ] **Step 6: focused tests 통과 확인**

```bash
uv run pytest -q \
  tests/test_session_opening_generation.py \
  tests/test_inline_generation.py \
  tests/test_chat_generation_worker.py \
  tests/test_draft_stream.py \
  tests/test_presentation_worker.py \
  tests/test_chat_svc_observability.py
```

Expected: PASS.

- [ ] **Step 7: 승인된 경우 커밋**

권장 메시지: `feat(generation): generate and present session opening`

---

### Task 5: chat-svc opening SSE endpoint 추가

**Dependencies:** Task 4.

**Files:**

- Modify: `src/relationship_quest_chat/application/turn_intake.py`
- Modify: `src/relationship_quest_chat/adapters/http/service.py`
- Modify: `src/relationship_quest_chat/adapters/http/app.py`
- Modify: `tests/test_session_opening_generation.py`
- Modify: `tests/test_async_turn_output_api.py`

- [ ] **Step 1: HTTP 실패 테스트 작성**

FastAPI test client로 다음을 고정한다.

- body에는 `clientMessageId`가 필수이고 `userMessage`는 schema에 없다.
- blank/129자 client id와 blank/129자 tts id를 거부한다.
- text-only beta + tts id는 `TTS_DISABLED`다.
- 다른 사용자의 run은 기존과 같은 404다.
- inline 성공은 accepted부터 output_ready까지 `turnNo=0`이며 source가 있다.
- worker 성공은 draft subscription과 durable GET replay를 기존 계약대로 사용한다.
- 같은 key와 다른 key 재호출 모두 singleton READY를 replay한다.
- opening active 중 messages stream은 `GENERATION_IN_PROGRESS`다.
- ordinary messages stream은 opening이 없는 run에서도 계속 동작한다.
- ordinary turn이 커밋된 뒤 빈 opening endpoint는
  `409 OPENING_WINDOW_CLOSED`, `retryable=false`이고 provider를 호출하지 않는다.
- retryable opening failure 뒤 ordinary turn이 먼저 커밋되면 opening retry도 같은 409다.

Run:

```bash
uv run pytest -q tests/test_session_opening_generation.py -k opening_stream
```

Expected: route 404 또는 request validation 실패다.

- [ ] **Step 2: worker accept use case 추가**

`TurnIntake.accept_opening`은 owner 확인, stable client id/tts trim,
`enqueue_opening_attempt` 호출, operational replay/retry/accepted event 기록만 수행한다.
입력 safety와 assessment capacity는 호출하지 않는다. `RunStore.accept_opening`은 이
use case를 위임한다.

- [ ] **Step 3: request model과 route 구현**

`OpenOpeningBody`는 `clientMessageId`와 optional `ttsClientId`만 가진다.
`POST /v1/runs/{run_id}/opening:stream`은 일반 stream route의 owner check, execution-mode
분기, worker subscription, SSE headers를 그대로 사용한다. inline은
`_inline_generation.open_opening`, worker는 `_store.accept_opening`을 호출한다.

Task 3의 `OpeningWindowClosed` typed mapping을 그대로 사용한다. route에서 직접 예외를
catch하지 않는다. existing GET events route는 변경하지 않는다.

- [ ] **Step 4: HTTP regression 통과 확인**

```bash
uv run pytest -q \
  tests/test_session_opening_generation.py \
  tests/test_async_turn_output_api.py \
  tests/test_inline_generation_http_errors.py
```

Expected: PASS.

- [ ] **Step 5: 승인된 경우 커밋**

권장 메시지: `feat(http): stream turn-zero session opening`

---

### Task 6: 안전한 activation flag와 계약 문서 추가

**Dependencies:** Task 5. Active content는 아직 v8이다.

**Files:**

- Modify: `src/relationship_quest_chat/config.py`
- Modify: `src/relationship_quest_chat/application/run_handle.py`
- Modify: `src/relationship_quest_chat/application/assembly.py`
- Modify: `src/relationship_quest_chat/application/journey.py`
- Modify: `src/relationship_quest_chat/application/inline_generation.py`
- Modify: `src/relationship_quest_chat/chat_generation_worker/loop.py`
- Modify: `src/relationship_quest_chat/chat_generation_worker/__main__.py`
- Modify: `src/relationship_quest_chat/operations/canary.py`
- Modify: `src/relationship_quest_chat/adapters/http/service.py`
- Modify: `src/relationship_quest_chat/adapters/http/app.py`
- Modify: `tests/test_chapter_opening_line.py`
- Modify: `tests/test_inline_generation.py`
- Modify: `tests/test_chat_generation_worker.py`
- Modify: `tests/test_chat_canaries.py`
- Modify: `tests/test_chat_svc_contract_docs.py`
- Modify: `docs/deployment/chat-svc-internal-api.md`
- Modify: `docs/deployment/chat-svc-internal-api.html`
- Modify: `docs/deployment/platform-api-chat-contract.md`
- Modify: `README.md`

- [ ] **Step 1: flag 실패 테스트 작성**

다음을 고정한다.

- env 누락 또는 false는 `generated_session_opening_enabled is False`다.
- true parser는 True다.
- flag false create는 기존 fixed opening DTO를 유지한다.
- flag true + v9 content create는 `messages=[]`, opening None, turn used 0이다.
- flag true + v8 content create는 run을 만들기 전에
  `SessionCreateFailed("generated opening prompt is unavailable")`로 실패한다.
- 이미 pin된 false-mode run의 opening endpoint는 `source=pinned`다.
- ON에서 생성됐지만 아직 opening이 비어 있는 run을 OFF executor로 처리하면 inline/worker
  모두 provider call 0회, fixed text, `source=pinned`다.

Run:

```bash
uv run pytest -q \
  tests/test_chapter_opening_line.py \
  tests/test_session_opening_generation.py \
  tests/test_inline_generation.py \
  tests/test_chat_generation_worker.py \
  tests/test_chat_canaries.py
```

Expected: setting과 assembly wiring이 없어 실패한다.

- [ ] **Step 2: setting과 dependency wiring 구현**

`RuntimeSettings`에 `generated_session_opening_enabled: bool`을 추가하고
`RQC_GENERATED_SESSION_OPENING_ENABLED`를 기본 false로 읽는다.
이 값은 `_build_default_store -> RunStore -> assemble_application -> AppContext ->
JourneyService` 순서와 HTTP `InlineGenerationService`, worker main의 `GenerationWorker`
constructor, generation canary assembly에 명시적으로 전달한다. application 코드가 직접
env를 읽지 않는다. 테스트 assembly도 생성 동작을 의도할 때만 true를 명시한다.

`JourneyService.create`는 true일 때 run insert 전에 resolved
`chapter_content.prompt_frame.writer.opening_turn_block`이 존재하는지 확인한다.
`chapter_content is None`이거나 block이 없는 v8이면 `SessionCreateFailed`다. 검사를 위해
pipeline private field를 읽지 않는다. 통과하면 `opening_dialogue=None`, false일 때는 기존
`opening_line_for(chapter_id)`를 넘긴다.

- [ ] **Step 3: 문서 계약 갱신**

세 문서와 HTML에 다음을 명시한다.

- flag OFF/ON create DTO 차이.
- OFF는 create뿐 아니라 inline/worker provider 호출도 막는 kill switch이며, 기존 empty
  run을 fixed/pinned로 수렴시킨다.
- opening request/response와 source 세 값.
- turn 0은 budget/assessment 밖이다.
- 구 pin run replay와 TTS first-request 규칙.
- opening이 없어도 일반 message는 이번 단계에서 허용되지만 첫 ordinary turn commit 뒤
  생성 창은 `OPENING_WINDOW_CLOSED`로 닫힌다.
- iOS 전에는 운영 flag를 켜지 않는다.

README migration head를 `0017_opening_gen_singleton`으로 갱신한다.
`tests/test_chat_svc_contract_docs.py`의 기존 “항상 fixed opening” assertion은 flag와
opening endpoint 계약 assertion으로 교체한다.

- [ ] **Step 4: compatibility suite 통과 확인**

```bash
uv run pytest -q \
  tests/test_chapter_opening_line.py \
  tests/test_session_opening_generation.py \
  tests/test_inline_generation.py \
  tests/test_chat_generation_worker.py \
  tests/test_chat_canaries.py \
  tests/test_chat_svc_contract_docs.py \
  tests/test_async_turn_output_api.py
```

Expected: PASS. 기본 flag가 false이므로 기존 create 호출자의 wire는 유지된다.

- [ ] **Step 5: compatibility 배포 checkpoint**

Task 1~6의 HTTP, generation worker, presentation worker 코드와 `0017` migration을 먼저
전체 fleet에 배포한다. 운영 env는
`RQC_GENERATED_SESSION_OPENING_ENABLED=false`를 명시한다. active content pointer가
아직 v8인 상태에서 다음 smoke를 수행한다.

- 세션 create가 fixed opening을 반환한다.
- opening endpoint가 provider 호출 없이 `source=pinned`를 반환한다.
- ON 시절 만들어진 empty run fixture도 OFF에서 fixed/pinned로 커밋되고 provider를
  호출하지 않는다.
- 일반 messages stream이 기존대로 동작한다.

이 checkpoint가 끝나기 전에 Task 7 pointer를 publish하지 않는다.

- [ ] **Step 6: 승인된 경우 커밋**

권장 메시지: `feat(session): gate generated opening activation`

---

### Task 7: active 15개 챕터를 split-frame-r5-v9로 재발급

**Dependencies:** Task 6 compatibility 코드가 운영 fleet 전체에 배포되어 있어야 한다.
운영 pointer publish는 api-server `033`과 operation-aware compatibility code도 flag OFF로
배포된 뒤에 수행한다. 로컬 content 테스트는 그 배포를 기다릴 필요가 없다.

**Rollback checkpoint:** publish 전 active quest pointer는 Lee Seo-yeon/Lee Ha-eun/Han
Somin `v1`, Park Sera/Seo Jian `v2`다. 이 다섯 revision은 v9 콘텐츠 이상 시 새 run pin을
중단하는 pointer rollback 기준이다. 이미 v9를 pin한 run 때문에 pointer rollback만으로
pre-v2 binary가 안전해지는 것은 아니다.

**Files:**

- Modify via CLI: `data/split_prompt_bundles/`
- Modify via CLI: `data/chapter_definitions/`
- Modify via CLI: `data/quests/`
- Modify via CLI: `data/pointers/content-pointers-v1.json`
- Modify: `tests/fixtures/prompt_hashes/served-wire.json`
- Test: `tests/test_content_bump.py`
- Test: `tests/test_content_resolvers.py`
- Test: `tests/test_served_bundle_invariants.py`

- [ ] **Step 1: dry-run 결과 확인**

```bash
uv run relationship-quest-content bump \
  --data-dir data \
  --frame split-frame-r5-v9 \
  --keep-prompt-versions
```

Expected:

- bundle 15개: Lee/Ha-eun/Han의 `r1 -> r2`, Park/Seo의 `r2 -> r3`.
- chapter definition 15개: Lee/Ha-eun/Han의 `v1 -> v2`, Park/Seo의 `v2 -> v3`.
- quest 5개: Lee Seo-yeon/Lee Ha-eun/Han Somin `v1 -> v2`, Park Sera/Seo Jian
  `v2 -> v3`.
- pointer update 5건.
- dialogue/assessment/final `promptVersion` 변경 0건.

- [ ] **Step 2: bump 적용**

```bash
uv run relationship-quest-content bump \
  --data-dir data \
  --frame split-frame-r5-v9 \
  --keep-prompt-versions \
  --write
```

CLI 산출물 외의 issued content 파일은 손으로 수정하지 않는다.

- [ ] **Step 3: served wire fixture 재생성 및 diff 검사**

```bash
uv run python scripts/freeze_served_wire.py
git diff -- tests/fixtures/prompt_hashes/served-wire.json
```

Expected: frame revision/digest와 opening 관련 fixture만 바뀐다. 기존 normal dialogue,
assessment, final prompt hash가 바뀌면 중단하고 v9가 v8 기존 필드를 byte-identical하게
복사했는지 고친다.

- [ ] **Step 4: content tests 통과 확인**

```bash
uv run pytest -q \
  tests/test_prompt_frame.py \
  tests/test_content_bump.py \
  tests/test_content_resolvers.py \
  tests/test_served_bundle_invariants.py \
  tests/test_session_opening_prompt.py
```

Expected: active 15개 chapter가 모두 prompt-frame-v2/v9를 pin하고 PASS.

- [ ] **Step 5: 새 image의 CLI로 publish/verify**

```bash
uv run relationship-quest-content publish --data-dir data
uv run relationship-quest-content verify --data-dir data
```

Expected: `driftCount=0`. Compatibility fleet가 이미 v2 parser를 실행 중인지 다시 확인한다.

- [ ] **Step 6: pointer rollback 절차 기록**

배포 change record에 위 5개 pre-bump quest revision과 다음 순서를 남긴다.

1. flag OFF.
2. pointer manifest만 pre-bump revision으로 바꾼 별도 rollback change publish.
3. `verify`의 `driftCount=0`과 v8 fixed-opening smoke 확인.
4. persisted run 중 `prompt_frame=split-frame-r5-v9` pin 존재 여부를 inventory.
5. v9 pin이 하나라도 있거나 판단할 수 없으면 v2 parser를 유지한 compatibility rollback
   build만 배포. persisted run pin은 수정하지 않는다.
6. v9 pin이 전혀 없음을 증명한 경우에만 pre-v2 binary rollback 검토.

v9 frame/bundle/chapter/quest definition 파일은 immutable history로 남기며 삭제하지 않는다.

- [ ] **Step 7: 승인된 경우 별도 content 커밋**

권장 메시지: `content: publish session opening prompt frame v9`

---

### Task 8: 전체 검증과 backend activation smoke

**Dependencies:** Task 7. api-server plan은 별도 저장소에서 완료되어야 public smoke가 가능하다.

- [ ] **Step 1: non-PG regression suite**

```bash
uv run pytest -q \
  tests/test_prompt_frame.py \
  tests/test_split_output_contracts.py \
  tests/test_session_opening_prompt.py \
  tests/test_session_opening_repository.py \
  tests/test_session_opening_generation.py \
  tests/test_inline_generation.py \
  tests/test_chat_generation_worker.py \
  tests/test_draft_stream.py \
  tests/test_presentation_worker.py \
  tests/test_async_turn_output_api.py \
  tests/test_http_exception_system.py \
  tests/test_chat_svc_observability.py \
  tests/test_chat_svc_contract_docs.py \
  tests/test_content_resolvers.py \
  tests/test_served_bundle_invariants.py
```

Expected: PASS.

- [ ] **Step 2: PostgreSQL migration/integration suite**

```bash
uv run alembic upgrade head
uv run pytest -q -m pg \
  tests/test_session_opening_migration_postgres.py \
  tests/test_split_run_repository_postgres.py \
  tests/test_inline_generation_postgres_integration.py
```

Expected: PASS. concurrent turn 0 insert 결과가 한 row여야 한다.

- [ ] **Step 3: flag OFF smoke**

운영과 같은 설정에서 새 세션, opening stream, 일반 turn을 차례로 호출한다.

Expected:

- create는 fixed opening.
- opening stream은 `source=pinned`, provider 호출 없음.
- turn 1 일반 대사는 opening을 history에 포함.

- [ ] **Step 4: 비운영 환경 flag ON smoke**

`RQC_GENERATED_SESSION_OPENING_ENABLED=true`인 비운영 환경에서 새 run을 만들고
opening stream을 끝까지 읽는다.

Expected:

- create `messages=[]`.
- accepted/output_ready의 `turnNo=0`, `source=generated`.
- GET run의 첫 메시지는 생성문이고 `turn.used=0`.
- dialogue row와 assessment job은 0건.
- presentation job은 DONE 또는 재시도 가능한 상태다.
- 같은 endpoint 재호출은 provider 호출 없이 같은 문장을 replay한다.

- [ ] **Step 5: late-opening window smoke**

별도 run에서 retryable opening failure를 만든 뒤 ordinary turn을 먼저 커밋하고 opening을
재시도한다.

Expected:

- 409 `OPENING_WINDOW_CLOSED`, `retryable=false`다.
- provider 재호출, opening pin, 추가 presentation/assessment가 없다.
- 기존 ordinary transcript 순서는 그대로다.

- [ ] **Step 6: 비운영 pointer rollback rehearsal**

비운영 DB에서 active pointer를 Task 7의 다섯 pre-bump revision으로 되돌려 publish/verify하고
flag OFF fixed-opening smoke를 수행한다. 다시 v9 pointer를 publish/verify해 원상 복귀한다.

Expected: 양방향 모두 `driftCount=0`; v8 상태에서도 새 compatibility binary가 정상
동작한다. rehearsal 중 v9 run을 하나 만든 뒤 pointer를 v8로 내려도 그 run이 계속 v9
parser로 재수화되는지 확인한다. 운영에서는 콘텐츠 이상 또는 compatibility rollback이
필요할 때만 pointer change를 적용하며 pre-v2 binary를 rehearsal하지 않는다.

- [ ] **Step 7: 운영 플래그 유지**

iOS 후속이 배포될 때까지 운영 값은 false로 유지한다. 이 task에서 true로 바꾸지 않는다.

## 완료 조건

- Task 1~8의 test command가 모두 PASS한다.
- active content는 prompt-frame-v2/v9이고 drift가 0이다.
- 운영 compatibility mode에서 기존 세션 계약이 유지된다.
- 비운영 ON smoke에서 LLM-generated turn 0과 presentation이 확인된다.
- generated opening은 1~2문장 검증을 통과하고 late opening은 transcript를 소급 변경하지
  않는다.
- api-server가 아직 배포되지 않았어도 chat-svc 내부 endpoint는 독립적으로 검증 가능하다.
