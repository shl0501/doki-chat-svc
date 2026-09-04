"""Resolve the per-role PostgreSQL DSN from either form the environment may carry.

Two shapes are accepted, per role, and the first that applies wins:

1. A whole DSN in ``RQC_<ROLE>_DATABASE_URL`` (``RQC_DATABASE_URL`` for runtime).
   Local compose, tests, canary reset and ``scripts/postgres_gate.py`` use this form.
2. Five pieces assembled here: the infrastructure-owned ``CHAT_DB_HOST`` /
   ``CHAT_DB_PORT`` / ``CHAT_DB_NAME`` (terraform environment, one RDS endpoint for
   every role) plus the secret-owned ``CHAT_DB_<ROLE>_USER`` /
   ``CHAT_DB_<ROLE>_PASSWORD``.  Replacing the database endpoint then touches only the
   infrastructure layer; rotating a role password touches only the secret file.

A role whose pieces are incomplete resolves to ``None`` — the same "not configured"
state as leaving the whole-DSN variable unset — so processes that never open that
role's connection keep booting and the role-specific startup validation names what
is missing.  The only eager failure is a present-but-malformed ``CHAT_DB_PORT``, and
that is raised only once a role is otherwise fully assemblable.

This module never logs or renders a credential.  It must not import
``relationship_quest_chat.config`` (that module imports this one).
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Literal

from sqlalchemy.engine import URL

DatabaseRole = Literal["runtime", "migration", "content", "admin"]

ASSEMBLED_DRIVERNAME = "postgresql+psycopg"
SHARED_ENV_VARS: tuple[str, str, str] = ("CHAT_DB_HOST", "CHAT_DB_PORT", "CHAT_DB_NAME")

# role -> (whole-DSN override variable, user variable, password variable)
_ROLE_ENV_VARS: dict[DatabaseRole, tuple[str, str, str]] = {
    "runtime": ("RQC_DATABASE_URL", "CHAT_DB_RUNTIME_USER", "CHAT_DB_RUNTIME_PASSWORD"),
    "migration": (
        "RQC_MIGRATION_DATABASE_URL",
        "CHAT_DB_MIGRATION_USER",
        "CHAT_DB_MIGRATION_PASSWORD",
    ),
    "content": ("RQC_CONTENT_DATABASE_URL", "CHAT_DB_CONTENT_USER", "CHAT_DB_CONTENT_PASSWORD"),
    "admin": ("RQC_ADMIN_DATABASE_URL", "CHAT_DB_ADMIN_USER", "CHAT_DB_ADMIN_PASSWORD"),
}


class DatabaseEnvError(ValueError):
    """A CHAT_DB_* value is present but malformed.  The message never carries a value."""


def _optional(env: Mapping[str, str], name: str) -> str | None:
    value = env.get(name)
    if value is None:
        return None
    value = value.strip()
    return value or None


def override_variable(role: DatabaseRole) -> str:
    """The whole-DSN environment variable name for ``role``."""

    return _ROLE_ENV_VARS[role][0]


def env_var_hint(role: DatabaseRole) -> str:
    """Both accepted forms for ``role``, for error messages that name a missing variable."""

    override, user, password = _ROLE_ENV_VARS[role]
    shared = "/".join(SHARED_ENV_VARS)
    return f"{override} (or {shared} + {user}/{password})"


def resolve_database_url(env: Mapping[str, str], role: DatabaseRole) -> str | None:
    """Return the DSN for ``role`` from ``env``, or ``None`` when it is not configured."""

    override, user_var, password_var = _ROLE_ENV_VARS[role]
    override_value = _optional(env, override)
    if override_value is not None:
        return override_value

    host_var, port_var, name_var = SHARED_ENV_VARS
    piece_names = (host_var, port_var, name_var, user_var, password_var)
    pieces = {name: _optional(env, name) for name in piece_names}
    if any(value is None for value in pieces.values()):
        return None

    raw_port = pieces[port_var]
    assert raw_port is not None
    try:
        port = int(raw_port)
    except ValueError:
        raise DatabaseEnvError(f"{port_var} must be an integer") from None
    if not 1 <= port <= 65535:
        raise DatabaseEnvError(f"{port_var} must be between 1 and 65535")

    # URL.create percent-encodes the raw password, so make_url round-trips it exactly.
    return URL.create(
        drivername=ASSEMBLED_DRIVERNAME,
        username=pieces[user_var],
        password=pieces[password_var],
        host=pieces[host_var],
        port=port,
        database=pieces[name_var],
    ).render_as_string(hide_password=False)


__all__ = [
    "ASSEMBLED_DRIVERNAME",
    "SHARED_ENV_VARS",
    "DatabaseEnvError",
    "DatabaseRole",
    "env_var_hint",
    "override_variable",
    "resolve_database_url",
]
