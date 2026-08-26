# Gemini native dialogue streaming final fix wave

Date: 2026-08-27
Worktree: `/Users/johnhuh619/projects/relationship-quest-chat/.worktrees/gemini-native-dialogue-streaming`
Branch: `codex/gemini-native-dialogue-streaming`

## Scope and source review

The final-review fix was implemented only in the requested worktree. Before
editing, I read these sources completely:

- `docs/superpowers/plans/2026-08-27-gemini-native-dialogue-streaming.md`
- `docs/superpowers/specs/2026-08-27-gemini-native-streaming-design.md`
- `.superpowers/sdd/2026-08-27-gemini-native-dialogue-streaming/review-bc4be60..e322b73.diff`

No provider calls, paid canary, database reset/publish, content mutation,
subagent, or reviewer dispatch was performed.

## Findings and fixes

### Canary arrival timing

`_response_chunks` now prefers a callable `HTTPResponse.read1(4096)`, which
performs at most one underlying read and exposes successive response arrivals to
the SSE parser. A response with no `read1` retains the bounded
`read(4096)` compatibility fallback. The existing cumulative byte limit,
transport-error redaction (`SSE_READ_FAILED`), bytes-only validation, CRLF and
UTF-8 parsing, and 30-sample accounting remain intact.

`_CoalescingRead1Response` is a deterministic response double: its `read()`
coalesces all frames while `read1()` releases them one at a time. The focused
test asserts that `read()` is never selected, that each frame is released by
`read1()`, and that the two draft timestamps are `900` and `1030` ms rather
than one coalesced timestamp.

### Native SDK and HTTP transport boundary

The installed `google-genai` 2.20.0 synchronous path uses `httpx` for API-key
requests, maps HTTP status responses to `google.genai.errors.APIError`, and can
use the auth-backed requests transport, which surfaces
`google.auth.exceptions.TransportError`. The adapter now maps the documented
SDK/API, SDK response-parsing, `httpx`, requests, Google auth transport, and
standard timeout/OS transport failures at both stream creation and iterator
advancement.

The boundary is isolated in `_native_stream`: only
`generate_content_stream`, `iter(stream)`, and `next(iterator)` are inside the
transport exception handlers. Chunk inspection and `on_text_delta` invocation
are outside those handlers, so application/callback exceptions pass through
unchanged.

Mapped errors use fixed provider-neutral messages and bounded context:
`provider="google-gemini"`, `endpoint="generate-content"`, and a validated
HTTP `status_code` when available. HTTP 429 and 5xx map to
`GeminiNativeAuthorError`; non-429 4xx maps to
`GeminiNativePermanentAuthorError`; transport failures without an HTTP status
map to retryable `GeminiNativeAuthorError`. Provider response bodies and
transport exception messages are not copied into the mapped error string.

The native `GenerateContentConfig` now explicitly sets
`automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True)`
because this text-only adapter supplies no tools.

## TDD evidence

The focused tests were added before their corresponding implementation fixes.

### RED: canary read1 behavior

Command:

```text
uv run pytest tests/test_chat_stream_canary.py -k 'read1' -v
```

Result before the canary implementation fix:

```text
1 selected, FAILED
E       assert response.read_calls == 0
E       assert 1 == 0
```

This demonstrated that the old implementation selected coalescing `read()`.

### RED: native transport boundary

Command:

```text
uv run pytest tests/test_gemini_native_adapter.py -k 'automatic_function_calling or creation_transport or iteration_api or iteration_transport or callback' -v
```

Result before the native implementation fix:

```text
9 selected; 5 failed, 4 passed, 14 deselected
```

The failures were the three creation-time transport cases and the two
iteration-time transport cases, which propagated `httpx.ConnectError`,
`httpx.TimeoutException`, `httpx.ReadError`, and
`google.auth.exceptions.TransportError` instead of mapping them.

The callback passthrough and iteration API status tests already passed under
the original APIError-only boundary, confirming the regression target was the
transport coverage rather than callback behavior.

### RED: automatic function calling mapping

Command:

```text
uv run pytest tests/test_gemini_native_adapter.py -k 'maps_system_history' -v
```

Result before the config implementation fix:

```text
1 failed, 22 deselected
E       AttributeError: 'NoneType' object has no attribute 'disable'
```

## GREEN and verification evidence

Focused native and canary suites:

```text
uv run pytest tests/test_gemini_native_adapter.py tests/test_chat_stream_canary.py -q
54 passed in 0.22s
```

Focused final-review native cases:

```text
uv run pytest tests/test_gemini_native_adapter.py -k 'maps_system_history or creation_transport or iteration_api or iteration_transport or callback' -v
10 passed, 13 deselected in 0.80s
```

Plan-specified native compatibility coverage:

```text
uv run pytest tests/test_gemini_native_adapter.py tests/test_gemini_openai_compatible_adapter.py -v
31 passed in 0.46s
```

Related factory, role, split-generation, worker, and operational-event
compatibility coverage:

```text
uv run pytest tests/test_author_adapter_factory.py tests/test_role_client_factory.py tests/test_split_generation.py tests/test_chat_generation_worker.py tests/test_operational_events.py -q
149 passed in 1.32s
```

Full test suite:

```text
uv run pytest -q
2133 passed, 259 skipped, 1 warning in 26.15s
```

The single warning is the existing Starlette deprecation warning about using
`httpx` with `starlette.testclient`; it did not fail a test.

Lint and repository checks:

```text
uv run ruff check src/relationship_quest_chat/adapters/llm/gemini_native.py src/relationship_quest_chat/operations/stream_canary.py tests/test_gemini_native_adapter.py tests/test_chat_stream_canary.py
All checks passed!

uv run ruff check .
All checks passed!

uv lock --check
Resolved 66 packages in 3ms

git diff --check
no output; exit 0
```

The final commit containing this report and the four amended source/test files
is supplied in the handoff.
