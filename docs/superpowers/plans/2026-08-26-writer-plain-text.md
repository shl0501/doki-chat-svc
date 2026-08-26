# Writer Plain-Text Output Implementation Plan (PR1)

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** dialogue writer의 출력을 구조화 JSON에서 플레인 텍스트로 전환하고 dialogue 경로의 repair를 제거한다.

**Architecture:** 번들의 `dialogue.responseSchemaVersion` 값(`character-dialogue-text-v1`)이 유일한 분기점이다. 컴파일러가 `response_schema=None`인 컴파일 결과를 만들면 파이프라인이 텍스트 스트림 클라이언트를 호출한다. 구버전 번들(JSON 경로)은 진행 중 run 호환을 위해 그대로 동작한다. 콘텐츠(새 프레임 리비전 + 활성 번들 9개)는 코드 배포 후 publish한다.

**Tech Stack:** Python 3.12+, FastAPI 서비스 내 도메인/포트/어댑터(hexagonal), openai SDK(chat-completions 스트리밍), pytest, content CLI(`relationship-quest-content bump`).

**Spec:** `docs/superpowers/specs/2026-08-26-writer-plain-text-design.md`

## Global Constraints

- 전환 대상은 `generate-character-dialogue` 한 경로. assessor/final-dialogue/user-final-message는 구조화 출력+repair 유지.
- 새 스키마 버전 문자열은 정확히 `character-dialogue-text-v1`.
- 구 JSON 경로는 삭제 금지(진행 중 run 호환). 삭제는 후속 정리 PR.
- 2층 검증(말투 `SPEECH_LEVEL_MISMATCH`, 종결 제안 `CHARACTER_FINAL_PROPOSAL_FORBIDDEN`, 500자)은 커밋 게이트로 유지. 실패 시 예외 → 워커 재시도 위임(파이프라인 내 재시도 금지).
- 테스트 실행: `uv run pytest <path> -v` (리포 루트에서).
- 배포 순서: 코드 먼저 → 콘텐츠 publish. 콘텐츠 작업 태스크는 코드 태스크 전부 완료 후 진행.

---

### Task 1: 도메인 계약 — 텍스트 스키마 버전 상수 + `validate_text`

**Files:**
- Modify: `src/relationship_quest_chat/domain/chapter_output_contracts.py`
- Test: `tests/test_split_output_contracts.py`

**Interfaces:**
- Produces: `CHARACTER_DIALOGUE_TEXT_SCHEMA_VERSION: str = "character-dialogue-text-v1"`, `CharacterDialogueValidator.validate_text(dialogue: str, *, required_speech_level: SpeechLevel | None = None, forbid_final_proposal: bool = True, future_signal_required: bool = False) -> str`

- [ ] **Step 1: 실패하는 테스트 작성** — `tests/test_split_output_contracts.py`에 추가:

```python
class TestCharacterDialogueValidatorText:
    def test_validate_text_accepts_plain_dialogue(self) -> None:
        validator = CharacterDialogueValidator()
        assert validator.validate_text("안녕하세요, 반가워요.") == "안녕하세요, 반가워요."

    def test_validate_text_strips_and_rejects_empty(self) -> None:
        validator = CharacterDialogueValidator()
        with pytest.raises(SplitOutputValidationError):
            validator.validate_text("   ")

    def test_validate_text_rejects_over_500_chars(self) -> None:
        validator = CharacterDialogueValidator()
        with pytest.raises(SplitOutputValidationError) as exc:
            validator.validate_text("가" * 501)
        assert "DIALOGUE_INVALID" in exc.value.codes

    def test_validate_text_enforces_speech_level(self) -> None:
        validator = CharacterDialogueValidator()
        with pytest.raises(SplitOutputValidationError) as exc:
            validator.validate_text(
                "야 뭐해? 재밌네.", required_speech_level=SpeechLevel.POLITE_KOREAN
            )
        assert "SPEECH_LEVEL_MISMATCH" in exc.value.codes

    def test_validate_text_forbids_final_proposal(self) -> None:
        validator = CharacterDialogueValidator()
        # 기존 dict 경로 테스트의 CHARACTER_FINAL_PROPOSAL_FORBIDDEN 케이스 문장을 재사용한다
        with pytest.raises(SplitOutputValidationError) as exc:
            validator.validate_text(
                "다음 주에 우리 영화 보러 갈래요?", future_signal_required=True
            )
        assert "CHARACTER_FINAL_PROPOSAL_FORBIDDEN" in exc.value.codes
```

주의: 기존 dict 기반 테스트에서 사용 중인 import(`SplitOutputValidationError`, `SpeechLevel`)와 위반 예문을 그대로 따른다. 예문이 실제 검증기를 통과/실패하는지 기존 테스트 데이터에서 확인해 조정한다.

- [ ] **Step 2: 실패 확인** — Run: `uv run pytest tests/test_split_output_contracts.py -k validate_text -v` → FAIL (`AttributeError: validate_text`)

- [ ] **Step 3: 구현** — `chapter_output_contracts.py`:

```python
CHARACTER_DIALOGUE_TEXT_SCHEMA_VERSION = "character-dialogue-text-v1"

# CharacterDialogueValidator 내부에 추가:
    def validate_text(
        self,
        dialogue: str,
        *,
        required_speech_level: SpeechLevel | None = None,
        forbid_final_proposal: bool = True,
        future_signal_required: bool = False,
    ) -> str:
        """Plain-text writer output: same content rules, no JSON envelope."""
        validated = _common_dialogue_validation(
            dialogue,
            validator=self._legacy_validator,
            required_speech_level=required_speech_level,
        )
        if forbid_final_proposal and _contains_character_final_proposal(
            validated, future_signal_required=future_signal_required
        ):
            _fail(
                "CHARACTER_FINAL_PROPOSAL_FORBIDDEN",
                "$.dialogue",
                (
                    "normal dialogue cannot propose a future date"
                    if future_signal_required
                    else "normal first-meeting dialogue cannot initiate a follow-up date"
                ),
            )
        return validated
```

`__all__`에 `CHARACTER_DIALOGUE_TEXT_SCHEMA_VERSION` 추가.

- [ ] **Step 4: 통과 확인** — Run: `uv run pytest tests/test_split_output_contracts.py -v` → 전체 PASS(기존 dict 경로 회귀 없음 포함)

- [ ] **Step 5: Commit** — `git commit -m 'feat(domain): character-dialogue-text-v1 contract and validate_text'`

### Task 2: 포트 — TextAuthorRequest / TextAuthorCompletion / TextStreamingAuthorClient

**Files:**
- Modify: `src/relationship_quest_chat/ports/author.py`
- Test: `tests/test_application_boundaries_exports.py` (export 검증 패턴이 있으면 추가, 없으면 생략)

**Interfaces:**
- Produces:

```python
@dataclass(frozen=True, slots=True)
class TextAuthorRequest:
    messages: tuple[ChatMessage, ...]
    model_config_version: str
    operation_name: str = "generate-character-dialogue"
    metadata: tuple[tuple[str, str], ...] = ()

@dataclass(frozen=True, slots=True)
class TextAuthorCompletion:
    text: str
    provider: str
    model: str
    usage: dict[str, Any] | None = None
    response_id: str | None = None
    streamed: bool = False
    time_to_first_token_ms: int | None = None
    provider_latency_ms: int | None = None

class TextStreamingAuthorClient(Protocol):
    def complete_text_stream(
        self,
        request: TextAuthorRequest,
        on_text_delta: Callable[[str], None] | None = None,
    ) -> TextAuthorCompletion: ...
```

- [ ] **Step 1: 구현** — 위 세 타입을 `author.py`의 `StreamingStructuredAuthorClient` 아래에 그대로 추가. docstring에 "deltas are user-visible dialogue text, not JSON wire" 명시.
- [ ] **Step 2: 타입 확인** — Run: `uv run python -c "from relationship_quest_chat.ports.author import TextAuthorRequest, TextAuthorCompletion, TextStreamingAuthorClient; print('ok')"` → ok
- [ ] **Step 3: Commit** — `git commit -m 'feat(ports): plain-text author request/completion/protocol'`

### Task 3: stub 어댑터 — 텍스트 큐 클라이언트

**Files:**
- Modify: `src/relationship_quest_chat/adapters/llm/stub.py`
- Test: `tests/test_split_generation.py`가 소비(다음 태스크). 자체 테스트는 인라인 doctest 수준으로 충분.

**Interfaces:**
- Consumes: Task 2의 `TextAuthorRequest`, `TextAuthorCompletion`
- Produces: `StubTextAuthorClient(texts: Iterable[str], *, delta_chunks: int = 3)` — `complete_text_stream` 구현. 큐에서 텍스트를 꺼내 `delta_chunks`개로 쪼개 `on_text_delta`에 순서대로 전달 후 완성본 반환. `requests: list[TextAuthorRequest]` 기록.

- [ ] **Step 1: 구현**

```python
class StubTextAuthorClient:
    """Deterministic queued plain-text provider for unit tests."""

    def __init__(self, texts: Iterable[str], *, delta_chunks: int = 3) -> None:
        self._texts = list(texts)
        self._delta_chunks = max(1, delta_chunks)
        self.requests: list[TextAuthorRequest] = []

    def complete_text_stream(
        self,
        request: TextAuthorRequest,
        on_text_delta: Callable[[str], None] | None = None,
    ) -> TextAuthorCompletion:
        self.requests.append(request)
        if not self._texts:
            raise AuthorClientError("stub has no queued text")
        text = self._texts.pop(0)
        if on_text_delta is not None:
            step = max(1, len(text) // self._delta_chunks)
            for start in range(0, len(text), step):
                on_text_delta(text[start : start + step])
        return TextAuthorCompletion(text=text, provider="stub", model="stub-writer-v1", streamed=True)
```

- [ ] **Step 2: Commit** — `git commit -m 'feat(llm-stub): queued plain-text stream client'`

### Task 4: openai-compatible 어댑터 — `complete_text_stream`

**Files:**
- Modify: `src/relationship_quest_chat/adapters/llm/openai_compatible_chat.py`
- Test: `tests/test_openai_compatible_chat_adapter.py`

**Interfaces:**
- Consumes: Task 2 타입.
- Produces: `OpenAICompatibleChatAuthorClient.complete_text_stream(request, on_text_delta=None) -> TextAuthorCompletion`

- [ ] **Step 1: 실패하는 테스트 작성** — 기존 테스트 파일의 fake client/stream 픽스처 패턴을 그대로 따라 추가:

```python
def test_complete_text_stream_omits_response_format_and_forwards_deltas() -> None:
    # 기존 테스트의 fake OpenAI client 픽스처를 재사용해 두 델타('안녕', '하세요.')를 흘린다
    deltas: list[str] = []
    completion = client.complete_text_stream(
        _text_request(), on_text_delta=deltas.append
    )
    assert deltas == ["안녕", "하세요."]
    assert completion.text == "안녕하세요."
    assert completion.streamed is True
    sent_kwargs = fake.captured_kwargs  # 픽스처가 기록한 create(**kwargs)
    assert "response_format" not in sent_kwargs

def test_complete_text_stream_rejects_empty_output() -> None:
    # 빈 content 스트림 → OpenAICompatibleChatPermanentAuthorError
```

- [ ] **Step 2: 실패 확인** — Run: `uv run pytest tests/test_openai_compatible_chat_adapter.py -k text_stream -v` → FAIL

- [ ] **Step 3: 구현** — `complete_structured`의 kwargs 조립·에러 매핑·finish_reason/refusal/빈출력 검사를 공유 헬퍼로 추출하거나 최소 중복으로 재사용하되:
  - `response_format` 키를 넣지 않는다.
  - `_consume_stream`에 `on_text_delta: Callable[[str], None] | None = None` 파라미터를 추가하고, content 델타 수신 시 호출(gemini 어댑터의 기존 패턴과 동일).
  - JSON 파싱 블록 없이 `TextAuthorCompletion(text=streamed.content, ...)` 반환.
  - Langfuse 메타데이터에서 `responseSchemaVersion` 키는 생략.

- [ ] **Step 4: 통과 확인** — Run: `uv run pytest tests/test_openai_compatible_chat_adapter.py -v` → 전체 PASS
- [ ] **Step 5: Commit** — `git commit -m 'feat(llm-openai): plain-text streaming completion'`

### Task 5: gemini 어댑터 — `complete_text_stream`

**Files:**
- Modify: `src/relationship_quest_chat/adapters/llm/gemini_openai_compatible.py`
- Test: `tests/test_gemini_openai_compatible_adapter.py`

**Interfaces:** Task 4와 동일 시그니처를 `GeminiOpenAICompatibleAuthorClient`에 구현.

- [ ] **Step 1: 실패하는 테스트 작성** — Task 4와 같은 두 케이스를 gemini 테스트 파일의 픽스처 패턴으로 작성(델타 포워딩 + `response_format` 부재 + 빈 출력 거부).
- [ ] **Step 2: 실패 확인** — Run: `uv run pytest tests/test_gemini_openai_compatible_adapter.py -k text_stream -v` → FAIL
- [ ] **Step 3: 구현** — `_complete`는 이미 `on_text_delta`를 받으므로, `response_format`을 조건부로 생략하는 내부 경로를 추가하고 JSON 파싱을 건너뛰어 `TextAuthorCompletion`을 반환하는 `complete_text_stream`을 구현. 기존 `_gemini_compatible_schema` 경로는 변경하지 않는다.
- [ ] **Step 4: 통과 확인** — Run: `uv run pytest tests/test_gemini_openai_compatible_adapter.py -v` → 전체 PASS
- [ ] **Step 5: Commit** — `git commit -m 'feat(llm-gemini): plain-text streaming completion'`

### Task 6: canary 래퍼 위임

**Files:**
- Modify: `src/relationship_quest_chat/operations/canary.py` (기존 `complete_structured_stream` 위임 래퍼 옆)
- Test: `tests/test_chat_canaries.py`

- [ ] **Step 1: 테스트** — 기존 스트리밍 위임 테스트 패턴을 복제해 `complete_text_stream`이 delegate로 전달되고 호출 카운터가 증가하는지 확인.
- [ ] **Step 2: 구현** — 래퍼에 `complete_text_stream(self, request, on_text_delta=None)` 추가, `getattr(self._delegate, "complete_text_stream", None)` 위임. delegate에 없으면 `AttributeError`를 그대로 낸다(구성 오류를 조기 노출).
- [ ] **Step 3: 확인+Commit** — `uv run pytest tests/test_chat_canaries.py -v` PASS 후 `git commit -m 'feat(canary): delegate plain-text stream'`

### Task 7: 컴파일러 분기 — `compile_dialogue`의 텍스트 경로

**Files:**
- Modify: `src/relationship_quest_chat/domain/prompting/split.py`
- Test: `tests/test_modular_split_prompting.py` (또는 `tests/test_split_prompting.py` 중 compile_dialogue를 커버하는 쪽)

**Interfaces:**
- `SplitCompiledPrompt.response_schema: dict[str, Any] | None` 으로 타입 완화 (None = 플레인 텍스트 계약).
- `dialogue_output_contract(frame, *, schema_version: str)` 로 시그니처 변경 — 호출부는 번들의 `response_schema_version`을 넘긴다.

- [ ] **Step 1: 실패하는 테스트 작성** — 기존 compile_dialogue 테스트 픽스처에서 번들의 `dialogue.response_schema_version`을 `character-dialogue-text-v1`로 바꾼 변형을 만들어:

```python
def test_compile_dialogue_text_bundle_has_no_response_schema() -> None:
    compiled = compiler.compile_dialogue(**fixture_kwargs)
    assert compiled.response_schema is None
    assert compiled.response_schema_version == "character-dialogue-text-v1"
    # outputContract 메시지에 새 버전 문자열이 렌더된다
    assert any("character-dialogue-text-v1" in m.content for m in compiled.messages)

def test_compile_dialogue_json_bundle_unchanged() -> None:
    compiled = compiler.compile_dialogue(**legacy_fixture_kwargs)
    assert compiled.response_schema == CHARACTER_DIALOGUE_JSON_SCHEMA
```

- [ ] **Step 2: 실패 확인** — Run: `uv run pytest tests/test_modular_split_prompting.py -k compile_dialogue -v` → FAIL
- [ ] **Step 3: 구현** —
  - `SplitCompiledPrompt.response_schema` 타입을 `dict[str, Any] | None`으로 변경.
  - `dialogue_output_contract(frame)` → `dialogue_output_contract(frame, *, schema_version)` 변경, 호출부(2곳 확인: split.py:507 외 legacy 경로가 있으면 함께)는 번들 버전을 전달.
  - `compile_dialogue` 끝에서: `is_text = self._bundle.dialogue.response_schema_version == CHARACTER_DIALOGUE_TEXT_SCHEMA_VERSION`; `response_schema=None if is_text else CHARACTER_DIALOGUE_JSON_SCHEMA`.
  - `bundles.py`의 파서가 허용 버전을 검증한다면 `character-dialogue-text-v1`을 허용 목록에 추가(검증이 없으면 변경 불필요 — 확인 필수).
- [ ] **Step 4: 통과 확인** — Run: `uv run pytest tests/test_modular_split_prompting.py tests/test_split_prompting.py tests/test_split_prompt_bundle_pairing.py -v` → PASS
- [ ] **Step 5: Commit** — `git commit -m 'feat(prompting): compile_dialogue plain-text branch'`

### Task 8: 파이프라인 — 텍스트 경로 + repair 제거 + `feed_text`

**Files:**
- Modify: `src/relationship_quest_chat/application/chapter_generation.py`
- Test: `tests/test_split_generation.py`

**Interfaces:**
- Consumes: Task 1 `validate_text`, Task 2 `TextAuthorRequest/TextStreamingAuthorClient`, Task 3 `StubTextAuthorClient`, Task 7 `compiled.response_schema is None` 분기 신호.
- Produces: `generate_dialogue` 동작 변경(텍스트 번들일 때). `_DialogueSentenceStream.feed_text(delta: str) -> None`.

- [ ] **Step 1: 실패하는 테스트 작성**

```python
def test_generate_dialogue_text_path_streams_sentences_and_skips_repair() -> None:
    client = StubTextAuthorClient(["안녕하세요. 오늘 날씨 좋네요."])
    pipeline = _text_bundle_pipeline(dialogue_client=client)  # 텍스트 번들 픽스처
    sentences: list[str] = []
    result = pipeline.generate_dialogue(
        persona=persona, prompt_input=prompt_input, on_sentence=sentences.append
    )
    assert result.dialogue == "안녕하세요. 오늘 날씨 좋네요."
    assert sentences == ["안녕하세요. ", "오늘 날씨 좋네요."]
    assert result.repaired is False and result.attempt_count == 1

def test_generate_dialogue_text_path_validation_failure_raises_without_second_call() -> None:
    client = StubTextAuthorClient(["야 반말이다."])  # POLITE 요구 픽스처와 충돌
    pipeline = _text_bundle_pipeline(dialogue_client=client)
    with pytest.raises(SplitOutputValidationError):
        pipeline.generate_dialogue(persona=persona, prompt_input=prompt_input)
    assert len(client.requests) == 1  # repair 재호출 없음

def test_generate_dialogue_json_path_still_repairs() -> None:
    # 기존 repair 테스트가 구버전 번들 픽스처로 계속 통과하는지 확인(이미 존재하면 유지만)
```

- [ ] **Step 2: 실패 확인** — Run: `uv run pytest tests/test_split_generation.py -k text_path -v` → FAIL
- [ ] **Step 3: 구현**
  - `_DialogueSentenceStream.feed_text`: `self._pending += delta; self._seen += delta` 후 기존 문장 매칭 루프 재사용(내부 while 블록을 `_drain_sentences()` 헬퍼로 추출해 `feed`/`feed_text` 공용화). `_raw`/`_partial_json_string_field`는 텍스트 경로에서 미사용.
  - `generate_dialogue`: `compiled.response_schema is None`이면 텍스트 경로 —

```python
request = TextAuthorRequest(
    messages=compiled.messages,
    model_config_version=compiled.model_config_version,
    operation_name="generate-character-dialogue",
    metadata=_request(compiled=compiled, messages=compiled.messages,
                      operation_name="generate-character-dialogue").metadata,
)  # 메타데이터 조립은 기존 _request 재사용; 반환값에서 metadata만 취한다
completion = self._dialogue_client.complete_text_stream(
    request, on_text_delta=stream.feed_text if stream is not None else None
)
dialogue = self._dialogue_validator.validate_text(
    completion.text, required_speech_level=speech_level,
    forbid_final_proposal=True,
    future_signal_required=(
        self._contract.dialogue_policy_id != "first-meeting-v1"
    ),
)
if stream is not None:
    stream.finish(dialogue)
return GeneratedDialogue(
    dialogue=dialogue, compiled_prompt=compiled, completions=(completion,),
    attempt_count=1, repaired=False,
    attempt_prompt_hashes=(compiled.prompt_hash,),
    attempt_validation_codes=((),), attempt_validation_details=((),),
    attempt_payloads=({"dialogue": dialogue},),
)
```

  - `_stream_prefix_is_safe`는 텍스트 경로에서 `validate_text` 기반으로 재정의(동일 인자). JSON 경로 로직은 손대지 않는다.
  - `GeneratedDialogue.completions` 타입을 `tuple[StructuredAuthorCompletion | TextAuthorCompletion, ...]`로 완화.
  - 검증 실패 예외는 잡지 않는다 — 워커 재시도가 처리(기존 `SplitOutputValidationError` 전파 경로 확인).
- [ ] **Step 4: 통과 확인** — Run: `uv run pytest tests/test_split_generation.py tests/test_split_chapter_runtime.py -v` → PASS
- [ ] **Step 5: Commit** — `git commit -m 'feat(pipeline): plain-text dialogue path without repair'`

### Task 9: 워커 왕복 통합 테스트 (양 경로)

**Files:**
- Test: `tests/test_split_generation.py` 또는 워커 왕복을 커버하는 기존 통합 테스트 파일(예: generation worker 테스트)에 추가

- [ ] **Step 1: 테스트 작성** — 텍스트 번들 픽스처로 워커 `_process` 왕복: `sentence` 이벤트가 durable 이벤트로 append되고 `output_ready.segments`가 검증 통과본과 일치. 구버전 번들 픽스처로 동일 왕복 회귀 없음.
- [ ] **Step 2: 확인** — Run: `uv run pytest tests/ -k 'generation' -v` → PASS
- [ ] **Step 3: 전체 스위트** — Run: `uv run pytest` → PASS. 실패 시 원인 수정 후 재실행.
- [ ] **Step 4: Commit** — `git commit -m 'test: worker round-trip on text and json dialogue paths'`

### Task 10: 콘텐츠 — 새 프레임 리비전 + 활성 번들 9개 + 캐스케이드

**Files:**
- Create: `data/prompt_frames/split-frame-r5-v8.json` (v7 복사 후 수정)
- Create: 새 번들 9개 (`data/split_prompt_bundles/`, 각 활성 번들의 next revision)
- Modify: bump CLI가 재발급하는 chapter_definitions / quests / pointer manifest

**Interfaces:** Consumes: Task 7의 허용 버전. 코드 태스크(1-9) 완료 후에만 진행.

- [ ] **Step 1: 프레임 작성** — v7을 복사해 `split-frame-r5-v8.json` 생성. writer 섹션에서:
  - 루프 규칙의 "schemaVersion과 dialogue만 반환한다..." 문구를 → "캐릭터 발화 텍스트만 출력한다. JSON·따옴표·설명·라벨·필드를 만들지 않는다. 평가, 사건, 점수, 감정 라벨, 행동, 장면, URL을 만들지 않는다."
  - `outputContract`의 `[STRUCTURED_OUTPUT_CONTRACT: {schema_version}]` 헤더는 `[TEXT_OUTPUT_CONTRACT: {schema_version}]`로, 본문 규칙 문장은 유지.
  - frame 파일 자체의 `revision`/식별 필드를 v8로.
- [ ] **Step 2: 번들 9개 생성** — 활성 번들 각각(first-meeting-generic-r5-v7, first-date-musical-r5-v6, some-date-yajang-r5-v6, wang-first-meeting-night-store-r9, wang-first-date-photo-booth-r8, wang-some-date-pojang-r6, moon-first-meeting-cafe-r1, moon-first-date-musical-r1, moon-some-date-yajang-r1)을 next revision으로 복사하고: `splitPromptBundleRevision`을 새 이름으로, `frameRevision: "split-frame-r5-v8"`, `dialogue.responseSchemaVersion: "character-dialogue-text-v1"`, `dialogue.promptVersion`을 next로. 스크립트로 일괄 처리:

```bash
uv run python - <<'EOF'
import json, pathlib
from relationship_quest_chat.content_cli.bump import next_revision
ACTIVE = ["first-meeting-generic-r5-v7", "first-date-musical-r5-v6", "some-date-yajang-r5-v6",
          "wang-first-meeting-night-store-r9", "wang-first-date-photo-booth-r8", "wang-some-date-pojang-r6",
          "moon-first-meeting-cafe-r1", "moon-first-date-musical-r1", "moon-some-date-yajang-r1"]
root = pathlib.Path("data/split_prompt_bundles")
for rev in ACTIVE:
    d = json.loads((root / f"{rev}.json").read_text())
    new = next_revision(rev)
    d["splitPromptBundleRevision"] = new
    d["frameRevision"] = "split-frame-r5-v8"
    d["dialogue"]["responseSchemaVersion"] = "character-dialogue-text-v1"
    d["dialogue"]["promptVersion"] = next_revision(d["dialogue"]["promptVersion"])
    (root / f"{new}.json").write_text(json.dumps(d, ensure_ascii=False, indent=2) + "\n")
    print(rev, "->", new)
EOF
```

  주의: 번들 파일의 실제 키 구조(중첩 위치)를 첫 파일에서 확인하고 스크립트를 맞춘다.
- [ ] **Step 3: 캐스케이드** — `uv run relationship-quest-content bump --data-dir data --bundle <old>=<new> ...` (9쌍) dry-run으로 계획 확인 후 apply. chapter_definitions/quests/pointers가 재발급되는지 diff로 확인.
- [ ] **Step 4: 트리 검증** — `uv run relationship-quest-content pack-validate --data-dir data --quest han-seoyun` (활성 quest 3종 각각) → PASS
- [ ] **Step 5: 통합 재확인** — 새 번들 리비전을 픽스처로 쓰는 스모크: `uv run pytest tests/ -k 'content or bundle or pairing' -v` → PASS
- [ ] **Step 6: Commit** — `git commit -m 'content: plain-text dialogue frame r5-v8 and bundle bumps'`

### Task 11: Golden evaluation 케이스

**Files:**
- Modify: `data/evaluation/` 또는 `evaluation-runs/` 내 Golden 시나리오 정의(리포 관례 확인 후 해당 위치)

- [ ] **Step 1:** "대사만, 여담·라벨·JSON 없음" 검사 케이스를 Golden 시나리오에 추가(텍스트 경로 번들 대상). 기존 케이스 형식을 따른다.
- [ ] **Step 2:** 평가 러너 스모크 후 Commit — `git commit -m 'eval: golden case for plain-text-only writer output'`

---

## 배포 게이트 (구현 완료 후, 운영 절차)

1. Langfuse에서 최근 dialogue repair 발동률 측정 — 5% 초과 시 프레임 지시문 보강 후 재측정.
2. 코드 배포(양 경로 지원) → 스테이징에서 구경로 회귀 확인 → 콘텐츠 publish(`relationship-quest-content publish && verify`).
3. publish 후 Langfuse `responseSchemaVersion` 메타데이터로 신경로 비율·검증 실패율 모니터링.
