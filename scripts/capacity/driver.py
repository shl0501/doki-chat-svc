"""Real loopback HTTP workload; all failed and missed starts remain observable."""

from __future__ import annotations

import argparse
import asyncio
import json
import subprocess
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import httpx

from scripts.capacity import events_report
from scripts.capacity.acceptance import request_failures
from scripts.capacity.final_history import page_metadata, wait_for_final_history_boundary
from scripts.capacity.measure import Measurements, sample_resources
from scripts.capacity.paths import run_root
from scripts.capacity.timing import correlate, pair_provider_intervals

ROOT = run_root()


def load_driver_runtime(path):
    from scripts.capacity.fake_provider import read_runtime, validate_local_url

    runtime = read_runtime(path)
    validate_local_url(runtime["API_URL"])
    validate_local_url(
        runtime["API_DATABASE_URL"].replace("postgresql+asyncpg:", "postgresql:", 1),
        database=True,
    )
    return runtime


def decode_frame(lines):
    event = "message"
    data = []
    event_id = None
    for line in lines:
        if line.startswith("event:"):
            event = line[6:].strip()
        elif line.startswith("data:"):
            data.append(line[5:].lstrip())
        elif line.startswith("id:"):
            event_id = line[3:].strip()
    if not data:
        return None
    return {"event": event, "id": event_id, "data": json.loads("\n".join(data))}


def classify_stream(status, frames):
    if status != 200:
        return False, f"HTTP_{status}"
    failed = [f for f in frames if f["event"] == "failed"]
    ready = [f for f in frames if f["event"] == "output_ready"]
    if failed:
        return False, failed[-1]["data"].get(
            "code", failed[-1]["data"].get("errorCode", "SSE_FAILED")
        )
    if len(ready) != 1:
        return False, "MISSING_TERMINAL" if not ready else "DUPLICATE_TERMINAL"
    data = ready[0]["data"]
    if (
        not isinstance(data, dict)
        or not isinstance(data.get("generationJobId"), str)
        or not data["generationJobId"]
        or type(data.get("turnNo")) is not int
        or data["turnNo"] < 0
        or type(data.get("attempt")) is not int
        or data["attempt"] < 1
        or not isinstance(data.get("segments"), list)
        or not data["segments"]
        or any(
            not isinstance(x, dict) or not isinstance(x.get("text"), str) or not x["text"].strip()
            for x in data["segments"]
        )
    ):
        return False, "INVALID_TERMINAL_PAYLOAD"
    if any(
        f["data"].get("generationJobId") != data["generationJobId"]
        or f["data"].get("attempt") != data["attempt"]
        for f in frames
        if f["event"] == "accepted"
    ):
        return False, "TERMINAL_IDENTITY_MISMATCH"
    return True, None


@dataclass
class User:
    member_id: int
    token: str
    character_id: int
    call_id: int | None = None
    turns: int = 0
    active: bool = False
    call_state: Literal["opening", "ready", "ending"] = "opening"
    opening_request_attempt: int = 0


WORKLOADS = ("mixed_lifecycle", "generation_throughput", "end_throughput")


def planned_action(user, workload="mixed_lifecycle"):
    if workload not in WORKLOADS:
        raise ValueError("unknown workload")
    if workload == "generation_throughput":
        if user.call_id is None:
            return "unsent_no_call"
        if user.call_state == "opening":
            return "unsent_opening"
        if user.call_state == "ending":
            return "unsent_ending"
        return "message"
    if workload == "end_throughput":
        if user.call_id is None:
            return "unsent_no_call"
        if user.call_state == "ending":
            return "end_retry"
        return "end"
    if user.call_state == "ending":
        return "end_retry"
    if user.call_id is None:
        return "open_then_message"
    return "opening_retry" if user.call_state == "opening" else "message"


class Driver:
    def __init__(self, client, measurements, args):
        self.client = client
        self.m = measurements
        self.args = args
        self.calls = []
        self.histories = []
        self.background_errors = []
        self.final_history_boundary = None
        self.phase = "initialization"

    @property
    def phase(self):
        return self._phase

    @phase.setter
    def phase(self, value):
        self._phase = value
        self.m.progress.emit("phase", phase=value)

    def auth(self, user):
        return {"Authorization": f"Bearer {user.token}"}

    async def json_request(
        self, user, method, path, operation, body=None, *, expected_call_id=None
    ):
        start = time.monotonic()
        phase = self.phase
        request_id = self.m.progress.start(operation, phase)
        result = {}
        status = 0
        code = None
        cancelled = None
        retryable = retry_after = None
        requested_call_id = expected_call_id if expected_call_id is not None else user.call_id
        try:
            response = await self.client.request(method, path, headers=self.auth(user), json=body)
            status = response.status_code
            retry_after = response.headers.get("Retry-After")
            try:
                result = response.json()
            except ValueError:
                result = {}
            ok = 200 <= status < 300
            if (
                operation in {"end", "repeat_end"}
                and ok
                and (
                    status != 200 or not isinstance(result, dict) or result.get("status") != "ended"
                )
            ):
                ok = False
                code = "END_NOT_COMPLETED"
            if (
                operation in {"end", "repeat_end"}
                and ok
                and (
                    type(expected_call_id) is not int
                    or expected_call_id <= 0
                    or type(result.get("call_id")) is not int
                    or result["call_id"] <= 0
                    or result["call_id"] != expected_call_id
                )
            ):
                ok = False
                code = "END_IDENTITY_MISMATCH"
            if ok and operation in {"history", "final_history"}:
                if (
                    not isinstance(result, dict)
                    or not isinstance(result.get("messages"), list)
                    or not result["messages"]
                ):
                    ok = False
                    code = "INVALID_HISTORY_PAYLOAD"
                else:
                    self.histories.append(
                        {
                            "member_id": user.member_id,
                            "character_id": user.character_id,
                            "messages": result["messages"],
                            **page_metadata(
                                path, operation, result, start, self.final_history_boundary
                            ),
                        }
                    )
            if not ok:
                detail = result.get("detail", {}) if isinstance(result, dict) else {}
                retryable = detail.get("retryable") if isinstance(detail, dict) else None
                code = code or (
                    detail.get("code", f"HTTP_{status}")
                    if isinstance(detail, dict)
                    else f"HTTP_{status}"
                )
        except asyncio.CancelledError as e:
            ok = False
            code = "DRIVER_CANCELLED"
            cancelled = e
        except Exception as e:
            ok = False
            code = type(e).__name__
        if operation == "call_start" and ok and isinstance(result, dict):
            self.m.progress.identity(
                request_id, phase, {"call_id": result.get("call_id"), "status": "call_started"}
            )
        self.m.request(
            operation=operation,
            status=status,
            elapsed=time.monotonic() - start,
            ok=ok,
            code=code,
            member_id=user.member_id,
            character_id=user.character_id,
            call_id=requested_call_id,
            expected_call_id=expected_call_id,
            retryable=retryable,
            retry_after=retry_after,
            phase=phase,
            started_monotonic=start,
            progress_request_id=request_id,
        )
        if cancelled:
            raise cancelled
        return ok, result

    async def stream(
        self, user, path, body, operation, client_message_id=None, disconnect_after=None
    ):
        start = time.monotonic()
        phase = self.phase
        request_id = self.m.progress.start(operation, phase)
        frames = []
        lines = []
        status = 0
        code = None
        turn_id = None
        ok = False
        cancelled = None
        retryable = None
        retry_after = None
        expected = {
            "member_id": user.member_id,
            "character_id": user.character_id,
            "call_id": user.call_id,
            "api_turn_id": None,
            "client_message_id": client_message_id,
            "kind": "opening" if operation == "opening" else "message",
            "status": "disconnected",
            "accepted": False,
            "http_code": "REQUEST_IN_FLIGHT",
        }
        if operation == "opening":
            user.opening_request_attempt += 1
            expected["opening_request_attempt"] = user.opening_request_attempt
        expected["progress_request_id"] = request_id
        self.m.expected.append(expected)
        self.m.progress.identity(request_id, phase, expected)
        stream_open = False
        try:
            async with (
                asyncio.timeout(getattr(self.args, "stream_deadline", 45)),
                self.client.stream("POST", path, headers=self.auth(user), json=body) as response,
            ):
                self.m.progress.emit("stream_open", request_id=request_id, phase=phase)
                stream_open = True
                status = response.status_code
                turn_id = response.headers.get("X-Chat-Turn-Id")
                retry_after = response.headers.get("Retry-After")
                if status == 200:
                    async for line in response.aiter_lines():
                        if line:
                            lines.append(line)
                        else:
                            frame = decode_frame(lines)
                            lines = []
                            if frame:
                                frames.append(frame)
                                if frame["event"] in {"accepted", "output_ready", "failed"}:
                                    self.m.progress.identity(request_id, phase, {
                                        "api_turn_id": turn_id,
                                        "run_id": frame["data"].get("runId"),
                                        "generation_job_id": frame["data"].get("generationJobId"),
                                        "generation_attempt": frame["data"].get("attempt"),
                                        "accepted": any(f["event"] == "accepted" for f in frames),
                                    })
                                if disconnect_after == frame["event"]:
                                    break
                    if lines:
                        frame = decode_frame(lines)
                        if frame:
                            frames.append(frame)
                    ok, code = classify_stream(status, frames)
                    if disconnect_after and any(f["event"] == disconnect_after for f in frames):
                        ok = False
                        code = "INTENTIONAL_DISCONNECT"
                else:
                    raw = await response.aread()
                    try:
                        error = json.loads(raw)
                        detail = error.get("detail", error)
                        retryable = detail.get("retryable") if isinstance(detail, dict) else None
                        code = (
                            detail.get("code", f"HTTP_{status}")
                            if isinstance(detail, dict)
                            else f"HTTP_{status}"
                        )
                    except (ValueError, AttributeError):
                        code = f"HTTP_{status}"
        except asyncio.CancelledError as e:
            code = "DRIVER_CANCELLED"
            cancelled = e
        except Exception as e:
            code = type(e).__name__
        finally:
            if stream_open:
                self.m.progress.emit("stream_close", request_id=request_id, phase=phase)
        row = self.m.request(
            operation=operation,
            status=status,
            elapsed=time.monotonic() - start,
            ok=ok,
            code=code,
            member_id=user.member_id,
            phase=phase,
            started_monotonic=start,
            progress_request_id=request_id,
            api_turn_id=turn_id,
            client_message_id=client_message_id,
            event_types=[x["event"] for x in frames],
            retryable=retryable,
            retry_after=retry_after,
            **(
                {
                    "opening_request_attempt": expected["opening_request_attempt"],
                    "call_id": expected["call_id"],
                    "character_id": expected["character_id"],
                }
                if operation == "opening"
                else {}
            ),
        )
        expected.update(
            {
                "member_id": user.member_id,
                "character_id": user.character_id,
                "call_id": user.call_id,
                "api_turn_id": turn_id,
                "client_message_id": client_message_id,
                "kind": "opening" if operation == "opening" else "message",
                "status": "committed"
                if ok
                else (
                    "disconnected"
                    if code in {"INTENTIONAL_DISCONNECT", "DRIVER_CANCELLED"}
                    or any(frame["event"] == "accepted" for frame in frames)
                    else "rejected"
                ),
                "accepted": any(x["event"] == "accepted" for x in frames),
                "http_code": code,
            }
        )
        if ok:
            terminal = next(x for x in frames if x["event"] == "output_ready")
            expected.update(
                generation_job_id=terminal["data"].get("generationJobId"),
                turn_no=terminal["data"].get("turnNo"),
                http_segments=terminal["data"].get("segments"),
                generation_attempt=terminal["data"].get("attempt"),
                terminal_event_id=terminal.get("id"),
            )
        self.m.progress.identity(request_id, phase, expected)
        if cancelled:
            raise cancelled
        return ok, frames, row

    async def begin(self, user):
        if user.call_state == "ending":
            return False
        if user.call_id is None:
            ok, data = await self.json_request(
                user, "POST", f"/api/v1/conversations/{user.character_id}/calls", "call_start"
            )
            if not ok:
                return False
            user.call_id = data["call_id"]
            user.turns = 0
            user.call_state = "opening"
            user.opening_request_attempt = 0
            self.calls.append(
                {
                    "member_id": user.member_id,
                    "call_id": user.call_id,
                    "character_id": user.character_id,
                }
            )
        if user.call_state == "ready":
            return True
        ok, _, _ = await self.stream(
            user, f"/api/v1/conversations/{user.character_id}/opening:stream", {}, "opening"
        )
        if ok:
            user.call_state = "ready"
        return ok

    async def end(self, user):
        if user.call_id is None:
            return True
        target = user.call_id
        # A timeout or rejection does not undo the durable end request. Only
        # completed public 200 lets this actor start another call or message.
        workload = getattr(self.args, "workload", "mixed_lifecycle")
        operation = (
            "repeat_end"
            if workload == "end_throughput" and user.call_state == "ending"
            else "end"
        )
        user.call_state = "ending"
        for row in self.m.expected:
            if row["call_id"] == target:
                row["end_expected"] = True
                if "progress_request_id" in row:
                    self.m.progress.identity(row["progress_request_id"], self.phase, row)
        ok, data = await self.json_request(
            user, "POST", f"/api/v1/calls/{target}/end", operation, {}, expected_call_id=target
        )
        if ok and data.get("status") != "ended":
            self.background_errors.append({"kind": "END_NOT_ENDED", "call_id": target})
            return False
        if ok:
            for row in self.m.expected:
                if row["call_id"] == target:
                    row["end_expected"] = True
            user.call_id = None
            user.call_state = "opening"
        return ok

    async def turn(self, user, index):
        try:
            workload = getattr(self.args, "workload", "mixed_lifecycle")
            if workload == "end_throughput":
                await self.end(user)
                return
            if workload == "generation_throughput":
                if user.call_id is None or user.call_state != "ready":
                    return
            # Lifecycle recovery consumes this scheduled arrival. No extra retry
            # loop or catch-up message hides its failed request or reduced TPS.
            if workload == "mixed_lifecycle" and user.call_state == "ending":
                await self.end(user)
                return
            if (workload == "mixed_lifecycle" and user.call_id is not None
                    and user.call_state == "opening"):
                await self.begin(user)
                return
            if (workload == "mixed_lifecycle" and user.call_id is None
                    and not await self.begin(user)):
                return
            cmid = f"capacity-{self.args.name}-{user.member_id}-{index}-{uuid.uuid4().hex[:12]}"
            message = (
                "오늘은 함께 산책하며 서로의 생각을 차분하게 나누고 싶어요. "
                "부담스럽다면 편하게 이야기해 주세요. "
                + ("저는 상대의 선택을 존중하고 천천히 알아가고 싶어요. " * 3)
            )
            ok, frames, _ = await self.stream(
                user,
                f"/api/v1/conversations/{user.character_id}/messages:stream",
                {"message": message, "client_message_id": cmid},
                "message",
                cmid,
            )
            if ok:
                user.turns += 1
                if self.args.clip_every and user.turns % self.args.clip_every == 0:
                    terminal = next(x for x in frames if x["event"] == "output_ready")
                    reply = (
                        " ".join(
                            str(x.get("text", "")) for x in terminal["data"].get("segments", [])
                        )
                        or "반가워요."
                    )
                    await self.json_request(
                        user,
                        "POST",
                        f"/api/v1/characters/{user.character_id}/followup-clip",
                        "clip",
                        {"reply_text": reply[:2000], "user_message": message, "stage": 1},
                    )
                if user.turns % self.args.history_every == 0:
                    await self.json_request(
                        user,
                        "GET",
                        f"/api/v1/conversations/{user.character_id}/messages?limit=50",
                        "history",
                    )
                if workload == "mixed_lifecycle" and user.turns >= self.args.turns_per_call:
                    await self.end(user)
        except Exception as e:
            self.background_errors.append({"member_id": user.member_id, "kind": type(e).__name__})
        finally:
            user.active = False


def persist_observations(path, measurements, driver):
    """Save irreplaceable HTTP evidence before any independent database audit."""
    for name, value in {
        "expected": measurements.expected,
        "schedule": measurements.schedule,
        "histories": driver.histories,
        "calls": driver.calls,
        "background-errors": driver.background_errors,
    }.items():
        (path / f"{name}.json").write_text(json.dumps(value, indent=2))


async def capture_audit(function, *args, **kwargs):
    """A failed proof is incomplete, while other evidence can still be collected."""
    try:
        result = await asyncio.to_thread(function, *args, **kwargs)
        return {**result, "complete": True}
    except Exception as exc:
        # Do not serialize exception text: even a query error can contain a DSN
        # or payload. Cancellation and process termination remain interruptible.
        return {
            "ok": False,
            "complete": False,
            "audit_label": function.__name__,
            "error_type": type(exc).__name__,
            "error_count": 1,
            "errors": [{"code": "AUDIT_INCOMPLETE"}],
            "unverifiable_count": 1,
            "unverifiable": [{"code": "AUDIT_DID_NOT_COMPLETE"}],
        }


async def collect_audit_evidence(path, measurements, driver):
    from scripts.capacity.audit import (
        audit_expected,
        audit_history_responses,
        audit_run_inventory,
    )

    persist_observations(path, measurements, driver)
    evidence = {
        "audit": await capture_audit(audit_expected, measurements.expected, require_drained=True),
        "history_audit": await capture_audit(audit_history_responses, driver.histories),
        "run_inventory": await capture_audit(audit_run_inventory, driver.calls),
    }
    evidence["audit_evidence_complete"] = all(value["complete"] for value in evidence.values())
    (path / "audit-evidence.json").write_text(json.dumps(evidence, indent=2, default=str))
    return evidence


async def run(args):
    runtime = load_driver_runtime(ROOT / "runtime.json")
    from scripts.capacity.fake_provider import loopback_network_guard

    loopback_network_guard()
    seed = json.loads(Path(args.seed).read_text())
    rows = seed["members"][args.offset : args.offset + args.users]
    if len(rows) != args.users:
        raise RuntimeError("Not enough seeded users")
    users = [
        User(
            int(x.get("member_id", x.get("id"))),
            x.get("token", x.get("access_token")),
            int(args.character_id or seed["character_id"]),
        )
        for x in rows
    ]
    actors = users[: args.active_users or len(users)]
    if not actors or (args.active_users and args.active_users > len(users)):
        raise RuntimeError("Invalid active user count")
    if any(not x.token for x in users):
        raise RuntimeError("Missing synthetic token")
    path = ROOT / "results" / args.name
    path.mkdir(parents=True, exist_ok=False)
    m = Measurements(path)
    pids = (
        json.loads((ROOT / "processes.json").read_text())
        if (ROOT / "processes.json").exists()
        else {}
    )
    manifest = json.loads((ROOT / "manifest.json").read_text())
    if set(pids) != set(manifest["processes"]):
        raise RuntimeError("Complete owned process inventory is required")
    for role, entry in pids.items():
        if not isinstance(entry, dict) or not entry.get("script"):
            raise RuntimeError("Missing owned process identity")
        command = subprocess.run(
            ["ps", "-p", str(entry["pid"]), "-o", "command="], capture_output=True, text=True
        ).stdout
        if entry["script"] not in command:
            raise RuntimeError(f"Owned {role} process is not running")
    pids = {k: v["pid"] if isinstance(v, dict) else v for k, v in pids.items()}
    stop = asyncio.Event()
    from scripts.capacity.audit import snapshot

    sampler = asyncio.create_task(
        sample_resources(stop, pids, path / "resources.jsonl", snapshot, interval=5)
    )
    start = time.monotonic()
    tasks = set()
    report = None
    driver = None
    try:
        before = await asyncio.to_thread(snapshot)
        log_start = events_report.offsets()
        from scripts.capacity.telemetry import read_telemetry, telemetry_offset

        telemetry_paths = {
            role: ROOT / f"{role}.telemetry.jsonl" for role in pids if role != "fake"
        }
        telemetry_start = {role: telemetry_offset(path) for role, path in telemetry_paths.items()}
        async with httpx.AsyncClient(
            base_url=runtime["API_URL"],
            timeout=httpx.Timeout(60, connect=5),
            limits=httpx.Limits(max_connections=240, max_keepalive_connections=100),
            trust_env=False,
        ) as client:
            from scripts.capacity.fleet_load import RoutedClient, collect_health, sum_health
            api_urls = runtime.get("API_URLS", [runtime["API_URL"]])
            health_urls = api_urls
            chat_urls = runtime.get("CHAT_URLS", [runtime["CHAT_URL"]])
            metric_headers = {"X-Capacity-Internal-Token": runtime["INTERNAL_TOKEN"]}
            clip_before_by_process = await collect_health(
                client, health_urls, "/capacity-local/v1/clip-metrics", metric_headers
            )
            clip_before = sum_health(
                [{"calls": row["calls"], "capacity_admissions": row["capacity_admissions"],
                  "provider": {key: row["provider"][key] for key in ("active", "waiting")}}
                 for row in clip_before_by_process])
            control_api_before = None
            if "CONTROL_URL" in runtime:
                control_api_before = (await collect_health(
                    client, [runtime["CONTROL_URL"]], "/internal/capacity",
                    {"X-RQC-Internal-Token": runtime["INTERNAL_TOKEN"]}))[0]
            fake_before = (
                await client.get(
                    runtime["FAKE_URL"] + "/metrics",
                    headers={"X-RQC-Internal-Token": runtime["INTERNAL_TOKEN"]},
                )
            ).json()
            control_headers = {"X-RQC-Internal-Token": runtime["INTERNAL_TOKEN"]}
            control_before_by_process = await collect_health(
                client, chat_urls, "/internal/operations", control_headers
            )
            control_before = sum_health([{"inlineAdmission": {key: row["inlineAdmission"][key]
                for key in ("active", "waiting")}} for row in control_before_by_process])
            driver = Driver(RoutedClient(client, api_urls, users), m, args)
            m.progress.emit(
                "config", logical_calls=args.users, actors=len(actors),
                action_rate=args.rate, scheduled_actions=int(args.duration * args.rate),
                workload=getattr(args, "workload", "mixed_lifecycle"),
            )
            init_sem = asyncio.Semaphore(getattr(args, "init_concurrency", 4))

            async def init(user):
                async with init_sem:
                    return await driver.begin(user)

            ready = await asyncio.gather(*(init(user) for user in users))
            if not all(ready):
                raise RuntimeError(f"Initialization failed: {sum(ready)}/{args.users}")
            initialized = time.monotonic()
            driver.phase = "paced"
            count = int(args.duration * args.rate)
            for i in range(count):
                due = initialized + i / args.rate
                await asyncio.sleep(max(0, due - time.monotonic()))
                user = actors[i % len(actors)]
                row = {
                    "scheduled_offset": i / args.rate,
                    "actual_offset": time.monotonic() - initialized,
                    "member_id": user.member_id,
                    "outcome": "busy" if user.active else "started",
                }
                action = planned_action(user, getattr(args, "workload", "mixed_lifecycle"))
                m.progress.emit("arrival", phase="paced", outcome=row["outcome"], action=action)
                m.schedule.append(row)
                if not user.active:
                    user.active = True
                    task = asyncio.create_task(driver.turn(user, i))
                    tasks.add(task)
                    task.add_done_callback(tasks.discard)
            await asyncio.sleep(max(0, initialized + args.duration - time.monotonic()))
            actual_window = time.monotonic() - initialized
            drain_started = time.monotonic()
            driver.phase = "drain"
            if tasks:
                await asyncio.wait_for(asyncio.gather(*tasks), timeout=30)
            workload_finished = time.monotonic()
            workload_summary = m.summarize(args.duration, actual_window)
            paced_requests = [row for row in m.requests if row.get("phase") in {"paced", "drain"}]
            workload_ok = (
                not request_failures(
                    paced_requests,
                    expected_overload=runtime["PROFILE"].get("expected_overload", False),
                )["unexpected"]
                and workload_summary["missed_busy_starts"] == 0
                and (workload_summary["scheduler_lag"]["max_ms"] or 0) <= 250
                and not driver.background_errors
                and all(
                    row["elapsed"] <= 30 for row in paced_requests if row["operation"] == "end"
                )
            )
            m.progress.emit("verdict", phase="workload", verdict="PASS" if workload_ok else "FAIL")
            overload_drain = None
            recovery_requests = []
            if runtime["PROFILE"].get("expected_overload"):
                while True:
                    point = await asyncio.to_thread(snapshot)
                    if (
                        point["chat"]["counts"]["outstanding_credits"] == 0
                        and point["chat"]["counts"]["projection_jobs_pending"] == 0
                    ):
                        break
                    if time.monotonic() - drain_started > 30:
                        raise RuntimeError("overload did not drain within declared 30 seconds")
                    await asyncio.sleep(0.25)
                overload_drain = time.monotonic() - drain_started
                driver.phase = "recovery"
                recovery_start = time.monotonic()
                recovery_tasks = []
                for i in range(45):
                    await asyncio.sleep(max(0, recovery_start + i / 1.5 - time.monotonic()))
                    user = actors[i % len(actors)]
                    if user.active:
                        raise RuntimeError("recovery actor is still busy")
                    user.active = True
                    task = asyncio.create_task(driver.turn(user, count + i))
                    tasks.add(task)
                    task.add_done_callback(tasks.discard)
                    recovery_tasks.append(task)
                await asyncio.wait_for(asyncio.gather(*recovery_tasks), timeout=30)
                recovery_requests = [row for row in m.requests if row["phase"] == "recovery"]
            driver.phase = "cleanup"
            cleanup_semaphore = asyncio.Semaphore(args.cleanup_concurrency)

            async def cleanup(user):
                async with cleanup_semaphore:
                    return await driver.end(user)

            cleanup_results = await asyncio.gather(*(cleanup(user) for user in users))
            m.progress.emit(
                "verdict", phase="cleanup", verdict="PASS" if all(cleanup_results) else "FAIL"
            )
            driver.final_history_boundary = await wait_for_final_history_boundary(
                client,
                runtime,
                ROOT / "runtime.json",
                timeout_seconds=10,
            )

            async def final_history(user):
                async with cleanup_semaphore:
                    await driver.json_request(
                        user,
                        "GET",
                        f"/api/v1/conversations/{user.character_id}/messages?limit=50",
                        "final_history",
                    )

            await asyncio.gather(*(final_history(user) for user in users))
            driver.phase = "audit"
            audits = await collect_audit_evidence(path, m, driver)
            proof = audits["audit"]
            history_proof = audits["history_audit"]
            after = await capture_audit(snapshot)
            from scripts.capacity.fleet_load import final_health
            after_health = await final_health(
                client, api_urls, chat_urls, runtime.get("CONTROL_URL"), runtime["INTERNAL_TOKEN"],
                pids.get("api-control"),
                require_relay_bytes=runtime["PROFILE"].get("require_relay_bytes", False),
            )
            (clip_after_by_process, control_after_by_process,
             control_api_after, drain_observations) = after_health
            clip_after = sum_health(
                [{"calls": row["calls"], "capacity_admissions": row["capacity_admissions"],
                  "provider": {key: row["provider"][key] for key in ("active", "waiting")}}
                 for row in clip_after_by_process])
            control_after = sum_health([{"inlineAdmission": {key: row["inlineAdmission"][key]
                for key in ("active", "waiting")}} for row in control_after_by_process])
            fake_after = (await client.get(runtime["FAKE_URL"] + "/metrics",
                headers={"X-RQC-Internal-Token": runtime["INTERNAL_TOKEN"]})).json()
            (path / "histories.json").write_text(json.dumps(driver.histories, indent=2))
            stop.set()
            await sampler
            resource_samples = [
                json.loads(line) for line in (path / "resources.jsonl").read_text().splitlines()
            ]
            sample_times = [x["elapsed_seconds"] for x in resource_samples]
            max_sample_gap = max(
                [b - a for a, b in zip(sample_times, sample_times[1:], strict=False)]
                + (
                    [sample_times[0], time.monotonic() - start - sample_times[-1]]
                    if sample_times
                    else [float("inf")]
                )
            )
            resource_faults = [
                {
                    "elapsed_seconds": x["elapsed_seconds"],
                    "database_error": x.get("database_error"),
                    "exited": [n for n, v in x["processes"].items() if v.get("exited")],
                }
                for x in resource_samples
                if x.get("database_error") or any(v.get("exited") for v in x["processes"].values())
            ]
            actual_message_posts = sum(
                x["operation"] == "message"
                and initialized <= x["started_monotonic"] < initialized + actual_window
                for x in m.requests
            )
            classification = request_failures(
                m.requests, expected_overload=runtime["PROFILE"].get("expected_overload", False)
            )
            report = {
                **m.summarize(args.duration, actual_window),
                "name": args.name,
                "users": args.users,
                "active_users": len(actors),
                "idle_users": len(users) - len(actors),
                "target_tps": args.rate,
                "source_chat": manifest["source_chat"],
                "source_api": manifest["source_api"],
                "initialization_seconds": initialized - start,
                "workload_and_inflight_drain_seconds": workload_finished - initialized,
                "total_seconds": time.monotonic() - start,
                "turns_per_call": args.turns_per_call,
                "clip_every": args.clip_every,
                "history_every": args.history_every,
                "cleanup_concurrency": args.cleanup_concurrency,
                "init_concurrency": getattr(args, "init_concurrency", 4),
                "actual_message_posts_in_window": actual_message_posts,
                "actual_message_post_tps": actual_message_posts / actual_window,
                "resource_sample_count": len(resource_samples),
                "resource_faults": resource_faults,
                "resource_max_sample_gap_seconds": max_sample_gap,
                "failure_classification": classification,
                "overload_drain_seconds": overload_drain,
                "recovery_requests": len(recovery_requests),
                "background_errors": driver.background_errors,
                "final_history_boundary": driver.final_history_boundary,
                "before": before,
                "after": after,
                **audits,
                # A later evidence failure must never leave a provisional pass.
                "passed": False,
                "final_drain_observations": drain_observations,
                "fleet_health": {"api_urls": health_urls, "chat_urls": chat_urls,
                                 "api_before": clip_before_by_process,
                                 "api_after": clip_after_by_process,
                                 "chat_before": control_before_by_process,
                                 "chat_after": control_after_by_process,
                                 "control_api_before": control_api_before,
                                 "control_api_after": control_api_after},
                "control_before": control_before,
                "control_after": control_after,
                "clip_metrics_before": clip_before,
                "clip_metrics_after": clip_after,
                "fake_provider_before": fake_before,
                "fake_provider_after": fake_after,
                "operational_events": events_report.summarize(log_start),
                "scope": (
                    "local real API+Chat HTTP/PG, fake model, no audio/device or remote qua"
                    "lification"
                ),
            }
            (path / "report.json").write_text(json.dumps(report, indent=2, default=str))
            (path / "schedule.json").write_text(json.dumps(m.schedule))
            report["passed"] = (
                bool(proof.get("ok"))
                and bool(history_proof.get("ok"))
                and audits["audit_evidence_complete"]
                and after["complete"]
                and not driver.background_errors
                and len(resource_samples) > 0
                and not resource_faults
                and max_sample_gap <= 20
                and report["missed_busy_starts"] == 0
                and (report["scheduler_lag"]["max_ms"] or 0) <= 250
                and not classification["unexpected"]
                and all(row["elapsed"] <= 30 for row in m.requests if row["operation"] == "end")
                and (
                    not runtime["PROFILE"].get("expected_overload")
                    or (
                        classification["expected_rejections"] > 0
                        and overload_drain is not None
                        and overload_drain <= 30
                    )
                )
            )
            report["admission_bounds_respected"] = all(
                x.get("database", {})
                .get("chat", {})
                .get("counts", {})
                .get("outstanding_credits", 0)
                <= runtime["PROFILE"]["global_limit"]
                and x.get("database", {})
                .get("chat", {})
                .get("counts", {})
                .get("max_member_outstanding", 0)
                <= runtime["PROFILE"]["member_limit"]
                for x in resource_samples
            )
            report["fake_active_recovered"] = all(
                v["active"] == 0 for v in fake_after["roles"].values()
            )
            report["inline_recovered"] = (
                control_after["inlineAdmission"]["active"] == 0
                and control_after["inlineAdmission"]["waiting"] == 0
            )
            report["api_provider_recovered"] = (
                clip_after["provider"]["active"] == 0 and clip_after["provider"]["waiting"] == 0
            )
            report["clip_model_calls"] = clip_after["calls"] - clip_before["calls"]
            report["clip_capacity_admissions"] = (
                clip_after["capacity_admissions"] - clip_before["capacity_admissions"]
            )
            report["clip_model_exercised"] = not args.clip_every or report["clip_model_calls"] > 0
            report["passed"] = (
                report["passed"]
                and report["admission_bounds_respected"]
                and report["fake_active_recovered"]
                and report["inline_recovered"]
                and report["api_provider_recovered"]
                and report["clip_model_exercised"]
            )
            telemetry_capture_after = time.monotonic()
            while True:
                health_checks = []
                for telemetry_path in telemetry_paths.values():
                    boundary = telemetry_offset(telemetry_path)
                    health_checks.append(
                        read_telemetry(
                            telemetry_path,
                            start_byte=boundary,
                            end_byte=boundary,
                            completed_after_monotonic=telemetry_capture_after,
                        )
                    )
                if (
                    all(evidence["ok"] for evidence in health_checks)
                    or any(
                        error["error"] != "stale telemetry health"
                        for evidence in health_checks
                        for error in evidence["errors"]
                    )
                    or time.monotonic() - telemetry_capture_after >= 5
                ):
                    break
                await asyncio.sleep(0.1)
            telemetry = {
                role: read_telemetry(
                    telemetry_path,
                    start_byte=telemetry_start[role],
                    end_byte=telemetry_offset(telemetry_path),
                    completed_after_monotonic=telemetry_capture_after,
                )
                for role, telemetry_path in telemetry_paths.items()
            }
            report["telemetry_integrity"] = {
                role: {key: value for key, value in evidence.items() if key != "events"}
                for role, evidence in telemetry.items()
            }
            report["passed"] = report["passed"] and all(
                evidence["ok"] for evidence in telemetry.values()
            )
            correlated = correlate(
                m.requests,
                m.expected,
                [
                    e
                    for role in telemetry if role == "api" or role.startswith("api-")
                    for e in telemetry[role]["events"]
                    if e.get("event") == "capacity.request_completed"
                ],
                [interval for role in telemetry if role == "chat" or role.startswith("chat-")
                 for interval in pair_provider_intervals(telemetry[role]["events"])],
            )
            (path / "correlated-timing.json").write_text(json.dumps(correlated, indent=2))
            report["correlated_timing"] = {k: v for k, v in correlated.items() if k != "samples"}
            from scripts.capacity.db_timing import summarize as summarize_db_timing

            report["downstream_timing"] = await capture_audit(
                summarize_db_timing, ROOT / "runtime.json"
            )
            downstream = report["downstream_timing"]
            report["downstream_latency_passed"] = (
                downstream["complete"]
                and downstream["projection"]["count"] > 0
                and downstream["history"]["count"] > 0
                and not downstream["missing_history_sources"]
                and not downstream["invalid_negative_intervals"]
                and downstream["projection"]["p95_ms"] <= 1000
                and downstream["history"]["p95_ms"] <= 1000
            )
            report["passed"] = report["passed"] and downstream["complete"]
            from scripts.capacity.resource_limits import check_resources

            report["resource_limits"] = check_resources(
                resource_samples, list(pids), runtime["PROFILE"]
            )
            report["passed"] = report["passed"] and report["resource_limits"]["ok"]
            from scripts.capacity.trends import check_trends

            report["sustained_trends"] = check_trends(
                resource_samples,
                list(pids),
                duration=args.duration,
                workload_start=initialized - start,
                workload_started_monotonic=initialized,
                process_rss_mib=runtime["PROFILE"]["process_rss_mib"],
                fleet_rss_mib=runtime["PROFILE"]["fleet_rss_mib"],
                instrumented=(ROOT / "DIAGNOSTIC.json").exists(),
                telemetry_events={
                    role: telemetry[role]["events"] if role in telemetry else [] for role in pids
                },
            )
            report["passed"] = report["passed"] and report["sustained_trends"]["ok"]
            from scripts.capacity.operational_evidence import assess_operations

            operational = assess_operations(
                telemetry,
                list(pids),
                runtime["PROFILE"],
                assessment_keys=proof.get("assessment_job_keys"),
                require_provider_activity=bool(actual_message_posts),
                api_health=clip_after_by_process[0],
                api_health_by_process=dict(zip(
                    ([f"api-http-{n}" for n in range(len(api_urls))])
                    if "CONTROL_URL" in runtime else ["api"],
                    clip_after_by_process, strict=True,
                )),
            )
            if control_api_after is not None:
                from scripts.capacity.fleet_load import control_health_drained
                report["control_process_drained"] = control_health_drained(
                    control_api_after, pids["api-control"]
                )
                report["passed"] = report["passed"] and report["control_process_drained"]
            report["checked_operational_evidence"] = operational
            report["provider_peak_by_process"] = operational["provider_peak_by_process"]
            report["provider_bounds_respected"] = operational["provider_bounds_respected"]
            report["provider_event_coverage"] = operational["provider_event_coverage"]
            report["assessment_queue"] = operational["assessment_queue"]
            report["assessment_queue_passed"] = operational["assessment_queue_passed"]
            # Coverage/integrity stays strict even when overload waives latency.
            report["passed"] = report["passed"] and operational["ok"]
            report["passed"] = report["passed"] and report["run_inventory"]["ok"]
            if runtime["PROFILE"].get("require_relay_bytes", False):
                report["required_relay_byte_drain_passed"] = bool(
                    drain_observations and drain_observations[-1]["drained"])
                report["passed"] = report["passed"] and report["required_relay_byte_drain_passed"]
            report["functional_passed"] = report["passed"]
            report["latency_passed"] = (
                not correlated["missing"]
                and not correlated["invalid"]
                and correlated["server_added"]["count"] > 0
                and correlated["server_added"]["p95_ms"] <= 250
            )
            # Overload latency is reported, but the declared contract is finite rejection/drain.
            if getattr(args, "workload", "mixed_lifecycle") == "mixed_lifecycle":
                report["passed"] = report["passed"] and (
                    (
                        report["latency_passed"]
                        and report["downstream_latency_passed"]
                        and report["assessment_queue_passed"]
                    )
                    or runtime["PROFILE"].get("expected_overload", False)
                )
            from scripts.capacity.progress_ledger import reduce_progress

            audit_ok = bool(
                proof.get("ok") and history_proof.get("ok")
                and audits["audit_evidence_complete"] and report["run_inventory"]["ok"]
            )
            for name, ok in (
                ("audit", audit_ok), ("overall", report["passed"])
            ):
                m.progress.emit("verdict", phase=name, verdict="PASS" if ok else "FAIL")
            report["progress"] = reduce_progress(path / "progress.jsonl", termination="complete")
            report["workload_semantics"] = getattr(args, "workload", "mixed_lifecycle")
            report["passed"] = report["passed"] and report["progress"]["overall_verdict"] == "PASS"
            (path / "report.json").write_text(json.dumps(report, indent=2, default=str))
            print(
                json.dumps(
                    {
                        k: report[k]
                        for k in [
                            "name",
                            "users",
                            "target_tps",
                            "planned_turn_starts",
                            "started_turns",
                            "missed_busy_starts",
                            "actual_started_tps",
                            "operations",
                            "background_errors",
                            "passed",
                        ]
                    },
                    default=str,
                ),
                flush=True,
            )
            print(
                json.dumps(
                    {
                        "audit_ok": proof.get("ok"),
                        "audit_errors": proof.get("errors"),
                        "report": str(path / "report.json"),
                    },
                    default=str,
                ),
                flush=True,
            )
    except BaseException as exc:
        (path / "fatal.json").write_text(
            json.dumps(
                {
                    "error_type": type(exc).__name__,
                    "elapsed_seconds": time.monotonic() - start,
                    "partial": m.summarize(args.duration),
                },
                indent=2,
            )
        )
        raise
    finally:
        if tasks:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
        if driver is not None:
            persist_observations(path, m, driver)
        else:
            (path / "expected.json").write_text(json.dumps(m.expected, indent=2))
            (path / "schedule.json").write_text(json.dumps(m.schedule))
        stop.set()
        await sampler
        m.close()
    return bool(report and report["passed"])


def parser():
    p = argparse.ArgumentParser()
    p.add_argument("--name", required=True)
    p.add_argument("--users", type=int, required=True)
    p.add_argument("--duration", type=float, required=True)
    p.add_argument("--rate", type=float, required=True)
    p.add_argument("--offset", type=int, default=0)
    p.add_argument("--seed", default=str(ROOT / "seed.json"))
    p.add_argument("--character-id", type=int)
    p.add_argument("--turns-per-call", type=int, default=8)
    p.add_argument("--history-every", type=int, default=3)
    p.add_argument("--clip-every", type=int, default=1)
    p.add_argument("--cleanup-concurrency", type=int, default=4)
    # Setup fan-out for opening 1,000 calls. The default keeps historical runs
    # comparable; raising it measures the server instead of this client gate.
    p.add_argument("--init-concurrency", type=int, default=4)
    p.add_argument("--active-users", type=int)
    p.add_argument("--stream-deadline", type=float, default=45)
    p.add_argument("--workload", choices=WORKLOADS, default="mixed_lifecycle")
    return p


if __name__ == "__main__":
    raise SystemExit(0 if asyncio.run(run(parser().parse_args())) else 1)
