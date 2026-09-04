"""Per-role DSN resolution: whole RQC_*_DATABASE_URL override vs. CHAT_DB_* pieces."""

from __future__ import annotations

import pytest
from sqlalchemy.engine import make_url

from relationship_quest_chat.admin.database_env import (
    ASSEMBLED_DRIVERNAME,
    DatabaseEnvError,
    DatabaseRole,
    env_var_hint,
    override_variable,
    resolve_database_url,
)

ROLES: tuple[DatabaseRole, ...] = ("runtime", "migration", "content", "admin")

SHARED = {
    "CHAT_DB_HOST": "db.internal",
    "CHAT_DB_PORT": "5433",
    "CHAT_DB_NAME": "chat",
}


def _pieces(role: DatabaseRole, *, password: str = "secret") -> dict[str, str]:
    upper = role.upper()
    return {
        **SHARED,
        f"CHAT_DB_{upper}_USER": f"chat_{role}",
        f"CHAT_DB_{upper}_PASSWORD": password,
    }


@pytest.mark.parametrize("role", ROLES)
def test_whole_url_override_wins_over_pieces(role: DatabaseRole) -> None:
    override = f"postgresql+psycopg://other:other-secret@elsewhere:5432/{role}"
    env = {**_pieces(role), override_variable(role): f"  {override}  "}

    assert resolve_database_url(env, role) == override


@pytest.mark.parametrize("role", ROLES)
def test_pieces_assemble_a_psycopg_url_that_round_trips(role: DatabaseRole) -> None:
    password = "p@ss/w%rd:with#odd?chars and space"
    url = resolve_database_url(_pieces(role, password=password), role)

    assert url is not None
    parsed = make_url(url)
    assert parsed.drivername == ASSEMBLED_DRIVERNAME
    assert parsed.username == f"chat_{role}"
    assert parsed.password == password
    assert parsed.host == "db.internal"
    assert parsed.port == 5433
    assert parsed.database == "chat"


def test_nothing_configured_resolves_to_none() -> None:
    assert all(resolve_database_url({}, role) is None for role in ROLES)


@pytest.mark.parametrize(
    "missing",
    [
        "CHAT_DB_HOST",
        "CHAT_DB_PORT",
        "CHAT_DB_NAME",
        "CHAT_DB_RUNTIME_USER",
        "CHAT_DB_RUNTIME_PASSWORD",
    ],
)
def test_incomplete_pieces_resolve_to_none_without_raising(missing: str) -> None:
    env = _pieces("runtime")
    env[missing] = "   "

    assert resolve_database_url(env, "runtime") is None


def test_role_pieces_do_not_leak_into_other_roles() -> None:
    env = _pieces("content")

    assert resolve_database_url(env, "content") is not None
    assert all(resolve_database_url(env, role) is None for role in ROLES if role != "content")


@pytest.mark.parametrize("raw_port", ["not-a-number", "0", "70000"])
def test_malformed_port_raises_only_when_a_role_is_assemblable(raw_port: str) -> None:
    env = {**_pieces("runtime"), "CHAT_DB_PORT": raw_port}

    with pytest.raises(DatabaseEnvError) as excinfo:
        resolve_database_url(env, "runtime")
    assert "CHAT_DB_PORT" in str(excinfo.value)
    assert "secret" not in str(excinfo.value)

    # The migration role has no user/password here, so the bad port is never inspected.
    assert resolve_database_url(env, "migration") is None


@pytest.mark.parametrize("role", ROLES)
def test_env_var_hint_names_both_forms(role: DatabaseRole) -> None:
    hint = env_var_hint(role)

    assert hint.startswith(override_variable(role))
    assert "CHAT_DB_HOST/CHAT_DB_PORT/CHAT_DB_NAME" in hint
    assert f"CHAT_DB_{role.upper()}_USER" in hint
    assert f"CHAT_DB_{role.upper()}_PASSWORD" in hint
