# Task 4 report — async turn output HTTP contract

## Status

Implemented the breaking async message contract: `POST /messages` returns `202` acceptance, durable owner-scoped
`GET /events` replays SSE after `Last-Event-ID`, active generation blocks messages/finalize with
`409 GENERATION_IN_PROGRESS`, and run DTOs expose the current job/status. The old POST-bound SSE path was removed.

## Commit

`01b08e9 feat: accept and stream async turn output`

## Tests

Focused verification:

```text
uv run ruff check src/relationship_quest_chat/poc_api/service.py src/relationship_quest_chat/poc_api/app.py src/relationship_quest_chat/adapters/storage/split_in_memory.py src/relationship_quest_chat/adapters/storage/postgres/repository.py src/relationship_quest_chat/ports/split_run_repository.py tests/test_async_turn_output_api.py tests/test_poc_api_internal_auth.py tests/test_poc_api_app.py
All checks passed!

uv run pytest -q tests/test_async_turn_output_api.py tests/test_poc_api_internal_auth.py tests/test_poc_api_app.py tests/test_turn_output_repository_contract.py
32 passed, 7 skipped
```

Full-suite result: `1599 passed, 151 skipped, 6 failed`. The failures are obsolete synchronous-message tests
(`tests/test_chat_worker.py` and `tests/test_poc_identity_idempotency.py`) that still expect a completed turn from
`POST /messages`, which this task intentionally replaces with `202` acceptance.

## Concerns

- The Task 2 repository contract had no public current-job read operation, so this task adds
  `generation_job_for_run` to both adapters and the port for the requested run DTO generation status.
- Task 3 now commits generated text into the canonical transcript and enqueues its assessment before presentation;
  this follow-up consumes that state. Full final/carryover HTTP flow conversion remains future coverage work.

## Projection follow-up

- Consumed Task 3's `TEXT_COMMITTED` projection state as an active generation state. `POST /finalize` now remains
  fenced until presentation reaches a terminal generation status.
- Migrated obsolete HTTP expectations to `202`/generation-job assertions; the worker projection suite covers the
  committed transcript and assessment enqueue before output-ready completion.
- Fresh full verification: `1610 passed, 151 skipped`.

## Review round 1 follow-up

- In-memory active-job exclusion now includes `TEXT_COMMITTED`; a regression test proves another message receives
  `409 GENERATION_IN_PROGRESS` while presentation remains pending.
- Replaced temporary identity-test exits with deterministic generation plus assessment-worker drains before retry,
  restart, finalize, and carryover assertions.
- Fresh verification: `1611 passed, 151 skipped` (`uv run pytest -q`).
