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
- The generation worker currently persists turn-output media events but does not commit the generated dialogue into
  the existing split-chapter transcript. That broader state-projection bridge is outside this HTTP-contract task and
  is required before old synchronous playthrough tests can be converted to an end-to-end async workflow.
