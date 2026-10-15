"""Build `RuntimeSettings` for a test without repeating the mandatory RQC_ENV.

`RQC_ENV` has no default (every process must say which world it is in), so a test
that only cares about one other setting would otherwise have to spell out `local`
each time.  Pass a mapping, keyword overrides, or nothing.
"""

from __future__ import annotations

from collections.abc import Mapping

from relationship_quest_chat.config import RuntimeSettings

LOCAL: Mapping[str, str] = {"RQC_ENV": "local"}


def settings_from(env: Mapping[str, str] | None = None, **extra: str) -> RuntimeSettings:
    """`RuntimeSettings.from_env` over `{"RQC_ENV": "local", **env, **extra}`."""

    return RuntimeSettings.from_env({**LOCAL, **(env or {}), **extra})
