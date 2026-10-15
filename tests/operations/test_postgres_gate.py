"""Lifecycle and report-verification coverage for the isolated PostgreSQL gate."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from scripts.postgres_gate import (
    GATE_COMMANDS,
    PostgresGateCleanupError,
    PostgresGateError,
    assert_executed_without_skips,
    require_createdb,
    run_gate,
)

_PASSING_REPORT = '<testsuites tests="12" failures="0" errors="0" skipped="0"/>'


class _FakeCursor:
    def __init__(self, owner: _FakeConnection) -> None:
        self._owner = owner

    def __enter__(self) -> _FakeCursor:
        return self

    def __exit__(self, *_exc_info: object) -> None:
        return None

    def execute(self, query: Any, params: Any = None) -> None:
        self._owner.executions.append((str(query), params))

    def fetchone(self) -> tuple[Any, ...] | None:
        return self._owner.row


class _FakeConnection:
    """psycopg-shaped connection that answers the CREATEDB preflight."""

    def __init__(self, row: tuple[Any, ...] | None = (True,)) -> None:
        self.row = row
        self.executions: list[tuple[str, Any]] = []

    def cursor(self) -> _FakeCursor:
        return _FakeCursor(self)

    def __enter__(self) -> _FakeConnection:
        return self

    def __exit__(self, *_exc_info: object) -> None:
        return None


class _FakeGate:
    """Records every database operation and child command the gate performs."""

    def __init__(self) -> None:
        self.env = {
            "RQC_PG_TEST_ADMIN_URL": "postgresql://admin:secret@db:5432/postgres",
            "RQC_DATABASE_URL": "postgresql://runtime:secret@db:5432/do_not_touch",
            "RQC_ADMIN_DATABASE_URL": (
                "postgresql://ambient-admin:secret@elsewhere:6432/do_not_touch_admin"
            ),
        }
        self.connection = _FakeConnection()
        self.created: list[tuple[str, str]] = []
        self.dropped: list[str] = []
        self.drop_attempts: list[str] = []
        self.commands: list[tuple[tuple[str, ...], dict[str, str]]] = []
        self.fail_command: tuple[str, ...] | None = None
        self.fail_drop = False

    def connect(self, _endpoint: Any) -> _FakeConnection:
        return self.connection

    def create(self, _connection: Any, database: str, owner: str) -> None:
        self.created.append((database, owner))

    def drop(self, _connection: Any, database: str) -> None:
        self.drop_attempts.append(database)
        if self.fail_drop:
            raise RuntimeError("drop failed")
        self.dropped.append(database)

    def run(self, command: tuple[str, ...], env: dict[str, str]) -> None:
        self.commands.append((tuple(command), dict(env)))
        if self.fail_command is not None and tuple(command) == self.fail_command:
            raise RuntimeError("child command failed")
        for argument in command:
            if argument.startswith("--junitxml="):
                Path(argument.split("=", 1)[1]).write_text(_PASSING_REPORT)


@pytest.fixture()
def fake_gate(monkeypatch) -> _FakeGate:
    gate = _FakeGate()
    monkeypatch.setattr("scripts.postgres_gate.connect_admin", gate.connect)
    monkeypatch.setattr("scripts.postgres_gate.create_database", gate.create)
    monkeypatch.setattr("scripts.postgres_gate.drop_database", gate.drop)
    return gate


def test_gate_creates_unique_database_and_never_uses_caller_application_url(
    fake_gate: _FakeGate,
) -> None:
    env = {
        "RQC_PG_TEST_ADMIN_URL": "postgresql://admin:secret@db:5432/postgres",
        "RQC_DATABASE_URL": "postgresql://runtime:secret@db:5432/do_not_touch",
        "RQC_ADMIN_DATABASE_URL": (
            "postgresql://ambient-admin:secret@elsewhere:6432/do_not_touch_admin"
        ),
    }
    run_gate(env, run_command=fake_gate.run, random_token=lambda: "abc123")

    assert fake_gate.created == [("rqc_test_abc123", "admin")]
    assert fake_gate.dropped == ["rqc_test_abc123"]
    assert all(
        child_env["RQC_DATABASE_URL"].endswith("/rqc_test_abc123")
        for _, child_env in fake_gate.commands
    )
    assert all(
        child_env["RQC_PG_TEST_DATABASE"] == "rqc_test_abc123"
        for _, child_env in fake_gate.commands
    )
    assert all(
        "do_not_touch" not in child_env["RQC_DATABASE_URL"] for _, child_env in fake_gate.commands
    )
    assert all(
        "do_not_touch_admin" not in child_env["RQC_ADMIN_DATABASE_URL"]
        for _, child_env in fake_gate.commands
    )
    assert all(
        child_env["RQC_ADMIN_DATABASE_URL"] == child_env["RQC_DATABASE_URL"]
        for _, child_env in fake_gate.commands
    )
    # RQC_ENV has no default; the gate is a local-shaped run unless the caller says otherwise.
    assert all(child_env["RQC_ENV"] == "local" for _, child_env in fake_gate.commands)


def test_gate_keeps_an_explicit_rqc_env(fake_gate: _FakeGate) -> None:
    env = {
        "RQC_PG_TEST_ADMIN_URL": "postgresql://admin:secret@db:5432/postgres",
        "RQC_ENV": "dev",
    }
    run_gate(env, run_command=fake_gate.run, random_token=lambda: "abc123")

    assert all(child_env["RQC_ENV"] == "dev" for _, child_env in fake_gate.commands)


def test_gate_child_dsns_use_the_psycopg_driver_even_for_a_bare_admin_url(
    fake_gate: _FakeGate,
) -> None:
    """A bare postgresql:// admin URL must not hand children the default DBAPI."""

    env = {"RQC_PG_TEST_ADMIN_URL": "postgresql://admin:secret@db:5432/postgres"}
    run_gate(env, run_command=fake_gate.run, random_token=lambda: "abc123")

    assert fake_gate.commands
    for _command, child_env in fake_gate.commands:
        for variable in (
            "RQC_DATABASE_URL",
            "RQC_MIGRATION_DATABASE_URL",
            "RQC_CONTENT_DATABASE_URL",
            "RQC_ADMIN_DATABASE_URL",
        ):
            assert child_env[variable].startswith("postgresql+psycopg://")


def test_gate_removes_all_ambient_libpq_variables_from_child_environment(
    fake_gate: _FakeGate,
) -> None:
    env = {
        "RQC_PG_TEST_ADMIN_URL": "postgresql://admin:secret@db/postgres",
        "UNRELATED_SETTING": "preserved",
        "PGHOSTADDR": "203.0.113.7",
        "PGSERVICE": "malicious",
        "PGPORT": "6432",
        "PGDATABASE": "production",
        "PGUSER": "other",
        "PGPASSWORD": "other-secret",
        "PGOPTIONS": "-c search_path=other",
        "PGSSLKEY": "/tmp/other.key",
    }

    run_gate(env, run_command=fake_gate.run, random_token=lambda: "cleanenv")

    assert fake_gate.commands
    for _command, child_env in fake_gate.commands:
        assert child_env["UNRELATED_SETTING"] == "preserved"
        assert not any(key.startswith("PG") for key in child_env)


def test_gate_runs_migration_content_and_marked_pytest_commands(fake_gate: _FakeGate) -> None:
    run_gate(fake_gate.env, run_command=fake_gate.run, random_token=lambda: "ordered")

    issued = [command for command, _ in fake_gate.commands]
    assert issued[: len(GATE_COMMANDS)] == list(GATE_COMMANDS)
    final = issued[-1]
    assert final[:4] == ("pytest", "-q", "-m", "pg")
    assert final[4].startswith("--junitxml=")
    for _, child_env in fake_gate.commands:
        assert child_env["RQC_MIGRATION_DATABASE_URL"].endswith("/rqc_test_ordered")
        assert child_env["RQC_CONTENT_DATABASE_URL"].endswith("/rqc_test_ordered")
        assert child_env["RQC_ADMIN_DATABASE_URL"] == child_env["RQC_DATABASE_URL"]


def test_gate_drops_temporary_database_after_command_failure(fake_gate: _FakeGate) -> None:
    fake_gate.fail_command = ("alembic", "upgrade", "head")
    with pytest.raises(PostgresGateError):
        run_gate(fake_gate.env, run_command=fake_gate.run, random_token=lambda: "failed")
    assert fake_gate.dropped == ["rqc_test_failed"]


def test_release_scope_publishes_and_verifies_without_the_pg_tests(fake_gate: _FakeGate) -> None:
    env = {**fake_gate.env, "RQC_PG_GATE_SCOPE": "release"}
    run_gate(env, run_command=fake_gate.run, random_token=lambda: "release")

    assert [command for command, _ in fake_gate.commands] == list(GATE_COMMANDS)
    assert fake_gate.dropped == ["rqc_test_release"]


def test_unknown_scope_is_rejected_before_any_database_exists(fake_gate: _FakeGate) -> None:
    env = {**fake_gate.env, "RQC_PG_GATE_SCOPE": "quick"}
    with pytest.raises(PostgresGateError, match="RQC_PG_GATE_SCOPE"):
        run_gate(env, run_command=fake_gate.run, random_token=lambda: "unknown")

    assert fake_gate.created == []
    assert fake_gate.commands == []


def test_cleanup_failure_makes_a_successful_gate_fail(fake_gate: _FakeGate) -> None:
    fake_gate.fail_drop = True
    with pytest.raises(PostgresGateError, match="cleanup"):
        run_gate(fake_gate.env, run_command=fake_gate.run, random_token=lambda: "leaked")


def test_gate_rejects_an_unsafe_generated_token(fake_gate: _FakeGate) -> None:
    with pytest.raises(PostgresGateError, match="token"):
        run_gate(fake_gate.env, run_command=fake_gate.run, random_token=lambda: 'a"; DROP')
    assert fake_gate.created == []
    assert fake_gate.commands == []


def test_gate_refuses_a_role_without_createdb(fake_gate: _FakeGate) -> None:
    fake_gate.connection.row = (False,)
    with pytest.raises(PostgresGateError) as failure:
        run_gate(fake_gate.env, run_command=fake_gate.run, random_token=lambda: "norole")
    assert "CREATEDB" in str(failure.value.__cause__)
    assert fake_gate.created == []
    assert fake_gate.commands == []


def test_createdb_preflight_requires_a_named_role() -> None:
    with pytest.raises(PostgresGateError, match="role"):
        require_createdb(_FakeConnection(), None)


def test_createdb_preflight_rejects_an_unknown_role() -> None:
    with pytest.raises(PostgresGateError, match="CREATEDB"):
        require_createdb(_FakeConnection(row=None), "ghost")


def test_gate_output_never_reveals_credentials(fake_gate: _FakeGate, capsys) -> None:
    run_gate(fake_gate.env, run_command=fake_gate.run, random_token=lambda: "quiet")

    captured = capsys.readouterr()
    assert "secret" not in captured.out + captured.err
    assert "rqc_test_quiet" in captured.out


def test_junit_report_requires_at_least_one_test_and_zero_skips(tmp_path: Path) -> None:
    report = tmp_path / "pytest.xml"
    report.write_text('<testsuites tests="167" failures="0" errors="0" skipped="0"/>')
    assert_executed_without_skips(report)


def test_junit_report_accepts_a_single_testsuite_root(tmp_path: Path) -> None:
    report = tmp_path / "pytest.xml"
    report.write_text('<testsuite tests="3" failures="0" errors="0" skipped="0"/>')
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


def test_junit_report_sums_nested_suites(tmp_path: Path) -> None:
    report = tmp_path / "pytest.xml"
    report.write_text(
        "<testsuites>"
        '<testsuite tests="4" skipped="0"/>'
        '<testsuite tests="2" skipped="1"/>'
        "</testsuites>"
    )
    with pytest.raises(PostgresGateError, match="skip"):
        assert_executed_without_skips(report)


def test_junit_report_rejects_malformed_or_missing_reports(tmp_path: Path) -> None:
    malformed = tmp_path / "malformed.xml"
    malformed.write_text("<testsuites>")
    with pytest.raises(PostgresGateError, match="report"):
        assert_executed_without_skips(malformed)

    with pytest.raises(PostgresGateError, match="report"):
        assert_executed_without_skips(tmp_path / "missing.xml")


def test_junit_report_rejects_a_root_without_any_suite(tmp_path: Path) -> None:
    report = tmp_path / "pytest.xml"
    report.write_text("<testsuites/>")
    with pytest.raises(PostgresGateError):
        assert_executed_without_skips(report)


def test_cleanup_failure_preserves_the_original_body_failure(fake_gate: _FakeGate) -> None:
    """Both failures must survive: the body failure is the more useful diagnosis."""

    fake_gate.fail_command = ("alembic", "upgrade", "head")
    fake_gate.fail_drop = True
    with pytest.raises(PostgresGateCleanupError) as failure:
        run_gate(fake_gate.env, run_command=fake_gate.run, random_token=lambda: "both")

    error = failure.value
    assert "cleanup" in str(error)
    assert "rqc_test_both" in str(error)
    assert "the gate body had already failed" in str(error)
    # The cleanup failure is the direct cause, and the body failure is still reachable.
    assert isinstance(error.__cause__, RuntimeError)
    assert str(error.__cause__) == "drop failed"
    assert isinstance(error.primary_error, RuntimeError)
    assert str(error.primary_error) == "child command failed"


def test_cleanup_failure_after_a_passing_body_has_no_primary_error(fake_gate: _FakeGate) -> None:
    fake_gate.fail_drop = True
    with pytest.raises(PostgresGateCleanupError) as failure:
        run_gate(fake_gate.env, run_command=fake_gate.run, random_token=lambda: "onlydrop")

    assert failure.value.primary_error is None
    assert "the gate body had already failed" not in str(failure.value)


def test_preflight_rejection_creates_and_drops_nothing(fake_gate: _FakeGate) -> None:
    """A database that was never created must never be dropped."""

    fake_gate.connection.row = (False,)
    with pytest.raises(PostgresGateError):
        run_gate(fake_gate.env, run_command=fake_gate.run, random_token=lambda: "nocreate")

    assert fake_gate.created == []
    assert fake_gate.drop_attempts == []
    assert fake_gate.dropped == []
    assert fake_gate.commands == []


def test_an_unsafe_token_never_reaches_a_drop(fake_gate: _FakeGate) -> None:
    with pytest.raises(PostgresGateError, match="token"):
        run_gate(fake_gate.env, run_command=fake_gate.run, random_token=lambda: "BAD-TOKEN")
    assert fake_gate.drop_attempts == []


def test_keyboard_interrupt_still_drops_the_database(fake_gate: _FakeGate) -> None:
    """Cleanup on every exit outranks the brief's narrower Exception handling."""

    def interrupt(command: tuple[str, ...], env: dict[str, str]) -> None:
        fake_gate.commands.append((tuple(command), dict(env)))
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        run_gate(fake_gate.env, run_command=interrupt, random_token=lambda: "interrupted")

    assert fake_gate.dropped == ["rqc_test_interrupted"]


def test_junit_report_rejects_recorded_failures_and_errors(tmp_path: Path) -> None:
    report = tmp_path / "pytest.xml"
    report.write_text('<testsuites tests="9" failures="2" errors="1" skipped="0"/>')
    with pytest.raises(PostgresGateError, match="failure"):
        assert_executed_without_skips(report)
