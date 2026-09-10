"""Disposable shared-PG outage before exact source ACK; never an unknown-commit test."""

from __future__ import annotations

import asyncio
import json
import re
import subprocess
import time
from contextlib import asynccontextmanager

from scripts.capacity.after_apply_fault import BOUNDARY, snapshot, validate_boundary
from scripts.capacity.runtime import private_json, remaining_seconds


def validate_container(value, config, output):
    name = config["CONTAINER"]
    suffix = name.removeprefix("rqc-capacity-")
    if not (
        re.fullmatch(r"[0-9a-f]{12}", suffix)
        and value.get("Name") == "/" + name
        and re.fullmatch(r"[0-9a-f]{64}", value.get("Id", ""))
        and value.get("Config", {}).get("Image") == "postgres:16.15-alpine"
        and value.get("Config", {}).get("Labels", {}).get("codex.capacity") == suffix
        and value.get("HostConfig", {}).get("PortBindings", {}).get("5432/tcp")
        == [{"HostIp": "127.0.0.1", "HostPort": str(config["PG_PORT"])}]
        and any(
            m.get("Source") == str(output / "postgres-password")
            and m.get("Destination") == "/run/secrets/pg-password"
            and m.get("RW") is False
            for m in value.get("Mounts", [])
        )
    ):
        raise ValueError("refusing container operation: runtime ownership mismatch")
    return value["Id"]


def validate_outage_recovery(before, after, failure):
    if not (
        before.get("boundary") == BOUNDARY
        and (failure.get("event_id"), failure.get("digest"))
        == (before["event_id"], before["digest"])
        and failure.get("failure") == "RunEventTransportError"
        and failure.get("db_stopped") is True
        and failure.get("http_response_rejected") is True
        and after.get("event_id") == before["event_id"]
        and after.get("digest") == before["digest"]
        and after.get("state") == "applied"
        and after.get("ack_pending") is False
        and after.get("receipt_digest") == before["digest"]
        and after.get("tombstone_exact") is True
        and after.get("effects") == before["effects"]
        and after.get("canonical_count") == 1
        and after.get("history_count") == 2
    ):
        raise ValueError("exact ACK outage/recovery/effects proof missing")


class OwnedDatabase:
    def __init__(self, config, output, deadline):
        self.config, self.output, self.deadline = config, output, deadline
        self.identity = validate_container(self.inspect(config["CONTAINER"]), config, output)

    def command(self, args, maximum=10, check=True):
        return subprocess.run(
            ["docker", *args],
            check=check,
            capture_output=True,
            text=True,
            timeout=remaining_seconds(self.deadline, maximum),
        )

    def inspect(self, identity):
        values = json.loads(self.command(["inspect", identity]).stdout)
        if len(values) != 1:
            raise ValueError("ambiguous owned container")
        return values[0]

    def verified(self):
        value = self.inspect(self.identity)
        if validate_container(value, self.config, self.output) != self.identity:
            raise ValueError("owned container identity changed")
        return value

    def stop(self):
        if not self.verified().get("State", {}).get("Running"):
            raise ValueError("owned database was not running before fault")
        self.command(["stop", "--time", "5", self.identity], maximum=10)
        if self.verified().get("State", {}).get("Running") is not False:
            raise ValueError("database stop was not observed")

    def start(self):
        self.verified()
        self.command(["start", self.identity], maximum=10)
        ready_deadline = min(self.deadline, time.monotonic() + 30)
        while time.monotonic() < ready_deadline:
            result = self.command(
                ["exec", self.identity, "pg_isready", "-U", "capacity_test"], maximum=3, check=False
            )
            if result.returncode == 0 and self.verified().get("State", {}).get("Running") is True:
                return
            time.sleep(0.2)
        raise TimeoutError("owned database restart readiness deadline")


@asynccontextmanager
async def stopped_database(database):
    # Shielding retains the one stop thread across caller cancellation. Its
    # subprocesses each have a finite timeout and share the scenario deadline.
    stop_task = asyncio.create_task(asyncio.to_thread(database.stop))
    try:
        await asyncio.shield(stop_task)
        yield
    finally:

        async def restore():
            try:
                await stop_task
            except Exception:
                pass  # A failed/uncertain stop still requires restart attempt.
            await asyncio.to_thread(database.start)

        cleanup = asyncio.create_task(restore())
        cancelled = False
        while not cleanup.done():
            try:
                await asyncio.shield(cleanup)
            except asyncio.CancelledError:
                cancelled = True
        cleanup.result()
        if cancelled:
            raise asyncio.CancelledError


async def outage(owner, config, output, original):
    from scripts.capacity.audit import AuditError

    barrier = output / "control-barrier.reached.json"
    deadline = min(owner.deadline, time.monotonic() + 30)
    while not barrier.exists():
        if time.monotonic() >= deadline:
            raise RuntimeError("NOT_EXERCISED: committed ACK barrier absent")
        await asyncio.sleep(0.05)
    marker = json.loads(barrier.read_text())
    before = await asyncio.to_thread(snapshot, output / "runtime.json", original, marker)
    validate_boundary(before, owner.processes["api-control"].pid)
    private_json(output / "ack-db-outage-before.json", json.loads(json.dumps(before, default=str)))
    if config["PROFILE"].get("observe_eventual_recovery", False):
        from scripts.capacity.eventual_outage_recovery import snapshot as assessment_snapshot
        from scripts.capacity.eventual_outage_recovery import validate_claim

        assessment = await asyncio.to_thread(assessment_snapshot, output / "runtime.json", original)
        validate_claim(assessment)
        private_json(
            output / "assessment-before-outage.json",
            json.loads(json.dumps(assessment, default=str)),
        )
    database = await asyncio.to_thread(OwnedDatabase, config, output, owner.deadline)
    failure_path = output / "control-ack-failure.json"
    # Even an uncertain stop CLI response must attempt bounded restart of the
    # verified same ID before runtime's existing owned archive/removal cleanup.
    async with stopped_database(database):
        private_json(output / "control-db-stopped.json", dict(container_id=database.identity))
        private_json(output / "control-barrier.release", dict(event_id=marker["event_id"]))
        failure_deadline = min(owner.deadline - 30, time.monotonic() + 15)
        while not failure_path.exists():
            if time.monotonic() >= failure_deadline:
                raise RuntimeError("NOT_EXERCISED: no actual target ACK transport failure")
            await asyncio.sleep(0.05)
        failure = json.loads(failure_path.read_text())
        if failure.get("pid") != owner.processes["api-control"].pid:
            raise ValueError("ACK failure did not originate in owned control process")
    while time.monotonic() < owner.deadline:
        try:
            after = await asyncio.to_thread(snapshot, output / "runtime.json", original, marker)
        except AuditError:
            await asyncio.sleep(0.2)
            continue
        if after["tombstone_exact"] and after["ack_pending"] is False:
            validate_outage_recovery(before, after, failure)
            private_json(
                output / "ack-db-outage-proof.json",
                dict(
                    boundary=BOUNDARY,
                    container_id=database.identity,
                    failure=failure,
                    event_id=marker["event_id"],
                    digest=marker["digest"],
                    exact_ack=True,
                    domain_effects_unchanged=True,
                    scope="Database unavailable before ACK; not unknown ACK commit response loss",
                ),
            )
            return
        await asyncio.sleep(0.2)
    raise RuntimeError("database outage ACK recovery deadline exceeded")
