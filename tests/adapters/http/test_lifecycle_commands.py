from __future__ import annotations

import asyncio
import threading
from dataclasses import asdict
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
    LifecycleAcceptance,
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
    # The drain reads this when a pass raises, to tell a shutdown apart from a
    # transient failure. A double that omits it would read as "still open".
    closed = False

    def __init__(self) -> None:
        self.roles = []

    async def run(self, operation, *args, **kwargs):
        self.roles.append(kwargs.pop("role", None))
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
        # Results an inline execution would settle at admission, by operation id.
        self.settled = {}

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

    def accept_and_execute(self, command, *, allow_new=True):
        # Goes through `accept` so a test that patches admission keeps its patch.
        status = self.accept(command, allow_new=allow_new)
        completion = self.settled.get(command.operation_id)
        if completion is not None:
            status = LifecycleCommandStatus(
                operation_id=status.operation_id,
                run_id=status.run_id,
                command_kind=status.command_kind,
                state=LifecycleCommandState.SUCCEEDED,
            )
            self.operations[command.operation_id] = status
        return LifecycleAcceptance(status=status, completion=completion, executed=True)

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


def test_completion_wire_preserves_optional_persisted_run_state(lifecycle_client, monkeypatch):
    client, store = lifecycle_client
    (legacy,) = store.claim_completions(limit=20)
    state = {
        "eventId": "state:persisted-terminal",
        "eventKind": "RUN_STATE",
        "schemaVersion": 1,
        "ownerId": "owner",
        "runId": "run-1",
        "characterUid": CHARACTER_UID,
        "chapterUid": CHAPTER_UID,
        "stateVersion": 7,
        "committedAt": "2026-09-12T01:02:03.123456Z",
        "digest": "d" * 64,
        "status": "COMPLETED",
        "admissionClosed": True,
        "turnLimit": 10,
        "usedTurns": 1,
        "assessedThroughTurn": 1,
        "cutoffTurn": 1,
        "contentRef": "release-1",
    }
    completion = SimpleNamespace(**(asdict(legacy) | {"run_state": state}))
    monkeypatch.setattr(store, "claim_completions", lambda **kwargs: (completion,))

    response = client.post(
        "/internal/lifecycle-completions:claim",
        json={"limit": 20},
        headers={"X-RQC-Internal-Token": "secret"},
    )

    assert response.status_code == 200
    (wire,) = response.json()["completions"]
    assert wire.get("runState") == state
    assert wire["resultDigest"] == legacy.result_digest
    assert wire["resultVersion"] == legacy.result_version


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


def test_lifecycle_acceptance_executes_on_the_execution_role_and_returns_a_settled_200(
    lifecycle_client, monkeypatch
):
    """A command that can finish at admission comes back done, with its result.

    The body carries the same completion the claim endpoint would return, under
    a completion claim token, so the API's receive and ACK path is unchanged.
    Nothing is left for the drain, so it is not woken.
    """

    client, store = lifecycle_client
    monkeypatch.setenv("RQC_LIFECYCLE_COMMANDS_ENABLED", "true")
    woken = []
    monkeypatch.setattr(app_module, "_wake_lifecycle_drain", lambda: woken.append(True))
    store.settled["op-1"] = store.claim_completions(limit=20)[0]

    response = client.post(
        "/v1/runs/run-1/lifecycle",
        json=_command_body(),
        headers={"X-User-Id": "owner", "X-RQC-Internal-Token": "secret"},
    )

    assert response.status_code == 200
    body = response.json()
    assert {key: body[key] for key in ("operationId", "runId", "commandKind", "state")} == {
        "operationId": "op-1", "runId": "run-1", "commandKind": "FINALIZE", "state": "SUCCEEDED",
    }
    claimed = client.post(
        "/internal/lifecycle-completions:claim",
        json={"limit": 20},
        headers={"X-RQC-Internal-Token": "secret"},
    ).json()["completions"][0]
    assert body["completion"] == claimed
    assert woken == []
    assert app_module._lifecycle_calls.roles[0] == app_module.LIFECYCLE_EXECUTION_ROLE


def test_lifecycle_acceptance_that_must_wait_keeps_the_202_envelope_and_wakes_the_drain(
    lifecycle_client, monkeypatch
):
    client, store = lifecycle_client
    monkeypatch.setenv("RQC_LIFECYCLE_COMMANDS_ENABLED", "true")
    woken = []
    monkeypatch.setattr(app_module, "_wake_lifecycle_drain", lambda: woken.append(True))

    response = client.post(
        "/v1/runs/run-1/lifecycle",
        json=_command_body(),
        headers={"X-User-Id": "owner", "X-RQC-Internal-Token": "secret"},
    )

    assert response.status_code == 202
    assert "completion" not in response.json()
    assert woken == [True]


def test_inline_execution_can_be_switched_off_and_admission_then_only_persists(
    lifecycle_client, monkeypatch
):
    client, store = lifecycle_client
    monkeypatch.setenv("RQC_LIFECYCLE_COMMANDS_ENABLED", "true")
    monkeypatch.setenv("RQC_LIFECYCLE_INLINE_EXECUTION_ENABLED", "false")
    store.settled["op-1"] = store.claim_completions(limit=20)[0]

    response = client.post(
        "/v1/runs/run-1/lifecycle",
        json=_command_body(),
        headers={"X-User-Id": "owner", "X-RQC-Internal-Token": "secret"},
    )

    assert response.status_code == 202
    assert response.json()["state"] == "PENDING"
    assert app_module._lifecycle_calls.roles[0] == app_module.LIFECYCLE_CONTROL_ROLE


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


@pytest.mark.parametrize("outcome", ["succeeded", "waiting", "failed"])
def test_lifecycle_drain_advances_ready_batches_after_any_claimed_work(monkeypatch, outcome):
    async def scenario():
        drained = asyncio.Event()
        pending = list(range(43))
        processed = []

        class Store:
            def run_one_ready(self, *, recover_expired=False, pass_id=None):
                if not pending:
                    return LifecycleProgress()
                processed.append(pending.pop(0))
                if not pending:
                    drained.set()
                return LifecycleProgress(claimed=1, **{outcome: 1})

        monkeypatch.setattr(app_module, "_lifecycle_store", Store())
        monkeypatch.setattr(app_module, "_lifecycle_calls", _Runner())
        monkeypatch.setattr(
            app_module,
            "_inline_settings",
            SimpleNamespace(worker_poll_seconds=60, lifecycle_max_concurrency=2),
        )
        tasks = app_module._start_lifecycle_drain()
        try:
            await asyncio.wait_for(drained.wait(), 5)
            assert processed == list(range(43))
        finally:
            await app_module._stop_lifecycle_drain(tasks)

    asyncio.run(scenario())


@pytest.mark.parametrize("outcome", ["waiting", "succeeded", "error", "idle"])
def test_lifecycle_drain_bounds_immediate_scans_and_parks_without_spin(monkeypatch, outcome):
    async def scenario():
        calls = 0

        class Store:
            def run_one_ready(self, *, recover_expired=False, pass_id=None):
                nonlocal calls
                calls += 1
                if outcome == "error":
                    raise RuntimeError("transient")
                if outcome == "idle":
                    return LifecycleProgress()
                return LifecycleProgress(claimed=1, **{outcome: 1})

        async def until(predicate):
            async with asyncio.timeout(5):
                while not predicate():
                    await asyncio.sleep(0)

        monkeypatch.setattr(app_module, "_lifecycle_store", Store())
        monkeypatch.setattr(app_module, "_lifecycle_calls", _Runner())
        monkeypatch.setattr(
            app_module,
            "_inline_settings",
            SimpleNamespace(worker_poll_seconds=60, lifecycle_max_concurrency=2),
        )
        tasks = app_module._start_lifecycle_drain()
        wake = app_module._lifecycle_wake
        try:
            if outcome in {"idle", "error"}:
                # Nothing was claimable, so each consumer parks after one scan
                # and does not scan again until something wakes it.
                await until(lambda: calls >= len(tasks))
                before = calls
                for _ in range(5):
                    await asyncio.sleep(0)
                assert calls == before == len(tasks)
                assert wake.revision == 0, "a parked consumer republished the wake"
            else:
                # Ready work keeps arriving. The pass budget still bounds one
                # turn: a consumer that used it republishes the wake and yields
                # instead of holding on, which is what keeps the backlog moving
                # without waiting for the poll.
                await until(lambda: wake.revision >= 1)
                assert calls >= app_module._LIFECYCLE_DRAIN_MAX_PASSES
        finally:
            await app_module._stop_lifecycle_drain(tasks)

    asyncio.run(scenario())


def test_lifecycle_acceptance_wakes_parked_drain_after_accept_returns(monkeypatch):
    async def scenario():
        parked = asyncio.Event()
        processed = asyncio.Event()
        store = _LifecycleStore()
        pending = []
        accept = store.accept

        def accept_and_commit(command, **kwargs):
            result = accept(command, **kwargs)
            pending.append(command.operation_id)
            return result

        def run_one_ready(*, recover_expired=False, pass_id=None):
            if pending:
                assert store.operations[pending.pop()].state is LifecycleCommandState.PENDING
                processed.set()
                return LifecycleProgress(claimed=1, succeeded=1)
            parked.set()
            return LifecycleProgress()

        monkeypatch.setattr(store, "accept", accept_and_commit)
        monkeypatch.setattr(store, "run_one_ready", run_one_ready, raising=False)
        monkeypatch.setattr(app_module, "_lifecycle_store", store)
        monkeypatch.setattr(app_module, "_lifecycle_calls", _Runner())
        monkeypatch.setenv("RQC_LIFECYCLE_COMMANDS_ENABLED", "true")
        monkeypatch.setattr(
            app_module,
            "_inline_settings",
            SimpleNamespace(worker_poll_seconds=60, lifecycle_max_concurrency=1),
        )
        tasks = app_module._start_lifecycle_drain()
        try:
            await asyncio.wait_for(parked.wait(), 5)
            request = Request({"type": "http", "headers": []})
            request.state.user_id = "owner"
            body = app_module.LifecycleCommandBody(**_command_body())

            async def parse_body(*args):
                return body

            monkeypatch.setattr(app_module, "_parse_lifecycle_body", parse_body)
            result = await app_module.lifecycle_command("run-1", request)
            assert result["state"] == "PENDING"
            await asyncio.wait_for(processed.wait(), 5)
        finally:
            await app_module._stop_lifecycle_drain(tasks)

    asyncio.run(scenario())


def test_lifecycle_wake_during_scan_is_not_lost_before_wait(monkeypatch):
    async def scenario():
        scanned = asyncio.Event()
        release_scan = asyncio.Event()
        recovered = asyncio.Event()
        scans = 0

        class Store:
            def run_one_ready(self, *, recover_expired=False, pass_id=None):
                nonlocal scans
                scans += 1
                if scans > 1:
                    recovered.set()
                return LifecycleProgress()

        class Runner(_Runner):
            async def run(self, operation, *args, **kwargs):
                progress = await super().run(operation, *args, **kwargs)
                if scans == 1:
                    scanned.set()
                    await release_scan.wait()
                return progress

        monkeypatch.setattr(app_module, "_lifecycle_store", Store())
        monkeypatch.setattr(app_module, "_lifecycle_calls", Runner())
        monkeypatch.setattr(
            app_module,
            "_inline_settings",
            SimpleNamespace(worker_poll_seconds=60, lifecycle_max_concurrency=1),
        )
        tasks = app_module._start_lifecycle_drain()
        try:
            await asyncio.wait_for(scanned.wait(), 5)
            wake = getattr(app_module, "_wake_lifecycle_drain", lambda: None)
            wake()
            release_scan.set()
            await asyncio.wait_for(recovered.wait(), 5)
        finally:
            await app_module._stop_lifecycle_drain(tasks)

    asyncio.run(scenario())


def test_lifecycle_fallback_rescans_without_local_wake(monkeypatch):
    async def scenario():
        recovered = asyncio.Event()
        scans = 0

        class Store:
            def run_one_ready(self, *, recover_expired=False, pass_id=None):
                nonlocal scans
                scans += 1
                if scans == 2:
                    recovered.set()
                return LifecycleProgress()

        monkeypatch.setattr(app_module, "_lifecycle_store", Store())
        monkeypatch.setattr(app_module, "_lifecycle_calls", _Runner())
        monkeypatch.setattr(
            app_module,
            "_inline_settings",
            SimpleNamespace(worker_poll_seconds=0.01, lifecycle_max_concurrency=1),
        )
        tasks = app_module._start_lifecycle_drain()
        try:
            await asyncio.wait_for(recovered.wait(), 5)
            assert scans == 2
        finally:
            await app_module._stop_lifecycle_drain(tasks)

    asyncio.run(scenario())


@pytest.mark.parametrize("failed", [False, True])
def test_local_stream_completion_wakes_lifecycle_without_changing_frames(monkeypatch, failed):
    async def scenario():
        wake = app_module._LifecycleWake()

        async def stream():
            yield "data: accepted\n\n"
            assert wake.revision == 0
            if failed:
                raise RuntimeError("disconnected")
            yield "data: output_ready\n\n"

        monkeypatch.setattr(app_module, "_lifecycle_wake", wake, raising=False)
        wrap = getattr(app_module, "_wake_lifecycle_after_stream", lambda value: value)
        frames = []
        try:
            async for frame in wrap(stream()):
                frames.append(frame)
        except RuntimeError:
            assert failed
        assert frames[0] == "data: accepted\n\n"
        if not failed:
            assert frames[-1] == "data: output_ready\n\n"
        assert wake.revision == 1

    asyncio.run(scenario())


@pytest.mark.parametrize("opening", [False, True])
def test_inline_routes_wake_lifecycle_after_stream_cleanup(monkeypatch, opening):
    async def scenario():
        wake = app_module._LifecycleWake()
        cleaned = asyncio.Event()

        class Service:
            async def open(self, *args, **kwargs):
                return object()

            open_opening = open

        async def stream(**kwargs):
            try:
                yield "data: output_ready\n\n"
            finally:
                cleaned.set()

        monkeypatch.setattr(app_module, "_lifecycle_wake", wake, raising=False)
        monkeypatch.setattr(app_module, "_inline_calls", _Runner())
        monkeypatch.setattr(app_module, "_inline_generation", Service())
        monkeypatch.setattr(app_module, "inline_generation_stream", stream)
        monkeypatch.setattr(app_module._store, "require_owned_run", lambda *args, **kwargs: None)
        monkeypatch.setattr(
            app_module.RuntimeSettings, "from_env",
            lambda: SimpleNamespace(
                generation_execution_mode=app_module.GenerationExecutionMode.INLINE
            ),
        )
        request = Request({"type": "http", "headers": []})
        if opening:
            response = await app_module.open_session_opening_stream(
                "run-1", request, app_module.OpenOpeningBody(clientMessageId="message-1"),
                x_user_id="owner",
            )
        else:
            response = await app_module.send_message_stream(
                "run-1", request,
                app_module.SendMessageBody(clientMessageId="message-1", userMessage="hello"),
                x_user_id="owner",
            )
        assert [frame async for frame in response.body_iterator] == ["data: output_ready\n\n"]
        assert cleaned.is_set()
        assert wake.revision == 1

    asyncio.run(scenario())


def test_lifecycle_drain_cancellation_leaves_runner_drainable(monkeypatch):
    async def scenario():
        started = threading.Event()
        release = threading.Event()

        class Store:
            def run_one_ready(self, *, recover_expired=False, pass_id=None):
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
            SimpleNamespace(worker_poll_seconds=60, lifecycle_max_concurrency=1),
        )

        tasks = app_module._start_lifecycle_drain()
        assert await asyncio.to_thread(started.wait, 1)
        await app_module._stop_lifecycle_drain(tasks)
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
        monkeypatch.setattr(app_module, "_start_lifecycle_drain", lambda: (task,))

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
            def run_one_ready(self, *, recover_expired=False, pass_id=None):
                nonlocal calls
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
