"""Isolated PostgreSQL gate: migrate, publish, verify, and run the pg contract lane.

The gate never touches a caller's application database. It creates one uniquely
named disposable database on the admin server, points every child command at it,
and drops it again even when a child command fails. No message, label, or
exception in this module renders a database URL, DSN, or credential.
"""

from __future__ import annotations

import os
import re
import secrets
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ElementTree
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

import psycopg

from scripts.db_ops.postgres_database import (
    PostgresAdminError,
    PostgresEndpoint,
    connect_admin,
    create_database,
    drop_database,
)

ADMIN_URL_VARIABLE = "RQC_PG_TEST_ADMIN_URL"
GATE_DATABASE_VARIABLE = "RQC_PG_TEST_DATABASE"
#: full(기본): 마이그레이션·콘텐츠 발행·검증 뒤 pg 테스트 전부.
#: release: 마이그레이션·콘텐츠 발행·검증만. CI가 DB 코드를 건드리지 않은 PR에 쓴다
#: (scripts/pg_gate_scope.sh). main push는 언제나 full이다.
SCOPE_VARIABLE = "RQC_PG_GATE_SCOPE"
GATE_SCOPES = ("full", "release")
DATABASE_PREFIX = "rqc_test_"
SAFE_TOKEN = re.compile(r"[a-z0-9]+")

GATE_COMMANDS: tuple[tuple[str, ...], ...] = (
    ("alembic", "upgrade", "head"),
    (sys.executable, "-m", "scripts.db_ops.content_release", "publish"),
    (sys.executable, "-m", "scripts.db_ops.content_release", "verify"),
)

CommandRunner = Callable[[Sequence[str], Mapping[str, str]], None]


class PostgresGateError(RuntimeError):
    """The isolated PostgreSQL gate could not run or did not prove what it claims."""


class PostgresGateCleanupError(PostgresGateError):
    """Cleanup failed, so a disposable database may still exist.

    When the gate body also failed, that original failure is the more useful
    diagnosis, so it is preserved on ``primary_error`` and in this exception's
    message rather than being discarded in favour of the cleanup failure.
    """

    def __init__(self, message: str, *, primary_error: BaseException | None = None) -> None:
        super().__init__(message)
        self.primary_error = primary_error


def _run_command(command: Sequence[str], env: Mapping[str, str]) -> None:
    subprocess.run(command, check=True, env=dict(env))


def require_createdb(connection: psycopg.Connection, username: str | None) -> None:
    """Fail before any DDL unless the admin role may create databases."""

    if not username:
        raise PostgresGateError("admin URL must include a PostgreSQL role")
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT rolcreatedb OR rolsuper FROM pg_roles WHERE rolname = %s",
            (username,),
        )
        row = cursor.fetchone()
    if row is None or row[0] is not True:
        raise PostgresGateError("PostgreSQL gate role must have CREATEDB")


def _suite_elements(root: ElementTree.Element) -> list[ElementTree.Element]:
    if root.tag == "testsuite":
        return [root]
    nested = list(root.iter("testsuite"))
    if nested:
        return nested
    if root.get("tests") is not None:
        return [root]
    return []


def _counter(element: ElementTree.Element, name: str) -> int:
    raw = element.get(name)
    if raw is None:
        return 0
    try:
        return int(raw)
    except ValueError as exc:
        raise PostgresGateError("JUnit report has a malformed counter") from exc


def assert_executed_without_skips(report: Path) -> None:
    """Prove the gate lane actually ran tests and skipped none of them."""

    try:
        root = ElementTree.parse(report).getroot()
    except (OSError, ElementTree.ParseError) as exc:
        raise PostgresGateError("JUnit report is missing or malformed") from exc

    suites = _suite_elements(root)
    if not suites:
        raise PostgresGateError("JUnit report contains no test suite")

    total = sum(_counter(suite, "tests") for suite in suites)
    skipped = sum(_counter(suite, "skipped") for suite in suites)
    failures = sum(_counter(suite, "failures") for suite in suites)
    errors = sum(_counter(suite, "errors") for suite in suites)
    if total <= 0:
        raise PostgresGateError("PostgreSQL gate executed no tests")
    if skipped:
        raise PostgresGateError(f"PostgreSQL gate skipped {skipped} test(s); it proves nothing")
    # The child pytest already fails the gate via a non-zero exit, so this is defence in
    # depth: the report must not claim a passing lane that recorded failures.
    if failures or errors:
        raise PostgresGateError(
            f"PostgreSQL gate recorded {failures} failure(s) and {errors} error(s)"
        )


def run_gate(
    environ: Mapping[str, str],
    *,
    run_command: CommandRunner | None = None,
    random_token: Callable[[], str] | None = None,
    connect: Callable[[PostgresEndpoint], Any] | None = None,
    create: Callable[[Any, str, str], None] | None = None,
    drop: Callable[[Any, str], None] | None = None,
) -> None:
    """Run the full gate against one disposable database and always clean it up.

    Collaborators default to None and resolve to this module's functions at call
    time, so tests substitute them by patching the module attributes.
    """

    run_command = run_command or _run_command
    random_token = random_token or (lambda: secrets.token_hex(6))
    connect = connect or connect_admin
    create = create or create_database
    drop = drop or drop_database

    try:
        raw_admin_url = environ[ADMIN_URL_VARIABLE]
    except KeyError as exc:
        raise PostgresGateError(f"{ADMIN_URL_VARIABLE} is required") from exc
    try:
        admin = PostgresEndpoint.parse(raw_admin_url)
    except PostgresAdminError as exc:
        raise PostgresGateError(str(exc)) from exc
    scope = environ.get(SCOPE_VARIABLE, "full")
    if scope not in GATE_SCOPES:
        raise PostgresGateError(f"{SCOPE_VARIABLE} must be one of: {', '.join(GATE_SCOPES)}")

    token = random_token()
    if SAFE_TOKEN.fullmatch(token) is None:
        raise PostgresGateError("generated database token is unsafe")
    database = f"{DATABASE_PREFIX}{token}"

    # Children resolve their engines through SQLAlchemy, so a bare postgresql:// admin
    # URL must be normalized or they would fall back to the default DBAPI.
    target_url = admin.url.set(drivername="postgresql+psycopg", database=database).render_as_string(
        hide_password=False
    )
    child_env = {
        key: value
        for key, value in environ.items()
        if not key.startswith("PG") and key != "RQC_ADMIN_DATABASE_URL"
    }
    # The gate is a local-shaped run against a disposable database: RQC_ENV has no
    # default, and alembic/content_release/pytest all parse settings. A caller that
    # sets it explicitly keeps its value.
    child_env.setdefault("RQC_ENV", "local")
    child_env.update(
        RQC_PG_TEST_DATABASE=database,
        RQC_DATABASE_URL=target_url,
        RQC_MIGRATION_DATABASE_URL=target_url,
        RQC_CONTENT_DATABASE_URL=target_url,
        # The default gate does not generate a separate Admin role, so the exact
        # gate-owned target replaces any ambient Admin application credential.
        RQC_ADMIN_DATABASE_URL=target_url,
    )

    primary_error: BaseException | None = None
    created = False
    try:
        with connect(admin) as connection:
            require_createdb(connection, admin.url.username)
            print(f"postgres gate: creating disposable database {database}")
            create(connection, database, admin.url.username or "postgres")
            created = True
        with tempfile.TemporaryDirectory(prefix="rqc-pg-gate-") as temporary:
            for command in GATE_COMMANDS:
                print(f"postgres gate: {' '.join(command)}")
                run_command(command, child_env)
            if scope == "release":
                print("postgres gate: release scope, pg tests skipped")
            else:
                report = Path(temporary) / "pytest.xml"
                print("postgres gate: pytest -m pg")
                run_command(
                    ("pytest", "-q", "-m", "pg", f"--junitxml={report}", "--durations=20"),
                    child_env,
                )
                assert_executed_without_skips(report)
    except BaseException as exc:  # noqa: BLE001 - Ctrl-C must still drop the database
        primary_error = exc

    # Only a database this call actually created may be dropped. Dropping
    # unconditionally would let a preflight rejection issue a DROP against a name the
    # gate never owned.
    if created:
        try:
            with connect(admin) as connection:
                print(f"postgres gate: dropping disposable database {database}")
                drop(connection, database)
        except Exception as cleanup_exc:
            message = f"temporary PostgreSQL database cleanup failed; {database} may remain"
            if primary_error is not None:
                message += " (the gate body had already failed)"
            error = PostgresGateCleanupError(message, primary_error=primary_error)
            # Chain cleanup onto the body failure so neither is lost: __cause__ is the
            # cleanup failure, and the original body failure stays on primary_error.
            raise error from cleanup_exc

    if primary_error is not None:
        if isinstance(primary_error, KeyboardInterrupt | SystemExit):
            raise primary_error
        raise PostgresGateError("PostgreSQL gate failed") from primary_error
    print(f"postgres gate: OK ({database} removed)")


def main(argv: Sequence[str] | None = None) -> int:
    if argv:
        print("postgres_gate takes no arguments", file=sys.stderr)
        return 2
    try:
        run_gate(os.environ)
    except PostgresGateError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
