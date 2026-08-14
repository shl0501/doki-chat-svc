# Task 6 report — async turn output compatibility

## Delivered

- Completed the internal Markdown and static HTML contract for `202 Accepted` message
  enqueueing, `409 GENERATION_IN_PROGRESS`, durable `Last-Event-ID` replay, and the
  `output_ready` SSE payload.
- Documented the per-segment text fallback (`audioRefs` entry is `null`) and the
  static-preset fallback (`videoRef` is `null`, `presetRef` is present).
- Added API regressions covering the acceptance body, active-job conflict, and replayed
  `output_ready` payload; added a worker regression for TTS text fallback.
- Added the deferred Task 5 regression: enqueue mode rejects a missing runtime database
  instead of selecting the in-memory outbox.

## Verification

Executed in `/Users/johnhuh619/projects/relationship-quest-chat/.worktrees/codex-async-turn-output`:

```text
$ uv run pytest -q
1616 passed, 151 skipped, 1 warning in 8.57s

$ cd apps/poc-web && npm test && npm run build
15 passed; production build succeeded

$ uv run ruff check tests/test_runtime_config.py tests/test_async_turn_output_api.py tests/test_chat_generation_worker.py
All checks passed!

$ git diff --check
(exit 0; no output)
```

`npm ci` was required once in this worktree before the web check because its local
`node_modules` directory was absent.

## Commit

`6395f2f docs: publish async turn output contract`
