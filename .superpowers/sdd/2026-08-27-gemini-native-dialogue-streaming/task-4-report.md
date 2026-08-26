# Task 4: Endpoint-specific provider telemetry

## Status

Complete. Native text telemetry now travels from the pipeline completion to the
generation worker's bounded `provider.completed` event. Native provider failures
may contribute only validated `provider` and `endpoint` tokens.

## Requirements

- Added frozen `ProviderTextTelemetry` with provider, endpoint, TTFT, latency, and
  chunk count.
- Propagated telemetry through `GeneratedTurnText`, `_GeneratedAttempt`, and the
  pipeline/worker boundary.
- Added only bounded `provider`, `endpoint`, `ttftMs`, and `chunkCount` fields to
  provider completion events; provider latency overrides wall latency when present.
- Preserved wall-latency fallback for legacy/non-native generators.
- Added conditional, token-validated provider failure context without exception
  strings, response IDs, text, prompts, or metadata.
- Preserved external SSE payloads, content pointers, provider request behavior, and
  prompts.

## Files

- `src/relationship_quest_chat/ports/author.py`
- `src/relationship_quest_chat/chat_generation_worker/dialogue.py`
- `src/relationship_quest_chat/chat_generation_worker/loop.py`
- `src/relationship_quest_chat/operations/events.py`
- `tests/test_operational_events.py`
- `tests/test_chat_generation_worker.py`

## TDD evidence

RED command:

```text
uv run pytest tests/test_operational_events.py tests/test_chat_generation_worker.py -k 'provider_completed or native_stream_telemetry' -v
```

Exit `1`. Pytest collected `108` items, selected `10`, and reported `4 failed,
6 passed, 98 deselected in 0.32s`. The failures were the expected missing
allowlist (`unknown operational event field(s): chunkCount, endpoint, provider,
ttftMs`), missing pipeline telemetry (`telemetry is None`), missing worker
propagation (`provider_completed == []`), and missing native failure context
(`KeyError: 'provider'`).

GREEN command:

```text
uv run pytest tests/test_operational_events.py tests/test_chat_generation_worker.py -k 'provider_completed or native_stream_telemetry' -v
```

Exit `0`: `10 passed, 98 deselected in 0.32s`.

## Verification

- `uv run pytest tests/test_operational_events.py tests/test_chat_generation_worker.py -v`
  — exit `0`, `108 passed in 1.30s`.
-
  ```text
  uv run ruff check src/relationship_quest_chat/operations/events.py src/relationship_quest_chat/chat_generation_worker/dialogue.py src/relationship_quest_chat/chat_generation_worker/loop.py tests/test_operational_events.py tests/test_chat_generation_worker.py
  ```

  Exit `0`: `All checks passed!`.
- `uv run pytest` — exit `0`, `2093 passed, 259 skipped, 1 warning in 25.43s`.
- `git diff --check` and `git diff --cached --check` — exit `0`.

## Commits

- `f5fd6dc` — `feat: observe native dialogue stream latency`

## Self-review

- Diff is limited to the six implementation/test files listed above.
- Event construction contains no response ID, text, prompt, metadata, or exception
  string.
- Provider and endpoint use the existing bounded token validator; TTFT is bounded
  to `86_400_000`, and chunk count to `1_000_000`.
- Existing event fields and wall-latency fallback remain intact.

## Concerns

No task-specific blockers. The full suite retains one pre-existing
`StarletteDeprecationWarning` about `httpx`/`starlette.testclient`.
