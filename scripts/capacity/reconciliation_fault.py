"""One-call actual HTTP/PG proof of the 64-reference cap and fair reconciliation.

Only synthetic loopback provider traffic is permitted. This is a deterministic
fault sequence, not a paced throughput benchmark, process-kill or outage test.
The harness never writes database rows or adjusts durable scheduling timestamps.
"""

from __future__ import annotations

import argparse
import asyncio
import copy
import json
import math
import re
import time
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlsplit
from uuid import uuid4

import httpx

from scripts.capacity.driver import Driver, User, classify_stream, load_driver_runtime
from scripts.capacity.faults import (
    ObservedClient,
    call_runs,
    owners_idle,
    require_fresh,
    sequence_audit,
)
from scripts.capacity.measure import Measurements
from scripts.capacity.telemetry import MONOTONIC_FIELD, read_telemetry

CAP = 64
RECOVERY_SECONDS = 35
MAX_GENERATION_PROBES = 1024


def _no_source(row):
    return (
        row.get("generation_job_id") is None
        and row.get("generation_attempt") == 0
        and row.get("last_event_id") == 0
        and row.get("terminal_event_id") is None
    )


def check_saturation(proof):
    errors = []
    ids = proof.get("busy_ids", [])
    busy = proof.get("busy_attempts", [])
    if len(ids) != CAP - 1 or len(set(ids)) != CAP - 1 or len(busy) != CAP - 1:
        errors.append("EXACTLY_63_DISTINCT_BUSY_REQUESTS_REQUIRED")
    if any(
        a.get("ok") is not False
        or a.get("frames")
        or a.get("request", {}).get("status") != 409
        or a.get("request", {}).get("code") != "GENERATION_IN_PROGRESS"
        or a.get("request", {}).get("retryable") is not True
        or a.get("request", {}).get("client_message_id") != cmid
        for a, cmid in zip(busy, ids, strict=False)
    ):
        errors.append("BUSY_REJECTION_CONTRACT_INVALID")
    if (
        proof.get("held_still_running") is not True
        or proof.get("provider_active_at_saturation") != 1
    ):
        errors.append("PROVIDER_COMPLETED_BEFORE_SATURATION")
    if proof.get("configured_cap") != CAP or proof.get("observed_cap") != CAP:
        errors.append("ACTUAL_API_CAP_NOT_64")
    before, after = proof.get("saturated", {}), proof.get("after_cap", {})
    messages = [r for r in before.get("api_turns", []) if r["operation_kind"] == "message"]
    if (
        len(messages) != CAP
        or {r["client_message_id"] for r in messages} != {*ids, proof.get("held_id")}
        or any(r["status"] not in {"pending", "streaming"} for r in messages)
    ):
        errors.append("EXACT_64_PENDING_REFERENCES_NOT_PROVEN")
    missing = [r for r in messages if r["client_message_id"] in ids]
    by_client = {r["client_message_id"]: r["id"] for r in missing}
    if any(
        a["request"].get("api_turn_id") != by_client.get(cmid)
        for a, cmid in zip(busy, ids, strict=False)
    ):
        errors.append("BUSY_RESPONSE_API_REFERENCE_IDENTITY_MISMATCH")
    if any(not _no_source(r) for r in missing) or any(
        j["client_message_id"] in ids for j in before.get("jobs", [])
    ):
        errors.append("BUSY_REJECTION_CREATED_REMOTE_SOURCE")
    rejection = proof.get("capacity_rejection", {}).get("request", {})
    if (
        rejection.get("status"),
        rejection.get("code"),
        rejection.get("retryable"),
        rejection.get("retry_after"),
    ) != (503, "CHAT_STREAM_CAPACITY_EXCEEDED", True, "1"):
        errors.append("LOCAL_CAPACITY_CONTRACT_INVALID")
    if {r["id"] for r in before.get("api_turns", [])} != {
        r["id"] for r in after.get("api_turns", [])
    }:
        errors.append("OVERFLOW_CREATED_API_REFERENCE")
    if proof.get("chat_posts_before_cap") != CAP or proof.get("chat_posts_after_cap") != CAP:
        errors.append("OVERFLOW_REACHED_CHAT_OR_BUSY_POSTS_MISSING")
    return errors


def check_recovery(proof):
    errors = []
    cmid = proof.get("retry_id")
    rows = proof.get("recovered", {}).get("api_turns", [])
    targets = [r for r in rows if r["client_message_id"] == cmid]
    if len(targets) != 1:
        return ["RECOVERY_TARGET_REFERENCE_NOT_UNIQUE"]
    target = targets[0]
    older = [
        r
        for r in rows
        if r["client_message_id"] in proof.get("busy_ids", [])
        and r["client_message_id"] != cmid
        and r["created_at"] < target["created_at"]
        and r["status"] == "pending"
        and _no_source(r)
    ]
    if len(older) <= 32:
        errors.append("MORE_THAN_32_OLDER_MISSES_NOT_PROVEN")
    lost = proof.get("lost_attempt", {})
    accepted = [f for f in lost.get("frames", []) if f["event"] == "accepted"]
    if (
        lost.get("ok") is not False
        or lost.get("request", {}).get("ok") is not False
        or lost.get("request", {}).get("code") != "INTENTIONAL_DISCONNECT"
        or len(accepted) != 1
        or any(f["event"] in {"output_ready", "failed"} for f in lost.get("frames", []))
        or proof.get("provider_started_before_disconnect") is not True
    ):
        errors.append("ACTUAL_ACCEPTED_SOCKET_LOSS_NOT_PROVEN")
    source = proof.get("source_terminal", {})
    terminal = source.get("terminal") or {}
    if (
        source.get("runId") != proof.get("run_id")
        or source.get("clientMessageId") != cmid
        or terminal.get("eventType") != "failed"
        or terminal.get("data", {}).get("retryable") is not True
        or target["status"] != "failed"
        or target["generation_job_id"] != source.get("generationJobId")
        or target["generation_attempt"] != source.get("attempt")
        or target["terminal_event_id"] != terminal.get("eventId")
        or (
            accepted and accepted[0]["data"].get("generationJobId") != source.get("generationJobId")
        )
    ):
        errors.append("LOST_TERMINAL_NOT_RECONCILED_EXACTLY")
    statuses = proof.get("history_statuses", [])
    if not statuses or any(status != 200 for status in statuses):
        errors.append("CANONICAL_HISTORY_FAILED_WITH_PENDING_BACKLOG")
    elapsed = proof.get("recovery_seconds")
    if not isinstance(elapsed, (int, float)) or not 0 <= elapsed <= RECOVERY_SECONDS:
        errors.append("FAIR_RECOVERY_EXCEEDED_DEADLINE")
    retry = proof.get("retry_attempt", {})
    ready = [f for f in retry.get("frames", []) if f["event"] == "output_ready"]
    if (
        retry.get("ok") is not True
        or not classify_stream(200, retry.get("frames", []))[0]
        or retry.get("request", {}).get("api_turn_id") != target["id"]
        or lost.get("request", {}).get("api_turn_id") != target["id"]
        or retry.get("request", {}).get("client_message_id") != cmid
        or len(ready) != 1
        or ready[0]["data"].get("generationJobId") != source.get("generationJobId")
        or ready[0]["data"].get("attempt") != source.get("attempt", -1) + 1
    ):
        errors.append("SAME_REFERENCE_RETRY_CHANGED_IDENTITY_OR_DID_NOT_RECOVER")
    return errors


def check_retirement(snapshot, missing_ids):
    errors = []
    rows = [r for r in snapshot.get("api_turns", []) if r["client_message_id"] in missing_ids]
    if len(rows) != len(missing_ids) or any(
        r["status"] != "failed"
        or not _no_source(r)
        or r.get("failure_code") != "RUN_CLOSED_BEFORE_ACCEPTED"
        or r.get("failure_retryable") is not False
        for r in rows
    ):
        errors.append("MISSING_REFERENCES_NOT_RETIRED_WITHOUT_SOURCE")
    if any(
        r["status"] in {"pending", "streaming"}
        or r.get("reconcile_claim_token") is not None
        or r.get("reconcile_lease_until") is not None
        for r in snapshot.get("api_turns", [])
    ):
        errors.append("UNFINISHED_REFERENCE_OR_RECONCILIATION_OWNER_REMAINS")
    if any(j["client_message_id"] in missing_ids for j in snapshot.get("jobs", [])) or any(
        h.get("chat_stream_turn_id") in {r["id"] for r in rows} for h in snapshot.get("history", [])
    ):
        errors.append("MISSING_REFERENCE_FABRICATED_JOB_OR_HISTORY")
    return errors


def http_counts(events):
    rows = [e for e in events if e.get("event") == "http.request.completed"]
    reads = [
        e
        for e in rows
        if e.get("method") == "GET" and e.get("route") == "/v1/runs/{run_id}/generation"
    ]
    return {
        "generation_gets": len(reads),
        "generation_4xx": sum(e.get("statusClass") == "4xx" for e in reads),
        "message_posts": sum(
            e.get("method") == "POST" and e.get("route") == "/v1/runs/{run_id}/messages:stream"
            for e in rows
        ),
    }


def check_complete_history(body, snapshot):
    messages = body.get("messages") if isinstance(body, dict) else None
    if not isinstance(messages, list) or any(
        not isinstance(row, dict) or type(row.get("id")) is not int for row in messages
    ):
        return ["HISTORY_IDS_INVALID"]
    returned = [row["id"] for row in messages]
    stored = [row["id"] for row in snapshot["history"]]
    if len(stored) >= 100:
        return ["SINGLE_CALL_HISTORY_EXCEEDS_FIXTURE_BOUND"]
    if len(returned) != len(set(returned)) or set(returned) != set(stored):
        return ["HISTORY_RESPONSE_NOT_COMPLETE"]
    return []


def load_scenario(runtime_path, seed_path):
    runtime = load_driver_runtime(runtime_path)
    for key, database, prefix in (
        ("API_DATABASE_URL", "API_DATABASE", "api_test_"),
        ("RQC_DATABASE_URL", "CHAT_DATABASE", "rqc_test_"),
    ):
        parsed = urlsplit(runtime[key])
        if (
            parsed.port != int(runtime["PG_PORT"])
            or parsed.path.lstrip("/") != runtime[database]
            or not runtime[database].startswith(prefix)
        ):
            raise ValueError("dedicated disposable database guard failed")
    path = Path(seed_path)
    if path.stat().st_mode & 0o077:
        raise ValueError("seed file must be private")
    seed = json.loads(path.read_text())
    row = seed["members"][0]
    user = User(
        int(row.get("member_id", row.get("id"))),
        row.get("token", row.get("access_token")),
        int(seed["character_id"]),
    )
    if not isinstance(user.token, str) or not user.token:
        raise ValueError("one seeded user with synthetic token is required")
    if str(runtime.get("API_ENV", {}).get("CHAT_STREAM_MAX_UNFINISHED_PER_PAIR")) != str(CAP):
        raise ValueError("runtime must explicitly configure the 64-reference cap")
    return runtime, user


def snapshot(runtime_path, member_id, run_id):
    from scripts.capacity.audit import _connection, _rows

    with _connection(runtime_path, "api") as conn:
        turns = _rows(
            conn,
            """SELECT id,client_message_id,operation_kind,status,generation_job_id,
            generation_attempt,last_event_id,terminal_event_id,failure_code,failure_retryable,
            created_at,reconcile_available_at,reconcile_miss_count,reconcile_claim_token,
            reconcile_lease_until,
            extract(epoch FROM reconcile_available_at-clock_timestamp())::float
            AS reconcile_delay_seconds FROM chat_stream_turn
            WHERE member_id=%s ORDER BY created_at,id""",
            (member_id,),
        )
        history = _rows(
            conn,
            """SELECT h.id,h.chat_stream_turn_id,h.chat_segment_index
            FROM chatting_history h JOIN chatting_room r ON r.id=h.chatting_room_id
            WHERE r.member_id=%s""",
            (member_id,),
        )
    with _connection(runtime_path, "chat") as conn:
        jobs = _rows(
            conn,
            """SELECT job_id,client_message_id,turn_no,status,attempts
            FROM runtime.generation_jobs WHERE run_id=%s""",
            (run_id,),
        )
    return {"api_turns": turns, "history": history, "jobs": jobs, "cross_database_atomic": False}


class ReconciliationFault:
    def __init__(self, runtime, runtime_path, user, directory, measurements, client):
        self.runtime, self.runtime_path, self.user = runtime, runtime_path, user
        self.directory, self.m, self.client = directory, measurements, client
        self.driver = Driver(client, measurements, SimpleNamespace(stream_deadline=25))
        self.prefix = "reconcile-" + uuid4().hex[:12]
        self.proof = {
            "busy_ids": [f"{self.prefix}-busy-{i}" for i in range(CAP - 1)],
            "held_id": self.prefix + "-held",
            "configured_cap": CAP,
        }
        self.errors, self.attempts, self.observations = [], [], []
        self.held_task = None
        self.telemetry_path = runtime_path.parent / "chat.telemetry.jsonl"
        self.telemetry_started = time.monotonic()

    async def diagnostic(self, service, path, *, body=None, user=False, params=None):
        start, status, ok = time.monotonic(), 0, False
        operation = "generation_poll" if path.endswith("/generation") else "diagnostic"
        try:
            headers = {
                (
                    "X-Capacity-Internal-Token" if service == "API_URL" else "X-RQC-Internal-Token"
                ): self.runtime["INTERNAL_TOKEN"]
            }
            if user:
                headers["X-User-Id"] = str(self.user.member_id)
            response = await self.client.request(
                "POST" if body is not None else "GET",
                self.runtime[service] + path,
                headers=headers,
                json=body,
                params=params,
                timeout=3,
            )
            status = response.status_code
            result = response.json()
            ok = status == 200 and isinstance(result, dict)
            if not ok:
                raise RuntimeError("diagnostic contract failed")
            return result
        finally:
            self.m.request(
                operation=operation,
                status=status,
                elapsed=time.monotonic() - start,
                ok=ok,
                code=None if ok else "DIAGNOSTIC_FAILED",
                phase=self.driver.phase,
            )

    async def control(self, **body):
        return await self.diagnostic("FAKE_URL", "/control", body=body)

    async def observe(self):
        fake = await self.diagnostic("FAKE_URL", "/metrics")
        operations = await self.diagnostic("CHAT_URL", "/internal/operations")
        api = await self.diagnostic("API_URL", "/capacity-local/v1/clip-metrics")
        row = {
            "fake": fake,
            "operations": operations,
            "api": api,
            "phase": self.driver.phase,
            "at_monotonic": time.monotonic(),
        }
        self.observations.append(row)
        return row

    async def drained(self):
        async with asyncio.timeout(10):
            while True:
                row = await self.observe()
                lanes = row["api"].get("rest_lanes", {})
                if (
                    owners_idle(row["fake"], row["operations"])
                    and lanes
                    and all(x.get("active") == 0 and x.get("waiting") == 0 for x in lanes.values())
                    and row["api"].get("stream_capacity", {}).get("active") == 0
                    and row["api"].get("provider", {}).get("active") == 0
                    and row["api"].get("provider", {}).get("waiting") == 0
                ):
                    return row
                await asyncio.sleep(0.1)

    async def snap(self):
        return await asyncio.to_thread(
            snapshot, self.runtime_path, self.user.member_id, self.proof["run_id"]
        )

    def counts(self):
        # This scenario owns one fresh Chat process/file. Read the full capture
        # and reconcile its record count with health, so deleting a first/last
        # GET cannot evade the parser's interior sequence-gap check. Re-reading
        # is bounded because an event write may precede its health publication.
        for _ in range(3):
            capture = read_telemetry(
                self.telemetry_path, completed_after_monotonic=time.monotonic() - 5
            )
            errors = list(capture["errors"])
            rows, health = capture["events"], capture.get("health") or {}
            identity = (health.get("pid"), health.get("instance"))
            if len(rows) != health.get("written") or any(
                (row.get("telemetryPid"), row.get("telemetryInstance")) != identity for row in rows
            ):
                errors.append({"error": "incomplete or replaced Chat telemetry capture"})
            if any(
                type(row.get(MONOTONIC_FIELD)) not in (int, float)
                or not math.isfinite(row[MONOTONIC_FIELD])
                for row in rows
            ):
                errors.append({"error": "invalid telemetry monotonic timestamp"})
            http_rows = [row for row in rows if row["event"] == "http.request.completed"]
            if any(
                not isinstance(row.get("method"), str)
                or not row["method"]
                or not isinstance(row.get("route"), str)
                or not row["route"]
                or row.get("statusClass") not in {"1xx", "2xx", "3xx", "4xx", "5xx"}
                or (
                    "requestId" in row
                    and (not isinstance(row["requestId"], str) or not row["requestId"])
                )
                for row in http_rows
            ):
                errors.append({"error": "invalid HTTP telemetry counter fields"})
            if not errors:
                break
        check = {
            "ok": not errors,
            "errors": errors,
            "health": health,
            "record_count": len(rows),
            "phase": self.driver.phase,
            "scenario_started_monotonic": self.telemetry_started,
        }
        self.proof.setdefault("telemetry_checks", []).append(check)
        if errors:
            self.errors.append("INVALID_CHAT_HTTP_TELEMETRY")
            raise RuntimeError("invalid Chat HTTP telemetry evidence")
        return http_counts(
            [row for row in http_rows if row[MONOTONIC_FIELD] >= self.telemetry_started]
        )

    def complete_history(self, body, state):
        errors = check_complete_history(body, state)
        self.proof.setdefault("history_completeness", []).append(
            {
                "phase": self.driver.phase,
                "errors": errors,
                "returned_ids": [row.get("id") for row in body.get("messages", [])],
                "stored_ids": [row["id"] for row in state["history"]],
            }
        )
        self.errors.extend(errors)
        if errors:
            raise RuntimeError("canonical history response is incomplete")

    async def attempt(self, cmid, *, disconnect=False, accepted_hook=None):
        driver = self.driver
        if accepted_hook is not None:
            driver = Driver(ObservedClient(self.client, accepted_hook), self.m, self.driver.args)
            driver.phase = self.driver.phase
        ok, frames, request = await driver.stream(
            self.user,
            f"/api/v1/conversations/{self.user.character_id}/messages:stream",
            {
                "message": "Synthetic local reconciliation exercise: tell me about a quiet walk.",
                "client_message_id": cmid,
            },
            "message",
            cmid,
            disconnect_after="accepted" if disconnect else None,
        )
        result = {"ok": ok, "frames": frames, "request": request}
        self.attempts.append(result)
        with (self.directory / "attempts.jsonl").open("a") as output:
            output.write(json.dumps(result) + "\n")
        return result

    async def provider_started(self, _frame):
        async with asyncio.timeout(3):
            while True:
                value = await self.diagnostic("FAKE_URL", "/metrics")
                if value["roles"]["dialogue"]["active"] == 1:
                    self.proof["provider_started_before_disconnect"] = True
                    return
                await asyncio.sleep(0.025)

    async def saturate(self):
        self.driver.phase = "saturate_64_references"
        await self.control(profile="baseline")
        if not await self.driver.begin(self.user):
            raise RuntimeError("call or opening failed")
        runs = await asyncio.to_thread(call_runs, self.runtime_path, self.driver.calls)
        self.proof["run_id"] = runs[self.user.call_id]
        self.proof["observed_cap"] = (await self.observe())["api"].get("unfinished_limit_per_pair")
        await self.control(role="dialogue", delay_seconds=12)
        started = asyncio.Event()

        async def accepted(frame):
            await self.provider_started(frame)
            started.set()

        self.held_task = asyncio.create_task(
            self.attempt(self.proof["held_id"], accepted_hook=accepted)
        )
        async with asyncio.timeout(4):
            await started.wait()
        self.proof["busy_attempts"] = []
        for cmid in self.proof["busy_ids"]:
            if self.held_task.done():
                raise RuntimeError("held generation finished before all busy requests")
            value = await self.attempt(cmid)
            self.proof["busy_attempts"].append(value)
            if (
                value["request"]["status"] != 409
                or value["request"]["code"] != "GENERATION_IN_PROGRESS"
            ):
                raise RuntimeError("busy rejection sequence interrupted")
        self.proof["saturated"] = await self.snap()
        metric = await self.diagnostic("FAKE_URL", "/metrics")
        self.proof["provider_active_at_saturation"] = metric["roles"]["dialogue"]["active"]
        self.proof["held_still_running"] = not self.held_task.done()
        self.proof["chat_posts_before_cap"] = self.counts()["message_posts"]
        self.proof["capacity_rejection"] = await self.attempt(self.prefix + "-overflow")
        self.proof["after_cap"] = await self.snap()
        self.proof["chat_posts_after_cap"] = self.counts()["message_posts"]
        self.errors.extend(check_saturation(self.proof))
        if self.errors:
            raise RuntimeError("saturation proof failed")
        self.proof["held_attempt"] = await self.held_task
        if not self.proof["held_attempt"]["ok"]:
            raise RuntimeError("held generation did not commit")
        await self.drained()
        self.proof["probes_after_saturation"] = self.counts()

    async def recover(self):
        self.driver.phase = "recover_late_reference"
        cmid = self.proof["busy_ids"][-1]
        self.proof["retry_id"] = cmid
        await self.control(role="dialogue", delay_seconds=3)
        self.proof["provider_started_before_disconnect"] = False
        self.proof["lost_attempt"] = await self.attempt(
            cmid, disconnect=True, accepted_hook=self.provider_started
        )
        start = time.monotonic()
        async with asyncio.timeout(5):
            while True:
                source = await self.diagnostic(
                    "CHAT_URL",
                    f"/v1/runs/{self.proof['run_id']}/generation",
                    user=True,
                    params={"clientMessageId": cmid},
                )
                if source.get("terminal") is not None:
                    break
                await asyncio.sleep(0.1)
        self.proof["source_terminal"] = source
        self.proof["history_statuses"] = []
        async with asyncio.timeout(max(0.1, RECOVERY_SECONDS - (time.monotonic() - start))):
            while True:
                ok, body = await self.driver.json_request(
                    self.user,
                    "GET",
                    f"/api/v1/conversations/{self.user.character_id}/messages?limit=100",
                    "history",
                )
                self.proof["history_statuses"].append(self.m.requests[-1]["status"])
                if not ok:
                    raise RuntimeError("canonical history failed with pending references")
                state = await self.snap()
                self.complete_history(body, state)
                target = next(r for r in state["api_turns"] if r["client_message_id"] == cmid)
                if target["status"] == "failed" and target["terminal_event_id"] is not None:
                    self.proof["recovered"] = state
                    break
                await asyncio.sleep(0.25)
        self.proof["recovery_seconds"] = time.monotonic() - start
        self.proof["probes_after_recovery"] = self.counts()
        await self.control(profile="baseline")
        await self.drained()
        self.proof["retry_attempt"] = await self.attempt(cmid)
        self.errors.extend(check_recovery(self.proof))

    async def finish(self):
        self.driver.phase = "end_and_retire_missing"
        try:
            await self.control(profile="baseline")
        except Exception as exc:
            self.errors.append("CONTROL_RESTORE_" + type(exc).__name__)
        if self.held_task is not None and not self.held_task.done():
            self.held_task.cancel()
            try:
                async with asyncio.timeout(5):
                    await asyncio.gather(self.held_task, return_exceptions=True)
            except Exception as exc:
                self.errors.append("HELD_STREAM_CLEANUP_" + type(exc).__name__)
        if self.user.call_id is not None and not await self.driver.end(self.user):
            self.errors.append("END_NOT_COMPLETED")
        if "run_id" not in self.proof:
            return
        async with asyncio.timeout(10):
            while True:
                state = await self.snap()
                if all(r["status"] not in {"pending", "streaming"} for r in state["api_turns"]):
                    self.proof["final"] = state
                    break
                await asyncio.sleep(0.25)
        from scripts.capacity.final_history import wait_for_final_history_boundary

        self.driver.final_history_boundary = await wait_for_final_history_boundary(
            self.client, self.runtime, self.runtime_path, timeout_seconds=10
        )
        self.proof["owners_idle"] = self.driver.final_history_boundary
        if not self.driver.final_history_boundary["ok"]:
            self.errors.append("FINAL_DRAIN_NOT_QUIESCENT")
        ok, body = await self.driver.json_request(
            self.user,
            "GET",
            f"/api/v1/conversations/{self.user.character_id}/messages?limit=100",
            "final_history",
        )
        if not ok:
            self.errors.append("FINAL_HISTORY_FAILED")
        else:
            self.complete_history(body, self.proof["final"])
        self.proof["probes_after_end"] = self.counts()

    def audit(self):
        from scripts.capacity.audit import (
            audit_expected,
            audit_history_responses,
            audit_run_inventory,
        )

        canonical = copy.deepcopy([row for row in self.m.expected if row["status"] == "committed"])
        results = {
            "canonical": audit_expected(canonical, self.runtime_path, require_drained=True),
            "history": audit_history_responses(self.driver.histories, self.runtime_path),
            "inventory": audit_run_inventory(self.driver.calls, self.runtime_path),
        }
        if "retry_attempt" in self.proof:
            sequence = {
                "case": "disconnect",
                "run_id": self.proof["run_id"],
                "member_id": self.user.member_id,
                "client_message_id": self.proof["retry_id"],
                "attempts": [self.proof["lost_attempt"], self.proof["retry_attempt"]],
                "settled": self.proof["source_terminal"],
            }
            results["attempt_sequence"] = sequence_audit(self.runtime_path, [sequence])
        self.errors.extend(
            name.upper() + "_AUDIT_FAILED"
            for name, value in results.items()
            if value.get("ok") is not True
        )
        if len(canonical) != 3:
            self.errors.append("EXACTLY_ONE_OPENING_AND_TWO_CANONICAL_MESSAGES_REQUIRED")
        return results

    def report(self, audits, elapsed):
        if "final" in self.proof:
            self.errors.extend(check_retirement(self.proof["final"], self.proof["busy_ids"][:-1]))
        else:
            self.errors.append("FINAL_DATABASE_PROOF_MISSING")
        failed = [r for r in self.m.requests if not r["ok"]]
        designated = {
            id(a["request"])
            for a in [
                *self.proof.get("busy_attempts", []),
                self.proof.get("capacity_rejection", {}),
                self.proof.get("lost_attempt", {}),
            ]
            if "request" in a
        }
        unexpected = [r for r in failed if id(r) not in designated]
        if unexpected or len(failed) != 65 or len(self.attempts) != 67:
            self.errors.append("FAILED_OR_PLANNED_WIRE_ATTEMPTS_NOT_EXACT")
        counts = self.proof.get("probes_after_end", {})
        if (
            counts.get("message_posts") != 66
            or not 63 <= counts.get("generation_gets", 0) <= MAX_GENERATION_PROBES
        ):
            self.errors.append("CHAT_REQUEST_COUNT_MISSING_OR_PROBE_BUDGET_EXCEEDED")
        scheduled = [
            r
            for point in ("saturated", "recovered")
            for r in self.proof.get(point, {}).get("api_turns", [])
        ]
        if not any(
            r.get("reconcile_miss_count", 0) > 0 and r.get("reconcile_delay_seconds", 0) > 0
            for r in scheduled
        ):
            self.errors.append("PERSISTED_MISSING_REFERENCE_BACKOFF_NOT_OBSERVED")
        self.errors.extend(x["kind"] for x in self.driver.background_errors)
        if not audits or "owners_idle" not in self.proof or "retry_attempt" not in self.proof:
            self.errors.append("INCOMPLETE_SCENARIO_PROOF")
        return {
            "passed": not self.errors,
            "errors": sorted(set(self.errors)),
            "synthetic": True,
            "elapsed_seconds": elapsed,
            "paced_throughput_claim": False,
            "not_covered": ["SIGKILL", "PostgreSQL outage", "sustained TCP backpressure"],
            "proof": self.proof,
            "audits": audits,
            "observations": self.observations,
            "all_expected_attempts": self.m.expected,
            "wire_attempts": self.attempts,
            "failed_requests": failed,
            "unexpected_failed_requests": unexpected,
            "counts": {
                "wire_message_attempts": len(self.attempts),
                "failed_requests": len(failed),
                "missing_refs_expected_retired": 62,
                **counts,
                "direct_diagnostic_generation_gets": sum(
                    r["operation"] == "generation_poll" for r in self.m.requests
                ),
            },
        }


async def run(args):
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", args.name):
        raise ValueError("safe scenario name required")
    runtime_path = Path(args.runtime).resolve()
    runtime, user = load_scenario(runtime_path, args.seed)
    from scripts.capacity.fake_provider import loopback_network_guard

    loopback_network_guard()
    await asyncio.to_thread(require_fresh, runtime_path)
    directory = runtime_path.parent / "results" / args.name
    directory.mkdir(parents=True, exist_ok=False)
    measurements = Measurements(directory)
    start, audits = time.monotonic(), {}
    async with httpx.AsyncClient(
        base_url=runtime["API_URL"],
        timeout=20,
        trust_env=False,
        limits=httpx.Limits(max_connections=8, max_keepalive_connections=8),
    ) as client:
        exercise = ReconciliationFault(runtime, runtime_path, user, directory, measurements, client)
        try:
            async with asyncio.timeout(80):
                await exercise.saturate()
                await exercise.recover()
        except Exception as exc:
            exercise.errors.append("SCENARIO_" + type(exc).__name__)
        finally:
            try:
                async with asyncio.timeout(25):
                    await exercise.finish()
            except Exception as exc:
                exercise.errors.append("CLEANUP_" + type(exc).__name__)
            try:
                audits = await asyncio.to_thread(exercise.audit)
            except Exception as exc:
                exercise.errors.append("AUDIT_" + type(exc).__name__)
            report = exercise.report(audits, time.monotonic() - start)
            (directory / "report.json").write_text(
                json.dumps(report, ensure_ascii=False, indent=2, default=str) + "\n"
            )
            measurements.close()
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runtime", required=True)
    parser.add_argument("--seed", required=True)
    parser.add_argument("--name", required=True)
    args = parser.parse_args()
    try:
        report = asyncio.run(run(args))
    except Exception as exc:
        print(json.dumps({"passed": False, "error": type(exc).__name__}))
        return 1
    print(json.dumps({key: report[key] for key in ("passed", "errors", "counts")}))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
