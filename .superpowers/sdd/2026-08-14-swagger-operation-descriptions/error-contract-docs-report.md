# Error-contract documentation correction report

## Behavior evidence

- `src/relationship_quest_chat/poc_api/app.py` shows normal handler errors are built under `detail.error`, and responses carry `X-Request-Id`; the SSE stream error payload remains `{"error":...,"requestId":...}`.
- `tests/test_poc_api_app.py` verifies normal error access through `response.json()["detail"]["error"]` and verifies the SSE response correlation ID through `response.headers["X-Request-Id"]` while SSE events retain `requestId`.
- `tests/test_poc_api_internal_auth.py` verifies `X-Request-Id` propagation on handler responses.

## Files changed

- `docs/deployment/chat-svc-internal-api.md`
- `docs/deployment/chat-svc-internal-api.html`

Both now document normal handler JSON as `{"detail":{"error":...}}`, correlation via the `X-Request-Id` response header, validation failures as `422 {"detail":[...]}`, and SSE error event data as `{"error":...,"requestId":...}`. No source code, endpoint behavior, or HTML styling changed.

## Commands and results

- `rg -n -C 2 'top-level \\`requestId\\`|top-level JSON|requestId.*JSON|X-Request-Id.*response header|detail.*error|422|event: error|data: \\{\\"error\\"' docs/deployment/chat-svc-internal-api.md docs/deployment/chat-svc-internal-api.html` — confirmed the REST, validation, and SSE distinctions.
- `git diff --check` — passed with no output.
- `git diff --word-diff=plain -- docs/deployment/chat-svc-internal-api.md docs/deployment/chat-svc-internal-api.html` — self-review confirmed only the requested documentation lines and example field changed.

## Commit

`docs: clarify chat-svc error correlation contract` (final commit hash supplied in the task handoff)

## Concerns

The inspected `_error()` implementation currently also adds a top-level `requestId` JSON field when a request ID is available. This task was explicitly documentation-only, so source behavior was not changed; implementation alignment should be handled separately if the intended contract is header-only.
