"""One reviewed DDL snapshot of a migrated disposable PostgreSQL database.

CI uses pg_dump inside its PostgreSQL service container so client and server
versions agree. Local callers can use the same container or an installed pg_dump.
Ownership and ACLs are intentionally excluded; role enforcement has real PG tests.
"""

from __future__ import annotations

import argparse
import difflib
import os
import subprocess

import sqlalchemy as sa
from alembic import command
from alembic.config import Config

from tests.support.paths import REPO_ROOT
from tests.support.postgres import verify_disposable_postgres_database

SNAPSHOT = REPO_ROOT / "tests/fixtures/postgres-schema.sql"


def dump_schema(engine: sa.Engine) -> str:
    database = engine.url.database
    options = [
        "--schema-only",
        "--no-owner",
        "--no-privileges",
        # A fixed guard makes this test-only dump deterministic without rewriting SQL.
        "--restrict-key=RQCTestSchemaSnapshot",
        "--schema=admin",
        "--schema=content",
        "--schema=runtime",
        "--dbname",
        str(database),
    ]
    container = os.environ.get("RQC_PG_TEST_CONTAINER")
    if container:
        args = [
            "docker",
            "exec",
            container,
            "pg_dump",
            "--username",
            engine.url.username or "postgres",
            *options,
        ]
        env = None
    else:
        args = ["pg_dump", *options]
        env = dict(
            {key: value for key, value in os.environ.items() if not key.startswith("PG")},
            PGHOST=engine.url.host or "localhost",
            PGPORT=str(engine.url.port or 5432),
            PGUSER=engine.url.username or "postgres",
            PGPASSWORD=engine.url.password or "",
        )
    result = subprocess.run(args, env=env, capture_output=True, text=True, timeout=60)
    if result.returncode:
        raise RuntimeError(
            "pg_dump failed; use the test server's client version or set RQC_PG_TEST_CONTAINER"
        )
    # Preserve SQL verbatim: even blank lines and trailing spaces can be literal data
    # inside function bodies. Client/server versions are pinned in CI.
    if not any(line.startswith("CREATE TABLE ") for line in result.stdout.splitlines()):
        raise RuntimeError("pg_dump returned no application tables")
    # Only normalize blank lines after pg_dump's final guard, outside every SQL body.
    return result.stdout.rstrip("\n") + "\n"


def assert_schema_snapshot(engine: sa.Engine) -> None:
    expected = SNAPSHOT.read_text()
    actual = dump_schema(engine)
    diff = "".join(
        difflib.unified_diff(
            expected.splitlines(keepends=True),
            actual.splitlines(keepends=True),
            fromfile=str(SNAPSHOT.relative_to(REPO_ROOT)),
            tofile="migrated PostgreSQL",
        )
    )
    assert not diff, "Schema changed; review the DDL diff before updating the snapshot:\n" + diff


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--write", action="store_true", help="Explicitly replace the reviewed snapshot"
    )
    args = parser.parse_args()
    engine = sa.create_engine(os.environ["RQC_DATABASE_URL"])
    try:
        # Refuse application DBs before running migrations or writing the snapshot.
        verify_disposable_postgres_database(engine, os.environ)
        command.upgrade(Config(str(REPO_ROOT / "alembic.ini")), "head")
        if args.write:
            SNAPSHOT.parent.mkdir(parents=True, exist_ok=True)
            SNAPSHOT.write_text(dump_schema(engine))
            print(f"Review the change in {SNAPSHOT.relative_to(REPO_ROOT)}")
        else:
            assert_schema_snapshot(engine)
            print("PostgreSQL schema snapshot matches")
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
