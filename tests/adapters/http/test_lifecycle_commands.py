from __future__ import annotations

import asyncio
import threading
from types import SimpleNamespace
from uuid import UUID

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from starlette.requests import Request

import relationship_quest_chat.adapters.http.app as app_module
from relationship_quest_chat.adapters.http.bounded_calls import (
    BoundedCallCapacityExceeded,
    BoundedCallRunner,
)
from relationship_quest_chat.adapters.storage.postgres.lifecycle import (
    LifecycleAdmissionDisabled,
    LifecycleBacklogFull,
    LifecycleCommandConflict,
    LifecycleCommandKind,
    LifecycleCommandState,
    LifecycleCommandStatus,
    LifecycleCompletion,
    LifecycleProgress,
    LifecycleRunStatus,
)
from relationship_quest_chat.domain.chapter.models import ChapterStatus
from relationship_quest_chat.ports.chapter_run_repository import UnknownRun

CHARACTER_UID = "11111111-1111-4111-8111-111111111111"
CHAPTER_UID = "21111111-1111-4111-8111-111111111111"


class _Runner:
    async def run(self, operation, *args, **kwargs):
        kwargs.pop("role", None)
        return operation(*args, **kwargs)


class _RejectedRunner:
    async def run(self, operation, *args, **kwargs):
        del operation, args, kwargs
        raise BoundedCallCapacityExceeded("full")


class _LifecycleStore:
    def __init__(self) -> None:
        self.accepted = []
        self.acked = []
        self.released = []
        self.operations = {}

    def accept(self, command, *, allow_new=True):
        existing = self.operations.get(command.operation_id)
        if existing is not None:
            return existing
        if not allow_new:
            raise LifecycleAdmissionDisabled("new lifecycle commands are disabled")
        self.accepted.append(command)
        status = LifecycleCommandStatus(
            operation_id=command.operation_id,
            run_id=command.run_id,
            command_kind=command.command_kind,
            state=LifecycleCommandState.PENDING,
        )
        self.operations[command.operation_id] = status
        return status

    def status(self, run_id, *, user_id):
        if user_id != "owner":
            raise AssertionError("membership identity was not forwarded")
        return LifecycleRunStatus(
            run_id=run_id,
            character_uid=UUID(CHARACTER_UID),
            chapter_uid=UUID(CHAPTER_UID),
            status=ChapterStatus.ACTIVE,
            turn_limit=10,
            used_turns=3,
            remaining_turns=7,
        )

    def claim_completions(self, *, limit: int):
        assert limit == 20
        return (
            LifecycleCompletion(
                operation_id="op-1",
                claim_token="aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
                result_version=1,
                result_digest="b" * 64,
                user_id="owner",
                run_id="run-1",
                character_uid=UUID(CHARACTER_UID),
                chapter_uid=UUID(CHAPTER_UID),
                command_kind=LifecycleCommandKind.FINALIZE,
                result={
                    "kind": "SETTLED",
                    "status": "COMPLETED",
                    "turnLimit": 10,
                    "cutoffTurn": 1,
                    "assessedThroughTurn": 1,
                    "settlement": {"outcome": "FAIL", "reasonCodes": ["FAIL_NO_USER_PROPOSAL"]},
                    "axes": {"familiarity": 10, "trust": 10, "comfort": 10, "attraction": 5},
                },
            ),
        )

    def ack_completions(self, acks):
        self.acked.extend(acks)
        return tuple(ack.operation_id for ack in acks)

    def release_completions(self, releases):
        self.released.extend(releases)
        return tuple(release.operation_id for release in releases)


@pytest.fixture()
def lifecycle_client(monkeypatch):
    monkeypatch.setenv("RQC_ENV", "development")
    monkeypatch.setenv("RQC_AUTH_MODE", "local")
    monkeypatch.setenv("RQC_INTERNAL_AUTH_TOKEN", "secret")
    monkeypatch.setattr(app_module, "_lifecycle_calls", _Runner())
    store = _LifecycleStore()
    monkeypatch.setattr(app_module, "_lifecycle_store", store)
    return TestClient(app_module.app), store


def _command_body():
    return {
        "operationId": "op-1",
        "clientActionId": "op-1",
        "commandKind": "FINALIZE",
        "characterUid": CHARACTER_UID,
        "chapterUid": CHAPTER_UID,
    }


def test_lifecycle_acceptance_requires_internal_token_even_in_local_mode(lifecycle_client):
    """Catch accidentally exposing durable lifecycle acceptance to local unauthenticated callers."""

    client, store = lifecycle_client

    response = client.post(
        "/v1/runs/run-1/lifecycle",
        json=_command_body(),
        headers={"X-User-Id": "owner"},
    )

    assert response.status_code == 401
    assert store.accepted == []


def test_lifecycle_acceptance_is_default_disabled(lifecycle_client, monkeypatch):
    """Catch enabling new command acceptance without the explicit rollout flag."""

    client, store = lifecycle_client
    monkeypatch.delenv("RQC_LIFECYCLE_COMMANDS_ENABLED", raising=False)

    response = client.post(
        "/v1/runs/run-1/lifecycle",
        json=_command_body(),
        headers={"X-User-Id": "owner", "X-RQC-Internal-Token": "secret"},
    )

    assert response.status_code == 503
    assert response.json()["detail"]["error"]["code"] == "LIFECYCLE_COMMANDS_DISABLED"
    assert store.accepted == []


def test_flag_off_allows_exact_existing_replay_but_rejects_new_command(
    lifecycle_client, monkeypatch
):
    client, store = lifecycle_client
    monkeypatch.setenv("RQC_LIFECYCLE_COMMANDS_ENABLED", "true")
    headers = {"X-User-Id": "owner", "X-RQC-Internal-Token": "secret"}
    accepted = client.post(
        "/v1/runs/run-1/lifecycle", json=_command_body(), headers=headers
    )
    assert accepted.status_code == 202

    monkeypatch.setenv("RQC_LIFECYCLE_COMMANDS_ENABLED", "false")
    replay = client.post("/v1/runs/run-1/lifecycle", json=_command_body(), headers=headers)
    fresh = client.post(
        "/v1/runs/run-2/lifecycle",
        json={**_command_body(), "operationId": "op-2", "clientActionId": "op-2"},
        headers=headers,
    )

    assert replay.status_code == 202
    assert fresh.status_code == 503


def test_lifecycle_acceptance_returns_pinned_202_envelope(lifecycle_client, monkeypatch):
    """Catch drift from the API-pinned POST 202 command response."""

    client, store = lifecycle_client
    monkeypatch.setenv("RQC_LIFECYCLE_COMMANDS_ENABLED", "true")

    response = client.post(
        "/v1/runs/run-1/lifecycle",
        json=_command_body(),
        headers={"X-User-Id": "owner", "X-RQC-Internal-Token": "secret"},
    )

    assert response.status_code == 202
    assert response.json() == {
        "operationId": "op-1",
        "runId": "run-1",
        "commandKind": "FINALIZE",
        "state": "PENDING",
    }
    assert store.accepted[0].user_id == "owner"
    assert store.accepted[0].client_action_id == "op-1"


def test_lifecycle_status_requires_both_auth_and_returns_strict_header_shape(
    lifecycle_client, monkeypatch
):
    client, _ = lifecycle_client
    monkeypatch.setenv("RQC_LIFECYCLE_COMMANDS_ENABLED", "false")

    missing_internal = client.get(
        "/v1/runs/run-1/lifecycle-status", headers={"X-User-Id": "owner"}
    )
    missing_member = client.get(
        "/v1/runs/run-1/lifecycle-status",
        headers={"X-RQC-Internal-Token": "secret"},
    )
    response = client.get(
        "/v1/runs/run-1/lifecycle-status",
        headers={"X-User-Id": "owner", "X-RQC-Internal-Token": "secret"},
    )

    assert missing_internal.status_code == 401
    assert missing_member.status_code == 401
    assert response.status_code == 200
    assert response.json() == {
        "runId": "run-1",
        "characterUid": CHARACTER_UID,
        "chapterUid": CHAPTER_UID,
        "status": "ACTIVE",
        "turnLimit": 10,
        "usedTurns": 3,
        "remainingTurns": 7,
    }


@pytest.mark.parametrize(
    "message",
    [
        "idempotency key reused for a different lifecycle command",
        "run already has a lifecycle command: run-1",
    ],
)
def test_lifecycle_command_conflicts_map_to_409(
    lifecycle_client, monkeypatch, message
):
    client, store = lifecycle_client
    monkeypatch.setenv("RQC_LIFECYCLE_COMMANDS_ENABLED", "true")

    def conflict(*args, **kwargs):
        del args, kwargs
        raise LifecycleCommandConflict(message)

    monkeypatch.setattr(store, "accept", conflict)
    response = client.post(
        "/v1/runs/run-1/lifecycle",
        json=_command_body(),
        headers={"X-User-Id": "owner", "X-RQC-Internal-Token": "secret"},
    )

    assert response.status_code == 409
    assert response.json()["detail"]["error"] == {
        "code": "LIFECYCLE_COMMAND_CONFLICT",
        "retryable": False,
        "message": "lifecycle command conflicts with an accepted operation",
    }


def test_lifecycle_backlog_full_maps_to_retryable_503(lifecycle_client, monkeypatch):
    client, store = lifecycle_client
    monkeypatch.setenv("RQC_LIFECYCLE_COMMANDS_ENABLED", "true")

    def full(*args, **kwargs):
        del args, kwargs
        raise LifecycleBacklogFull("secret pending count")

    monkeypatch.setattr(store, "accept", full)
    response = client.post(
        "/v1/runs/run-1/lifecycle",
        json=_command_body(),
        headers={"X-User-Id": "owner", "X-RQC-Internal-Token": "secret"},
    )

    assert response.status_code == 503
    assert response.headers["Retry-After"] == "1"
    assert response.json()["detail"]["error"] == {
        "code": "LIFECYCLE_BACKLOG_FULL",
        "retryable": True,
        "message": "lifecycle command backlog is full",
    }


@pytest.mark.parametrize("endpoint", ["command", "status"])
def test_lifecycle_unknown_or_nonmember_run_is_nonleaking_404(
    lifecycle_client, monkeypatch, endpoint
):
    client, store = lifecycle_client
    monkeypatch.setenv("RQC_LIFECYCLE_COMMANDS_ENABLED", "true")

    def unknown(*args, **kwargs):
        del args, kwargs
        raise UnknownRun("unknown run: private-run-id")

    headers = {"X-User-Id": "nonmember", "X-RQC-Internal-Token": "secret"}
    if endpoint == "command":
        monkeypatch.setattr(store, "accept", unknown)
        response = client.post(
            "/v1/runs/private-run-id/lifecycle", json=_command_body(), headers=headers
        )
    else:
        monkeypatch.setattr(store, "status", unknown)
        response = client.get(
            "/v1/runs/private-run-id/lifecycle-status", headers=headers
        )

    assert response.status_code == 404
    assert response.json()["detail"]["error"] == {
        "code": "RUN_NOT_FOUND",
        "retryable": False,
        "message": "session not found",
        "runId": "private-run-id",
    }
    assert "unknown run" not in response.text


def test_completion_claim_and_ack_use_internal_only_wire(lifecycle_client):
    """Catch returning full run/dialogue data or accepting stale unauthenticated acks."""

    client, store = lifecycle_client

    missing = client.post("/internal/lifecycle-completions:claim", json={"limit": 20})
    assert missing.status_code == 401

    claimed = client.post(
        "/internal/lifecycle-completions:claim",
        json={"limit": 20},
        headers={"X-RQC-Internal-Token": "secret"},
    )
    assert claimed.status_code == 200
    assert claimed.json()["completions"][0] == {
        "operationId": "op-1",
        "claimToken": "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
        "resultVersion": 1,
        "resultDigest": "b" * 64,
        "userId": "owner",
        "runId": "run-1",
        "characterUid": CHARACTER_UID,
        "chapterUid": CHAPTER_UID,
        "commandKind": "FINALIZE",
        "result": {
            "kind": "SETTLED",
            "status": "COMPLETED",
            "turnLimit": 10,
            "cutoffTurn": 1,
            "assessedThroughTurn": 1,
            "settlement": {"outcome": "FAIL", "reasonCodes": ["FAIL_NO_USER_PROPOSAL"]},
            "axes": {"familiarity": 10, "trust": 10, "comfort": 10, "attraction": 5},
        },
    }

    acked = client.post(
        "/internal/lifecycle-completions:ack",
        json={
            "acks": [
                {
                    "operationId": "op-1",
                    "claimToken": "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
                    "resultVersion": 1,
                    "resultDigest": "b" * 64,
                }
            ]
        },
        headers={"X-RQC-Internal-Token": "secret"},
    )
    assert acked.status_code == 200
    assert acked.json() == {"acked": ["op-1"]}
    assert store.acked[0].claim_token == "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"


def test_completion_release_uses_internal_only_ack_reference_wire(lifecycle_client):
    """Catch deferred completions being released through ACK or unauthenticated paths."""

    client, store = lifecycle_client

    missing = client.post(
        "/internal/lifecycle-completions:release",
        json={
            "releases": [
                {
                    "operationId": "op-1",
                    "claimToken": "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
                    "resultVersion": 1,
                    "resultDigest": "b" * 64,
                }
            ]
        },
    )
    assert missing.status_code == 401

    released = client.post(
        "/internal/lifecycle-completions:release",
        json={
            "releases": [
                {
                    "operationId": "op-1",
                    "claimToken": "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
                    "resultVersion": 1,
                    "resultDigest": "b" * 64,
                }
            ]
        },
        headers={"X-RQC-Internal-Token": "secret"},
    )

    assert released.status_code == 200
    assert released.json() == {"released": ["op-1"]}
    assert store.released[0].claim_token == "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
    assert store.acked == []


@pytest.mark.parametrize(
    ("path", "payload"),
    [
        ("/internal/lifecycle-completions:claim", {"limit": True}),
        ("/internal/lifecycle-completions:claim", {"limit": 1, "extra": "forbidden"}),
        (
            "/internal/lifecycle-completions:ack",
            {"acks": [{"operationId": "op-1", "claimToken": "not-a-uuid", "resultVersion": 1,
                        "resultDigest": "b" * 64}]},
        ),
        (
            "/internal/lifecycle-completions:ack",
            {"acks": [{"operationId": "op-1", "claimToken": "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
                        "resultVersion": True, "resultDigest": "b" * 64}]},
        ),
        (
            "/internal/lifecycle-completions:ack",
            {"acks": [{"operationId": "op-1", "claimToken": "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
                        "resultVersion": 2, "resultDigest": "z" * 64}]},
        ),
        ("/internal/lifecycle-completions:release", {"releases": []}),
        ("/internal/lifecycle-completions:release", {"releases": [
            {"operationId": "op-1", "claimToken": "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
             "resultVersion": 1, "resultDigest": "b" * 64}
        ], "extra": "forbidden"}),
        (
            "/internal/lifecycle-completions:release",
            {
                "releases": [
                    {
                        "operationId": "op-1",
                        "claimToken": "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
                        "resultVersion": 1,
                        "resultDigest": "b" * 64,
                    }
                ]
                * 21
            },
        ),
    ],
)
def test_lifecycle_wire_rejects_non_exact_types_and_fields(lifecycle_client, path, payload):
    client, store = lifecycle_client
    response = client.post(path, json=payload, headers={"X-RQC-Internal-Token": "secret"})
    assert response.status_code == 422
    assert store.acked == []


def test_lifecycle_command_forbids_extra_fields(lifecycle_client, monkeypatch):
    client, store = lifecycle_client
    monkeypatch.setenv("RQC_LIFECYCLE_COMMANDS_ENABLED", "true")
    response = client.post(
        "/v1/runs/run-1/lifecycle",
        json={**_command_body(), "extra": "forbidden"},
        headers={"X-User-Id": "owner", "X-RQC-Internal-Token": "secret"},
    )
    assert response.status_code == 422
    assert store.accepted == []


def test_lifecycle_body_is_bounded_before_json_parse(lifecycle_client):
    client, store = lifecycle_client
    response = client.post(
        "/internal/lifecycle-completions:claim",
        content=(chunk for chunk in (b'{"limit":1,"padding":"', b"x" * (64 * 1024), b'"}')),
        headers={"X-RQC-Internal-Token": "secret"},
    )
    assert response.status_code == 413
    assert store.acked == []


def test_lifecycle_rejects_lying_oversized_content_length_before_parse(lifecycle_client):
    client, _ = lifecycle_client
    response = client.post(
        "/internal/lifecycle-completions:claim",
        content=b'{"limit":1}',
        headers={"X-RQC-Internal-Token": "secret", "Content-Length": str(64 * 1024 + 1)},
    )
    assert response.status_code == 413


def test_lifecycle_auth_rejects_without_reading_request_stream(lifecycle_client):
    client, _ = lifecycle_client
    consumed = False

    def body():
        nonlocal consumed
        consumed = True
        yield b'{"limit":1}'

    response = client.post("/internal/lifecycle-completions:claim", content=body())
    assert response.status_code == 401
    assert not consumed


def test_lifecycle_capacity_is_retryable_and_bounded(lifecycle_client, monkeypatch):
    client, _ = lifecycle_client
    monkeypatch.setattr(app_module, "_lifecycle_calls", _RejectedRunner())
    response = client.post(
        "/internal/lifecycle-completions:claim",
        json={"limit": 1},
        headers={"X-RQC-Internal-Token": "secret"},
    )
    assert response.status_code == 503
    assert response.headers["Retry-After"] == "1"
    assert response.json()["detail"]["error"]["code"] == "LIFECYCLE_CAPACITY_EXCEEDED"


def test_lifecycle_request_read_has_a_finite_deadline(monkeypatch):
    async def scenario():
        async def receive():
            await asyncio.Event().wait()

        request = Request(
            {"type": "http", "method": "POST", "path": "/", "headers": []},
            receive,
        )
        monkeypatch.setattr(app_module, "LIFECYCLE_REQUEST_READ_TIMEOUT_SECONDS", 0.001)
        with pytest.raises(HTTPException) as error:
            await app_module._bounded_lifecycle_body(request)
        assert error.value.status_code == 408

    asyncio.run(scenario())


class _StopDrain(asyncio.CancelledError):
    pass


def test_lifecycle_drain_continues_after_success_before_poll_sleep(monkeypatch):
    async def scenario():
        original_sleep = asyncio.sleep
        sleeps: list[float] = []

        class Store:
            def __init__(self) -> None:
                self.calls = 0

            def run_ready(self, *, limit):
                assert limit == 1
                self.calls += 1
                if self.calls <= 2:
                    return LifecycleProgress(claimed=1, succeeded=1)
                return LifecycleProgress()

        async def fake_sleep(delay):
            sleeps.append(delay)
            if delay > 0:
                raise _StopDrain
            await original_sleep(0)

        store = Store()
        monkeypatch.setattr(app_module, "_lifecycle_store", store)
        monkeypatch.setattr(app_module, "_lifecycle_calls", _Runner())
        monkeypatch.setattr(
            app_module,
            "_inline_settings",
            SimpleNamespace(worker_poll_seconds=60),
        )
        monkeypatch.setattr(app_module.asyncio, "sleep", fake_sleep)

        with pytest.raises(_StopDrain):
            await app_module._lifecycle_drain_loop()

        assert store.calls == 3
        assert sleeps == [0, 0, 60]

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "progress",
    [
        LifecycleProgress(claimed=1, waiting=1),
        LifecycleProgress(claimed=1, failed=1),
        LifecycleProgress(),
    ],
)
def test_lifecycle_drain_waits_after_pending_failed_or_idle(progress, monkeypatch):
    async def scenario():
        sleeps: list[float] = []

        class Store:
            def __init__(self) -> None:
                self.calls = 0

            def run_ready(self, *, limit):
                assert limit == 1
                self.calls += 1
                return progress

        async def fake_sleep(delay):
            sleeps.append(delay)
            raise _StopDrain

        store = Store()
        monkeypatch.setattr(app_module, "_lifecycle_store", store)
        monkeypatch.setattr(app_module, "_lifecycle_calls", _Runner())
        monkeypatch.setattr(
            app_module,
            "_inline_settings",
            SimpleNamespace(worker_poll_seconds=60),
        )
        monkeypatch.setattr(app_module.asyncio, "sleep", fake_sleep)

        with pytest.raises(_StopDrain):
            await app_module._lifecycle_drain_loop()

        assert store.calls == 1
        assert sleeps == [60]

    asyncio.run(scenario())


def test_lifecycle_drain_waits_after_progress_exception(monkeypatch):
    async def scenario():
        sleeps: list[float] = []

        class Store:
            def __init__(self) -> None:
                self.calls = 0

            def run_ready(self, *, limit):
                assert limit == 1
                self.calls += 1
                raise RuntimeError("transient")

        async def fake_sleep(delay):
            sleeps.append(delay)
            raise _StopDrain

        store = Store()
        monkeypatch.setattr(app_module, "_lifecycle_store", store)
        monkeypatch.setattr(app_module, "_lifecycle_calls", _Runner())
        monkeypatch.setattr(
            app_module,
            "_inline_settings",
            SimpleNamespace(worker_poll_seconds=60),
        )
        monkeypatch.setattr(app_module.asyncio, "sleep", fake_sleep)

        with pytest.raises(_StopDrain):
            await app_module._lifecycle_drain_loop()

        assert store.calls == 1
        assert sleeps == [60]

    asyncio.run(scenario())


def test_lifecycle_drain_cancellation_leaves_runner_drainable(monkeypatch):
    async def scenario():
        started = threading.Event()
        release = threading.Event()

        class Store:
            def run_ready(self, *, limit):
                assert limit == 1
                started.set()
                release.wait(timeout=1)
                return LifecycleProgress(claimed=1, succeeded=1)

        runner = BoundedCallRunner(
            1,
            max_waiters=1,
            wait_timeout=1,
            thread_name_prefix="test-lifecycle-cancel",
        )
        monkeypatch.setattr(app_module, "_lifecycle_store", Store())
        monkeypatch.setattr(app_module, "_lifecycle_calls", runner)
        monkeypatch.setattr(
            app_module,
            "_inline_settings",
            SimpleNamespace(worker_poll_seconds=60),
        )

        task = asyncio.create_task(app_module._lifecycle_drain_loop())
        assert await asyncio.to_thread(started.wait, 1)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        release.set()
        await runner.close()
        assert runner.retained_futures == 0

    asyncio.run(scenario())


def test_lifespan_cleans_started_lifecycle_task_when_later_startup_fails(monkeypatch):
    async def scenario():
        cancelled = asyncio.Event()

        class Closable:
            async def close(self):
                pass

            async def aclose(self):
                pass

        class Hub:
            async def start(self):
                await asyncio.sleep(0)
                raise RuntimeError("draft startup failed")

            async def stop(self):
                pass

        async def drain():
            try:
                await asyncio.Event().wait()
            finally:
                cancelled.set()

        task = asyncio.create_task(drain())
        monkeypatch.setattr(app_module, "_start_lifecycle_drain", lambda: task)

        monkeypatch.setattr(app_module, "_draft_stream_hub", Hub())
        monkeypatch.setattr(app_module, "_inline_capacity", Closable())
        monkeypatch.setattr(app_module, "_inline_generation", Closable())
        monkeypatch.setattr(app_module, "_inline_calls", Closable())
        monkeypatch.setattr(app_module, "_canonical_read_calls", Closable())
        monkeypatch.setattr(app_module, "_lifecycle_calls", Closable())
        monkeypatch.setattr(
            app_module.RuntimeSettings,
            "from_env",
            lambda: SimpleNamespace(
                generation_execution_mode=app_module.GenerationExecutionMode.WORKER,
                generation_fleet_budget_path=None,
            ),
        )
        try:
            with pytest.raises(RuntimeError, match="draft startup failed"):
                async with app_module._lifespan(app_module.app):
                    pass
            assert cancelled.is_set()
        finally:
            if not task.done():
                task.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await task

    asyncio.run(scenario())


def test_two_sequential_lifespans_recreate_and_drain_lifecycle_runner(monkeypatch):
    async def scenario():
        calls = 0

        class Store:
            def run_ready(self, *, limit):
                nonlocal calls
                assert limit == 1
                calls += 1

        class Closable:
            async def close(self):
                pass

            async def aclose(self):
                pass

        class Hub:
            async def start(self):
                pass

            async def stop(self):
                pass

        async def wait_for_call(target):
            async with asyncio.timeout(1):
                while calls < target:
                    await asyncio.sleep(0)

        first_runner = BoundedCallRunner(
            2,
            max_waiters=8,
            wait_timeout=0.25,
            thread_name_prefix="test-lifecycle",
        )
        monkeypatch.setattr(app_module, "_lifecycle_calls", first_runner)
        monkeypatch.setattr(app_module, "_lifecycle_store", Store())
        monkeypatch.setattr(
            app_module,
            "_inline_settings",
            SimpleNamespace(
                worker_poll_seconds=0.001,
                lifecycle_max_concurrency=2,
                lifecycle_max_waiters=None,
                lifecycle_wait_timeout_seconds=None,
            ),
        )
        monkeypatch.setattr(app_module, "_draft_stream_hub", Hub())
        monkeypatch.setattr(app_module, "_inline_capacity", Closable())
        monkeypatch.setattr(app_module, "_inline_generation", Closable())
        monkeypatch.setattr(app_module, "_inline_calls", Closable())
        monkeypatch.setattr(app_module, "_canonical_read_calls", Closable())
        monkeypatch.setattr(
            app_module.RuntimeSettings,
            "from_env",
            lambda: SimpleNamespace(
                generation_execution_mode=app_module.GenerationExecutionMode.INLINE,
                generation_fleet_budget_path=None,
            ),
        )

        async with app_module._lifespan(app_module.app):
            await wait_for_call(1)
        assert first_runner.closed
        assert first_runner.retained_futures == 0

        async with app_module._lifespan(app_module.app):
            second_runner = app_module._lifecycle_calls
            assert second_runner is not first_runner
            await wait_for_call(2)
        assert second_runner.closed
        assert second_runner.retained_futures == 0

    asyncio.run(scenario())
