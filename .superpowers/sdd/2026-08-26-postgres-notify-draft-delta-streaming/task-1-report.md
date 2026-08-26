# Task 1 implementation report

## Implementation summary

Implemented the transport-neutral draft event contract and worker-side delta emitter.

- Added immutable `DraftDelta` and `DraftReset` events plus the exact `rqc-draft-event-v1` wire codec.
- Added strict JSON-object, schema, event-token, key, field-type, enum, and duplicate-key validation. Decoder failures normalize to `ValueError("invalid draft event payload")` without exposing raw JSON or exception chains.
- Added the `DraftEventPublisher` protocol.
- Added immediate delta publication, UTF-8 byte-bounded Unicode code-point splitting, empty-delta suppression, contiguous sequence numbers, reset publication only after a successful delta, `has_published`, and one-shot publisher-failure disablement.
- No PostgreSQL, HTTP, Redis, migration, cancellation, classifier, or unrelated production changes were made.

## Files changed

- `src/relationship_quest_chat/domain/draft_stream.py`
- `src/relationship_quest_chat/ports/draft_events.py`
- `src/relationship_quest_chat/chat_generation_worker/draft_stream.py`
- `tests/test_draft_stream.py`
- This report: `.superpowers/sdd/2026-08-26-postgres-notify-draft-delta-streaming/task-1-report.md`

## TDD RED

Command:

```text
uv run pytest -q tests/test_draft_stream.py
```

Expected failing output:

```text
ERROR collecting tests/test_draft_stream.py
ModuleNotFoundError: No module named 'relationship_quest_chat.domain.draft_stream'
1 error in 0.05s
```

Why it failed: the codec tests were intentionally written before the production contract module, so test collection correctly failed at the missing module boundary.

During self-review, an additional boundary test also produced a deliberate RED:

```text
uv run pytest -q tests/test_draft_stream.py
1 failed, 9 passed in 0.04s
assert 177 <= 176
```

That failure exposed a one-byte boundary risk when the sizing clock call and final event clock call crossed a timestamp digit boundary. The emitter was corrected to snapshot one timestamp for sizing and publication of each delta.

## TDD GREEN

Focused tests:

```text
uv run pytest -q tests/test_draft_stream.py
..........                                                               [100%]
10 passed in 0.02s
```

Focused lint:

```text
uv run ruff check src/relationship_quest_chat/domain/draft_stream.py src/relationship_quest_chat/ports/draft_events.py src/relationship_quest_chat/chat_generation_worker/draft_stream.py tests/test_draft_stream.py
All checks passed!
```

## Full-suite verification

Command:

```text
uv run pytest -q
```

Output summary:

```text
1946 passed, 257 skipped, 1 warning in 22.12s
```

The single warning is the existing Starlette/httpx deprecation warning from `fastapi.testclient`.

## Self-review findings

- Wire keys, schema version, event tokens, reset reason values, and notify channel match the Task 1 brief.
- Event models are frozen and slotted; identifiers, positive turn numbers, non-negative sequence/timestamps, non-empty delta text, and enum reason values are validated.
- Decoder rejects non-objects, wrong schema/event tokens, missing or extra keys, duplicate keys, invalid field types, and booleans used as integers, while keeping errors sanitized.
- Emitter measures the actual serialized UTF-8 payload, splits only at Python Unicode code-point boundaries, never publishes an empty delta, preserves contiguous sequence numbers, and guarantees the configured byte limit for the final event.
- Publisher exceptions disable the emitter once, invoke the optional failure callback without propagating the publisher failure into generation, and cause later emits/resets to no-op.
- No logging was added; generated text is not logged.
- Focused tests, Ruff, and the full suite were run against the final implementation.

## Concerns

- Unrelated HTTP/SSE work appeared in the shared worktree during this task: modified `src/relationship_quest_chat/adapters/http/app.py`, untracked `src/relationship_quest_chat/adapters/http/generation_sse.py`, and modified `tests/test_async_turn_output_api.py`. These files are outside Task 1, were not touched, and will remain uncommitted/excluded from the Task 1 commit.
- The full suite reports one pre-existing Starlette/httpx deprecation warning; it is unrelated to these files.

## Fix Round 1

### Scope and implementation

- Covering test file: `tests/test_draft_stream.py`.
- Changed production file: `src/relationship_quest_chat/chat_generation_worker/draft_stream.py`.
- The emitter now rejects non-integer, too-small, and over-7,000-byte configured limits with sanitized `ValueError`s.
- The publication boundary measures every encoded event, including `DraftReset`, against both the configured limit and the global 7,000-byte ceiling before calling the publisher.
- Added focused coverage for duplicate/extra keys, wrong field types, boolean integers, constructor invariants, empty-delta suppression, `has_published`, limit boundaries, oversized reset identifiers, reset-publish failure, and failure callbacks that raise.
- No Task 2 adapter or Task 5 HTTP files were changed.

### TDD RED

Exact command:

```text
uv run pytest -q tests/test_draft_stream.py
```

Output:

```text
4 failed, 38 passed in 0.06s
```

The failures were the expected missing constructor validation for the global/too-small limits and missing configured/global size checks before publishing reset events.

### TDD GREEN and lint

Exact test command:

```text
uv run pytest -q tests/test_draft_stream.py
```

Output:

```text
..........................................                               [100%]
42 passed in 0.03s
```

Exact Ruff command:

```text
uv run ruff check src/relationship_quest_chat/domain/draft_stream.py src/relationship_quest_chat/ports/draft_events.py src/relationship_quest_chat/chat_generation_worker/draft_stream.py tests/test_draft_stream.py
```

Output:

```text
All checks passed!
```

### Fix Round 1 concerns

The shared worktree contains unrelated untracked Task 2 files under `src/relationship_quest_chat/adapters/draft_stream/` and `tests/test_postgres_draft_stream.py`; they were not touched or staged.
