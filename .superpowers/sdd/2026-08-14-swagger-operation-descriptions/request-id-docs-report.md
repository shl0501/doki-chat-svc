# Request-ID documentation correction report

## Status

Updated only `docs/deployment/chat-svc-internal-api.md` and `docs/deployment/chat-svc-internal-api.html` to qualify the `X-Request-Id` guarantee: normal responses include the header for a valid caller-supplied or server-generated ID, while clients must not depend on a header/body request ID for overlong-ID rejection before request state is set or for unhandled outer failures. Existing normal-handler `detail.error`/header, validation `422`, and post-start SSE `error`/`requestId` distinctions remain unchanged.

## Commit

`HEAD` — `docs: clarify request ID response contract` (final commit hash supplied in handoff)

## Verification

- Inspected `src/relationship_quest_chat/poc_api/app.py:211-278`; middleware validates the 128-character limit before setting request state and adds the response header after normal handler execution.
- `rg -n -C 2 'top-level \`requestId\`|top-level JSON|requestId.*JSON|X-Request-Id.*response header|detail.*error|422|event: error|data: \\{\"error\"' docs/deployment/chat-svc-internal-api.md docs/deployment/chat-svc-internal-api.html` — passed; confirmed the documented REST, validation, and SSE distinctions.
- Negative `rg` checks for the removed “Every response includes” and Korean “모든 응답에는 … 있다” claims — passed with no matches.
- `git diff --check` — passed.
- `uv run pytest -q tests/test_poc_api_app.py tests/test_poc_api_internal_auth.py` — `22 passed, 1 warning`.
- Self-review with `git diff --word-diff=plain` — confirmed documentation-only scope and no style/source changes.

## Concerns

The existing `_error()` implementation also emits a top-level `requestId` JSON field when an ID is available, while the existing contract text describes normal handler correlation as header-only. This task was explicitly documentation-only, so implementation behavior was not changed; reconcile that separate source/contract discrepancy independently if header-only JSON is required.
