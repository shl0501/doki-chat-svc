from copy import deepcopy
from datetime import UTC

import pytest

from scripts.capacity.after_apply_fault import validate_boundary, validate_recovery


def evidence():
    return dict(
        boundary="api_applied_commit_before_source_ack",
        pid=12,
        event_id="evt",
        digest="digest",
        receipt_digest="digest",
        state="applied",
        ack_pending=True,
        claim_exact=True,
        claim_live=True,
        control_applied=True,
        identity_exact=True,
        canonical_count=1,
        history_count=2,
        effects={"history": ["user", "character"], "turn": ["ready"]},
    )


def test_exact_committed_boundary():
    validate_boundary(evidence(), 12)


@pytest.mark.parametrize(
    "field,value",
    [
        ("boundary", "before_commit"),
        ("pid", 13),
        ("state", "deferred"),
        ("ack_pending", False),
        ("claim_exact", False),
        ("claim_live", False),
        ("identity_exact", False),
        ("control_applied", False),
        ("canonical_count", 2),
        ("history_count", 4),
    ],
)
def test_rejects_false_boundary(field, value):
    item = evidence()
    item[field] = value
    with pytest.raises(ValueError):
        validate_boundary(item, 12)


def test_duplicate_exact_identity_and_unchanged_effects():
    before = evidence()
    after = deepcopy(before)
    after.update(ack_pending=False, tombstone_exact=True)
    duplicate = dict(event_id="evt", digest="digest", outcome="duplicate")
    validate_recovery(before, after, duplicate)
    for change in [dict(event_id="other"), dict(digest="other"), dict(outcome="applied")]:
        with pytest.raises(ValueError):
            validate_recovery(before, after, duplicate | change)
    after["effects"]["history"].append("duplicate")
    with pytest.raises(ValueError):
        validate_recovery(before, after, duplicate)


@pytest.mark.parametrize("database_outage", [False, True])
def test_ack_hook_stops_before_network_and_records_exact_control_apply(
    monkeypatch, tmp_path, database_outage
):
    import asyncio

    asyncio.run(_exercise_hook(monkeypatch, tmp_path, database_outage))


async def _exercise_hook(monkeypatch, tmp_path, database_outage):
    import asyncio
    import json
    import sys
    from datetime import datetime, timedelta
    from types import ModuleType, SimpleNamespace

    from scripts.capacity.after_apply_fault import install

    wire = dict(
        eventKind="GENERATION_TERMINAL", jobId="job", attempt=2, eventId="evt", digest="digest"
    )
    event = SimpleNamespace(to_wire=lambda: wire)
    calls = []

    async def claim(**kwargs):
        return [
            SimpleNamespace(
                event=event,
                claim_token="token",
                claim_deadline=datetime.now(UTC) + timedelta(seconds=120),
            )
        ]

    async def apply(db, received):
        calls.append("apply")
        return "applied"

    class RunEventTransportError(Exception):
        pass

    class LifecycleTransportError(Exception):
        pass

    async def ack(reference):
        calls.append("network_ack")
        if database_outage and reference["eventId"] == "evt":
            raise RunEventTransportError() from LifecycleTransportError(
                "unexpected lifecycle response"
            )
        return True

    for name in ("app", "app.services", "app.services.character", "app.services.conversation"):
        monkeypatch.setitem(sys.modules, name, ModuleType(name))
    transport = SimpleNamespace(
        claim_events=claim, ack_event=ack, RunEventTransportError=RunEventTransportError
    )
    consumer = SimpleNamespace(apply_run_event=apply)
    monkeypatch.setattr(
        sys.modules["app.services.character"], "chat_svc_events", transport, raising=False
    )
    monkeypatch.setattr(
        sys.modules["app.services.conversation"], "run_event_consumer", consumer, raising=False
    )
    (tmp_path / "control-barrier.arm").write_text(json.dumps(dict(jobId="job", attempt=2)))
    install(tmp_path, database_outage=database_outage)
    await transport.claim_events()
    await consumer.apply_run_event(None, event)
    task = asyncio.create_task(
        transport.ack_event(dict(eventId="evt", digest="digest", claimToken="token"))
    )
    await asyncio.sleep(0)
    try:
        assert not task.done()
        marker = json.loads((tmp_path / "control-barrier.reached.json").read_text())
        assert marker["apply"]["event_id"] == "evt"
        assert marker["apply"]["outcome"] == "applied"
        assert calls == ["apply"]
        if database_outage:
            (tmp_path / "control-db-stopped.json").write_text("{}")
            (tmp_path / "control-barrier.release").write_text("{}")
            with pytest.raises(RunEventTransportError):
                await task
            failure = json.loads((tmp_path / "control-ack-failure.json").read_text())
            assert failure["http_response_rejected"] is True
            assert (failure["event_id"], failure["digest"], failure["db_stopped"]) == (
                "evt",
                "digest",
                True,
            )
    finally:
        if not task.done():
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
    assert await transport.ack_event(dict(eventId="other", digest="other", claimToken="token"))
    assert calls == (
        ["apply", "network_ack", "network_ack"] if database_outage else ["apply", "network_ack"]
    )
