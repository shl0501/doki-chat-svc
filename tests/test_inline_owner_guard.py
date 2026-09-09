"""Stream authorization must hide ownership without hydrating an unused full run DTO."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI

from relationship_quest_chat.adapters.http import app as app_module
from relationship_quest_chat.adapters.http.bounded_calls import BoundedCallRunner
from relationship_quest_chat.adapters.http.http_errors import register_exception_handlers
from relationship_quest_chat.adapters.http.service import RunStore
from relationship_quest_chat.adapters.storage.in_memory import InMemoryChapterRunRepository
from relationship_quest_chat.application.errors import GenerationCapacityExceeded
from relationship_quest_chat.application.run_query import RunQuery
from tests.test_split_run_repository_contract import _created, postgres_contract_repository


@pytest.fixture(params=["memory", pytest.param("postgres", marks=pytest.mark.pg)])
def repository(request):
    repo = (
        postgres_contract_repository(request.getfixturevalue("pg_clean"))
        if request.param == "postgres"
        else InMemoryChapterRunRepository()
    )
    _created(repo, "owner-run", user_id="alice")
    return repo


@pytest.mark.parametrize("opening", [False, True])
@pytest.mark.parametrize("identity", ["owner", "wrong-owner", "missing"])
def test_stream_guard_uses_one_bounded_owner_read_before_admission(
    repository, monkeypatch, opening, identity
):
    def forbidden(*args, **kwargs):
        raise AssertionError("authorization must not hydrate transcript, content, pipeline or DTO")

    monkeypatch.setattr(repository, "load_run", forbidden)
    query = RunQuery(SimpleNamespace(_repository=repository, require=forbidden))
    store = object.__new__(RunStore)
    store._query = query
    monkeypatch.setattr(store, "get", forbidden)
    monkeypatch.setattr(app_module, "_store", store)
    monkeypatch.setattr(app_module, "_validate_inline_input", lambda text: None)
    monkeypatch.setenv("GENERATION_EXECUTION_MODE", "inline")
    statements = []
    if hasattr(repository, "_engine"):
        import sqlalchemy as sa

        def record_sql(conn, cursor, statement, parameters, context, executemany):
            statements.append(statement)

        sa.event.listen(repository._engine, "before_cursor_execute", record_sql)
    admissions = []

    class RejectAfterGuard:
        async def open(self, *args, **kwargs):
            admissions.append(args)
            raise GenerationCapacityExceeded()

        open_opening = open

    monkeypatch.setattr(app_module, "_inline_generation", RejectAfterGuard())

    async def scenario():
        calls = BoundedCallRunner(1)
        operations = []

        class CountedCalls:
            async def run(self, operation, *args, **kwargs):
                operations.append(operation.__name__)
                return await calls.run(operation, *args, **kwargs)

        monkeypatch.setattr(app_module, "_inline_calls", CountedCalls())
        app = FastAPI()
        register_exception_handlers(app)
        endpoint = (
            app_module.open_session_opening_stream if opening else app_module.send_message_stream
        )
        suffix = "opening:stream" if opening else "messages:stream"
        app.add_api_route("/v1/runs/{run_id}/" + suffix, endpoint, methods=["POST"])
        user = "mallory" if identity == "wrong-owner" else "alice"
        run_id = "missing-run" if identity == "missing" else "owner-run"
        body = {"clientMessageId": "m"}
        if not opening:
            body["userMessage"] = "hello"
        try:
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client:
                response = await client.post(
                    f"/v1/runs/{run_id}/{suffix}", json=body, headers={"X-User-Id": user}
                )
            assert response.status_code == (429 if identity == "owner" else 404)
            assert len(admissions) == (1 if identity == "owner" else 0)
            assert operations == ["require_owned_run"]
            if hasattr(repository, "_engine"):
                assert len(statements) == 1
                assert "runtime.chapter_runs" in statements[0]
                assert "user_id" in statements[0]
                assert "FOR UPDATE" not in statements[0]
            if identity != "owner":
                assert response.json()["detail"]["error"]["code"] == "RUN_NOT_FOUND"
        finally:
            await calls.close()
            if hasattr(repository, "_engine"):
                sa.event.remove(repository._engine, "before_cursor_execute", record_sql)

    asyncio.run(scenario())
