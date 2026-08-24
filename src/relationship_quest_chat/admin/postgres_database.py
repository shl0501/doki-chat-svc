"""Safe primitives for PostgreSQL database administration.

Parsing keeps credentials out of log output, and every identifier reaching
administration SQL is composed via :mod:`psycopg.sql` rather than string
formatting.
"""

from __future__ import annotations

from dataclasses import dataclass

import psycopg
from psycopg import sql
from sqlalchemy.engine import URL, make_url

_SAFE_QUERY_PARAMETERS = frozenset(
    {
        "application_name",
        "channel_binding",
        "client_encoding",
        "connect_timeout",
        "fallback_application_name",
        "gssencmode",
        "gsslib",
        "keepalives",
        "keepalives_count",
        "keepalives_idle",
        "keepalives_interval",
        "krbsrvname",
        "requirepeer",
        "requiressl",
        "sslcert",
        "sslcompression",
        "sslcrl",
        "sslcrldir",
        "sslkey",
        "ssl_max_protocol_version",
        "ssl_min_protocol_version",
        "sslmode",
        "sslnegotiation",
        "sslrootcert",
        "sslsni",
        "tcp_user_timeout",
    }
)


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
            _ = url.port
        except Exception:  # noqa: BLE001 - any parse failure is a caller error
            raise PostgresAdminError("invalid PostgreSQL database URL") from None
        if backend != "postgresql" or not database:
            raise PostgresAdminError("a PostgreSQL URL with a database name is required")
        if host is not None and "," in host:
            raise PostgresAdminError("a single PostgreSQL server is required")
        if any(key not in _SAFE_QUERY_PARAMETERS for key in url.query):
            raise PostgresAdminError("PostgreSQL URL query parameters may not override identity")
        return cls(url)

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

    return psycopg.connect(endpoint.psycopg_dsn, autocommit=True)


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
