#!/usr/bin/env python3
"""Measure actual sustained TCP SSE connections, never logical admission counts.

Product InlineGenerationService/InlineStreamingResponse, synthetic provider, and
explicit in-memory persistence. Run a small smoke before coordinating the matrix.
No vendor calls, database writes, or product configuration changes occur.
"""

import argparse
import asyncio
import json
import os
import resource
import socket
import subprocess
import sys
import time
import urllib.request
from contextlib import asynccontextmanager
from pathlib import Path


def summarize(target, samples, clients, guard, normal_seconds, final):
    minimum = min((s["workload_sse"] for s in samples), default=0)
    accepted_minimum = min((s["client_accepted_open"] for s in samples), default=0)
    owner_minimum = min((s["owner_active"] for s in samples), default=0)
    result = "OBSERVED"
    if guard:
        result = "RESOURCE_GUARD"
    elif minimum < target or accepted_minimum < target or owner_minimum < target:
        result = "TARGET_NOT_SUSTAINED"
    elif any(client.get("error") for client in clients):
        result = "CLIENT_FAILURE"
    elif final.get("ready_workload") != target or final.get("canonical_workload") != target:
        result = "CANONICAL_FAILURE"
    elif any(
        final.get(key, -1) != 0
        for key in ("owner_active", "owner_tasks", "capacity_active", "queued_bytes")
    ):
        result = "OWNER_NOT_RELEASED"
    elif len(clients) != target or not all(c.get("ready") for c in clients):
        result = "CLIENT_TERMINAL_MISSING"
    elif normal_seconds is None:
        result = "NORMAL_PROBE_FAILED"
    return {
        "result": result,
        "target": target,
        "sustained_sse_min": minimum,
        "sustained_client_accepted_min": accepted_minimum,
        "sustained_generation_owner_min": owner_minimum,
        "peak_sse": max(
            (s.get("peak_workload_sse", s["workload_sse"]) for s in samples), default=0
        ),
        "peak_generation_owners_including_probe": max(
            (s.get("peak_owner_active", s["owner_active"]) for s in samples), default=0
        ),
        "peak_rss_bytes": max(
            [*(s["rss_peak_bytes"] for s in samples), final.get("rss_peak_bytes", 0)]
        ),
        "peak_file_descriptors": max((s["file_descriptors"] for s in samples), default=0),
        "peak_cpu_one_core_percent": max((s["cpu_one_core_percent"] for s in samples), default=0),
        "peak_queued_bytes": max(
            (s.get("peak_queued_bytes", s["queued_bytes"]) for s in samples), default=0
        ),
        "normal_seconds": normal_seconds,
        "resource_guard": guard,
        "client_errors": [c["error"] for c in clients if c.get("error")],
        "final": final,
    }


def serve(args, config):
    sys.path[:0] = [str(args.repo_root / "src"), str(args.repo_root)]
    import uvicorn
    from fastapi import FastAPI, Request
    from tests.test_split_run_repository_contract import _created

    from relationship_quest_chat.adapters.http.bounded_calls import BoundedCallRunner
    from relationship_quest_chat.adapters.http.generation_sse import (
        InlineStreamingResponse,
        inline_generation_stream,
    )
    from relationship_quest_chat.adapters.http.inline_capacity import InlineGenerationCapacity
    from relationship_quest_chat.adapters.storage.in_memory import InMemoryChapterRunRepository
    from relationship_quest_chat.application.inline_generation import InlineGenerationService
    from relationship_quest_chat.chat_generation_worker.dialogue import GeneratedTurnText
    from relationship_quest_chat.domain.turn_output import character_text_segments

    repo = InMemoryChapterRunRepository()
    for name in [*(f"load-{i}" for i in range(args.target)), "probe"]:
        _created(repo, name, user_id="capacity-" + name)
    released = asyncio.Event()
    live = set()
    closed = set()
    peaks = {"peak_workload_sse": 0, "peak_owner_active": 0, "peak_queued_bytes": 0}
    cpu_previous = [time.monotonic(), time.process_time()]

    class Text:
        def stream(self, job):
            async def generated():
                try:
                    streaming = (
                        args.mode == "stream"
                        or (args.mode == "mixed" and int(job.run_id.split("-")[-1]) % 2 == 0)
                        if job.run_id != "probe"
                        else False
                    )
                    if job.run_id == "probe":
                        await asyncio.sleep(0.01)
                    else:
                        while not released.is_set():
                            try:
                                await asyncio.wait_for(
                                    released.wait(),
                                    config["stream_interval_seconds"] if streaming else 60,
                                )
                            except TimeoutError:
                                if streaming:
                                    yield "x" * config["stream_chunk_bytes"]
                    if job.run_id != "probe" and args.completion == "paced":
                        await asyncio.sleep((int(job.run_id.split("-")[-1]) // 4) * 0.05)
                    persisted = repo.load_run(job.run_id)
                    text = "Synthetic capacity probe completed."
                    yield GeneratedTurnText(
                        segments=character_text_segments(text),
                        dialogue=text,
                        snapshot=persisted.snapshot,
                        persist_before=persisted.snapshot,
                        state_version=persisted.state_version,
                    )
                finally:
                    closed.add(job.run_id)

            return generated()

    owner_cap = args.target + config["owner_probe_reserve"]
    call_rejections = []

    class MeasuredCalls(BoundedCallRunner):
        async def run(self, operation, *values, **kwargs):
            from relationship_quest_chat.adapters.http.bounded_calls import (
                BoundedCallCapacityExceeded,
            )

            try:
                return await super().run(operation, *values, **kwargs)
            except BoundedCallCapacityExceeded as exc:
                call_rejections.append(
                    {
                        "operation": operation.__name__,
                        "error": str(exc),
                        "running": self.running,
                        "waiting": self.waiting,
                    }
                )
                raise

    calls = MeasuredCalls(
        config["db_call_workers"],
        max_waiters=config["db_call_waiters"],
        wait_timeout=config["db_call_wait_seconds"],
    )
    capacity = InlineGenerationCapacity(max_in_flight=owner_cap, max_waiters=1, wait_timeout=0.1)
    heartbeat = (
        config["heartbeat_seconds"]
        if args.mode in {"heartbeat", "mixed"}
        else config["idle_heartbeat_seconds"]
    )
    service = InlineGenerationService(
        repo,
        text=Text(),
        calls=calls,
        capacity=capacity,
        lease_seconds=120,
        provider_timeout_seconds=90,
        heartbeat_seconds=heartbeat,
        process_owned=True,
        observer_write_timeout_seconds=2,
        execution_owner_max_executions=owner_cap,
    )

    from relationship_quest_chat.application.generation_subscription import GenerationSubscription

    original_offer = GenerationSubscription.offer

    def record_offer(subscription, item):
        offered = original_offer(subscription, item)
        peaks["peak_queued_bytes"] = max(
            peaks["peak_queued_bytes"], service._execution_owner.queued_bytes
        )
        return offered

    GenerationSubscription.offer = record_offer

    @asynccontextmanager
    async def lifespan(app):
        yield
        released.set()
        await service.aclose()
        await calls.close()
        await capacity.close()

    app = FastAPI(lifespan=lifespan)
    from relationship_quest_chat.adapters.http.http_errors import register_exception_handlers

    register_exception_handlers(app)

    @app.post("/stream/{name}")
    async def stream(name: str, request: Request):
        session = await service.open(name, "message", "hello")
        live.add(name)
        peaks["peak_workload_sse"] = max(
            peaks["peak_workload_sse"], sum(n != "probe" for n in live)
        )
        peaks["peak_owner_active"] = max(
            peaks["peak_owner_active"], service._execution_owner.active_count
        )
        return InlineStreamingResponse(
            session,
            inline_generation_stream(request=request, session=session),
            media_type="text/event-stream",
        )

    @app.post("/release")
    async def release():
        released.set()
        return {"released": True}

    @app.get("/metrics")
    async def metrics():
        now, cpu = time.monotonic(), time.process_time()
        cpu_percent = 100 * (cpu - cpu_previous[1]) / max(now - cpu_previous[0], 0.000001)
        cpu_previous[:] = [now, cpu]
        usage = resource.getrusage(resource.RUSAGE_SELF)
        owner = service._execution_owner
        result = {
            **peaks,
            "workload_sse": sum(name != "probe" for name in live),
            "owner_active": owner.active_count,
            "owner_tasks": owner.retained_tasks,
            "capacity_active": capacity.active,
            "queued_bytes": owner.queued_bytes,
            "db_calls_waiting": calls.waiting,
            "db_call_rejections": list(call_rejections),
            "db_calls_running": calls.running,
            "rss_peak_bytes": usage.ru_maxrss * (1 if sys.platform == "darwin" else 1024),
            "file_descriptors": len(
                os.listdir("/dev/fd" if sys.platform == "darwin" else "/proc/self/fd")
            ),
            "cpu_one_core_percent": cpu_percent,
            "provider_closed": len(closed),
            "configured_owner_cap": owner_cap,
        }
        if released.is_set() and owner.active_count == 0:
            jobs = [
                repo.generation_job_for_message(f"load-{i}", "message") for i in range(args.target)
            ]
            result["generation_jobs"] = [
                {
                    "run_id": job.run_id,
                    "job_id": job.job_id,
                    "attempt": job.attempts,
                    "status": job.status.value,
                    "error_code": job.last_error_code,
                    "retryable": job.last_error_retryable,
                    "lease_present": job.lease_expires_at is not None,
                    "terminal": (
                        lambda event: (
                            None
                            if event is None
                            else {
                                "type": event.event_type,
                                "attempt": event.payload.get("attempt"),
                                "event_id": event.event_id,
                            }
                        )
                    )(repo.generation_terminal_event(job.job_id, claim_attempt=job.attempts)),
                }
                for job in jobs
                if job is not None
            ]
            result["ready_workload"] = sum(
                job is not None and job.status.value == "READY" for job in jobs
            )
            result["canonical_workload"] = sum(
                len(repo.load_run(f"load-{i}").snapshot.dialogue_turns) == 1
                for i in range(args.target)
            )
        return result

    async def measured(scope, receive, send):
        try:
            await app(scope, receive, send)
        finally:
            if scope.get("path", "").startswith("/stream/"):
                live.discard(scope["path"].rsplit("/", 1)[1])

    uvicorn.run(
        measured,
        host="127.0.0.1",
        port=args.port,
        loop="asyncio",
        http="h11",
        log_level="warning",
        access_log=False,
        backlog=2048,
    )


def http_json(port, path="/metrics", method="GET"):
    request = urllib.request.Request(
        f"http://127.0.0.1:{port}{path}", data=b"" if method == "POST" else None, method=method
    )
    with urllib.request.urlopen(request, timeout=5) as response:
        return json.load(response)


def observe_event(name, state, event, event_id, payload):
    if state.get("ready"):
        raise ValueError("event after terminal READY")
    if ("runId" in payload and payload["runId"] != name) or payload.get("turnNo") != 1:
        raise ValueError("wrong run or turn")
    if event in {"accepted", "output_ready"} and payload.get("runId") != name:
        raise ValueError("missing run identity")
    if event == "accepted":
        if state.get("accepted") or payload.get("attempt") != 1:
            raise ValueError("invalid accepted attempt/order")
        state["job_id"] = payload["generationJobId"]
        state["accepted"] = True
        state["accepted_at"] = time.monotonic()
    elif not state.get("accepted"):
        raise ValueError("event before accepted")
    if payload.get("generationJobId") != state["job_id"]:
        raise ValueError("wrong generation job")
    if "attempt" in payload and payload["attempt"] != 1:
        raise ValueError("wrong attempt")
    if event_id:
        value = int(event_id)
        if value <= state.get("last_event_id", 0):
            raise ValueError("durable event IDs out of order")
        state["last_event_id"] = value
    elif event in {"accepted", "output_ready", "sentence"}:
        raise ValueError("missing durable event ID")
    if event == "draft_delta":
        if payload.get("seq") != state.get("draft_seq", 0):
            raise ValueError("draft sequence out of order")
        state["draft_seq"] = payload["seq"] + 1
    if event == "output_ready":
        if payload.get("attempt") != 1:
            raise ValueError("terminal attempt missing")
        state["ready"] = True
    state["event_count"] = state.get("event_count", 0) + 1


async def client(port, name, state):
    import httpx

    started = time.monotonic()
    try:
        async with httpx.AsyncClient(timeout=120, trust_env=False) as http:
            async with http.stream("POST", f"http://127.0.0.1:{port}/stream/{name}") as response:
                response.raise_for_status()
                state["open"] = True
                event, event_id, data = "", "", []
                async for line in response.aiter_lines():
                    state["bytes"] += len(line.encode())
                    if not line:
                        if data:
                            observe_event(name, state, event, event_id, json.loads("\n".join(data)))
                        event, event_id, data = "", "", []
                    elif line.startswith("event:"):
                        event = line[6:].lstrip()
                    elif line.startswith("id:"):
                        event_id = line[3:].lstrip()
                    elif line.startswith("data:"):
                        data.append(line[5:].lstrip())
                        if sum(map(len, data)) > 65536:
                            raise ValueError("SSE event exceeds probe limit")
                if data or not state["ready"]:
                    raise ValueError("incomplete SSE terminal")
        state["seconds"] = time.monotonic() - started
    except Exception as exc:
        state["error"] = f"{type(exc).__name__}: {exc}"
    finally:
        state["open"] = False
        state["closed_at"] = time.monotonic()


async def cancel_clients(tasks):
    for task in tasks:
        if not task.done():
            task.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)


async def cell(args, config, target, mode, directory):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    log_path = directory / f"{mode}-{target}.server.txt"
    command = [
        sys.executable,
        str(Path(__file__).resolve()),
        "--serve",
        "--port",
        str(port),
        "--target",
        str(target),
        "--mode",
        mode,
        "--repo-root",
        str(args.repo_root),
        "--config",
        str(args.config),
        "--completion",
        args.completion,
    ]
    with log_path.open("w") as log:
        process = subprocess.Popen(
            command, cwd=args.repo_root, stdout=log, stderr=subprocess.STDOUT
        )
        tasks = []
        states = [
            {"open": False, "accepted": False, "ready": False, "bytes": 0} for _ in range(target)
        ]
        samples, guard, normal_seconds, final = [], None, None, {}
        try:
            deadline = time.monotonic() + 30
            while True:
                if process.poll() is not None:
                    raise RuntimeError(f"server exited: {log_path}")
                try:
                    await asyncio.to_thread(http_json, port)
                    break
                except OSError:
                    if time.monotonic() >= deadline:
                        raise
                    await asyncio.sleep(0.1)
            ramp_started = time.monotonic()
            for start in range(0, target, config["admission_ramp_concurrency"]):
                batch = range(start, min(target, start + config["admission_ramp_concurrency"]))
                tasks.extend(
                    asyncio.create_task(client(port, f"load-{i}", states[i])) for i in batch
                )
                async with asyncio.timeout(10):
                    while not all(states[i]["accepted"] or states[i].get("error") for i in batch):
                        await asyncio.sleep(0.01)
                if any(states[i].get("error") for i in batch):
                    break
            ramp_seconds = time.monotonic() - ramp_started
            deadline = time.monotonic() + 20
            while time.monotonic() < deadline:
                if sum(s["open"] and s["accepted"] for s in states) == target:
                    break
                if any(s.get("error") for s in states):
                    break
                await asyncio.sleep(0.05)
            cpu_over = 0
            probe_state = {"open": False, "accepted": False, "ready": False, "bytes": 0}
            probe = asyncio.create_task(client(port, "probe", probe_state))
            tasks.append(probe)
            hold_started = time.monotonic()
            until = hold_started + config["hold_seconds"]
            while time.monotonic() < until:
                sample = await asyncio.to_thread(http_json, port)
                sample["client_accepted_open"] = sum(s["open"] and s["accepted"] for s in states)
                samples.append(sample)
                budget = config["resource_budget"]
                cpu_over = (
                    cpu_over + 1
                    if sample["cpu_one_core_percent"] > budget["max_cpu_one_core_percent"]
                    else 0
                )
                if sample["rss_peak_bytes"] > budget["max_rss_bytes"]:
                    guard = "RSS budget exceeded"
                elif sample["file_descriptors"] > budget["max_file_descriptors"]:
                    guard = "FD budget exceeded"
                elif cpu_over >= budget["max_consecutive_cpu_samples"]:
                    guard = "sustained CPU budget exceeded"
                if guard:
                    break
                await asyncio.sleep(0.25)
            hold_stopped = time.monotonic()
            await asyncio.wait_for(probe, 5)
            if probe_state["ready"]:
                normal_seconds = probe_state.get("seconds")
            await asyncio.to_thread(http_json, port, "/release", "POST")
            await asyncio.wait_for(asyncio.gather(*tasks), 20)
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                final = await asyncio.to_thread(http_json, port)
                if final["owner_active"] == 0 and final["owner_tasks"] == 0:
                    break
                await asyncio.sleep(0.05)
            result = summarize(target, samples, states, guard, normal_seconds, final)
            continuous = all(
                state.get("accepted_at", float("inf")) <= hold_started
                and state.get("closed_at", 0) >= hold_stopped
                for state in states
            )
            if result["result"] == "OBSERVED" and not continuous:
                result["result"] = "TARGET_NOT_SUSTAINED"
            result.update(
                measurement_window_seconds=hold_stopped - hold_started,
                ramp_seconds=ramp_seconds,
                clients=states,
                actual_continuous_cohort=continuous,
                evidence_class="short synthetic observation; not validated capacity",
                validated_capacity=False,
            )
            result.update(
                mode=mode,
                completion_scenario=args.completion,
                completion_batch=4 if args.completion == "paced" else target,
                completion_batch_interval_seconds=0.05 if args.completion == "paced" else 0,
                samples=samples,
                scope=config["scope"],
                hold_seconds=config["hold_seconds"],
                configured_owner_cap=target + config["owner_probe_reserve"],
                normal_probe=probe_state,
                server_log=str(log_path),
            )
        except Exception as exc:
            result = {
                "result": "HARNESS_OR_PRODUCT_ERROR",
                "target": target,
                "mode": mode,
                "error": f"{type(exc).__name__}: {exc}",
                "samples": samples,
                "server_log": str(log_path),
            }
        finally:
            await cancel_clients(tasks)
            process.terminate()
            try:
                await asyncio.to_thread(process.wait, 5)
            except subprocess.TimeoutExpired:
                process.kill()
                await asyncio.to_thread(process.wait)
        (directory / f"{mode}-{target}.json").write_text(json.dumps(result, indent=2))
        return result


async def matrix(args, config):
    args.output.mkdir(parents=True, exist_ok=False)
    source_revision = subprocess.check_output(
        ["git", "rev-parse", "HEAD"], cwd=args.repo_root, text=True
    ).strip()
    source_status = subprocess.check_output(
        ["git", "status", "--porcelain"], cwd=args.repo_root, text=True
    )
    results = []
    for target in config["targets"]:
        for mode in config["modes"]:
            result = await cell(args, config, target, mode, args.output)
            results.append(result)
            print(
                json.dumps({k: v for k, v in result.items() if k not in {"samples", "final"}}),
                flush=True,
            )
            if result["result"] in {"RESOURCE_GUARD", "HARNESS_OR_PRODUCT_ERROR"}:
                break
        if results[-1]["result"] in {"RESOURCE_GUARD", "HARNESS_OR_PRODUCT_ERROR"}:
            break
    report = {
        "tested_revision": source_revision,
        "source_dirty": bool(source_status),
        "source_status": source_status,
        "validated_capacity": False,
        "config": config,
        "completed_cells": len(results),
        "planned_cells": len(config["targets"]) * len(config["modes"]),
        "cells": results,
    }
    (args.output / "matrix.json").write_text(json.dumps(report, indent=2))
    return (
        0
        if len(results) == report["planned_cells"]
        and all(r["result"] == "OBSERVED" for r in results)
        else 1
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo-root", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument(
        "--config",
        type=Path,
        default=Path(__file__).resolve().parent / "capacity/inline-single-process-matrix.json",
    )
    parser.add_argument("--output", type=Path, default=Path("/tmp/inline-sse-capacity"))
    parser.add_argument("--targets", help="Comma-separated smoke subset")
    parser.add_argument("--hold-seconds", type=float, help="Override short observation duration")
    parser.add_argument("--modes", help="Comma-separated mode subset")
    parser.add_argument(
        "--allow-load",
        action="store_true",
        help="Explicitly enable targets above25 after coordination",
    )
    parser.add_argument("--completion", choices=["synchronized", "paced"], default="synchronized")
    parser.add_argument("--serve", action="store_true")
    parser.add_argument("--port", type=int, default=0)
    parser.add_argument("--target", type=int, default=2)
    parser.add_argument("--mode", default="idle")
    args = parser.parse_args()
    args.repo_root, args.config = args.repo_root.resolve(), args.config.resolve()
    config = json.loads(args.config.read_text())
    if args.targets:
        config["targets"] = [int(value) for value in args.targets.split(",")]
    if args.modes:
        config["modes"] = args.modes.split(",")
    if args.hold_seconds is not None:
        config["hold_seconds"] = args.hold_seconds
    if not 0 < config["hold_seconds"] <= 60:
        parser.error("hold duration must be within0..60 seconds")
    if any(not 1 <= n <= 1000 for n in config["targets"]):
        parser.error("targets must be within1..1000")
    if any(mode not in {"idle", "heartbeat", "stream", "mixed"} for mode in config["modes"]):
        parser.error("unsupported mode")
    if not args.serve and max(config["targets"]) > 25 and not args.allow_load:
        parser.error("coordinate a quiet measurement window, then pass --allow-load")
    return serve(args, config) if args.serve else asyncio.run(matrix(args, config))


if __name__ == "__main__":
    raise SystemExit(main())
