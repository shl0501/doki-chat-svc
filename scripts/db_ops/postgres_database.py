"""Repository-only primitives for disposable PostgreSQL database administration.

Parsing keeps credentials out of log output, and every identifier reaching
administration SQL is composed via :mod:`psycopg.sql` rather than string
formatting.
"""

from __future__ import annotations

from dataclasses import dataclass

import psycopg
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict
from sqlalchemy.engine import URL, make_url

_SAFE_QUERY_PARAMETERS = frozenset(
    {
        "application_name",
        "client_encoding",
        "connect_timeout",
        "keepalives",
        "keepalives_count",
        "keepalives_idle",
        "keepalives_interval",
        "ssl_max_protocol_version",
        "ssl_min_protocol_version",
        "sslmode",
        "sslrootcert",
        "tcp_user_timeout",
    }
)


def _contains_control(value: str) -> bool:
    return any(ord(character) < 32 or ord(character) == 127 for character in value)


class PostgresAdminError(RuntimeError):
    """A destructive PostgreSQL administration precondition failed."""


@dataclass(frozen=True, slots=True)
class PostgresEndpoint:
    """A validated PostgreSQL URL with redaction and psycopg DSN rendering."""

    url: URL

    @classmethod
    def parse(cls, raw: str) -> PostgresEndpoint:
        try:
            url = make_url(raw)
            backend = url.get_backend_name()
            database = url.database
            host = url.host
            port = url.port
        except Exception:  # noqa: BLE001 - any parse failure is a caller error
            raise PostgresAdminError("invalid PostgreSQL database URL") from None
        if backend != "postgresql" or not database:
            raise PostgresAdminError("a PostgreSQL URL with a database name is required")
        if host is not None and "," in host:
            raise PostgresAdminError("a single PostgreSQL server is required")
        if any(key not in _SAFE_QUERY_PARAMETERS for key in url.query):
            raise PostgresAdminError("PostgreSQL URL query parameters may not override identity")
        if any(not isinstance(value, str) for value in url.query.values()):
            raise PostgresAdminError("PostgreSQL URL query parameters must have single values")

        canonical_host = host or "localhost"
        canonical_port = 5432 if port is None else port
        if not 1 <= canonical_port <= 65535:
            raise PostgresAdminError("invalid PostgreSQL database URL")
        canonical = url.set(host=canonical_host, port=canonical_port)

        try:
            components = (
                canonical.username,
                canonical.password,
                canonical.database,
                canonical.host,
                *canonical.query.keys(),
                *canonical.query.values(),
            )
            if any(
                _contains_control(component) for component in components if component is not None
            ):
                raise ValueError
            effective = conninfo_to_dict(
                canonical.set(drivername="postgresql").render_as_string(hide_password=False)
            )
            effective_host = effective.get("host")
            if (
                not effective_host
                or effective_host != canonical_host
                or effective_host.startswith("/")
                or "," in effective_host
                or effective.get("port") != str(canonical_port)
                or effective.get("dbname") != canonical.database
            ):
                raise ValueError
            decoded_values = (
                effective.get("user"),
                effective.get("password"),
                *(effective.get(key) for key in canonical.query),
            )
            if any(_contains_control(value) for value in decoded_values if value is not None):
                raise ValueError
        except Exception:  # noqa: BLE001 - bounded validation error must redact raw input
            raise PostgresAdminError("invalid PostgreSQL database URL") from None
        return cls(canonical)

    @property
    def host(self) -> str:
        return self.url.host or "localhost"

    @property
    def port(self) -> int:
        return self.url.port or 5432

    @property
    def database(self) -> str:
        assert self.url.database is not None
        return self.url.database

    @property
    def redacted(self) -> str:
        return self.url.render_as_string(hide_password=True)

    @property
    def psycopg_dsn(self) -> str:
        return self.url.set(drivername="postgresql").render_as_string(hide_password=False)


def require_same_server(admin: PostgresEndpoint, target: PostgresEndpoint) -> None:
    """Raise unless the admin and target endpoints address one server."""

    if (admin.host, admin.port) != (target.host, target.port):
        raise PostgresAdminError("admin and target must use the same PostgreSQL server")


def connect_admin(endpoint: PostgresEndpoint) -> psycopg.Connection:
    """Open an autocommit admin connection; DROP/CREATE cannot run in a transaction."""

    try:
        return psycopg.connect(endpoint.psycopg_dsn, autocommit=True)
    except Exception:  # noqa: BLE001 - libpq errors may include credential-bearing conninfo
        raise PostgresAdminError("could not connect to PostgreSQL admin server") from None


def active_client_sessions(connection: psycopg.Connection, database: str) -> int:
    """Count client backends currently connected to the named database."""

    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT count(*) FROM pg_stat_activity "
            "WHERE datname = %s AND backend_type = 'client backend'",
            (database,),
        )
        row = cursor.fetchone()
    assert row is not None
    return int(row[0])


def drop_database(connection: psycopg.Connection, database: str) -> None:
    """Drop the named database if it exists, quoting the identifier safely."""

    with connection.cursor() as cursor:
        cursor.execute(sql.SQL("DROP DATABASE IF EXISTS {}").format(sql.Identifier(database)))


def create_database(connection: psycopg.Connection, database: str, owner: str) -> None:
    """Create the named database owned by the named role, quoting both safely."""

    with connection.cursor() as cursor:
        cursor.execute(
            sql.SQL("CREATE DATABASE {} OWNER {}").format(
                sql.Identifier(database), sql.Identifier(owner)
            )
        )
