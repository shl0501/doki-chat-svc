# Backend PostgreSQL Reset and CI Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add a guarded canary database reset, an isolated PostgreSQL test gate, required backend GitHub Actions jobs, and migration-head documentation aligned with reset-only Alembic revision `0013_binary_chapter_outcome`.

**Architecture:** Keep local reset as Compose volume deletion, while canary reset uses a small PostgreSQL administration module plus a testable orchestration CLI. The PostgreSQL gate creates a unique temporary database from an admin DSN, runs migration/content/PG tests there, and removes it on every exit; GitHub Actions supplies a fresh PostgreSQL 17.6 service for that gate.

**Tech Stack:** Python 3.12, psycopg 3, SQLAlchemy URL parsing, Alembic, PostgreSQL 17.6, pytest 8, Bash, GitHub Actions, uv 0.11.28.

**Spec:** `docs/superpowers/specs/2026-08-21-backend-postgres-reset-and-ci-design.md`

## Global Constraints

- Preserve migration `0013_binary_chapter_outcome` and its strict non-empty-settlement rejection.
- Existing local and canary runs, settlements, content pins, and published content do not need preservation.
- Local reset is exactly Compose volume deletion and recreation; add no local confirmation program.
- Before local reset, `RQC_CHAT_IMAGE` must identify an image built from the current checkout.
- Canary reset accepts exact `RQC_DEPLOY_ENV=canary` only and must reject production before database mutation.
- Canary reset uses PostgreSQL DSNs and no Docker- or cloud-provider-specific database command.
- PostgreSQL tests must run against a newly created `rqc_test_<random>` database, never a caller's application database.
- GitHub Actions runs backend-only fast and PostgreSQL jobs for pull requests and pushes to `main`.
- Add no frontend, live LLM, safety, TTS, or media work.
- Never print complete DSNs, passwords, provider keys, or database credentials.
- Preserve unrelated modified and untracked files already present in the working tree.

## File Map

- Create `src/relationship_quest_chat/admin/__init__.py`: package boundary for destructive administrative operations; exports no runtime API.
- Create `src/relationship_quest_chat/admin/postgres_database.py`: parse and redact PostgreSQL endpoints, inspect active sessions, and create/drop databases with quoted identifiers.
- Create `src/relationship_quest_chat/admin/canary_reset.py`: validate canary-only settings and orchestrate reset, migration, content publication, and invariant checks.
- Create `scripts/chat_canary_reset.py`: thin argparse entry point calling the canary reset module.
- Create `scripts/postgres_gate.py`: own isolated test-database lifecycle, child gate commands, JUnit skip verification, and cleanup failure handling.
- Create `scripts/gate_postgres.sh`: stable local/CI entry point that runs `scripts/postgres_gate.py` in the uv environment.
- Create `tests/test_postgres_database_admin.py`: unit coverage for endpoint parsing, safety checks, identifier quoting, and active-session behavior.
- Create `tests/test_canary_reset.py`: unit coverage for canary configuration and ordered orchestration.
- Create `tests/test_postgres_gate.py`: unit coverage for isolated naming, command environment, JUnit checks, and cleanup behavior.
- Modify `tests/test_fresh_migration_path.py`: add the real PostgreSQL `0012` non-empty settlement rejection test.
- Create `.github/workflows/backend.yml`: independent `backend-fast` and `backend-postgres` jobs.
- Create `tests/test_backend_ci_contract.py`: lock workflow triggers, pinned actions, PostgreSQL version, and backend-only commands.
- Modify `tests/test_chat_svc_contract_docs.py`: lock current migration-head and reset-policy documentation.
- Modify `README.md`, `docs/deployment/chat-svc-schema.md`, `docs/deployment/chat-svc-schema.html`, `docs/deployment/chat-svc-docker.md`, `docs/runbooks/chat-svc-deploy-rollback.md`, and `docs/runbooks/chat-db-backup-restore.md`: align operational documentation with `0013` and the three reset paths.

---

### Task 1: PostgreSQL Administration Primitives

**Files:**
- Create: `src/relationship_quest_chat/admin/__init__.py`
- Create: `src/relationship_quest_chat/admin/postgres_database.py`
- Create: `tests/test_postgres_database_admin.py`

**Interfaces:**
- Consumes: SQLAlchemy `make_url()` for parsing `postgresql` and `postgresql+psycopg` URLs; psycopg `Connection` and `sql.Identifier` for administration SQL.
- Produces: `PostgresEndpoint.parse(raw: str) -> PostgresEndpoint`, `require_same_server(admin, target) -> None`, `connect_admin(endpoint) -> psycopg.Connection`, `active_client_sessions(connection, database: str) -> int`, `drop_database(connection, database: str) -> None`, and `create_database(connection, database: str, owner: str) -> None`.

- [ ] **Step 1: Write endpoint parsing and redaction tests**

Create `tests/test_postgres_database_admin.py` with:

```python
from __future__ import annotations

import pytest

from relationship_quest_chat.admin.postgres_database import (
    PostgresAdminError,
    PostgresEndpoint,
    require_same_server,
)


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


@pytest.mark.parametrize("raw", ["sqlite:///tmp.db", "postgresql://db.internal"])
def test_endpoint_rejects_non_postgres_or_missing_database(raw: str) -> None:
    with pytest.raises(PostgresAdminError):
        PostgresEndpoint.parse(raw)


def test_admin_and_target_must_share_host_and_port() -> None:
    admin = PostgresEndpoint.parse("postgresql://u:p@db-a:5432/postgres")
    target = PostgresEndpoint.parse("postgresql://u:p@db-b:5432/chat_canary")

    with pytest.raises(PostgresAdminError, match="same PostgreSQL server"):
        require_same_server(admin, target)
```

- [ ] **Step 2: Run the focused tests and verify the import fails**

Run:

```bash
uv run pytest -q tests/test_postgres_database_admin.py
```

Expected: collection fails with `ModuleNotFoundError: relationship_quest_chat.admin`.

- [ ] **Step 3: Implement endpoint parsing and redaction**

Create `src/relationship_quest_chat/admin/__init__.py` containing only a module docstring. Create `postgres_database.py` with this public shape:

```python
from __future__ import annotations

from dataclasses import dataclass

import psycopg
from psycopg import sql
from sqlalchemy.engine import URL, make_url


class PostgresAdminError(RuntimeError):
    """A destructive PostgreSQL administration precondition failed."""


@dataclass(frozen=True, slots=True)
class PostgresEndpoint:
    url: URL

    @classmethod
    def parse(cls, raw: str) -> "PostgresEndpoint":
        try:
            url = make_url(raw)
        except Exception as exc:
            raise PostgresAdminError("invalid PostgreSQL database URL") from exc
        if url.get_backend_name() != "postgresql" or not url.database:
            raise PostgresAdminError("a PostgreSQL URL with a database name is required")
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
        return self.url.set(drivername="postgresql").render_as_string(
            hide_password=False
        )


def require_same_server(admin: PostgresEndpoint, target: PostgresEndpoint) -> None:
    if (admin.host, admin.port) != (target.host, target.port):
        raise PostgresAdminError("admin and target must use the same PostgreSQL server")
```

- [ ] **Step 4: Add fake-connection tests for safe administration SQL**

Extend `tests/test_postgres_database_admin.py` with a recording cursor/connection and these assertions:

```python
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
    rendered = [query.as_string(recording_connection) for query, _ in recording_connection.executions]
    assert rendered == [
        'DROP DATABASE IF EXISTS "chat""unsafe"',
        'CREATE DATABASE "chat""unsafe" OWNER "owner""unsafe"',
    ]
```

The fake must implement the cursor context manager and `execute`; do not assert against hand-built SQL strings in production code.

- [ ] **Step 5: Implement connection and administration functions**

Add:

```python
def connect_admin(endpoint: PostgresEndpoint) -> psycopg.Connection:
    connection = psycopg.connect(endpoint.psycopg_dsn, autocommit=True)
    return connection


def active_client_sessions(connection: psycopg.Connection, database: str) -> int:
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
    with connection.cursor() as cursor:
        cursor.execute(sql.SQL("DROP DATABASE IF EXISTS {}").format(sql.Identifier(database)))


def create_database(connection: psycopg.Connection, database: str, owner: str) -> None:
    with connection.cursor() as cursor:
        cursor.execute(
            sql.SQL("CREATE DATABASE {} OWNER {}").format(
                sql.Identifier(database), sql.Identifier(owner)
            )
        )
```

- [ ] **Step 6: Run focused tests and lint**

Run:

```bash
uv run pytest -q tests/test_postgres_database_admin.py
uv run ruff check src/relationship_quest_chat/admin tests/test_postgres_database_admin.py
```

Expected: all tests pass and Ruff reports no findings.

- [ ] **Step 7: Commit the administration primitive**

```bash
git add src/relationship_quest_chat/admin tests/test_postgres_database_admin.py
git commit -m "feat(admin): add safe postgres database operations"
```

---

### Task 2: Canary Reset Orchestration

**Files:**
- Create: `src/relationship_quest_chat/admin/canary_reset.py`
- Create: `scripts/chat_canary_reset.py`
- Create: `tests/test_canary_reset.py`

**Interfaces:**
- Consumes: Task 1's endpoint and administration functions.
- Produces: `CanaryResetSettings.from_env(environ, confirm_database)`, `reset_canary(settings, *, connect, run_command) -> None`, and `main(argv=None) -> int`.

- [ ] **Step 1: Write canary configuration safety tests**

Create `tests/test_canary_reset.py` with:

```python
from __future__ import annotations

import pytest

from relationship_quest_chat.admin.canary_reset import (
    CanaryResetError,
    CanaryResetSettings,
)


BASE_ENV = {
    "RQC_DEPLOY_ENV": "canary",
    "RQC_CANARY_ADMIN_DATABASE_URL": "postgresql://admin:secret@db:5432/postgres",
    "RQC_DATABASE_URL": "postgresql+psycopg://runtime:secret@db:5432/chat_canary",
    "RQC_CANARY_DATABASE_OWNER": "runtime",
}


@pytest.mark.parametrize("value", [None, "", "local", "production", "CANARY"])
def test_settings_reject_every_non_exact_canary_environment(value: str | None) -> None:
    env = dict(BASE_ENV)
    if value is None:
        env.pop("RQC_DEPLOY_ENV")
    else:
        env["RQC_DEPLOY_ENV"] = value
    with pytest.raises(CanaryResetError, match="exact RQC_DEPLOY_ENV=canary"):
        CanaryResetSettings.from_env(env, confirm_database="chat_canary")


def test_settings_require_exact_confirmation_name() -> None:
    with pytest.raises(CanaryResetError, match="confirmation database name"):
        CanaryResetSettings.from_env(BASE_ENV, confirm_database="other")


@pytest.mark.parametrize("database", ["postgres", "template0", "template1"])
def test_settings_reject_system_database(database: str) -> None:
    env = dict(BASE_ENV, RQC_DATABASE_URL=f"postgresql://u:p@db:5432/{database}")
    with pytest.raises(CanaryResetError, match="system database"):
        CanaryResetSettings.from_env(env, confirm_database=database)
```

- [ ] **Step 2: Run the focused tests and verify they fail**

Run:

```bash
uv run pytest -q tests/test_canary_reset.py
```

Expected: collection fails because `canary_reset` does not exist.

- [ ] **Step 3: Implement immutable canary settings**

Create `src/relationship_quest_chat/admin/canary_reset.py` with:

```python
from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
import os
import subprocess

from relationship_quest_chat.admin.postgres_database import (
    PostgresAdminError,
    PostgresEndpoint,
    require_same_server,
)


class CanaryResetError(RuntimeError):
    """The canary reset is unsafe or failed verification."""


@dataclass(frozen=True, slots=True)
class CanaryResetSettings:
    admin: PostgresEndpoint
    target: PostgresEndpoint
    owner: str

    @classmethod
    def from_env(
        cls, environ: Mapping[str, str], *, confirm_database: str
    ) -> "CanaryResetSettings":
        if environ.get("RQC_DEPLOY_ENV") != "canary":
            raise CanaryResetError("reset requires exact RQC_DEPLOY_ENV=canary")
        try:
            admin = PostgresEndpoint.parse(environ["RQC_CANARY_ADMIN_DATABASE_URL"])
            target = PostgresEndpoint.parse(environ["RQC_DATABASE_URL"])
            owner = environ["RQC_CANARY_DATABASE_OWNER"].strip()
        except (KeyError, PostgresAdminError) as exc:
            raise CanaryResetError("canary reset database configuration is invalid") from exc
        if not owner:
            raise CanaryResetError("RQC_CANARY_DATABASE_OWNER is required")
        if target.database in {"postgres", "template0", "template1"}:
            raise CanaryResetError("refusing to reset a PostgreSQL system database")
        if confirm_database != target.database:
            raise CanaryResetError("confirmation database name does not match target")
        try:
            require_same_server(admin, target)
        except PostgresAdminError as exc:
            raise CanaryResetError(str(exc)) from exc
        return cls(admin=admin, target=target, owner=owner)
```

- [ ] **Step 4: Write ordered orchestration and failure tests**

Add fakes that record database operations and child commands, then add:

```python
def test_reset_refuses_active_target_connections(settings, fake_dependencies) -> None:
    fake_dependencies.sessions = 1
    with pytest.raises(CanaryResetError, match="active client session"):
        reset_canary(settings, **fake_dependencies.kwargs())
    assert fake_dependencies.operations == ["connect", "sessions"]


def test_reset_runs_destructive_and_bootstrap_steps_in_order(settings, fake_dependencies) -> None:
    reset_canary(settings, **fake_dependencies.kwargs())
    assert fake_dependencies.operations == [
        "connect", "sessions", "drop", "create", "migrate", "publish", "verify", "invariants"
    ]
    for command, env in fake_dependencies.commands:
        assert env["RQC_DATABASE_URL"].endswith("/chat_canary")
        assert env["RQC_MIGRATION_DATABASE_URL"].endswith("/chat_canary")
        assert env["RQC_CONTENT_DATABASE_URL"].endswith("/chat_canary")


@pytest.mark.parametrize("failed_operation", ["migrate", "publish", "verify", "invariants"])
def test_reset_stops_after_the_first_failed_stage(
    settings, fake_dependencies, failed_operation: str
) -> None:
    fake_dependencies.fail_at = failed_operation
    with pytest.raises(CanaryResetError):
        reset_canary(settings, **fake_dependencies.kwargs())
    assert fake_dependencies.operations[-1] == failed_operation
```

- [ ] **Step 5: Implement orchestration and invariant verification**

Use dependency injection for tests and real defaults for CLI execution:

```python
CommandRunner = Callable[[Sequence[str], Mapping[str, str]], None]


def _run_command(command: Sequence[str], env: Mapping[str, str]) -> None:
    subprocess.run(command, check=True, env=dict(env))


def reset_canary(
    settings: CanaryResetSettings,
    *,
    connect=connect_admin,
    sessions=active_client_sessions,
    drop=drop_database,
    create=create_database,
    run_command: CommandRunner = _run_command,
    verify_invariants=_verify_invariants,
) -> None:
    try:
        with connect(settings.admin) as connection:
            if sessions(connection, settings.target.database):
                raise CanaryResetError(
                    "target database still has active client sessions; stop API and workers"
                )
            drop(connection, settings.target.database)
            create(connection, settings.target.database, settings.owner)
        env = dict(os.environ)
        target_url = settings.target.url.render_as_string(hide_password=False)
        env.update(
            RQC_DATABASE_URL=target_url,
            RQC_MIGRATION_DATABASE_URL=target_url,
            RQC_CONTENT_DATABASE_URL=target_url,
        )
        run_command(("alembic", "upgrade", "head"), env)
        run_command(("relationship-quest-content", "publish"), env)
        run_command(("relationship-quest-content", "verify"), env)
        verify_invariants(target_url)
    except CanaryResetError:
        raise
    except Exception as exc:
        raise CanaryResetError("canary database reset failed; traffic must remain stopped") from exc
```

`_verify_invariants(target_url)` creates a short-lived SQLAlchemy engine and asserts:

```sql
SELECT version_num FROM alembic_version = '0013_binary_chapter_outcome'
SELECT count(*) FROM runtime.settlements = 0
SELECT count(*) FROM content.content_pointers WHERE kind = 'quest' AND state = 'ACTIVE' > 0
```

Dispose the engine in `finally` and report only invariant names, never the URL.

- [ ] **Step 6: Add and test the thin CLI**

Create `scripts/chat_canary_reset.py`:

```python
from __future__ import annotations

import argparse
import os
import sys

from relationship_quest_chat.admin.canary_reset import (
    CanaryResetError,
    CanaryResetSettings,
    reset_canary,
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--confirm-destructive-reset", required=True, metavar="DATABASE")
    args = parser.parse_args(argv)
    try:
        settings = CanaryResetSettings.from_env(
            os.environ, confirm_database=args.confirm_destructive_reset
        )
        reset_canary(settings)
    except CanaryResetError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    print(f"canary database reset complete: {settings.target.database}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
```

Test `main()` by monkeypatching settings and reset functions. Assert success returns 0, failure returns 1, and captured output never contains `secret`.

- [ ] **Step 7: Run focused tests and lint**

```bash
uv run pytest -q tests/test_postgres_database_admin.py tests/test_canary_reset.py
uv run ruff check src/relationship_quest_chat/admin scripts/chat_canary_reset.py tests/test_canary_reset.py
```

Expected: all tests pass with no lint findings.

- [ ] **Step 8: Commit the canary reset**

```bash
git add src/relationship_quest_chat/admin/canary_reset.py scripts/chat_canary_reset.py tests/test_canary_reset.py
git commit -m "feat(admin): add guarded canary database reset"
```

---

### Task 3: Isolated PostgreSQL Gate

**Files:**
- Create: `scripts/postgres_gate.py`
- Create: `scripts/gate_postgres.sh`
- Create: `tests/test_postgres_gate.py`
- Modify: `tests/test_fresh_migration_path.py`

**Interfaces:**
- Consumes: Task 1's PostgreSQL endpoint and create/drop functions.
- Produces: `run_gate(environ: Mapping[str, str], *, run_command, random_token) -> None`, JUnit verification with zero skipped tests, and executable `scripts/gate_postgres.sh`.

- [ ] **Step 1: Write isolated lifecycle tests**

Create `tests/test_postgres_gate.py` and import `scripts.postgres_gate`. Add fakes and:

```python
def test_gate_creates_unique_database_and_never_uses_caller_application_url(fake_gate) -> None:
    env = {
        "RQC_PG_TEST_ADMIN_URL": "postgresql://admin:secret@db:5432/postgres",
        "RQC_DATABASE_URL": "postgresql://runtime:secret@db:5432/do_not_touch",
    }
    run_gate(env, run_command=fake_gate.run, random_token=lambda: "abc123")

    assert fake_gate.created == [("rqc_test_abc123", "admin")]
    assert fake_gate.dropped == ["rqc_test_abc123"]
    assert all(
        child_env["RQC_DATABASE_URL"].endswith("/rqc_test_abc123")
        for _, child_env in fake_gate.commands
    )
    assert all("do_not_touch" not in child_env["RQC_DATABASE_URL"] for _, child_env in fake_gate.commands)


def test_gate_drops_temporary_database_after_command_failure(fake_gate) -> None:
    fake_gate.fail_command = ("alembic", "upgrade", "head")
    with pytest.raises(PostgresGateError):
        run_gate(fake_gate.env, run_command=fake_gate.run, random_token=lambda: "failed")
    assert fake_gate.dropped == ["rqc_test_failed"]


def test_cleanup_failure_makes_a_successful_gate_fail(fake_gate) -> None:
    fake_gate.fail_drop = True
    with pytest.raises(PostgresGateError, match="cleanup"):
        run_gate(fake_gate.env, run_command=fake_gate.run, random_token=lambda: "leaked")
```

- [ ] **Step 2: Run the test and verify the module is missing**

```bash
uv run pytest -q tests/test_postgres_gate.py
```

Expected: collection fails because `scripts.postgres_gate` does not exist.

- [ ] **Step 3: Implement gate lifecycle and exact child commands**

Create `scripts/postgres_gate.py` with:

```python
GATE_COMMANDS = (
    ("alembic", "upgrade", "head"),
    ("relationship-quest-content", "publish"),
    ("relationship-quest-content", "verify"),
)


def run_gate(
    environ: Mapping[str, str],
    *,
    run_command=_run_command,
    random_token=lambda: secrets.token_hex(6),
    connect=connect_admin,
    create=create_database,
    drop=drop_database,
) -> None:
    admin = PostgresEndpoint.parse(environ["RQC_PG_TEST_ADMIN_URL"])
    token = random_token()
    if re.fullmatch(r"[a-z0-9]+", token) is None:
        raise PostgresGateError("generated database token is unsafe")
    database = f"rqc_test_{token}"
    target = admin.url.set(database=database)
    child_env = dict(environ)
    target_url = target.render_as_string(hide_password=False)
    child_env.update(
        RQC_DATABASE_URL=target_url,
        RQC_MIGRATION_DATABASE_URL=target_url,
        RQC_CONTENT_DATABASE_URL=target_url,
    )
    primary_error: Exception | None = None
    try:
        with connect(admin) as connection:
            require_createdb(connection, admin.url.username)
            create(connection, database, admin.url.username or "postgres")
        with tempfile.TemporaryDirectory(prefix="rqc-pg-gate-") as temporary:
            for command in GATE_COMMANDS:
                run_command(command, child_env)
            report = Path(temporary) / "pytest.xml"
            run_command(
                ("pytest", "-q", "-m", "pg", f"--junitxml={report}"), child_env
            )
            assert_executed_without_skips(report)
    except Exception as exc:
        primary_error = exc
    try:
        with connect(admin) as connection:
            drop(connection, database)
    except Exception as cleanup_exc:
        raise PostgresGateError("temporary PostgreSQL database cleanup failed") from cleanup_exc
    if primary_error is not None:
        raise PostgresGateError("PostgreSQL gate failed") from primary_error
```

Implement the preflight called above as:

```python
def require_createdb(connection: psycopg.Connection, username: str | None) -> None:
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
```

Add one focused fake-connection test for a false result and assert no database is created.

- [ ] **Step 4: Add JUnit zero-skip tests and implementation**

Add tests that write minimal XML reports:

```python
def test_junit_report_requires_at_least_one_test_and_zero_skips(tmp_path: Path) -> None:
    report = tmp_path / "pytest.xml"
    report.write_text('<testsuites tests="167" failures="0" errors="0" skipped="0"/>')
    assert_executed_without_skips(report)


@pytest.mark.parametrize(
    "xml",
    [
        '<testsuites tests="0" failures="0" errors="0" skipped="0"/>',
        '<testsuites tests="167" failures="0" errors="0" skipped="1"/>',
    ],
)
def test_junit_report_rejects_empty_or_skipped_gate(tmp_path: Path, xml: str) -> None:
    report = tmp_path / "pytest.xml"
    report.write_text(xml)
    with pytest.raises(PostgresGateError):
        assert_executed_without_skips(report)
```

Implement parsing with `xml.etree.ElementTree`. If the root is `testsuite`, inspect that one element; otherwise collect every descendant `testsuite`. Sum each suite's `tests` and `skipped` attributes. Reject malformed XML, a missing suite, zero tests, or any skip.

- [ ] **Step 5: Add the stable shell entry point**

Create executable `scripts/gate_postgres.sh`:

```bash
#!/usr/bin/env bash
# Isolated PostgreSQL migration, content, and contract-test lane.
set -Eeuo pipefail
cd "$(dirname "$0")/.."
: "${RQC_PG_TEST_ADMIN_URL:?set RQC_PG_TEST_ADMIN_URL to a disposable-test admin DSN}"
uv run python scripts/postgres_gate.py
```

Run `chmod +x scripts/gate_postgres.sh`. `postgres_gate.py`'s `main()` prints only phase labels and sanitized database names.

- [ ] **Step 6: Add a real PostgreSQL rejection regression**

Extend `tests/test_fresh_migration_path.py` with a test that creates its own isolated database through the existing `fresh_database` fixture, upgrades to `0012_prompt_frame_kind`, and inserts this minimum graph:

```python
config = Config(str(_REPO_ROOT / "alembic.ini"))
command.upgrade(config, "0012_prompt_frame_kind")
with fresh_database.begin() as conn:
    conn.execute(
        sa.text(
            "INSERT INTO content.content_releases (id, manifest_hash, published_by) "
            "VALUES ('release-before-binary', repeat('0', 64), 'test')"
        )
    )
    conn.execute(
        sa.text(
            "INSERT INTO runtime.quest_playthroughs "
            "(id, user_id, character_id, content_release_id) VALUES "
            "('playthrough-before-binary', 'user', 'character', 'release-before-binary')"
        )
    )
    conn.execute(
        sa.text(
            "INSERT INTO runtime.chapter_runs "
            "(id, playthrough_id, chapter_id, content_release_id) VALUES "
            "('run-before-binary', 'playthrough-before-binary', 'chapter', "
            "'release-before-binary')"
        )
    )
    conn.execute(
        sa.text(
            "INSERT INTO runtime.settlements "
            "(run_id, outcome, character_act, hold_reason, axes_snapshot, "
            "decision_digest, rules_version, metrics_version, payload) VALUES "
            "('run-before-binary', 'HOLD', 'DEFER', 'HOLD_READINESS', "
            "'{}'::jsonb, repeat('1', 64), 'rules-v1', 'metrics-v1', '{}'::jsonb)"
        )
    )
```

Then assert:

```python
with pytest.raises(RuntimeError, match="requires an empty runtime.settlements table"):
    command.upgrade(config, "0013_binary_chapter_outcome")

with fresh_database.connect() as conn:
    assert conn.execute(sa.text("SELECT version_num FROM alembic_version")).scalar_one() == (
        "0012_prompt_frame_kind"
    )
```

Do not modify the shared `pg_engine` database.

- [ ] **Step 7: Run unit and real isolated PostgreSQL gates**

First run unit coverage:

```bash
uv run pytest -q tests/test_postgres_database_admin.py tests/test_postgres_gate.py
uv run ruff check scripts/postgres_gate.py tests/test_postgres_gate.py tests/test_fresh_migration_path.py
```

Then use the existing local PostgreSQL only as an admin server; the gate creates and removes its own database:

```bash
RQC_PG_TEST_ADMIN_URL='postgresql+psycopg://rqc:rqc-local-only@localhost:54329/postgres' \
  scripts/gate_postgres.sh
```

Expected: migration, publish, verify, and all selected PG tests pass with zero skips; the temporary database is absent afterward.

- [ ] **Step 8: Commit the PostgreSQL gate**

```bash
git add scripts/postgres_gate.py scripts/gate_postgres.sh tests/test_postgres_gate.py tests/test_fresh_migration_path.py
git commit -m "ci: add isolated postgres backend gate"
```

---

### Task 4: Backend GitHub Actions Workflow

**Files:**
- Create: `.github/workflows/backend.yml`
- Create: `tests/test_backend_ci_contract.py`

**Interfaces:**
- Consumes: existing `scripts/gate_all.sh` and Task 3's `scripts/gate_postgres.sh`.
- Produces: `backend-fast` and `backend-postgres` checks on pull requests and `main` pushes.

- [ ] **Step 1: Write the workflow contract test**

Create `tests/test_backend_ci_contract.py`:

```python
from pathlib import Path


WORKFLOW = Path(__file__).parents[1] / ".github/workflows/backend.yml"


def test_backend_workflow_has_fast_and_postgres_jobs() -> None:
    text = WORKFLOW.read_text(encoding="utf-8")
    assert "pull_request:" in text
    assert "push:" in text and "main" in text
    assert "backend-fast:" in text
    assert "backend-postgres:" in text
    assert "scripts/gate_all.sh" in text
    assert "scripts/gate_postgres.sh" in text
    assert "postgres:17.6-alpine@sha256:" in text
    assert "RQC_PG_TEST_ADMIN_URL" in text


def test_backend_workflow_is_backend_only_and_pins_actions() -> None:
    text = WORKFLOW.read_text(encoding="utf-8")
    assert "npm " not in text
    assert "GEMINI_API_KEY" not in text
    assert "OPENAI_API_KEY" not in text
    assert "actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1" in text
    assert "astral-sh/setup-uv@c771a70e6277c0a99b617c7a806ffedaca235ff9" in text
```

- [ ] **Step 2: Run the focused test and verify the workflow is missing**

```bash
uv run pytest -q tests/test_backend_ci_contract.py
```

Expected: `FileNotFoundError` for `.github/workflows/backend.yml`.

- [ ] **Step 3: Create the pinned backend workflow**

Create `.github/workflows/backend.yml`:

```yaml
name: backend

on:
  pull_request:
  push:
    branches: [main]

permissions:
  contents: read

jobs:
  backend-fast:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1
      - uses: astral-sh/setup-uv@c771a70e6277c0a99b617c7a806ffedaca235ff9 # v9.0.0
        with:
          version: "0.11.28"
          enable-cache: true
      - run: uv sync --frozen
      - run: scripts/gate_all.sh

  backend-postgres:
    runs-on: ubuntu-latest
    services:
      postgres:
        image: postgres:17.6-alpine@sha256:ef257d85f76e48da1c64832459b59fcaba1a4dac97bf5d7450c77753542eee94
        env:
          POSTGRES_USER: postgres
          POSTGRES_PASSWORD: postgres-ci-only
          POSTGRES_DB: postgres
        ports:
          - 5432:5432
        options: >-
          --health-cmd "pg_isready -U postgres -d postgres"
          --health-interval 2s
          --health-timeout 3s
          --health-retries 30
    env:
      RQC_PG_TEST_ADMIN_URL: postgresql+psycopg://postgres:postgres-ci-only@127.0.0.1:5432/postgres
    steps:
      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1
      - uses: astral-sh/setup-uv@c771a70e6277c0a99b617c7a806ffedaca235ff9 # v9.0.0
        with:
          version: "0.11.28"
          enable-cache: true
      - run: uv sync --frozen
      - run: scripts/gate_postgres.sh
```

The action SHAs and uv pin follow the current official uv GitHub Actions guidance and the repository's Docker uv version.

- [ ] **Step 4: Run contract, lint, and Compose structure checks**

```bash
uv run pytest -q tests/test_backend_ci_contract.py
uv run ruff check tests/test_backend_ci_contract.py
docker compose -f compose.yaml -f compose.local.yaml config --quiet
```

Expected: all commands exit zero.

- [ ] **Step 5: Commit the workflow**

```bash
git add .github/workflows/backend.yml tests/test_backend_ci_contract.py
git commit -m "ci: run backend fast and postgres gates"
```

---

### Task 5: Operational Documentation and Contract Locks

**Files:**
- Modify: `README.md`
- Modify: `docs/deployment/chat-svc-schema.md`
- Modify: `docs/deployment/chat-svc-schema.html`
- Modify: `docs/deployment/chat-svc-docker.md`
- Modify: `docs/runbooks/chat-svc-deploy-rollback.md`
- Modify: `docs/runbooks/chat-db-backup-restore.md`
- Modify: `tests/test_chat_svc_contract_docs.py`

**Interfaces:**
- Consumes: Tasks 2-4 command names and environment contracts.
- Produces: one authoritative current-head/reset story locked by serving tests.

- [ ] **Step 1: Add failing current-head and reset-policy tests**

Append to `tests/test_chat_svc_contract_docs.py`:

```python
CURRENT_OPERATIONAL_DOCS = (
    REPO / "README.md",
    REPO / "docs/deployment/chat-svc-schema.md",
    REPO / "docs/deployment/chat-svc-schema.html",
    REPO / "docs/deployment/chat-svc-docker.md",
    REPO / "docs/runbooks/chat-svc-deploy-rollback.md",
    REPO / "docs/runbooks/chat-db-backup-restore.md",
)


def test_operational_docs_identify_binary_outcome_migration_head() -> None:
    for path in CURRENT_OPERATIONAL_DOCS[:3]:
        text = path.read_text(encoding="utf-8")
        assert "0013_binary_chapter_outcome" in text
        assert "head 0010" not in text
        assert "0010_opening_dialogue`다" not in text


def test_operational_docs_separate_local_canary_and_production_reset() -> None:
    combined = "\n".join(path.read_text(encoding="utf-8") for path in CURRENT_OPERATIONAL_DOCS)
    assert "docker compose -f compose.yaml -f compose.local.yaml down -v" in combined
    assert "scripts/chat_canary_reset.py" in combined
    assert "--confirm-destructive-reset" in combined
    assert "RQC_DEPLOY_ENV=canary" in combined
    assert "production" in combined.lower()
    assert "자동" in combined and "거부" in combined


def test_deploy_docs_require_postgres_gate_and_content_verify() -> None:
    deploy = (REPO / "docs/runbooks/chat-svc-deploy-rollback.md").read_text(encoding="utf-8")
    assert "scripts/gate_postgres.sh" in deploy
    assert "relationship-quest-content verify" in deploy
```

- [ ] **Step 2: Run the focused test and verify stale-head failures**

```bash
uv run pytest -q tests/test_chat_svc_contract_docs.py
```

Expected: new assertions fail because README and schema docs still identify `0010`.

- [ ] **Step 3: Update README and schema documentation**

Make these exact semantic changes:

- Replace README's process-row head with `0013_binary_chapter_outcome`.
- Replace README's `0001...0010` migration range with `0001...0013`.
- Add a local reset block using `down -v` followed by `up -d chat-api chat-worker chat-generation-worker`.
- Immediately before that block, require building the current checkout into the `RQC_CHAT_IMAGE` tag.
- Replace schema Markdown and HTML head labels with `0013_binary_chapter_outcome`.
- Document `runtime.settlements.failure_reason` and the `PASS | FAIL` check constraint in both schema formats.
- Keep Markdown authoritative and make the HTML mirror state the same revision and field names.

- [ ] **Step 4: Update deployment and rollback procedures**

In `chat-svc-docker.md`, add separate subsections:

```text
Local reset: build the current RQC_CHAT_IMAGE, Compose down -v, then up -d.
Canary reset: stop API/workers, set the four required variables, run
uv run python scripts/chat_canary_reset.py --confirm-destructive-reset "$DATABASE_NAME",
then restart and check /ready.
Production: the reset command is forbidden; ordinary deployments keep the existing
migrate -> publish -> ready chain.
```

In `chat-svc-deploy-rollback.md`:

- Require both `scripts/gate_all.sh` and `scripts/gate_postgres.sh` before deployment.
- Add a one-time `0013` canary reset section before the ordinary additive deployment section.
- State that traffic and both workers stop before canary reset.
- State that an `0012` backup can only be restored with the prior image/content tree.
- Keep migration downgrade forbidden as the default rollback path.

In `chat-db-backup-restore.md`, state that an `0012` backup is an optional old-release rollback artifact and cannot be attached to the `0013` application.

- [ ] **Step 5: Run documentation contract tests and residual scans**

```bash
uv run pytest -q tests/test_chat_svc_contract_docs.py tests/test_binary_outcome_migration.py
rg -n 'head 0010|0010_opening_dialogue`다|Alembic head는 <code>0010</code>' \
  README.md docs/deployment docs/runbooks
```

Expected: tests pass and `rg` returns no matches.

- [ ] **Step 6: Run all backend verification**

```bash
scripts/gate_all.sh
RQC_PG_TEST_ADMIN_URL='postgresql+psycopg://rqc:rqc-local-only@localhost:54329/postgres' \
  scripts/gate_postgres.sh
docker compose -f compose.yaml -f compose.local.yaml config --quiet
git diff --check
```

Expected: fast and PostgreSQL gates pass, PostgreSQL reports zero skips, Compose config is valid, and Git reports no whitespace errors.

- [ ] **Step 7: Exercise the authorized local destructive reset**

Record the current local stack only for diagnostic output, then execute the approved destructive reset:

```bash
docker build -f docker/chat-svc.Dockerfile -t relationship-quest-chat:local .
docker compose -f compose.yaml -f compose.local.yaml down -v
docker compose -f compose.yaml -f compose.local.yaml up -d chat-api chat-worker chat-generation-worker
curl --fail --silent http://127.0.0.1:8010/ready
docker compose -f compose.yaml -f compose.local.yaml exec -T postgres \
  psql -U rqc -d rqc -Atc 'SELECT version_num FROM alembic_version'
```

Expected: `/ready` returns `{"status":"ok"}` and the query returns `0013_binary_chapter_outcome`.

- [ ] **Step 8: Commit documentation and contract locks**

```bash
git add README.md docs/deployment/chat-svc-schema.md docs/deployment/chat-svc-schema.html \
  docs/deployment/chat-svc-docker.md docs/runbooks/chat-svc-deploy-rollback.md \
  docs/runbooks/chat-db-backup-restore.md tests/test_chat_svc_contract_docs.py
git commit -m "docs: align postgres reset deployment contract"
```

---

### Task 6: Final Scope and Release Verification

**Files:**
- Verify only; modify a file only if a failing check proves it does not meet the approved spec.

**Interfaces:**
- Consumes: all deliverables from Tasks 1-5.
- Produces: fresh evidence that the implementation, isolated PG lane, workflow contract, and docs satisfy the spec.

- [ ] **Step 1: Verify the changed-file scope**

```bash
git diff --name-only 8ebbcb9..HEAD
git status --short
```

Expected: implementation files match this plan's File Map; pre-existing unrelated modified/untracked files remain uncommitted and unchanged.

- [ ] **Step 2: Run the complete fast backend gate**

```bash
scripts/gate_all.sh
```

Expected: Ruff, serving tests, evaluation tests, and network-free dataset validations pass.

- [ ] **Step 3: Run the complete isolated PostgreSQL gate**

```bash
RQC_PG_TEST_ADMIN_URL='postgresql+psycopg://rqc:rqc-local-only@localhost:54329/postgres' \
  scripts/gate_postgres.sh
```

Expected: all PG-selected tests execute with zero failures, errors, or skips; temporary database cleanup succeeds.

- [ ] **Step 4: Verify operational state and documentation**

```bash
curl --fail --silent http://127.0.0.1:8010/live
curl --fail --silent http://127.0.0.1:8010/ready
docker compose -f compose.yaml -f compose.local.yaml exec -T postgres \
  psql -U rqc -d rqc -Atc 'SELECT version_num FROM alembic_version'
RQC_DATABASE_URL='postgresql+psycopg://rqc:rqc-local-only@localhost:54329/rqc' \
  uv run relationship-quest-content verify
rg -n 'head 0010|Alembic head는 <code>0010</code>' README.md docs/deployment docs/runbooks
```

Expected: both probes return OK, DB head is `0013_binary_chapter_outcome`, content drift is zero, and the residual scan has no output.

- [ ] **Step 5: Verify commits and whitespace**

```bash
git log --oneline 8ebbcb9..HEAD
git diff --check 8ebbcb9..HEAD
```

Expected: focused commits exist for administration primitives, canary reset, PG gate, workflow, and docs; whitespace check exits zero.

- [ ] **Step 6: Prepare the handoff**

Report:

- exact fast-gate pass/skip counts
- exact PostgreSQL pass/skip counts
- local `/ready` and Alembic head evidence
- canary reset command and its required environment variables
- GitHub workflow job names
- commit list
- any pre-existing unrelated worktree changes that remain

Do not claim GitHub-hosted execution occurred until the workflow has actually run on GitHub; report only local workflow-contract verification before push.
