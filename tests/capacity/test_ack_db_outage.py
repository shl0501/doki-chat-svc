from copy import deepcopy

import pytest

from scripts.capacity.ack_db_outage import validate_container, validate_outage_recovery


def owned(tmp_path):
    return dict(
        Id="a" * 64,
        Name="/rqc-capacity-abcdef123456",
        Config=dict(Image="postgres:16.15-alpine", Labels={"codex.capacity": "abcdef123456"}),
        HostConfig={"PortBindings": {"5432/tcp": [{"HostIp": "127.0.0.1", "HostPort": "55439"}]}},
        Mounts=[
            dict(
                Source=str(tmp_path / "postgres-password"),
                Destination="/run/secrets/pg-password",
                RW=False,
            )
        ],
    )


def test_container_requires_exact_runtime_ownership(tmp_path):
    config = dict(CONTAINER="rqc-capacity-abcdef123456", PG_PORT=55439)
    value = owned(tmp_path)
    assert validate_container(value, config, tmp_path) == "a" * 64
    for path, changed in [
        ("Name", "/user-db"),
        ("Id", "invalid"),
        ("Config", {"Labels": {}}),
        ("Mounts", []),
    ]:
        with pytest.raises(ValueError):
            validate_container(value | {path: changed}, config, tmp_path)


def test_recovery_requires_actual_exact_target_transport_failure_and_same_effects():
    before = dict(
        boundary="api_applied_commit_before_source_ack",
        event_id="e",
        digest="d",
        effects={"history": [1, 2]},
        canonical_count=1,
        history_count=2,
    )
    after = before | dict(
        state="applied", ack_pending=False, receipt_digest="d", tombstone_exact=True
    )
    failure = dict(
        event_id="e",
        digest="d",
        failure="RunEventTransportError",
        db_stopped=True,
        http_response_rejected=True,
    )
    validate_outage_recovery(before, after, failure)
    for altered in [
        failure | {"event_id": "wrong"},
        failure | {"failure": "timeout_timer"},
        failure | {"db_stopped": False},
        failure | {"http_response_rejected": False},
    ]:
        with pytest.raises(ValueError):
            validate_outage_recovery(before, after, altered)
    with pytest.raises(ValueError):
        validate_outage_recovery(before | {"boundary": "before_commit"}, after, failure)
    for key in ("event_id", "digest"):
        with pytest.raises(ValueError):
            validate_outage_recovery(before, after | {key: "wrong"}, failure)
    changed = deepcopy(after)
    changed["effects"]["history"].append(3)
    with pytest.raises(ValueError):
        validate_outage_recovery(before, changed, failure)


@pytest.mark.parametrize("cancel_twice", [False, True])
def test_cancelled_stop_is_joined_before_restart(monkeypatch, cancel_twice):
    import asyncio

    from scripts.capacity import ack_db_outage as module

    async def exercise():
        context = module.stopped_database
        entered, release = asyncio.Event(), asyncio.Event()
        order = []

        class Database:
            def stop(self):
                pass

            def start(self):
                pass

        async def fake_thread(fn):
            if fn.__name__ == "stop":
                order.append("stop_started")
                entered.set()
                await release.wait()
                order.append("stop_finished")
            else:
                order.append("restart")

        monkeypatch.setattr(module.asyncio, "to_thread", fake_thread)

        async def operation():
            async with context(Database()):
                raise AssertionError("cancelled stop must not enter fault body")

        task = asyncio.create_task(operation())
        await asyncio.wait_for(entered.wait(), timeout=1)
        task.cancel()
        await asyncio.sleep(0)
        assert order == ["stop_started"]
        assert not task.done()
        if cancel_twice:
            task.cancel()
            await asyncio.sleep(0)
            assert order == ["stop_started"]
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert order == ["stop_started", "stop_finished", "restart"]

    asyncio.run(exercise())
