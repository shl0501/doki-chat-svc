"""Bounded local HTTP fault exercise; every failed attempt remains in evidence.

This covers SDK-wire 429, accepted socket disconnect/retry, and delayed SSE reads.
It does not cover process death, PostgreSQL outage, or sustained TCP backpressure.
Run only on a newly seeded, exclusively owned disposable capacity runtime.
"""

from __future__ import annotations

import argparse
import asyncio
import copy
import json
import math
import re
import time
from collections import Counter
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import httpx

from scripts.capacity.driver import Driver, User, classify_stream, decode_frame
from scripts.capacity.measure import Measurements, distribution


def check_sequence(sequence, events, job):
    """Prove both attempts against immutable event IDs, not just the final job row."""
    errors = []
    attempts = sequence.get("attempts", [])
    if len(attempts) != 2:
        return ["EXACTLY_TWO_WIRE_ATTEMPTS_REQUIRED"]
    first, retry = attempts
    wanted_code = (
        "PROVIDER_RATE_LIMITED" if sequence["case"] == "provider_429" else "INTENTIONAL_DISCONNECT"
    )
    if (
        first.get("ok") is not False
        or first.get("request", {}).get("ok") is not False
        or first.get("request", {}).get("code") != wanted_code
    ):
        errors.append("FIRST_FAILURE_NOT_PRESERVED")
    first_request, retry_request = first.get("request", {}), retry.get("request", {})
    if (
        not first_request.get("api_turn_id")
        or first_request.get("api_turn_id") != retry_request.get("api_turn_id")
        or any(
            request.get("client_message_id") != sequence["client_message_id"]
            or request.get("member_id") != sequence["member_id"]
            for request in (first_request, retry_request)
        )
    ):
        errors.append("RETRY_CHANGED_API_OPERATION_IDENTITY")
    accepted = [f for f in first.get("frames", []) if f["event"] == "accepted"]
    ready = [f for f in retry.get("frames", []) if f["event"] == "output_ready"]
    if len(accepted) != 1 or len(ready) != 1:
        return errors + ["ACCEPTED_OR_RETRY_TERMINAL_MISSING"]
    old, new = accepted[0]["data"], ready[0]["data"]
    settled = sequence.get("settled", {})
    terminal = settled.get("terminal") or {}
    if (
        settled.get("runId") != sequence["run_id"]
        or settled.get("clientMessageId") != sequence["client_message_id"]
        or settled.get("generationJobId") != old.get("generationJobId")
        or settled.get("attempt") != old.get("attempt")
        or terminal.get("eventType") not in {"failed", "output_ready"}
        or terminal.get("data", {}).get("attempt") != old.get("attempt")
    ):
        errors.append("FIRST_ATTEMPT_TERMINAL_IDENTITY_INVALID")
    old_attempt = old.get("attempt")
    if type(old_attempt) is not int or old_attempt != 1:
        return errors + ["INVALID_FIRST_ATTEMPT"]
    expected_attempt = old_attempt + (terminal.get("eventType") == "failed")
    if (
        retry.get("ok") is not True
        or retry.get("request", {}).get("ok") is not True
        or not classify_stream(200, retry.get("frames", []))[0]
        # API public SSE omits private runId; immutable DB and finite-result
        # ownership above/below remain mandatory. A supplied conflict is invalid.
        or ("runId" in old and old["runId"] != sequence["run_id"])
        or ("runId" in new and new["runId"] != sequence["run_id"])
        or new.get("generationJobId") != old.get("generationJobId")
        or new.get("turnNo") != old.get("turnNo")
        or new.get("attempt") != expected_attempt
    ):
        errors.append("RETRY_CHANGED_IDENTITY_OR_ATTEMPT")
    first_terminal = {
        "event": terminal.get("eventType"),
        "id": terminal.get("eventId"),
        "data": terminal.get("data", {}),
    }
    if terminal.get("eventType") == "output_ready" and str(terminal.get("eventId")) != str(
        ready[0].get("id")
    ):
        errors.append("COMMIT_WINNER_WAS_NOT_REPLAYED")
    if sequence["case"] == "provider_429":
        failed = [f for f in first.get("frames", []) if f["event"] == "failed"]
        if (
            terminal.get("eventType") != "failed"
            or len(failed) != 1
            or str(failed[0].get("id")) != str(terminal.get("eventId"))
            or terminal.get("data", {}).get("errorCode", terminal.get("data", {}).get("code"))
            != "PROVIDER_RATE_LIMITED"
            or terminal.get("data", {}).get("retryable") is not True
        ):
            errors.append("PROVIDER_429_TERMINAL_NOT_PROVEN")
    relevant = [e for e in events if e["job_id"] == old.get("generationJobId")]
    for frame in [accepted[0], first_terminal, *retry.get("frames", [])]:
        if frame["event"] not in {"accepted", "failed", "output_ready"}:
            continue
        matches = [
            e
            for e in relevant
            if str(e["event_id"]) == str(frame.get("id"))
            and e["event_type"] == frame["event"]
            and e["payload"].get("attempt") == frame["data"].get("attempt")
        ]
        if len(matches) != 1:
            errors.append("WIRE_EVENT_NOT_DURABLE")
        elif any(
            matches[0]["payload"].get(key) != frame["data"][key]
            for key in ("segments", "errorCode", "retryable")
            if key in frame["data"]
        ):
            errors.append("DURABLE_PAYLOAD_DIFFERS_FROM_WIRE")
    accepted_counts = Counter(
        e["payload"].get("attempt") for e in relevant if e["event_type"] == "accepted"
    )
    if any(count != 1 for count in accepted_counts.values()) or set(accepted_counts) != set(
        range(1, expected_attempt + 1)
    ):
        errors.append("MISSING_OR_MULTIPLE_ACCEPTED_PER_ATTEMPT")
    terminal_counts = Counter(
        e["payload"].get("attempt")
        for e in relevant
        if e["event_type"] in {"failed", "output_ready"}
    )
    if any(count != 1 for count in terminal_counts.values()) or set(terminal_counts) != set(
        range(old_attempt, expected_attempt + 1)
    ):
        errors.append("MISSING_OR_MULTIPLE_TERMINALS_PER_ATTEMPT")
    if (
        job.get("job_id") != old.get("generationJobId")
        or job.get("run_id") != sequence["run_id"]
        or job.get("client_message_id") != sequence["client_message_id"]
        or job.get("status") != "READY"
        or job.get("attempts") != expected_attempt
        or job.get("committed_segments") != new.get("segments")
    ):
        errors.append("CANONICAL_JOB_DIFFERS_FROM_RETRY")
    return sorted(set(errors))


def check_paced(schedule, sequences):
    wanted = list(range(100))
    disconnected = list(range(0, 100, 5))
    errors = []
    if sorted(row["index"] for row in schedule) != wanted or any(
        row.get("outcome") != "completed" for row in schedule
    ):
        errors.append("PACED_START_OR_COMPLETION_MISSING")
    for row in schedule:
        actual = row.get("actual_offset")
        planned = row["index"] / 1.5
        if (
            row.get("scheduled_offset") != planned
            or type(actual) not in (int, float)
            or not math.isfinite(actual)
            or not -0.001 <= actual - planned <= 0.250
        ):
            errors.append("PACED_SCHEDULER_LAG_OR_OFFSET_INVALID")
            break
    if sorted(row["index"] for row in schedule if row.get("disconnect")) != disconnected:
        errors.append("PACED_DISCONNECT_PLAN_CHANGED")
    if (
        sorted(row["index"] for row in sequences if row["case"] == "paced_disconnect")
        != disconnected
    ):
        errors.append("PACED_DISCONNECT_RETRY_EVIDENCE_MISSING")
    return errors


def canonical_expected(expected):
    return copy.deepcopy([row for row in expected if row["status"] == "committed"])


def owners_idle(fake, operations):
    roles = fake.get("roles", {})
    inline = operations.get("inlineAdmission", {})
    return (
        "dialogue" in roles
        and "assessment" in roles
        and all(value.get("active") == 0 for value in roles.values())
        and inline.get("active") == 0
        and inline.get("waiting") == 0
    )


def slow_recovery_proven(before, observation, settled, *, run_id, client_message_id, reader_paused):
    previous = before.get("roles", {}).get("dialogue", {})
    current = observation.get("fake", {}).get("roles", {}).get("dialogue", {})
    terminal = settled.get("terminal") or {}
    return (
        reader_paused
        and owners_idle(observation.get("fake", {}), observation.get("operations", {}))
        and type(previous.get("started")) is int
        and type(current.get("started")) is int
        and current["started"] == previous["started"] + 1
        and type(previous.get("completed")) is int
        and type(current.get("completed")) is int
        and current["completed"] == previous["completed"] + 1
        and settled.get("runId") == run_id
        and settled.get("clientMessageId") == client_message_id
        and bool(settled.get("generationJobId"))
        and settled.get("attempt") == 1
        and terminal.get("eventType") == "output_ready"
        and terminal.get("eventId") is not None
        and terminal.get("data", {}).get("attempt") == 1
    )


class ObservedClient:
    """Wrap only response consumption; closing forwards to the actual HTTP socket.

    The accepted hook runs before exposing the frame delimiter to Driver, keeping
    the socket open while checking provider admission or deliberately pausing reads.
    """

    def __init__(self, client, accepted_hook):
        self.client = client
        self.accepted_hook = accepted_hook

    @asynccontextmanager
    async def stream(self, *args, **kwargs):
        async with self.client.stream(*args, **kwargs) as response:
            yield ObservedResponse(response, self.accepted_hook)


class ObservedResponse:
    def __init__(self, response, accepted_hook):
        self.response = response
        self.accepted_hook = accepted_hook

    def __getattr__(self, name):
        return getattr(self.response, name)

    async def aiter_lines(self):
        pending = []
        fired = False
        async for line in self.response.aiter_lines():
            if line:
                pending.append(line)
            else:
                frame = decode_frame(pending)
                pending = []
                if frame and frame["event"] == "accepted" and not fired:
                    fired = True
                    await self.accepted_hook(frame)
            yield line


def load_fault_runtime(runtime_path, seed_path):
    from urllib.parse import urlsplit

    from scripts.capacity.driver import load_driver_runtime

    runtime = load_driver_runtime(runtime_path)
    for key, database, prefix in (
        ("API_DATABASE_URL", "API_DATABASE", "api_test_"),
        ("RQC_DATABASE_URL", "CHAT_DATABASE", "rqc_test_"),
    ):
        value = urlsplit(runtime[key])
        if (
            value.port != int(runtime["PG_PORT"])
            or value.path.lstrip("/") != runtime[database]
            or not runtime[database].startswith(prefix)
        ):
            raise ValueError("dedicated disposable database guard failed")
    path = Path(seed_path)
    if path.stat().st_mode & 0o077:
        raise ValueError("seed file must be private")
    seed = json.loads(path.read_text())
    rows = seed["members"][:100]
    users = [
        User(
            int(x.get("member_id", x.get("id"))),
            x.get("token", x.get("access_token")),
            int(seed["character_id"]),
        )
        for x in rows
    ]
    if (
        len(users) != 100
        or len({u.member_id for u in users}) != 100
        or any(not u.token for u in users)
    ):
        raise ValueError("100 distinct seeded users with synthetic tokens are required")
    return runtime, users


def require_fresh(runtime_path):
    from scripts.capacity.audit import _connection, _value

    for role, table in (("chat", "runtime.chapter_runs"), ("api", "video_chatting")):
        with _connection(runtime_path, role) as conn:
            if _value(conn, f"SELECT count(*) FROM {table}") != 0:
                raise ValueError("fault exercise requires unused disposable databases")


def call_runs(runtime_path, calls):
    from scripts.capacity.audit import _connection, _rows

    with _connection(runtime_path, "api") as conn:
        rows = _rows(
            conn,
            "SELECT call_id,run_id FROM call_finalization_intent WHERE call_id=ANY(%s)",
            ([c["call_id"] for c in calls],),
        )
    result = {row["call_id"]: row["run_id"] for row in rows if row["run_id"]}
    if len(result) != len(calls):
        raise ValueError("every initialized call must have one bound Chat run")
    return result


def sequence_audit(runtime_path, sequences):
    from scripts.capacity.audit import _connection, _rows

    run_ids = sorted({s["run_id"] for s in sequences})
    with _connection(runtime_path, "chat") as conn:
        jobs = _rows(
            conn,
            "SELECT job_id,run_id,client_message_id,status,attempts,committed_segments "
            "FROM runtime.generation_jobs WHERE run_id=ANY(%s)",
            (run_ids,),
        )
        events = _rows(
            conn,
            "SELECT job_id,event_id,event_type,payload FROM runtime.generation_events "
            "WHERE run_id=ANY(%s) AND event_type IN ('accepted','failed','output_ready') "
            "ORDER BY event_id",
            (run_ids,),
        )
    findings = []
    for sequence in sequences:
        matches = [
            j
            for j in jobs
            if j["run_id"] == sequence["run_id"]
            and j["client_message_id"] == sequence["client_message_id"]
        ]
        errors = check_sequence(sequence, events, matches[0] if len(matches) == 1 else {})
        if len(matches) != 1:
            errors.append("EXACTLY_ONE_CANONICAL_JOB_REQUIRED")
        findings.append(
            {
                "case": sequence["case"],
                "client_message_id": sequence["client_message_id"],
                "errors": errors,
            }
        )
    return {
        "ok": bool(sequences) and all(not row["errors"] for row in findings),
        "findings": findings,
        "durable_events": events,
        "jobs": jobs,
    }


class FaultRun:
    def __init__(self, runtime, runtime_path, users, directory, measurements, client):
        self.runtime = runtime
        self.runtime_path = runtime_path
        self.users = users
        self.directory = directory
        self.m = measurements
        self.client = client
        self.driver = Driver(client, measurements, SimpleNamespace(stream_deadline=30))
        self.runs = {}
        self.sequences = []
        self.ownership = []
        self.errors = []
        self.attempts = []
        self.prefix = f"fault-{uuid4().hex[:12]}"
        self.controlled = False
        # Predeclare every paced operation before any network request.
        self.m.schedule = [
            {
                "index": i,
                "member_id": users[i].member_id,
                "scheduled_offset": i / 1.5,
                "disconnect": i % 5 == 0,
                "outcome": "not_started",
            }
            for i in range(100)
        ]

    async def diagnostic(
        self, service, method, path, operation, *, body=None, user=None, params=None
    ):
        started = time.monotonic()
        status = 0
        ok = False
        code = None
        try:
            headers = {"X-RQC-Internal-Token": self.runtime["INTERNAL_TOKEN"]}
            if user:
                headers["X-User-Id"] = str(user.member_id)
            response = await self.client.request(
                method,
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
                code = f"HTTP_{status}"
                raise RuntimeError("diagnostic request failed")
            return result
        except BaseException as exc:
            code = code or type(exc).__name__
            raise
        finally:
            self.m.request(
                operation=operation,
                status=status,
                elapsed=time.monotonic() - started,
                ok=ok,
                code=code,
                phase=self.driver.phase,
                member_id=user.member_id if user else None,
            )

    async def control(self, **body):
        self.controlled = True  # Also restore after an uncertain control response.
        return await self.diagnostic("FAKE_URL", "POST", "/control", "fake_control", body=body)

    async def metrics(self):
        return await self.diagnostic("FAKE_URL", "GET", "/metrics", "fake_metrics")

    async def observe(self):
        fake = await self.metrics()
        operations = await self.diagnostic(
            "CHAT_URL", "GET", "/internal/operations", "chat_operations"
        )
        row = {
            "at_monotonic": time.monotonic(),
            "phase": self.driver.phase,
            "fake": fake,
            "operations": operations,
        }
        self.ownership.append(row)
        return row

    async def drained(self, *, timeout=10):
        async with asyncio.timeout(timeout):
            while True:
                row = await self.observe()
                if owners_idle(row["fake"], row["operations"]):
                    return row
                await asyncio.sleep(0.1)

    async def settled(self, user, client_message_id):
        async with asyncio.timeout(5):
            while True:
                value = await self.diagnostic(
                    "CHAT_URL",
                    "GET",
                    f"/v1/runs/{self.runs[user.call_id]}/generation",
                    "generation_poll",
                    user=user,
                    params={"clientMessageId": client_message_id},
                )
                if value.get("terminal") is not None:
                    return value
                await asyncio.sleep(0.1)

    async def attempt(self, user, client_message_id, *, disconnect=False, accepted_hook=None):
        driver = self.driver
        if accepted_hook:
            driver = Driver(ObservedClient(self.client, accepted_hook), self.m, self.driver.args)
            driver.phase = self.driver.phase
        ok, frames, request = await driver.stream(
            user,
            f"/api/v1/conversations/{user.character_id}/messages:stream",
            {
                "message": "Synthetic local fault exercise: please tell me about a quiet walk.",
                "client_message_id": client_message_id,
            },
            "message",
            client_message_id,
            disconnect_after="accepted" if disconnect else None,
        )
        row = {"ok": ok, "frames": frames, "request": request}
        self.attempts.append(row)
        # Append before any retry, so success cannot overwrite the first wire evidence.
        with (self.directory / "attempts.jsonl").open("a") as output:
            output.write(json.dumps(row, ensure_ascii=False) + "\n")
        return row

    async def retry_sequence(self, user, case, *, index=None, accepted_hook=None):
        cmid = f"{self.prefix}-{case}-{user.member_id}"
        sequence = {
            "case": case,
            "index": index,
            "member_id": user.member_id,
            "client_message_id": cmid,
            "run_id": self.runs[user.call_id],
            "attempts": [],
        }
        self.sequences.append(sequence)
        sequence["attempts"].append(
            await self.attempt(
                user, cmid, disconnect=case != "provider_429", accepted_hook=accepted_hook
            )
        )
        sequence["settled"] = await self.settled(user, cmid)
        if case == "provider_429":
            # Honor the injected Retry-After; never do an invisible automatic retry.
            await asyncio.sleep(1)
        sequence["attempts"].append(await self.attempt(user, cmid))
        return sequence["attempts"][-1]["ok"]

    async def initialize(self):
        semaphore = asyncio.Semaphore(4)

        async def begin(user):
            async with semaphore:
                try:
                    if not await self.driver.begin(user):
                        self.errors.append("INITIALIZATION_REQUEST_FAILED")
                except Exception as exc:
                    self.errors.append("INITIALIZATION_" + type(exc).__name__)

        await asyncio.gather(*(begin(user) for user in self.users))
        if self.errors:
            raise RuntimeError("not all synthetic calls initialized")
        self.runs = await asyncio.to_thread(call_runs, self.runtime_path, self.driver.calls)

    async def provider_fault(self):
        self.driver.phase = "provider_429"
        before = (await self.drained())["fake"]
        await self.control(role="dialogue", status=429, next_count=1, retry_after_seconds=1)
        succeeded = await self.retry_sequence(self.users[0], "provider_429")
        after = (await self.drained())["fake"]
        self.provider_evidence = {"before": before, "after": after}
        if not succeeded:
            self.errors.append("PROVIDER_RETRY_FAILED")
        if (
            after["roles"]["dialogue"]["failed"] - before["roles"]["dialogue"]["failed"] != 1
            or after["controls"]["dialogue"]["remaining"] != 0
        ):
            self.errors.append("EXACTLY_ONE_FAKE_PROVIDER_FAILURE_REQUIRED")

    async def isolated_disconnect(self):
        self.driver.phase = "provider_started_disconnect"
        await self.drained()
        await self.control(role="dialogue", status=200, next_count=0, delay_seconds=2)
        self.provider_started = None

        async def provider_started(frame):
            async with asyncio.timeout(3):
                while True:
                    metrics = await self.metrics()
                    if metrics.get("roles", {}).get("dialogue", {}).get("active", 0) > 0:
                        self.provider_started = {
                            "accepted": frame,
                            "metrics": metrics,
                            "at_monotonic": time.monotonic(),
                        }
                        return
                    await asyncio.sleep(0.05)

        try:
            if not await self.retry_sequence(
                self.users[1], "disconnect", accepted_hook=provider_started
            ):
                self.errors.append("ISOLATED_DISCONNECT_RETRY_FAILED")
            if self.provider_started is None:
                self.errors.append("PROVIDER_DID_NOT_START_BEFORE_SOCKET_CLOSE")
            await self.drained()
        finally:
            await self.control(profile="baseline")

    async def paced(self):
        self.driver.phase = "paced_100"
        start = time.monotonic()

        async def operation(row):
            await asyncio.sleep(max(0, start + row["scheduled_offset"] - time.monotonic()))
            row.update(outcome="started", actual_offset=time.monotonic() - start)
            try:
                user = self.users[row["index"]]
                if row["disconnect"]:
                    ok = await self.retry_sequence(user, "paced_disconnect", index=row["index"])
                else:
                    attempt = await self.attempt(user, f"{self.prefix}-paced-{user.member_id}")
                    ok = attempt["ok"]
                row["outcome"] = "completed" if ok else "failed"
            except Exception as exc:
                row.update(outcome="failed", error=type(exc).__name__)

        # Exactly 100 scheduled actors; no unbounded producer, retries, or task list.
        await asyncio.gather(*(operation(row) for row in self.m.schedule))
        self.errors.extend(check_paced(self.m.schedule, self.sequences))
        await self.drained()

    async def slow_consumer(self):
        self.driver.phase = "slow_sse_consumer"
        before = (await self.drained())["fake"]
        cmid = f"{self.prefix}-slow"
        user = self.users[2]
        reading_paused = asyncio.Event()
        resume = asyncio.Event()
        self.slow_evidence = {
            "read_pause_seconds": 3,
            "ownership_recovered_while_reader_paused": False,
        }

        async def pause(_frame):
            reading_paused.set()
            async with asyncio.timeout(15):
                await resume.wait()

        task = asyncio.create_task(self.attempt(user, cmid, accepted_hook=pause))
        try:
            async with asyncio.timeout(5):
                await reading_paused.wait()
            # Small synthetic payloads fit socket buffers: this is delayed reading,
            # not a claim that sustained TCP backpressure was induced.
            await asyncio.sleep(3)
            settled = await self.settled(user, cmid)
            observed = await self.drained(timeout=4)
            self.slow_evidence.update(
                ownership_recovered_while_reader_paused=slow_recovery_proven(
                    before,
                    observed,
                    settled,
                    run_id=self.runs[user.call_id],
                    client_message_id=cmid,
                    reader_paused=not task.done(),
                ),
                observation=observed,
                terminal_while_paused=settled,
                before=before,
            )
        finally:
            resume.set()
            result = await task
        ready = next((frame for frame in result["frames"] if frame["event"] == "output_ready"), {})
        paused = self.slow_evidence.get("terminal_while_paused", {})
        if (
            not result["ok"]
            or not self.slow_evidence["ownership_recovered_while_reader_paused"]
            or str(ready.get("id")) != str((paused.get("terminal") or {}).get("eventId"))
            or ready.get("data", {}).get("generationJobId") != paused.get("generationJobId")
        ):
            self.errors.append("SLOW_READER_OWNERSHIP_RECOVERY_FAILED")

    async def finish_calls(self):
        from scripts.capacity.final_history import wait_for_final_history_boundary

        self.driver.phase = "final_drain"
        semaphore = asyncio.Semaphore(4)
        users = [user for user in self.users if user.call_id is not None]

        async def finish(user):
            async with semaphore:
                try:
                    if not await self.driver.end(user):
                        self.errors.append("END_REQUEST_FAILED")
                except Exception as exc:
                    self.errors.append("FINAL_DRAIN_" + type(exc).__name__)

        await asyncio.gather(*(finish(user) for user in users))
        self.errors.extend(x["kind"] for x in self.driver.background_errors)
        self.driver.final_history_boundary = await wait_for_final_history_boundary(
            self.client, self.runtime, self.runtime_path, timeout_seconds=10
        )
        if not self.driver.final_history_boundary["ok"]:
            self.errors.append("FINAL_DRAIN_NOT_QUIESCENT")

        async def history(user):
            async with semaphore:
                ok, _ = await self.driver.json_request(
                    user,
                    "GET",
                    f"/api/v1/conversations/{user.character_id}/messages?limit=100",
                    "final_history",
                )
                if not ok:
                    self.errors.append("FINAL_HISTORY_FAILED")

        await asyncio.gather(*(history(user) for user in users))

    def audit(self):
        from scripts.capacity.audit import (
            audit_expected,
            audit_history_responses,
            audit_run_inventory,
        )

        canonical = canonical_expected(self.m.expected)
        results = {
            "canonical": audit_expected(canonical, self.runtime_path, require_drained=True),
            "history": audit_history_responses(self.driver.histories, self.runtime_path),
            "inventory": audit_run_inventory(self.driver.calls, self.runtime_path),
            "sequences": sequence_audit(self.runtime_path, self.sequences),
        }
        for name, result in results.items():
            if result.get("ok") is not True:
                self.errors.append(name.upper() + "_AUDIT_FAILED")
        if len(canonical) != 203:  # 100 openings + 100 paced + 3 isolated messages.
            self.errors.append("CANONICAL_OPERATION_COUNT_INVALID")
        return results

    def report(self, audits):
        failure_rows = [r for r in self.m.requests if not r["ok"]]
        designated = {id(s["attempts"][0]["request"]) for s in self.sequences if s.get("attempts")}
        unexpected = [r for r in failure_rows if id(r) not in designated]
        if unexpected:
            self.errors.append("UNEXPECTED_REQUEST_FAILURES")
        if len(self.sequences) != 22:
            self.errors.append("FAULT_SEQUENCE_COUNT_INVALID")
        if len(failure_rows) != 22:
            self.errors.append("EXPECTED_22_FAILED_WIRE_ATTEMPTS")
        self.errors.extend(check_paced(self.m.schedule, self.sequences))
        actual = [
            r["actual_offset"]
            for r in self.m.schedule
            if type(r.get("actual_offset")) in (int, float) and math.isfinite(r["actual_offset"])
        ]
        actual_window = max(actual) + 1 / 1.5 if actual else None
        pacing = {
            "planned_tps": 1.5,
            "planned_window_seconds": 100 / 1.5,
            "actual_dispatch_window_seconds": actual_window,
            "started_tps": len(actual) / actual_window if actual_window else 0,
            "scheduler_lag": distribution(
                [
                    max(0, r["actual_offset"] - r["scheduled_offset"])
                    for r in self.m.schedule
                    if type(r.get("actual_offset")) in (int, float)
                    and math.isfinite(r["actual_offset"])
                ]
            ),
            "max_scheduler_lag_budget_ms": 250,
        }
        return {
            "passed": not self.errors and bool(audits),
            "pacing": pacing,
            "errors": sorted(set(self.errors)),
            "synthetic": True,
            "coverage": [
                "SDK wire 429",
                "provider-started socket disconnect",
                "20 of 100 paced accepted disconnect/retry",
                "delayed SSE consumption",
            ],
            "not_covered": ["SIGKILL", "PostgreSQL outage", "sustained TCP backpressure"],
            "scheduled": self.m.schedule,
            "requests": self.m.requests,
            "failed_requests": failure_rows,
            "unexpected_failed_requests": unexpected,
            "all_expected_attempts": self.m.expected,
            "wire_attempts": self.attempts,
            "sequences": self.sequences,
            "ownership": self.ownership,
            "audits": audits,
            "provider_failure": getattr(self, "provider_evidence", None),
            "provider_started_before_disconnect": getattr(self, "provider_started", None),
            "slow_consumer": getattr(self, "slow_evidence", None),
            "counts": {
                "requests": len(self.m.requests),
                "failed_requests": len(failure_rows),
                "unexpected_failed_requests": len(unexpected),
                "wire_message_attempts": len(self.attempts),
                "canonical_successes": len(canonical_expected(self.m.expected)),
            },
        }


async def run(args):
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", args.name):
        raise ValueError("safe scenario name required")
    runtime_path = Path(args.runtime).resolve()
    runtime, users = load_fault_runtime(runtime_path, args.seed)
    from scripts.capacity.fake_provider import loopback_network_guard

    loopback_network_guard()
    await asyncio.to_thread(require_fresh, runtime_path)
    directory = runtime_path.parent / "results" / args.name
    directory.mkdir(parents=True, exist_ok=False)
    measurements = Measurements(directory)
    audits = {}
    async with httpx.AsyncClient(
        base_url=runtime["API_URL"],
        timeout=30,
        limits=httpx.Limits(max_connections=40, max_keepalive_connections=20),
        trust_env=False,
    ) as client:
        exercise = FaultRun(runtime, runtime_path, users, directory, measurements, client)
        try:
            await exercise.control(profile="baseline")
            await exercise.initialize()
            for name in ("provider_fault", "isolated_disconnect", "paced", "slow_consumer"):
                try:
                    await getattr(exercise, name)()
                except Exception as exc:
                    exercise.errors.append(name.upper() + "_" + type(exc).__name__)
        except Exception as exc:
            exercise.errors.append("SETUP_" + type(exc).__name__)
        finally:
            try:
                if exercise.controlled:
                    await exercise.control(profile="baseline")
            except Exception as exc:
                exercise.errors.append("CONTROL_RESTORE_" + type(exc).__name__)
            try:
                await exercise.finish_calls()
            except Exception as exc:
                exercise.errors.append("DRAIN_" + type(exc).__name__)
            try:
                audits = await asyncio.to_thread(exercise.audit)
            except Exception as exc:
                exercise.errors.append("AUDIT_" + type(exc).__name__)
            report = exercise.report(audits)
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
    print(
        json.dumps(
            {"passed": report["passed"], "errors": report["errors"], "counts": report["counts"]}
        )
    )
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
