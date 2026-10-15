"""Install test doubles into the HTTP app's module globals and hand back a client.

`adapters/http/app.py` builds its collaborators at import time and the routes read them
from module globals, so tests swap those globals. This is the one place that knows which
globals exist. Note the coupling it does not hide: `_inline_generation` was built over the
import-time store's repository, so a test that streams generation over a swapped store must
also pass `inline=`.
"""

from __future__ import annotations

from collections.abc import Mapping

import pytest
from fastapi.testclient import TestClient

from relationship_quest_chat.adapters.http import app as app_module

KEEP = object()
LOCAL_ENV: Mapping[str, str] = {"RQC_ENV": "local", "RQC_AUTH_MODE": "local"}


def deployed_env(internal_token: str, environment: str = "prod") -> dict[str, str]:
    """A deployed environment: auth mode is derived from RQC_ENV, not configured."""

    return {
        "RQC_ENV": environment,
        "RQC_INTERNAL_AUTH_TOKEN": internal_token,
    }


def install_app(
    monkeypatch: pytest.MonkeyPatch,
    *,
    store: object = KEEP,
    inline: object = KEEP,
    inline_calls: object = KEEP,
    inline_capacity: object = KEEP,
    database_engine: object = KEEP,
    env: Mapping[str, str] | None = None,
    raise_server_exceptions: bool = True,
) -> TestClient:
    """Patch the given app globals for this test and return a `TestClient` over the app."""

    for key, value in (env or {}).items():
        monkeypatch.setenv(key, value)
    for name, value in (
        ("_store", store),
        ("_inline_generation", inline),
        ("_inline_calls", inline_calls),
        ("_inline_capacity", inline_capacity),
        ("_database_engine", database_engine),
    ):
        if value is not KEEP:
            monkeypatch.setattr(app_module, name, value)
    return TestClient(app_module.app, raise_server_exceptions=raise_server_exceptions)


class Closable:
    """Stand-in for a runner/capacity/service the app lifespan shuts down."""

    def __init__(self) -> None:
        self.closed = False

    async def close(self) -> None:
        self.closed = True

    async def aclose(self) -> None:
        self.closed = True


LIFESPAN_CLOSABLES = (
    "_inline_capacity",
    "_inline_generation",
    "_reply_suggestions",
    "_reply_suggestion_preparer",
    "_reply_suggestion_calls",
    "_inline_calls",
    "_canonical_read_calls",
    "_lifecycle_calls",
)


def isolate_lifespan(monkeypatch: pytest.MonkeyPatch) -> dict[str, Closable]:
    """Give the app lifespan throwaway closables so it cannot close the shared globals.

    The import-time runners are shared by every test in the process; a test that runs the
    real lifespan would otherwise leave them closed for whoever runs next.
    """

    doubles = {name: Closable() for name in LIFESPAN_CLOSABLES}
    for name, double in doubles.items():
        monkeypatch.setattr(app_module, name, double)
    return doubles
