"""Read-only rollout fence coverage for legacy generation jobs."""

from __future__ import annotations

import importlib
import json
from collections.abc import Iterator

import pytest
import sqlalchemy as sa

from relationship_quest_chat.domain.turn_output import GenerationStatus

_NONTERMINAL = (
    GenerationStatus.PENDING,
    GenerationStatus.GENERATING_TEXT,
    GenerationStatus.TEXT_COMMITTED,
    GenerationStatus.PREPARING_TURN_OUTPUT,
)
_PROHIBITED_BODY = "system prompt secret is ROLLOUT-SECRET"
_PRIVATE_DSN = "postgresql+psycopg://runtime:password@private-db/chat"


class _ConnectionContext:
    def __init__(self, connection: sa.Connection) -> None:
        self._connection = connection

    def __enter__(self) -> sa.Connection:
        return self._connection

    def __exit__(self, *_exc_info: object) -> None:
        return None


class _ScriptEngine:
    def __init__(self, connection: sa.Connection) -> None:
        self._connection = connection
        self.disposed = False

    def connect(self) -> _ConnectionContext:
        return _ConnectionContext(self._connection)

    def dispose(self) -> None:
        self.disposed = True


class _DisposalFailureEngine(_ScriptEngine):
    def dispose(self) -> None:
        raise RuntimeError(_PRIVATE_DSN)


@pytest.fixture()
def generation_jobs_connection() -> Iterator[sa.Connection]:
    engine = sa.create_engine("sqlite://", future=True)
    connection = engine.connect()
    connection.exec_driver_sql("ATTACH DATABASE ':memory:' AS runtime")
    connection.exec_driver_sql(
        "CREATE TABLE runtime.generation_jobs ("
        "status TEXT NOT NULL, user_text TEXT NOT NULL, committed_segments TEXT)"
    )
    try:
        yield connection
    finally:
        connection.close()
        engine.dispose()


def _fence_module():
    return importlib.import_module("relationship_quest_chat.chat_generation_worker.rollout_fence")


def _script_module():
    return importlib.import_module("scripts.check_generation_rollout_fence")


def _insert_job(
    connection: sa.Connection,
    status: GenerationStatus,
    *,
    user_text: str = "ordinary prompt",
    committed_segments: object | None = None,
) -> None:
    connection.exec_driver_sql(
        "INSERT INTO runtime.generation_jobs(status, user_text, committed_segments) "
        "VALUES (?, ?, ?)",
        (
            status.value,
            user_text,
            None if committed_segments is None else json.dumps(committed_segments),
        ),
    )


def test_empty_generation_table_passes_with_one_read_only_query(
    generation_jobs_connection: sa.Connection,
) -> None:
    fence = _fence_module()
    statements: list[str] = []

    def record_query(
        _connection,
        _cursor,
        statement: str,
        _parameters,
        _context,
        _executemany,
    ) -> None:
        statements.append(statement)

    sa.event.listen(generation_jobs_connection, "before_cursor_execute", record_query)

    assert fence.count_nonterminal_generation_jobs(generation_jobs_connection) == 0
    fence.assert_no_nonterminal_generation_jobs(generation_jobs_connection)

    assert len(statements) == 2
    assert all(statement.lstrip().upper().startswith("SELECT") for statement in statements)


@pytest.mark.parametrize("status", [GenerationStatus.READY, GenerationStatus.FAILED])
def test_terminal_generation_jobs_pass(
    generation_jobs_connection: sa.Connection,
    status: GenerationStatus,
) -> None:
    fence = _fence_module()
    _insert_job(generation_jobs_connection, status)

    assert fence.count_nonterminal_generation_jobs(generation_jobs_connection) == 0
    fence.assert_no_nonterminal_generation_jobs(generation_jobs_connection)


@pytest.mark.parametrize("status", _NONTERMINAL)
def test_each_nonterminal_generation_status_blocks_rollout(
    generation_jobs_connection: sa.Connection,
    status: GenerationStatus,
) -> None:
    fence = _fence_module()
    _insert_job(generation_jobs_connection, status)

    assert fence.count_nonterminal_generation_jobs(generation_jobs_connection) == 1
    with pytest.raises(fence.NonterminalGenerationJobs):
        fence.assert_no_nonterminal_generation_jobs(generation_jobs_connection)


def test_text_committed_prohibited_body_blocks_without_being_read_or_rendered(
    generation_jobs_connection: sa.Connection,
) -> None:
    fence = _fence_module()
    _insert_job(
        generation_jobs_connection,
        GenerationStatus.TEXT_COMMITTED,
        user_text="private prompt",
        committed_segments=({"segmentId": "legacy-0", "text": _PROHIBITED_BODY},),
    )
    executions: list[tuple[str, object]] = []

    def record_query(
        _connection,
        _cursor,
        statement: str,
        parameters: object,
        _context,
        _executemany,
    ) -> None:
        executions.append((statement, parameters))

    sa.event.listen(generation_jobs_connection, "before_cursor_execute", record_query)

    with pytest.raises(fence.NonterminalGenerationJobs):
        fence.assert_no_nonterminal_generation_jobs(generation_jobs_connection)

    rendered = repr(executions)
    assert executions
    assert all(statement.lstrip().upper().startswith("SELECT") for statement, _ in executions)
    assert "committed_segments" not in rendered
    assert "user_text" not in rendered
    assert _PROHIBITED_BODY not in rendered
    assert "private prompt" not in rendered


def test_script_uses_runtime_credentials_and_passes_when_no_nonterminal_jobs(
    generation_jobs_connection: sa.Connection,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    script = _script_module()
    settings = object()
    seen: list[tuple[object, str]] = []
    engine = _ScriptEngine(generation_jobs_connection)

    monkeypatch.setattr(script.RuntimeSettings, "from_env", lambda: settings)
    monkeypatch.setattr(
        script,
        "build_postgres_engine",
        lambda received, *, role: seen.append((received, role)) or engine,
    )

    assert script.main() == 0
    assert seen == [(settings, "runtime")]
    assert engine.disposed is True
    assert capsys.readouterr().out == ""


def test_script_blocks_with_bounded_message_and_never_prints_content_or_dsn(
    generation_jobs_connection: sa.Connection,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    script = _script_module()
    _insert_job(
        generation_jobs_connection,
        GenerationStatus.TEXT_COMMITTED,
        user_text="private prompt",
        committed_segments=({"segmentId": "legacy-0", "text": _PROHIBITED_BODY},),
    )
    engine = _ScriptEngine(generation_jobs_connection)
    monkeypatch.setattr(script.RuntimeSettings, "from_env", lambda: object())
    monkeypatch.setattr(script, "build_postgres_engine", lambda *_args, **_kwargs: engine)

    assert script.main() == 1
    assert engine.disposed is True

    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.strip() == script.NONTERMINAL_JOBS_MESSAGE
    assert _PROHIBITED_BODY not in captured.err
    assert "private prompt" not in captured.err
    assert _PRIVATE_DSN not in captured.err


def test_script_redacts_database_disposal_failure(
    generation_jobs_connection: sa.Connection,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    script = _script_module()
    engine = _DisposalFailureEngine(generation_jobs_connection)
    monkeypatch.setattr(script.RuntimeSettings, "from_env", lambda: object())
    monkeypatch.setattr(script, "build_postgres_engine", lambda *_args, **_kwargs: engine)

    assert script.main() == 2

    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.strip() == script.CHECK_FAILED_MESSAGE
    assert _PRIVATE_DSN not in captured.err
