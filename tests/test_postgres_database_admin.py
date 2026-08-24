from __future__ import annotations

from typing import Any

import pytest

from relationship_quest_chat.admin.postgres_database import (
    PostgresAdminError,
    PostgresEndpoint,
    active_client_sessions,
    connect_admin,
    create_database,
    drop_database,
    require_same_server,
)


def _secret_fragment(label: str) -> str:
    return f"{label}-{'fragment'}"


def test_endpoint_parses_sqlalchemy_psycopg_url_without_exposing_password() -> None:
    endpoint = PostgresEndpoint.parse(
        "postgresql+psycopg://admin:super-secret@db.internal:5432/postgres"
    )

    assert endpoint.host == "db.internal"
    assert endpoint.port == 5432
    assert endpoint.database == "postgres"
    assert endpoint.psycopg_dsn.startswith("postgresql://admin:")
    assert "super-secret" not in endpoint.redacted
    assert "***" in endpoint.redacted


@pytest.mark.parametrize(
    "query",
    (
        "host=other",
        "host=other,backup",
        "host=other&host=backup",
        "hostaddr=127.0.0.2",
        "port=6432",
        "dbname=other",
        "database=other",
        "service=other",
        "servicefile=/tmp/other.conf",
        "user=other",
        "password=other",
        "passfile=/tmp/other.pgpass",
        "sslpassword=other",
        "conninfo=host%3Dother",
        "dsn=host%3Dother",
        "target_session_attrs=read-write",
        "load_balance_hosts=random",
    ),
    ids=(
        "host",
        "multi-host-value",
        "repeated-host",
        "hostaddr",
        "port",
        "dbname",
        "database",
        "service",
        "servicefile",
        "user",
        "password",
        "passfile",
        "sslpassword",
        "conninfo",
        "dsn",
        "target-session-attrs",
        "load-balance-hosts",
    ),
)
def test_endpoint_rejects_query_parameters_that_can_override_connection_identity(
    query: str,
) -> None:
    raw = f"postgresql+psycopg://runtime:secret@db:5432/rqc_test_actual?{query}"

    with pytest.raises(PostgresAdminError, match="query parameters"):
        PostgresEndpoint.parse(raw)


def test_endpoint_rejects_multiple_hosts_in_the_authority() -> None:
    raw = "postgresql+psycopg://runtime:secret@db,backup:5432/rqc_test_actual"

    with pytest.raises(PostgresAdminError, match="single PostgreSQL server"):
        PostgresEndpoint.parse(raw)


@pytest.mark.parametrize(
    ("query", "expected"),
    (
        ("sslmode=require", "require"),
        ("sslrootcert=/safe/ca.pem", "/safe/ca.pem"),
        ("ssl_min_protocol_version=TLSv1.2", "TLSv1.2"),
        ("ssl_max_protocol_version=TLSv1.3", "TLSv1.3"),
        ("connect_timeout=5", "5"),
        ("application_name=rqc-tests", "rqc-tests"),
        ("client_encoding=UTF8", "UTF8"),
        ("keepalives=1", "1"),
        ("keepalives_count=3", "3"),
        ("keepalives_idle=10", "10"),
        ("keepalives_interval=5", "5"),
        ("tcp_user_timeout=1000", "1000"),
    ),
)
def test_endpoint_allows_only_reviewed_non_identity_query_options(
    query: str,
    expected: str,
) -> None:
    endpoint = PostgresEndpoint.parse(
        f"postgresql+psycopg://runtime:secret@db:5432/rqc_test_actual?{query}"
    )

    assert endpoint.host == "db"
    assert endpoint.port == 5432
    assert endpoint.database == "rqc_test_actual"
    assert tuple(endpoint.url.query.values()) == (expected,)


@pytest.mark.parametrize(
    "query",
    (
        "sslcert=/tmp/client.crt",
        "sslkey=/tmp/client.key",
        "krbsrvname=other",
        "gsslib=gssapi",
        "gssencmode=require",
        "channel_binding=require",
        "sslsni=0",
        "requirepeer=proxy-user",
        "fallback_application_name=other",
        "requiressl=1",
        "sslcompression=1",
        "sslcrl=/tmp/other.crl",
        "sslcrldir=/tmp/crls",
        "sslnegotiation=direct",
    ),
)
def test_endpoint_rejects_credential_auth_and_routing_query_selectors(query: str) -> None:
    raw = f"postgresql+psycopg://runtime:secret@db:5432/rqc_test_actual?{query}"

    with pytest.raises(PostgresAdminError, match="query parameters"):
        PostgresEndpoint.parse(raw)


def test_endpoint_rejects_repeated_safe_query_values() -> None:
    raw = (
        "postgresql+psycopg://runtime:secret@db:5432/rqc_test_actual"
        "?sslmode=require&sslmode=verify-full"
    )

    with pytest.raises(PostgresAdminError, match="single values"):
        PostgresEndpoint.parse(raw)


@pytest.mark.parametrize(
    "raw",
    (
        "postgresql://runtime:secret@/rqc_test_actual",
        "postgresql://runtime:secret@localhost/rqc_test_actual",
    ),
    ids=("host-and-port-omitted", "port-omitted"),
)
def test_endpoint_canonical_url_contains_explicit_tcp_host_and_port(raw: str) -> None:
    endpoint = PostgresEndpoint.parse(raw)

    assert endpoint.url.host == "localhost"
    assert endpoint.url.port == 5432
    assert "@localhost:5432/" in endpoint.url.render_as_string(hide_password=False)


@pytest.mark.parametrize("port", (0, -1, 65536, 99999))
def test_endpoint_rejects_ports_outside_tcp_range(port: int) -> None:
    raw = f"postgresql://runtime:secret@localhost:{port}/rqc_test_actual"

    with pytest.raises(PostgresAdminError, match="invalid PostgreSQL database URL"):
        PostgresEndpoint.parse(raw)


@pytest.mark.parametrize("component", ("username", "password", "query"))
@pytest.mark.parametrize("encoded_control", ("%00", "%0A", "%1F"))
def test_endpoint_rejects_control_characters_without_leaking_full_traceback(
    component: str,
    encoded_control: str,
) -> None:
    fragment = _secret_fragment(component)
    username = f"{fragment}{encoded_control}" if component == "username" else "runtime"
    password = f"{fragment}{encoded_control}" if component == "password" else "secret"
    query = f"?application_name={fragment}{encoded_control}" if component == "query" else ""
    raw = f"postgresql://{username}:{password}@db/rqc_test_actual{query}"

    with pytest.raises(PostgresAdminError, match="invalid PostgreSQL database URL") as failure:
        PostgresEndpoint.parse(raw)

    rendered = str(failure.getrepr(style="long"))
    assert failure.value.__cause__ is None
    assert fragment not in rendered


def test_endpoint_rejects_percent_encoded_unix_socket_authority_without_leaking_it() -> None:
    encoded_socket = "%2F" + "%2F".join(("var", "run", "postgresql"))
    decoded_socket = "/" + "/".join(("var", "run", "postgresql"))
    raw = f"postgresql://runtime:secret@{encoded_socket}:5432/rqc_test_actual"

    with pytest.raises(PostgresAdminError, match="invalid PostgreSQL database URL") as failure:
        PostgresEndpoint.parse(raw)

    rendered = str(failure.getrepr(style="long"))
    assert failure.value.__cause__ is None
    assert encoded_socket not in rendered
    assert decoded_socket not in rendered


@pytest.mark.parametrize("component", ("host", "database"))
@pytest.mark.parametrize("encoded_control", ("%00", "%0A", "%1F", "%7F"))
def test_endpoint_rejects_controls_in_decoded_connection_identity_without_leaking_traceback(
    component: str,
    encoded_control: str,
) -> None:
    fragment = _secret_fragment(f"decoded-{component}")
    host = f"{fragment}{encoded_control}" if component == "host" else "db"
    database = f"{fragment}{encoded_control}" if component == "database" else "rqc_test_actual"
    raw = f"postgresql://runtime:secret@{host}:5432/{database}"

    with pytest.raises(PostgresAdminError, match="invalid PostgreSQL database URL") as failure:
        PostgresEndpoint.parse(raw)

    rendered = str(failure.getrepr(style="long"))
    assert failure.value.__cause__ is None
    assert fragment not in rendered


def test_endpoint_malformed_url_full_traceback_never_contains_raw_secret_fragments() -> None:
    fragments = (
        _secret_fragment("username"),
        _secret_fragment("password"),
        _secret_fragment("query"),
    )
    raw = f"postgresql://{fragments[0]}:{fragments[1]}@db:not-a-port/rqc_test_actual"
    raw += f"?application_name={fragments[2]}"

    with pytest.raises(PostgresAdminError, match="invalid PostgreSQL database URL") as failure:
        PostgresEndpoint.parse(raw)

    rendered = str(failure.getrepr(style="long"))
    assert failure.value.__cause__ is None
    for fragment in fragments:
        assert fragment not in rendered


@pytest.mark.parametrize("raw", ["sqlite:///tmp.db", "postgresql://db.internal"])
def test_endpoint_rejects_non_postgres_or_missing_database(raw: str) -> None:
    with pytest.raises(PostgresAdminError):
        PostgresEndpoint.parse(raw)


def test_admin_and_target_must_share_host_and_port() -> None:
    admin = PostgresEndpoint.parse("postgresql://u:p@db-a:5432/postgres")
    target = PostgresEndpoint.parse("postgresql://u:p@db-b:5432/chat_canary")

    with pytest.raises(PostgresAdminError, match="same PostgreSQL server"):
        require_same_server(admin, target)


def test_connect_admin_wraps_connection_errors_without_exposing_credentials(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fragment = _secret_fragment("connect-password")
    endpoint = PostgresEndpoint.parse(f"postgresql://runtime:{fragment}@db/postgres")

    def fail_connect(*_args: Any, **_kwargs: Any) -> None:
        raise OSError(f"connection failed with {fragment}")

    monkeypatch.setattr("psycopg.connect", fail_connect)
    with pytest.raises(PostgresAdminError, match="connect") as failure:
        connect_admin(endpoint)

    rendered = str(failure.getrepr(style="long"))
    assert failure.value.__cause__ is None
    assert fragment not in rendered


class _RecordingCursor:
    def __init__(self, owner: _RecordingConnection) -> None:
        self._owner = owner

    def __enter__(self) -> _RecordingCursor:
        return self

    def __exit__(self, *_exc_info: object) -> None:
        return None

    def execute(self, query: Any, params: Any = None) -> None:
        self._owner.executions.append((query, params))

    def fetchone(self) -> tuple[Any, ...] | None:
        return (self._owner.scalar,)


class _RecordingConnection:
    """Minimal psycopg-shaped connection that records executed statements."""

    def __init__(self) -> None:
        self.executions: list[tuple[Any, Any]] = []
        self.scalar: Any = 0
        # psycopg's Composable.as_string() reads `context.connection` for the encoding.
        self.connection = None

    def cursor(self) -> _RecordingCursor:
        return _RecordingCursor(self)


@pytest.fixture()
def recording_connection() -> _RecordingConnection:
    return _RecordingConnection()


def test_active_sessions_counts_only_target_client_backends(recording_connection) -> None:
    recording_connection.scalar = 2
    assert active_client_sessions(recording_connection, "chat_canary") == 2
    query, params = recording_connection.executions[-1]
    assert "pg_stat_activity" in str(query)
    assert "client backend" in str(query)
    assert params == ("chat_canary",)


def test_drop_and_create_use_composed_identifiers(recording_connection) -> None:
    drop_database(recording_connection, 'chat"unsafe')
    create_database(recording_connection, 'chat"unsafe', 'owner"unsafe')
    rendered = [
        query.as_string(recording_connection) for query, _ in recording_connection.executions
    ]
    assert rendered == [
        'DROP DATABASE IF EXISTS "chat""unsafe"',
        'CREATE DATABASE "chat""unsafe" OWNER "owner""unsafe"',
    ]
