"""Harness-only exact post-commit/pre-ACK process-loss boundary and oracles."""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import time
from datetime import UTC, datetime
from pathlib import Path

BOUNDARY = "api_applied_commit_before_source_ack"


def validate_boundary(value, pid):
    if not (
        value.get("boundary") == BOUNDARY
        and value.get("pid") == pid
        and value.get("state") == "applied"
        and value.get("ack_pending") is True
        and all(
            value.get(key) is True
            for key in ("claim_exact", "claim_live", "control_applied", "identity_exact")
        )
        and value.get("canonical_count") == 1
        and value.get("history_count") == 2
    ):
        raise ValueError("NOT_EXERCISED: exact committed control apply boundary missing")


def validate_recovery(before, after, duplicate):
    if not (
        (duplicate.get("event_id"), duplicate.get("digest"), duplicate.get("outcome"))
        == (before["event_id"], before["digest"], "duplicate")
        and after.get("event_id") == before["event_id"]
        and after.get("digest") == before["digest"]
        and after.get("receipt_digest") == before["digest"]
        and after.get("state") == "applied"
        and after.get("ack_pending") is False
        and after.get("tombstone_exact") is True
        and after.get("effects") == before["effects"]
        and after.get("canonical_count") == 1
        and after.get("history_count") == 2
    ):
        raise ValueError("redelivery identity, ACK, or exactly-once effect mismatch")


def install(directory: Path, *, database_outage=False):
    """Wrap only this disposable control process; no product callback is changed."""
    from app.services.character import chat_svc_events as transport
    from app.services.conversation import run_event_consumer as consumer

    from scripts.capacity.runtime import private_json

    arm = directory / "control-barrier.arm"
    reached = directory / "control-barrier.reached.json"
    original_claim, original_ack = transport.claim_events, transport.ack_event
    original_apply = consumer.apply_run_event
    target_claims, outcomes = {}, {}

    def target(wire):
        if not arm.exists():
            return False
        selected = json.loads(arm.read_text())
        return (
            wire.get("eventKind") == "GENERATION_TERMINAL"
            and wire.get("jobId") == selected["jobId"]
            and wire.get("attempt") == selected["attempt"]
        )

    async def claim(*args, **kwargs):
        claims = await original_claim(*args, **kwargs)
        for item in claims:
            wire = item.event.to_wire()
            if target(wire):
                target_claims[wire["eventId"]] = dict(
                    event_id=wire["eventId"],
                    digest=wire["digest"],
                    claimTokenHash=hashlib.sha256(item.claim_token.encode()).hexdigest(),
                    claimDeadline=item.claim_deadline.isoformat(),
                )
        return claims

    async def apply(db, event):
        outcome = await original_apply(db, event)
        wire = event.to_wire()
        if target(wire):
            observation = dict(
                event_id=wire["eventId"],
                digest=wire["digest"],
                outcome=str(outcome),
                pid=os.getpid(),
            )
            outcomes[wire["eventId"]] = observation
            if str(outcome) == "duplicate" and not (directory / "control-duplicate.json").exists():
                private_json(directory / "control-duplicate.json", observation)
        return outcome

    async def ack(reference):
        event_id = reference["eventId"]
        if event_id in target_claims and not reached.exists():
            # flush_event_acks obtained this reference from an independent session
            # filtering committed state=applied. Parent additionally reads PG itself.
            selected = target_claims[event_id]
            if (
                reference["digest"] != selected["digest"]
                or hashlib.sha256(reference["claimToken"].encode()).hexdigest()
                != selected["claimTokenHash"]
            ):
                raise ValueError("target ACK changed identity")
            private_json(
                reached,
                dict(selected, boundary=BOUNDARY, pid=os.getpid(), apply=outcomes.get(event_id)),
            )
            if database_outage:
                while not (directory / "control-barrier.release").exists():
                    await asyncio.sleep(0.05)
            else:
                await asyncio.Event().wait()  # existing consumer timeout bounds this wait
        try:
            return await original_ack(reference)
        except transport.RunEventTransportError as exc:
            failure_path = directory / "control-ack-failure.json"
            if database_outage and event_id in target_claims and not failure_path.exists():
                private_json(
                    failure_path,
                    dict(
                        event_id=event_id,
                        digest=reference["digest"],
                        pid=os.getpid(),
                        failure="RunEventTransportError",
                        http_response_rejected=(
                            type(exc.__cause__).__name__ == "LifecycleTransportError"
                            and str(exc.__cause__) == "unexpected lifecycle response"
                        ),
                        db_stopped=(directory / "control-db-stopped.json").exists(),
                    ),
                )
            raise

    transport.claim_events, transport.ack_event = claim, ack
    consumer.apply_run_event = apply


def snapshot(runtime_path, original, marker):
    from scripts.capacity.audit import _connection, _rows

    with _connection(runtime_path, "api") as conn:
        receipt = _rows(
            conn,
            "SELECT state,digest,ack_pending,claim_token,claim_until "
            "FROM chat_run_event_receipt WHERE event_id=%s",
            (marker["event_id"],),
        )
        turns = _rows(
            conn,
            "SELECT id,chat_svc_run_id,generation_job_id,generation_attempt,status,"
            "committed_turn_no,terminal_event_id FROM chat_stream_turn WHERE id=%s",
            (original["api_turn_id"],),
        )
        history = _rows(
            conn,
            "SELECT * FROM chatting_history WHERE chat_stream_turn_id=%s ORDER BY id",
            (original["api_turn_id"],),
        )
    with _connection(runtime_path, "chat") as conn:
        source = _rows(
            conn,
            "SELECT payload,digest,claim_token,claim_until FROM runtime.run_events "
            "WHERE event_id=%s",
            (marker["event_id"],),
        )
        tombstones = _rows(
            conn,
            "SELECT digest FROM runtime.run_event_tombstones WHERE event_id=%s",
            (marker["event_id"],),
        )
        canonical = _rows(
            conn,
            "SELECT * FROM runtime.dialogue_turns WHERE run_id=%s AND turn_no=%s",
            (original["run_id"], original["turn_no"]),
        )
    row = receipt[0] if len(receipt) == 1 else {}
    turn = turns[0] if len(turns) == 1 else {}
    event = source[0] if len(source) == 1 else {}
    wire = event.get("payload", {})
    return dict(
        marker,
        state=row.get("state"),
        receipt_digest=row.get("digest"),
        ack_pending=row.get("ack_pending"),
        control_applied=tuple(
            (marker.get("apply") or {}).get(key) for key in ("event_id", "digest", "outcome", "pid")
        )
        == (marker["event_id"], marker["digest"], "applied", marker["pid"]),
        claim_exact=bool(event)
        and row.get("digest") == event.get("digest") == marker["digest"]
        and row.get("claim_token") == event.get("claim_token")
        and hashlib.sha256((event.get("claim_token") or "").encode()).hexdigest()
        == marker["claimTokenHash"]
        and row.get("claim_until")
        == event.get("claim_until")
        == datetime.fromisoformat(marker["claimDeadline"]),
        claim_live=bool(event.get("claim_until") and event["claim_until"] > datetime.now(UTC)),
        identity_exact=(
            turn.get("chat_svc_run_id"),
            turn.get("generation_job_id"),
            turn.get("generation_attempt"),
            turn.get("committed_turn_no"),
        )
        == (original["run_id"], original["job_id"], original["attempt"], original["turn_no"])
        and wire.get("runId") == original["run_id"]
        and wire.get("jobId") == original["job_id"]
        and wire.get("attempt") == original["attempt"]
        and len(canonical) == 1
        and canonical[0]["client_message_id"] == original["client_message_id"]
        and str(turn.get("terminal_event_id")) == str(wire.get("terminalEventId")),
        canonical_count=len(canonical),
        history_count=len(history),
        effects=dict(turn=turns, history=history, canonical=canonical),
        tombstone_exact=len(tombstones) == 1 and tombstones[0]["digest"] == marker["digest"],
    )


async def crash(owner, output, original):
    from scripts.capacity.runtime import private_json

    barrier = output / "control-barrier.reached.json"
    deadline = min(owner.deadline, time.monotonic() + 30)
    while not barrier.exists():
        if time.monotonic() >= deadline:
            raise RuntimeError("NOT_EXERCISED: post-apply ACK barrier not reached")
        await asyncio.sleep(0.05)
    marker = json.loads(barrier.read_text())
    before = await asyncio.to_thread(snapshot, output / "runtime.json", original, marker)
    validate_boundary(before, owner.processes["api-control"].pid)
    private_json(
        output / "control-after-apply-before.json", json.loads(json.dumps(before, default=str))
    )
    await asyncio.to_thread(owner.stop, "api-control", 1, kill=True)
    # Do not alter SQL lease state. Expired ACK is fenced naturally, then the
    # existing consumer reclaims this same event and recognizes its local receipt.
    until = datetime.fromisoformat(marker["claimDeadline"]).timestamp() + 0.1
    while time.time() < until:
        if time.monotonic() >= owner.deadline - 30:
            raise RuntimeError("source lease exceeds scenario recovery budget")
        await asyncio.sleep(min(0.5, until - time.time()))
    await asyncio.to_thread(owner.replace, "api-control", 1)
    duplicate_path = output / "control-duplicate.json"
    while time.monotonic() < owner.deadline:
        after = await asyncio.to_thread(snapshot, output / "runtime.json", original, marker)
        if duplicate_path.exists() and after["tombstone_exact"] and after["ack_pending"] is False:
            duplicate = json.loads(duplicate_path.read_text())
            if duplicate.get("pid") != owner.processes["api-control"].pid:
                raise ValueError("duplicate outcome not from owned replacement")
            validate_recovery(before, after, duplicate)
            private_json(
                output / "control-after-apply-proof.json",
                dict(
                    boundary=BOUNDARY,
                    event_id=marker["event_id"],
                    digest=marker["digest"],
                    duplicate=duplicate,
                    domain_effects_unchanged=True,
                    exact_ack=True,
                    lease_expired_naturally=True,
                ),
            )
            return
        await asyncio.sleep(0.2)
    raise RuntimeError("post-apply redelivery/ACK deadline exceeded")
