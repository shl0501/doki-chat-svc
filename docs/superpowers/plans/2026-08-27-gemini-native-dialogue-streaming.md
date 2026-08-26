# Gemini Native Dialogue Streaming Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Route plain-text dialogue generation through Gemini native `generate_content_stream` so provider chunks reach the existing SSE draft path as they are generated.

**Architecture:** Add a Gemini-native text adapter behind the existing provider-neutral author ports and select it with `(provider, endpoint)`. Keep PostgreSQL NOTIFY, chat-svc SSE, Platform API proxy, durable final events, and existing structured-role adapters unchanged; activate the new path through versioned content pins.

**Tech Stack:** Python 3.12, `google-genai>=2.19,<3`, pytest, FastAPI, PostgreSQL `LISTEN/NOTIFY`, versioned JSON content, Docker Compose.

**Spec:** `docs/superpowers/specs/2026-08-27-gemini-native-streaming-design.md`

## Global Constraints

- Only plain-text dialogue generation moves to Gemini native `generateContent`; assessor, final writer, and user-final-message remain on their existing adapters.
- The model stays `gemini-3.6-flash` with `thinkingLevel=MINIMAL` and `maxOutputTokens=600`.
- External SSE event names, payloads, ordering, and reconnect behavior do not change.
- Provider chunks must be forwarded immediately; no application-level character, word, sentence, or timer batching may be added.
- Thought parts must never be forwarded as `draft_delta`.
- A failed attempt must emit the existing `draft_reset` behavior and must not fall back to another endpoint inside the same attempt.
- Existing versioned model configs and adapters remain available for pinned runs and rollback.
- Logs and operational events must not contain prompts, user text, generated text, API keys, or exception messages.
- Content rollout order is code first, native canary second, content pointer promotion last.

---

## File Structure

### New files

- `src/relationship_quest_chat/adapters/llm/gemini_native.py`: Converts provider-neutral text requests to Gemini native SDK requests and consumes native stream chunks.
- `tests/test_gemini_native_adapter.py`: Covers request mapping, chunk forwarding, thought filtering, usage, finish reasons, timing, and provider errors.
- `data/models/dialogue-gemini-3-6-flash-native-minimal-v1.json`: Immutable model configuration selecting the native Gemini endpoint.
- Nine new `data/split_prompt_bundles/*.json` revisions: Preserve prompts and output contracts while pinning the native dialogue model config.
- Cascade-generated chapter definition and quest revisions: Preserve all chapter data while linking the new bundle revisions.
- `src/relationship_quest_chat/operations/stream_canary.py`: Runs and validates the bounded 30-turn native streaming canary.
- `scripts/chat_stream_canary.py`: Explicit-opt-in CLI wrapper for the live canary.
- `tests/test_chat_stream_canary.py`: Covers SSE parsing, timing aggregation, final reconciliation, and fail-closed CLI behavior.

### Modified files

- `pyproject.toml`, `uv.lock`: Add the official Google Gen AI Python SDK.
- `src/relationship_quest_chat/domain/model_config.py`: Admit the versioned `generate-content` endpoint.
- `src/relationship_quest_chat/ports/author.py`: Make structured and text-streaming capabilities independently runtime-checkable and carry bounded provider telemetry.
- `src/relationship_quest_chat/adapters/llm/factory.py`: Register the native Gemini builder and return capability-based clients.
- `src/relationship_quest_chat/adapters/llm/role_clients.py`: Validate the dialogue capability required by the pinned bundle.
- `src/relationship_quest_chat/application/chapter_generation.py`: Require the appropriate capability at the plain-text or legacy JSON branch.
- `src/relationship_quest_chat/chat_generation_worker/dialogue.py`: Preserve provider stream telemetry with generated text.
- `src/relationship_quest_chat/chat_generation_worker/loop.py`: Include bounded endpoint/TTFT/chunk fields in provider operational events.
- `src/relationship_quest_chat/operations/events.py`: Allow only bounded provider telemetry fields.
- `tests/test_content_parsers.py`, `tests/test_author_adapter_factory.py`, `tests/test_role_client_factory.py`, `tests/test_split_generation.py`, `tests/test_operational_events.py`, `tests/test_chat_generation_worker.py`, `tests/test_content_resolvers.py`: Add focused regression coverage.
- `data/pointers/content-pointers-v1.json`: Promote new quest revisions after code and canary gates pass.
- `docs/runbooks/chat-svc-deploy-rollback.md`: Document native rollout, canary, and pointer rollback.

---

### Task 1: Native endpoint model configuration

**Files:**
- Modify: `pyproject.toml`
- Modify: `uv.lock`
- Modify: `src/relationship_quest_chat/domain/model_config.py`
- Create: `data/models/dialogue-gemini-3-6-flash-native-minimal-v1.json`
- Test: `tests/test_content_parsers.py`

**Interfaces:**
- Consumes: Existing `WriterModelConfig` and `parse_model_config(key, payload, digest)`.
- Produces: A valid config with `provider="google-gemini"` and `endpoint="generate-content"` that later factory tasks can select.

- [ ] **Step 1: Write the failing endpoint parser tests**

Add tests that prove the new endpoint is accepted only as a versioned, credential-free model config:

```python
def test_model_config_accepts_gemini_native_generate_content() -> None:
    payload = _valid_model_config()
    payload.update(
        {
            "configVersion": "dialogue-gemini-native-v1",
            "provider": "google-gemini",
            "endpoint": "generate-content",
            "baseUrl": None,
        }
    )

    parsed = parse_model_config("dialogue-gemini-native-v1", payload, "digest")

    assert parsed.endpoint == "generate-content"


def test_generate_content_endpoint_rejects_non_gemini_provider() -> None:
    payload = _valid_model_config()
    payload.update(
        {
            "configVersion": "dialogue-native-v1",
            "provider": "xai",
            "endpoint": "generate-content",
        }
    )

    with pytest.raises(ValueError, match="generate-content.*google-gemini"):
        parse_model_config("dialogue-native-v1", payload, "digest")
```

- [ ] **Step 2: Run the parser tests and verify the new endpoint fails**

Run:

```bash
uv run pytest tests/test_content_parsers.py -k 'generate_content' -v
```

Expected: FAIL because `generate-content` is not in the supported endpoint set.

- [ ] **Step 3: Add the SDK and endpoint validation**

Run:

```bash
uv add 'google-genai>=2.19,<3'
```

Change endpoint validation while preserving the existing factory as the general provider
registration boundary:

```python
if payload["endpoint"] not in {
    "responses",
    "openai-chat-completions",
    "generate-content",
}:
    raise ValueError("writer model config endpoint transport is unsupported")
if payload["endpoint"] == "generate-content" and payload["provider"] != "google-gemini":
    raise ValueError("generate-content endpoint requires provider google-gemini")
```

Create the immutable model config exactly as follows:

```json
{
  "configVersion": "dialogue-gemini-3-6-flash-native-minimal-v1",
  "provider": "google-gemini",
  "endpoint": "generate-content",
  "baseUrl": null,
  "apiKeyEnv": "GEMINI_API_KEY",
  "model": "gemini-3.6-flash",
  "reasoningEffort": "minimal",
  "temperature": null,
  "maxOutputTokens": 600,
  "timeoutSeconds": 60,
  "maxRetries": 0,
  "store": false
}
```

- [ ] **Step 4: Run focused and lockfile checks**

Run:

```bash
uv lock --check
uv run pytest tests/test_content_parsers.py -v
uv run ruff check src/relationship_quest_chat/domain/model_config.py tests/test_content_parsers.py
```

Expected: all commands exit 0.

- [ ] **Step 5: Commit the endpoint configuration**

```bash
git add pyproject.toml uv.lock src/relationship_quest_chat/domain/model_config.py tests/test_content_parsers.py data/models/dialogue-gemini-3-6-flash-native-minimal-v1.json
git commit -m "feat: add Gemini native model endpoint"
```

---

### Task 2: Gemini native text-streaming adapter

**Files:**
- Create: `src/relationship_quest_chat/adapters/llm/gemini_native.py`
- Create: `tests/test_gemini_native_adapter.py`
- Modify: `src/relationship_quest_chat/ports/author.py`

**Interfaces:**
- Consumes: `WriterModelConfig`, `TextAuthorRequest`, and `Callable[[str], None]`.
- Produces: `GeminiNativeTextAuthorClient.complete_text_stream(request, on_text_delta) -> TextAuthorCompletion`.
- Produces: `TextAuthorCompletion.endpoint: str | None` and `TextAuthorCompletion.chunk_count: int | None` with backwards-compatible defaults.
- Produces: Native `AuthorClientError` instances carrying bounded `provider` and `endpoint` attributes for failure-rate telemetry.

- [ ] **Step 1: Write fake native SDK fixtures and failing request-mapping tests**

Use an injected client so unit tests never call Google:

```python
class FakeModels:
    def __init__(self, chunks: list[object]) -> None:
        self.chunks = chunks
        self.calls: list[dict[str, object]] = []

    def generate_content_stream(self, **kwargs):
        self.calls.append(kwargs)
        return iter(self.chunks)


class FakeClient:
    def __init__(self, chunks: list[object]) -> None:
        self.models = FakeModels(chunks)


def test_native_adapter_maps_system_history_and_minimal_thinking() -> None:
    fake = FakeClient([_answer_chunk("안녕하세요.", finish_reason="STOP")])
    client = GeminiNativeTextAuthorClient(config=_config(), client=fake)
    request = TextAuthorRequest(
        messages=(
            ChatMessage(ChatRole.SYSTEM, "캐릭터로 답하세요."),
            ChatMessage(ChatRole.USER, "안녕"),
            ChatMessage(ChatRole.ASSISTANT, "반가워요."),
            ChatMessage(ChatRole.USER, "오늘 어때요?"),
        ),
        model_config_version=_config().config_version,
    )

    client.complete_text_stream(request)

    call = fake.models.calls[0]
    assert call["model"] == "gemini-3.6-flash"
    assert call["config"].max_output_tokens == 600
    assert call["config"].thinking_config.thinking_level.value == "MINIMAL"
    assert call["config"].system_instruction == "캐릭터로 답하세요."
    assert [content.role for content in call["contents"]] == ["user", "model", "user"]
```

- [ ] **Step 2: Write failing chunk, thought, timing, usage, and error tests**

Cover the native response contract explicitly:

```python
def test_native_adapter_forwards_only_answer_parts_in_provider_order() -> None:
    fake = FakeClient(
        [
            _chunk(_part("숨은 생각", thought=True)),
            _chunk(_part("반")),
            _chunk(_part("가워요."), usage=_usage(20, 5, 25), finish_reason="STOP"),
        ]
    )
    ticks = iter((0, 900_000_000, 1_050_000_000))
    deltas: list[str] = []
    client = GeminiNativeTextAuthorClient(
        config=_config(), client=fake, monotonic_ns=lambda: next(ticks)
    )

    completion = client.complete_text_stream(_request(), deltas.append)

    assert deltas == ["반", "가워요."]
    assert completion.text == "반가워요."
    assert completion.endpoint == "generate-content"
    assert completion.chunk_count == 2
    assert completion.time_to_first_token_ms == 900
    assert completion.provider_latency_ms == 1050
    assert completion.usage == {
        "input_tokens": 20,
        "output_tokens": 5,
        "total_tokens": 25,
    }


@pytest.mark.parametrize("finish_reason", ["MAX_TOKENS", "SAFETY", "BLOCKLIST"])
def test_native_adapter_rejects_non_stop_finish_reason(finish_reason: str) -> None:
    client = GeminiNativeTextAuthorClient(
        config=_config(), client=FakeClient([_answer_chunk("일부", finish_reason=finish_reason)])
    )

    with pytest.raises(GeminiNativePermanentAuthorError):
        client.complete_text_stream(_request())


def test_native_adapter_rejects_empty_answer() -> None:
    client = GeminiNativeTextAuthorClient(
        config=_config(), client=FakeClient([_chunk(_part("생각", thought=True), finish_reason="STOP")])
    )

    with pytest.raises(GeminiNativePermanentAuthorError, match="without text output"):
        client.complete_text_stream(_request())
```

Also test model-config mismatch before SDK invocation and mapping of Google `APIError` status 429/5xx to retryable `GeminiNativeAuthorError`, while non-429 4xx maps to `GeminiNativePermanentAuthorError`.

- [ ] **Step 3: Run the adapter tests and verify they fail**

Run:

```bash
uv run pytest tests/test_gemini_native_adapter.py -v
```

Expected: FAIL because the native adapter module and telemetry fields do not exist.

- [ ] **Step 4: Add backwards-compatible completion telemetry**

Extend `TextAuthorCompletion` without changing existing constructors:

```python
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
    endpoint: str | None = None
    chunk_count: int | None = None
```

Give `AuthorClientError` optional bounded source context without changing existing call sites:

```python
class AuthorClientError(RuntimeError):
    def __init__(
        self,
        message: str,
        *,
        provider: str | None = None,
        endpoint: str | None = None,
    ) -> None:
        super().__init__(message)
        self.provider = provider
        self.endpoint = endpoint
```

- [ ] **Step 5: Implement the native adapter**

Use the official SDK and inspect candidate parts rather than `chunk.text`, so thought parts can be excluded explicitly:

```python
from google import genai
from google.genai import errors, types


class GeminiNativeTextAuthorClient:
    def __init__(self, *, config, api_key=None, client=None, monotonic_ns=time.monotonic_ns):
        if config.provider != "google-gemini" or config.endpoint != "generate-content":
            raise ValueError("GeminiNativeTextAuthorClient requires a native Gemini config")
        if client is None and not api_key:
            raise ValueError("Gemini native API key is required")
        self._config = config
        self._client = client or genai.Client(
            api_key=api_key,
            http_options=types.HttpOptions(
                api_version="v1beta",
                timeout=int(config.timeout_seconds * 1000),
                retry_options=types.HttpRetryOptions(attempts=config.max_retries + 1),
            ),
        )
        self._monotonic_ns = monotonic_ns

    def complete_text_stream(self, request, on_text_delta=None):
        self._require_matching_config_version(request)
        system_instruction, contents = _native_messages(request.messages)
        native_config = types.GenerateContentConfig(
            system_instruction=system_instruction,
            max_output_tokens=self._config.max_output_tokens,
            thinking_config=types.ThinkingConfig(
                thinking_level={
                    "minimal": types.ThinkingLevel.MINIMAL,
                    "low": types.ThinkingLevel.LOW,
                    "medium": types.ThinkingLevel.MEDIUM,
                    "high": types.ThinkingLevel.HIGH,
                }[self._config.reasoning_effort]
            ),
        )
        started_ns = self._monotonic_ns()
        parts: list[str] = []
        first_token_ms = None
        chunk_count = 0
        usage = None
        finish_reason = None
        try:
            stream = self._client.models.generate_content_stream(
                model=self._config.model,
                contents=contents,
                config=native_config,
            )
            for chunk in stream:
                usage = getattr(chunk, "usage_metadata", None) or usage
                for candidate in getattr(chunk, "candidates", None) or ():
                    finish_reason = getattr(candidate, "finish_reason", None) or finish_reason
                    content = getattr(candidate, "content", None)
                    for part in getattr(content, "parts", None) or ():
                        text = getattr(part, "text", None)
                        if getattr(part, "thought", False) or not isinstance(text, str) or not text:
                            continue
                        if first_token_ms is None:
                            first_token_ms = _elapsed_ms(started_ns, self._monotonic_ns())
                        parts.append(text)
                        chunk_count += 1
                        if on_text_delta is not None:
                            on_text_delta(text)
        except errors.APIError as error:
            raise _mapped_native_error(error) from error
        latency_ms = _elapsed_ms(started_ns, self._monotonic_ns())
        text = "".join(parts)
        _require_normal_finish(finish_reason, text)
        return TextAuthorCompletion(
            text=text,
            provider="google-gemini",
            model=self._config.model,
            usage=_native_usage(usage),
            streamed=True,
            time_to_first_token_ms=first_token_ms,
            provider_latency_ms=latency_ms,
            endpoint="generate-content",
            chunk_count=chunk_count,
        )
```

`_native_messages` must join system messages with `"\n\n"`, map assistant to Gemini `model`, map user to `user`, and preserve message order. `_require_normal_finish` must accept only `None` or `STOP` and must reject empty final text. `_mapped_native_error` must instantiate the retryable or permanent subclass with `provider="google-gemini"` and `endpoint="generate-content"`; it must not copy the provider response body or exception message into operational fields.

- [ ] **Step 6: Run focused adapter verification**

Run:

```bash
uv run pytest tests/test_gemini_native_adapter.py tests/test_gemini_openai_compatible_adapter.py -v
uv run ruff check src/relationship_quest_chat/adapters/llm/gemini_native.py src/relationship_quest_chat/ports/author.py tests/test_gemini_native_adapter.py
```

Expected: all tests and lint checks pass.

- [ ] **Step 7: Commit the adapter**

```bash
git add src/relationship_quest_chat/adapters/llm/gemini_native.py src/relationship_quest_chat/ports/author.py tests/test_gemini_native_adapter.py
git commit -m "feat: stream dialogue through Gemini native API"
```

---

### Task 3: Capability-aware role assembly and factory selection

**Files:**
- Modify: `src/relationship_quest_chat/ports/author.py`
- Modify: `src/relationship_quest_chat/adapters/llm/factory.py`
- Modify: `src/relationship_quest_chat/adapters/llm/role_clients.py`
- Modify: `src/relationship_quest_chat/application/chapter_generation.py`
- Test: `tests/test_author_adapter_factory.py`
- Test: `tests/test_role_client_factory.py`
- Test: `tests/test_split_generation.py`

**Interfaces:**
- Consumes: `GeminiNativeTextAuthorClient` from Task 2.
- Produces: Runtime-checkable `TextStreamingAuthorClient` and `StructuredAuthorClient` capabilities.
- Produces: `build_author_client(...) -> AuthorClient`, where `AuthorClient` is the union of supported capabilities.

- [ ] **Step 1: Write failing factory and capability tests**

Add these behaviors:

```python
def test_native_model_config_selects_native_text_adapter() -> None:
    config = LocalModelConfigRegistry(PROJECT_ROOT / "data" / "models").resolve(
        "dialogue-gemini-3-6-flash-native-minimal-v1"
    )

    client = build_author_client(config=config, api_key="test-key")

    assert isinstance(client, GeminiNativeTextAuthorClient)
    assert isinstance(client, TextStreamingAuthorClient)
    assert not isinstance(client, StructuredAuthorClient)


def test_plain_text_bundle_rejects_dialogue_client_without_text_stream(monkeypatch) -> None:
    bundle = _bundle(dialogue_schema="character-dialogue-text-v1")
    monkeypatch.setattr(role_clients_mod, "build_author_client", lambda **_: _StructuredOnly())

    with pytest.raises(ValueError, match="dialogue.*TextStreamingAuthorClient"):
        EnvRoleClientFactory(_file_source()).clients_for(bundle)


def test_json_bundle_rejects_dialogue_client_without_structured_completion(monkeypatch) -> None:
    bundle = _bundle(dialogue_schema="character-dialogue-v1")
    monkeypatch.setattr(role_clients_mod, "build_author_client", lambda **_: _TextOnly())

    with pytest.raises(ValueError, match="dialogue.*StructuredAuthorClient"):
        EnvRoleClientFactory(_file_source()).clients_for(bundle)
```

Add a direct `ChapterModelPipeline` regression test proving the plain-text branch raises a bounded configuration error before provider invocation when given a structured-only dialogue client.

- [ ] **Step 2: Run the focused tests and verify failure**

Run:

```bash
uv run pytest tests/test_author_adapter_factory.py tests/test_role_client_factory.py tests/test_split_generation.py -k 'native or capability or plain_text_bundle or json_bundle' -v
```

Expected: FAIL because the native registry entry and runtime-checkable capability guards do not exist.

- [ ] **Step 3: Make author capabilities runtime-checkable and independent**

Define the public union and remove the requirement that every dialogue client implement both methods:

```python
@runtime_checkable
class StructuredAuthorClient(Protocol):
    def complete_structured(self, request: StructuredAuthorRequest) -> StructuredAuthorCompletion: ...


@runtime_checkable
class TextStreamingAuthorClient(Protocol):
    def complete_text_stream(
        self,
        request: TextAuthorRequest,
        on_text_delta: Callable[[str], None] | None = None,
    ) -> TextAuthorCompletion: ...


type AuthorClient = StructuredAuthorClient | TextStreamingAuthorClient


@dataclass(frozen=True, slots=True)
class RoleClients:
    dialogue: AuthorClient
    assessor: StructuredAuthorClient
    final: StructuredAuthorClient
```

- [ ] **Step 4: Register the native builder**

Add a builder that rejects Langfuse OpenAI instrumentation rather than silently routing through a compatibility client:

```python
def _gemini_native(
    config: WriterModelConfig,
    api_key: str,
    langfuse_tracing: bool,
    langfuse_prompt: Any | None,
) -> AuthorClient:
    if langfuse_tracing or langfuse_prompt is not None:
        raise ValueError("Gemini native adapter does not use Langfuse OpenAI instrumentation")
    return GeminiNativeTextAuthorClient(config=config, api_key=api_key)


_AUTHOR_ADAPTERS[("google-gemini", "generate-content")] = _gemini_native
```

Change `AuthorClientBuilder` and `build_author_client` return types to `AuthorClient`.

- [ ] **Step 5: Validate bundle-required capabilities during role assembly**

After building all three clients, enforce the pinned output contract:

```python
dialogue = _role_client(self._source, revisions[0])
if bundle is not None and bundle.dialogue.response_schema_version == CHARACTER_DIALOGUE_TEXT_SCHEMA_VERSION:
    if not isinstance(dialogue, TextStreamingAuthorClient):
        raise ValueError("plain-text dialogue requires TextStreamingAuthorClient")
elif not isinstance(dialogue, StructuredAuthorClient):
    raise ValueError("structured dialogue requires StructuredAuthorClient")

if not isinstance(assessor, StructuredAuthorClient):
    raise ValueError("assessment requires StructuredAuthorClient")
if not isinstance(final, StructuredAuthorClient):
    raise ValueError("final dialogue requires StructuredAuthorClient")
```

Repeat the capability check at the branch in `ChapterModelPipeline.generate_dialogue` so direct construction cannot bypass the assembly invariant.

- [ ] **Step 6: Run factory, role, and pipeline regression tests**

Run:

```bash
uv run pytest tests/test_author_adapter_factory.py tests/test_role_client_factory.py tests/test_split_generation.py -v
uv run ruff check src/relationship_quest_chat/ports/author.py src/relationship_quest_chat/adapters/llm/factory.py src/relationship_quest_chat/adapters/llm/role_clients.py src/relationship_quest_chat/application/chapter_generation.py
```

Expected: all commands exit 0.

- [ ] **Step 7: Commit capability-based assembly**

```bash
git add src/relationship_quest_chat/ports/author.py src/relationship_quest_chat/adapters/llm/factory.py src/relationship_quest_chat/adapters/llm/role_clients.py src/relationship_quest_chat/application/chapter_generation.py tests/test_author_adapter_factory.py tests/test_role_client_factory.py tests/test_split_generation.py
git commit -m "refactor: select author adapters by capability"
```

---

### Task 4: Endpoint-specific provider telemetry

**Files:**
- Modify: `src/relationship_quest_chat/ports/author.py`
- Modify: `src/relationship_quest_chat/chat_generation_worker/dialogue.py`
- Modify: `src/relationship_quest_chat/chat_generation_worker/loop.py`
- Modify: `src/relationship_quest_chat/operations/events.py`
- Test: `tests/test_operational_events.py`
- Test: `tests/test_chat_generation_worker.py`

**Interfaces:**
- Consumes: `TextAuthorCompletion.endpoint`, `chunk_count`, `time_to_first_token_ms`, and `provider_latency_ms` from Task 2.
- Produces: `ProviderTextTelemetry(provider, endpoint, ttft_ms, latency_ms, chunk_count)` carried from pipeline output to the generation worker.
- Produces: Redacted `provider.completed` fields `provider`, `endpoint`, `ttftMs`, and `chunkCount`.
- Produces: Redacted `provider.failed` fields `provider` and `endpoint` when the native adapter supplied bounded error context.

- [ ] **Step 1: Write failing bounded-event tests**

Add the new bounded fields and privacy assertions:

```python
def test_provider_completed_accepts_bounded_native_stream_telemetry(caplog) -> None:
    logger = logging.getLogger("tests.provider-telemetry")
    with caplog.at_level(logging.INFO, logger=logger.name):
        emit_operational_event(
            logger,
            "provider.completed",
            role="generation",
            provider="google-gemini",
            endpoint="generate-content",
            latencyMs=1164,
            ttftMs=975,
            chunkCount=3,
        )

    payload = json.loads(caplog.records[-1].message)
    assert payload["provider"] == "google-gemini"
    assert payload["endpoint"] == "generate-content"
    assert payload["ttftMs"] == 975
    assert payload["chunkCount"] == 3
    assert "text" not in payload
```

Add parameterized rejection tests for provider/endpoint values with whitespace or more than 128 characters, negative TTFT, and chunk counts above 1,000,000.

Add a worker failure test using
`GeminiNativeAuthorError("private", provider="google-gemini", endpoint="generate-content")`.
Assert that the emitted `provider.failed` includes those two bounded tokens and does not contain
`"private"`.

- [ ] **Step 2: Write the failing worker propagation test**

Return a `GeneratedTurnText` carrying known native telemetry and assert the worker event contains only bounded fields:

```python
provider_completed = [
    payload for payload in operational if payload["event"] == "provider.completed"
]
assert provider_completed == [
    {
        "schemaVersion": "rqc-ops-event-v1",
        "event": "provider.completed",
        "role": "generation",
        "provider": "google-gemini",
        "endpoint": "generate-content",
        "latencyMs": 1050,
        "ttftMs": 900,
        "chunkCount": 2,
    }
]
```

- [ ] **Step 3: Run focused tests and verify failure**

Run:

```bash
uv run pytest tests/test_operational_events.py tests/test_chat_generation_worker.py -k 'provider_completed or native_stream_telemetry' -v
```

Expected: FAIL because the event allowlist and generated-text telemetry do not exist.

- [ ] **Step 4: Add the bounded telemetry value object and propagation**

Define:

```python
@dataclass(frozen=True, slots=True)
class ProviderTextTelemetry:
    provider: str
    endpoint: str
    ttft_ms: int
    latency_ms: int
    chunk_count: int
```

Add `provider_telemetry: ProviderTextTelemetry | None = None` to `GeneratedTurnText` and the worker's `_GeneratedAttempt`. In `PipelineTextGenerator.generate`, build it only when all native completion fields are present. Preserve the value in `_unpack_generated`.

In `_generate_text`, unpack `produced` before emitting `provider.completed`; the current code emits
the event before creating `_GeneratedAttempt`, so the order must become:

```python
attempt = replace(self._unpack_generated(produced), draft_emitter=emitter)
fields = _provider_completed_fields(attempt, provider_started=provider_started)
emit_operational_event(LOGGER, "provider.completed", **fields)
if pending_accepts:
    await asyncio.gather(*pending_accepts)
```

Remove the later duplicate `_unpack_generated(produced)` assignment.

Change the successful provider event to prefer provider-reported timing while retaining current wall latency as a fallback:

```python
fields: dict[str, object] = {
    "role": "generation",
    "latencyMs": max(0, round((time.monotonic() - provider_started) * 1000)),
}
if attempt.provider_telemetry is not None:
    telemetry = attempt.provider_telemetry
    fields.update(
        {
            "provider": telemetry.provider,
            "endpoint": telemetry.endpoint,
            "latencyMs": telemetry.latency_ms,
            "ttftMs": telemetry.ttft_ms,
            "chunkCount": telemetry.chunk_count,
        }
    )
emit_operational_event(LOGGER, "provider.completed", **fields)
```

Do not include provider response IDs, text, prompt metadata, or exception strings.

For the failure path, start from the existing bounded event fields and add source context only when
the exception carries valid tokens:

```python
fields = {
    "role": "generation",
    "failureKind": provider_failure_kind(exc),
    "latencyMs": max(0, round((time.monotonic() - provider_started) * 1000)),
}
if is_operational_token(getattr(exc, "provider", None)):
    fields["provider"] = exc.provider
if is_operational_token(getattr(exc, "endpoint", None)):
    fields["endpoint"] = exc.endpoint
emit_operational_event(LOGGER, "provider.failed", **fields)
```

- [ ] **Step 5: Extend the operational allowlist safely**

Add `provider` and `endpoint` to bounded token fields, and add integer bounds:

```python
_INTEGER_LIMITS.update({"ttftMs": 86_400_000, "chunkCount": 1_000_000})
_TOKEN_FIELDS = _TOKEN_FIELDS | frozenset({"provider", "endpoint"})
```

- [ ] **Step 6: Run telemetry and worker regression tests**

Run:

```bash
uv run pytest tests/test_operational_events.py tests/test_chat_generation_worker.py -v
uv run ruff check src/relationship_quest_chat/operations/events.py src/relationship_quest_chat/chat_generation_worker/dialogue.py src/relationship_quest_chat/chat_generation_worker/loop.py tests/test_operational_events.py tests/test_chat_generation_worker.py
```

Expected: all commands exit 0.

- [ ] **Step 7: Commit native stream observability**

```bash
git add src/relationship_quest_chat/ports/author.py src/relationship_quest_chat/chat_generation_worker/dialogue.py src/relationship_quest_chat/chat_generation_worker/loop.py src/relationship_quest_chat/operations/events.py tests/test_operational_events.py tests/test_chat_generation_worker.py
git commit -m "feat: observe native dialogue stream latency"
```

---

### Task 5: Versioned content activation and rollback chain

**Files:**
- Create: `data/split_prompt_bundles/first-meeting-generic-r5-v9.json`
- Create: `data/split_prompt_bundles/first-date-musical-r5-v8.json`
- Create: `data/split_prompt_bundles/some-date-yajang-r5-v8.json`
- Create: `data/split_prompt_bundles/wang-first-meeting-night-store-r11.json`
- Create: `data/split_prompt_bundles/wang-first-date-photo-booth-r10.json`
- Create: `data/split_prompt_bundles/wang-some-date-pojang-r8.json`
- Create: `data/split_prompt_bundles/moon-first-meeting-cafe-r3.json`
- Create: `data/split_prompt_bundles/moon-first-date-musical-r3.json`
- Create: `data/split_prompt_bundles/moon-some-date-yajang-r3.json`
- Create: Cascade-generated `data/chapter_definitions/*.json` and `data/quests/*.json` revisions.
- Modify: `data/pointers/content-pointers-v1.json`
- Modify: `tests/test_content_resolvers.py`
- Test: `tests/test_content_registry_contract.py`
- Test: `tests/test_content_bump.py`

**Interfaces:**
- Consumes: Native model config and adapter registry from Tasks 1-3.
- Produces: Every active plain-text dialogue bundle pins `dialogue-gemini-3-6-flash-native-minimal-v1`; structured role pins remain byte-identical.

- [ ] **Step 1: Change the active-content regression test first**

Update the nine-case test expectation and assert the endpoint:

```python
revision = content.prompt_bundle.dialogue.model_config_revision
assert revision == "dialogue-gemini-3-6-flash-native-minimal-v1"
config = resolvers.resolve_model_config(real_source, revision)
assert config.provider == "google-gemini"
assert config.endpoint == "generate-content"
assert config.model == "gemini-3.6-flash"
assert config.reasoning_effort == "minimal"
assert config.max_output_tokens == 600
```

- [ ] **Step 2: Run the active-content test and verify failure**

Run:

```bash
uv run pytest tests/test_content_resolvers.py -k 'every_active_plain_text_dialogue' -v
```

Expected: all nine cases fail because active bundles still pin the compatibility config.

- [ ] **Step 3: Author the nine immutable bundle revisions**

Copy each source bundle to the exact target revision below. Change only
`splitPromptBundleRevision` and `dialogue.modelConfigRevision`; keep dialogue prompt version,
text response schema, contract, frame, assessment, final dialogue, and compiler options byte-equivalent.

| Source | Target |
|---|---|
| `first-meeting-generic-r5-v8` | `first-meeting-generic-r5-v9` |
| `first-date-musical-r5-v7` | `first-date-musical-r5-v8` |
| `some-date-yajang-r5-v7` | `some-date-yajang-r5-v8` |
| `wang-first-meeting-night-store-r10` | `wang-first-meeting-night-store-r11` |
| `wang-first-date-photo-booth-r9` | `wang-first-date-photo-booth-r10` |
| `wang-some-date-pojang-r7` | `wang-some-date-pojang-r8` |
| `moon-first-meeting-cafe-r2` | `moon-first-meeting-cafe-r3` |
| `moon-first-date-musical-r2` | `moon-first-date-musical-r3` |
| `moon-some-date-yajang-r2` | `moon-some-date-yajang-r3` |

Every target must contain:

```json
"dialogue": {
  "responseSchemaVersion": "character-dialogue-text-v1",
  "modelConfigRevision": "dialogue-gemini-3-6-flash-native-minimal-v1"
}
```

The snippet shows the two invariant fields, not a replacement for the bundle's other required dialogue fields.

- [ ] **Step 4: Dry-run the nine-way content cascade**

Run:

```bash
uv run relationship-quest-content bump --data-dir data --keep-prompt-versions \
  --bundle FIRST_MEETING_CAFE=first-meeting-generic-r5-v9 \
  --bundle FIRST_DATE_MUSICAL=first-date-musical-r5-v8 \
  --bundle SOME_DATE_YAJANG=some-date-yajang-r5-v8 \
  --bundle WANG_FIRST_MEETING_NIGHT_STORE=wang-first-meeting-night-store-r11 \
  --bundle WANG_FIRST_DATE_PHOTO_BOOTH=wang-first-date-photo-booth-r10 \
  --bundle WANG_SOME_DATE_POJANG=wang-some-date-pojang-r8 \
  --bundle MOON_FIRST_MEETING_CAFE=moon-first-meeting-cafe-r3 \
  --bundle MOON_FIRST_DATE_MUSICAL=moon-first-date-musical-r3 \
  --bundle MOON_SOME_DATE_YAJANG=moon-some-date-yajang-r3
```

Expected: the dry-run lists nine chapter revisions, three quest revisions, and three quest pointer updates without changing files.

- [ ] **Step 5: Apply the content cascade**

Run the same command with `--write`. Expected generated revisions are:

```text
first-meeting-cafe-han-musical-v8
first-date-musical-v8
some-date-yajang-v8
wang-first-meeting-night-store-v12
wang-first-date-photo-booth-v11
wang-some-date-pojang-v9
moon-first-meeting-cafe-v3
moon-first-date-musical-v3
moon-some-date-yajang-v3
han-seoyun-quest-v10
wang-dagyeong-quest-v11
moon-haewon-quest-v3
```

The pointer manifest must end at those three new quest revisions.

- [ ] **Step 6: Verify content invariants and regression tests**

Run:

```bash
uv run pytest tests/test_content_resolvers.py tests/test_content_registry_contract.py tests/test_content_bump.py -v
uv run relationship-quest-content pack-validate --data-dir data --quest han-seoyun-quest-v10
uv run relationship-quest-content pack-validate --data-dir data --quest wang-dagyeong-quest-v11
uv run relationship-quest-content pack-validate --data-dir data --quest moon-haewon-quest-v3
```

Expected: all tests and all three pack validations pass.

- [ ] **Step 7: Commit the versioned activation chain**

```bash
git add data/models data/split_prompt_bundles data/chapter_definitions data/quests data/pointers/content-pointers-v1.json tests/test_content_resolvers.py
git commit -m "content: activate Gemini native dialogue streaming"
```

---

### Task 6: Thirty-run canary, deployment documentation, and live E2E

**Files:**
- Create: `src/relationship_quest_chat/operations/stream_canary.py`
- Create: `scripts/chat_stream_canary.py`
- Create: `tests/test_chat_stream_canary.py`
- Modify: `docs/runbooks/chat-svc-deploy-rollback.md`

**Interfaces:**
- Consumes: `POST /v1/me/characters/{character}/chapters/{chapter}/session` and `POST /v1/runs/{runId}/messages:stream`.
- Produces: `StreamCanaryResult` with sample count, p50/p95 first-draft latency, failures, reconciliation mismatches, and burst samples.
- Produces: Exit 0 only when all 30 samples complete and the approved gates pass.

- [ ] **Step 1: Write failing SSE parser and metric tests**

Define deterministic records and nearest-rank percentile behavior:

```python
@dataclass(frozen=True, slots=True)
class StreamSample:
    first_draft_ms: int
    delta_times_ms: tuple[int, ...]
    draft_text: str
    final_text: str
    terminal_event: str


def test_stream_sample_requires_sequential_draft_and_matching_final() -> None:
    frames = [
        _frame("accepted", {"generationJobId": "g1"}, event_id="1"),
        _frame("draft_delta", {"draftId": "d1", "seq": 0, "text": "반"}),
        _frame("draft_delta", {"draftId": "d1", "seq": 1, "text": "가워요."}),
        _frame("output_ready", {"segments": [{"text": "반가워요."}]}, event_id="2"),
    ]

    sample = consume_stream(frames, elapsed_ms=iter((100, 900, 1030, 1200)).__next__)

    assert sample.first_draft_ms == 900
    assert sample.delta_times_ms == (900, 1030)
    assert sample.draft_text == sample.final_text == "반가워요."


def test_canary_gate_uses_all_thirty_samples_for_p95() -> None:
    samples = tuple(_sample(ms) for ms in [900] * 28 + [1500, 1999])
    result = evaluate_stream_samples(samples)
    assert result.sample_count == 30
    assert result.p95_first_draft_ms == 1500
    assert result.passed is True
```

Add failing cases for missing seq, `draft_reset`, `failed`, final mismatch, fewer than 30 samples, p95 above 2,000ms, and two-or-more deltas whose timestamps are all identical.

- [ ] **Step 2: Write failing CLI safety tests**

Require both the canary environment and explicit live-provider opt-in:

```python
def test_cli_refuses_without_canary_environment(capsys) -> None:
    exit_code = main(["--confirm-live-provider"], environ={})
    assert exit_code == 2
    assert json.loads(capsys.readouterr().err)["errorCode"] == "CANARY_ENVIRONMENT_REQUIRED"


def test_cli_refuses_without_explicit_provider_confirmation(monkeypatch, capsys) -> None:
    exit_code = main([], environ={"RQC_DEPLOY_ENV": "canary"})
    assert exit_code == 2
    assert json.loads(capsys.readouterr().err)["errorCode"] == "LIVE_PROVIDER_OPT_IN_REQUIRED"
```

- [ ] **Step 3: Run canary tests and verify failure**

Run:

```bash
uv run pytest tests/test_chat_stream_canary.py -v
```

Expected: FAIL because the canary module and CLI do not exist.

- [ ] **Step 4: Implement the bounded 30-run canary**

Cycle ten times through these fixed scenarios:

```python
SCENARIOS = (
    ("han-seoyun", "FIRST_MEETING_CAFE", "오늘 만나서 반가워요. 요즘 가장 관심 있는 일이 뭐예요?"),
    ("wang-dagyeong", "WANG_FIRST_MEETING_NIGHT_STORE", "여기 자주 와요? 오늘 하루는 어땠어요?"),
    ("moon-haewon", "MOON_FIRST_MEETING_CAFE", "처음 뵙네요. 요즘 즐겁게 하는 일이 있어요?"),
)
SAMPLE_COUNT = 30
MAX_P95_FIRST_DRAFT_MS = 2_000
```

For each sample, mint unique `X-User-Id`, idempotency key, and `clientMessageId`; open a new session; start the POST SSE timer immediately before the request; parse frames incrementally; require `draftId + seq` continuity; stop only at `output_ready` or `failed`; and compare concatenated draft with `" ".join(segment["text"] for segment in segments)` after normalizing only the exact joining rule used by the client contract.

Do not print generated text. The JSON result may contain only:

```python
{
    "schemaVersion": "rqc-stream-canary-result-v1",
    "status": "passed" | "failed",
    "sampleCount": 30,
    "p50FirstDraftMs": int,
    "p95FirstDraftMs": int,
    "terminalFailures": int,
    "reconciliationMismatches": int,
    "burstSamples": int,
}
```

Exit nonzero if any sample fails, any final mismatch occurs, p95 exceeds 2,000ms, or a multi-delta response has all deltas at one millisecond timestamp.

- [ ] **Step 5: Document rollout and rollback commands**

Add a Gemini native subsection to the existing draft-streaming runbook with this order. The
canary content publish targets an isolated canary database; it is not the production pointer
promotion:

```bash
# 1. Deploy code to canary and production while production content pointers remain active.
uv run pytest -q

# 2. Publish the native pointer manifest only to the isolated canary content database.
RQC_CONTENT_DATABASE_URL="$RQC_CANARY_CONTENT_DATABASE_URL" \
uv run relationship-quest-content publish --data-dir data

# 3. Run 30 paid provider turns against that isolated canary environment.
RQC_DEPLOY_ENV=canary \
RQC_CANARY_BASE_URL=https://canary-chat.internal \
RQC_INTERNAL_AUTH_TOKEN="$RQC_INTERNAL_AUTH_TOKEN" \
uv run python scripts/chat_stream_canary.py --confirm-live-provider

# 4. After the gate passes, promote the same reviewed manifest in production.
uv run relationship-quest-content publish --data-dir data
uv run relationship-quest-content verify --data-dir data
```

Document rollback as republishing the prior quest pointers (`han-seoyun-quest-v9`, `wang-dagyeong-quest-v10`, `moon-haewon-quest-v2`) for new sessions while retaining native adapter code for already-pinned native runs.

- [ ] **Step 6: Run automated verification**

Run:

```bash
uv run pytest tests/test_chat_stream_canary.py tests/test_chat_canaries.py -v
uv run ruff check src/relationship_quest_chat/operations/stream_canary.py scripts/chat_stream_canary.py tests/test_chat_stream_canary.py
uv run pytest -q
uv run ruff check .
```

Expected: the full test suite and repository lint both exit 0.

- [ ] **Step 7: Commit canary and runbook**

```bash
git add src/relationship_quest_chat/operations/stream_canary.py scripts/chat_stream_canary.py tests/test_chat_stream_canary.py docs/runbooks/chat-svc-deploy-rollback.md
git commit -m "test: gate Gemini native dialogue streaming"
```

- [ ] **Step 8: Rebuild fresh local services and run the visual E2E**

Use the existing destructive local-only reset procedure, rebuild chat-svc and Platform API, publish the new content into the fresh PostgreSQL database, and open a new run after the native pointer is active. In the browser live page, verify:

```text
accepted
draft_delta seq=0
draft_delta seq=1..N when the provider supplies more chunks
sentence/audio/video
output_ready
```

Record HTTP first byte, first `draft_delta`, delta count, and total completion time. Confirm the first draft is below 2,000ms for the visual sample, the displayed text grows before `output_ready`, and final replacement exactly matches the durable segments.

- [ ] **Step 9: Run the paid 30-sample gate only with explicit approval**

Run the command from Step 5 in a canary environment with a real Gemini key. Expected output has `status="passed"`, `sampleCount=30`, `p95FirstDraftMs<=2000`, and zero terminal failures, reconciliation mismatches, and burst samples.

If paid canary execution has not been explicitly authorized for the environment, stop after the deterministic tests and report that production promotion remains gated; do not infer authorization from local unit or E2E approval.

---

## Final Verification Checklist

- [ ] `uv lock --check` exits 0.
- [ ] `uv run pytest -q` exits 0 with no skipped native unit contract tests.
- [ ] `uv run ruff check .` exits 0.
- [ ] All nine active dialogue bundles resolve to `dialogue-gemini-3-6-flash-native-minimal-v1`.
- [ ] Assessor and final writer configs still resolve to their pre-change revisions.
- [ ] Existing compatibility adapter tests pass, proving pinned-run and rollback support remains.
- [ ] Local browser E2E displays more than one visible update when the provider supplies multiple chunks and reconciles to `output_ready`.
- [ ] The paid 30-sample gate passes before production pointer promotion.
- [ ] `git status --short` contains no implementation-created uncommitted files; pre-existing user changes remain untouched.
