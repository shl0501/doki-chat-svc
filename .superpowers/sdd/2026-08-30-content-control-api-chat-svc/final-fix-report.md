# Final whole-branch fix report

Date: 2026-08-30
Branch: `codex/content-control-api`

## Finding 1: bounded dependency failures and parameter-safe SQL errors

- Added an unexpected-exception handler when content control is registered. Requests whose paths start with `/internal/content/v1` now receive status 503 with the bounded `CONTENT_DEPENDENCY_UNAVAILABLE` envelope.
- Preserved public-app exception behavior: non-content-control exceptions are delegated to a previously registered catch-all when present, otherwise the original exception is re-raised.
- Enabled SQLAlchemy `hide_parameters=True` in the shared PostgreSQL engine builder for every database role, preventing bound persona/prompt values from appearing in SQLAlchemy exception strings.
- Added HTTP regressions for an `OperationalError` from `/head` and for unchanged propagation of a non-content-control route failure.
- Extended runtime and admin engine-construction contracts to require parameter hiding.

## Finding 2: chat-api artifact materialization capacity

- Overrode `chat-api` `/tmp` to `768m`, `mem_limit` to `1g`, and deploy memory to `1G`, mirroring the existing admin service while retaining the runtime anchor's CPU, PID, and reservation values.
- Added a direct `chat-api` resource contract and extended the artifact-budget test across both `chat-api` and `chat-admin-api`.
- The asserted budget is 576 MiB of bounded artifact materialization plus at least 192 MiB fixed overhead.

## Test-driven regression evidence

Command:

```text
uv run pytest tests/test_content_control_api.py tests/test_admin_deployment_contract.py tests/test_postgres_engine.py tests/test_runtime_config.py -q
```

Initial output tail before implementation:

```text
FAILED tests/test_content_control_api.py::test_head_dependency_failure_is_503_with_the_bounded_error_envelope
FAILED tests/test_admin_deployment_contract.py::test_chat_api_has_artifact_materialization_capacity
FAILED tests/test_admin_deployment_contract.py::test_content_api_tmpfs_covers_every_artifact_limit_plus_fixed_overhead[chat-api]
FAILED tests/test_postgres_engine.py::test_build_runtime_engine_uses_bounded_pool_and_postgres_timeouts
FAILED tests/test_runtime_config.py::test_admin_engine_uses_its_dedicated_dsn_and_connection_policy
5 failed, 87 passed, 1 warning in 3.31s
```

Focused green output tail:

```text
92 passed, 1 warning in 2.63s
```

## Required verification

Command:

```text
uv run pytest tests/test_content_control_api.py tests/test_admin_deployment_contract.py tests/test_chat_svc_contract_docs.py tests/test_postgres_engine.py tests/test_runtime_config.py -q
```

Output tail:

```text
127 passed, 1 warning in 3.04s
```

Command:

```text
uv run ruff check .
```

Output tail:

```text
All checks passed!
```

Command:

```text
bash scripts/gate_serving.sh
```

Output tail:

```text
All checks passed!
40 passed in 13.03s
2491 passed, 301 skipped, 1 warning in 20.64s
```

The warning in pytest output is the existing Starlette deprecation warning emitted by FastAPI's `TestClient`. The skipped cases are the serving lane's environment-dependent tests; the gate exited successfully.

## Scoped re-review correction: preserve the public bare 500 response

This section supersedes the earlier statement that a non-content-control exception is re-raised when no previous catch-all exists.

- Confirmed that re-raising from the registered server-error handler prevents Starlette from sending its normal response body; a no-raise test client observed status 500 with an empty body.
- Kept delegation to a previously registered Exception/500 handler unchanged.
- When no previous catch-all exists, unrelated paths now receive Starlette's default-equivalent `PlainTextResponse("Internal Server Error", status_code=500)`.
- Content-control paths still receive the bounded 503 `CONTENT_DEPENDENCY_UNAVAILABLE` envelope.
- Strengthened the unrelated-route regression to assert the actual status and response text with `raise_server_exceptions=False`.

Red command:

```text
uv run pytest tests/test_content_control_api.py -q
```

Red output tail:

```text
FAILED tests/test_content_control_api.py::test_non_content_control_exceptions_are_not_swallowed
AssertionError: assert '' == 'Internal Server Error'
1 failed, 12 passed, 1 warning in 1.91s
```

Covering command and output tail:

```text
uv run pytest tests/test_content_control_api.py -q
13 passed, 1 warning in 1.97s
```

Lint command and output tail:

```text
uv run ruff check .
All checks passed!
```
