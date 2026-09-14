#!/usr/bin/env python3
"""Real TCP no-read probe; synthetic provider, explicit memory or disposable PostgreSQL scope.

Run with a repository containing the process-owned InlineGenerationService:
  python scripts/probe_inline_tcp_backpressure.py --repo-root /path/to/repo --output /tmp/probe.json
The result is NOT_EXERCISED unless uvicorn actually pauses writes and a send waits.
"""

import argparse
import asyncio
import json
import os
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path


def serve(args):
    sys.path[:0] = [str(args.repo_root / "src"), str(args.repo_root)]
    from contextlib import asynccontextmanager

    import uvicorn
    from fastapi import FastAPI, Request
    from tests.test_split_run_repository_contract import _created
    from uvicorn.protocols.http.h11_impl import H11Protocol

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

    metrics = {
        "pause_writing": 0,
        "resume_writing": 0,
        "max_write_buffer": 0,
        "max_send_wait_seconds": 0.0,
        "cancelled_sends": 0,
        "provider_closed": {},
        "committed_at": {},
        "renewals": {},
        "sessions": {},
        "stream_transports": {},
    }

    protocols = set()

    class Protocol(H11Protocol):
        def connection_made(self, transport):
            super().connection_made(transport)
            protocols.add(self)
            transport.set_write_buffer_limits(high=16384, low=4096)
            sock = transport.get_extra_info("socket")
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 8192)

        def connection_lost(self, exc):
            path = getattr(self, "scope", {}).get("path", "")
            if path in {"/stream/slow", "/stream/normal"}:
                name = path.rsplit("/", 1)[-1]
                metrics["stream_transports"][name] = {
                    "is_closing": self.transport.is_closing(),
                    "connection_lost": True,
                    "lost_at": time.monotonic(),
                    "detached_before_close": bool(
                        metrics["sessions"].get(name)
                        and metrics["sessions"][name]._subscription.reason
                    ),
                }
            protocols.discard(self)
            super().connection_lost(exc)

        def pause_writing(self):
            metrics["pause_writing"] += 1
            metrics["max_write_buffer"] = max(
                metrics["max_write_buffer"], self.transport.get_write_buffer_size()
            )
            super().pause_writing()

        def resume_writing(self):
            metrics["resume_writing"] += 1
            super().resume_writing()

    from uuid import uuid4

    run_ids = {name: f"tcp-{uuid4().hex}-{name}" for name in ("slow", "normal")}
    names = {value: key for key, value in run_ids.items()}

    class RecordingRepository:
        def renew_generation_lease(self, job_id, **kwargs):
            result = super().renew_generation_lease(job_id, **kwargs)
            metrics["renewals"][names[result.run_id]] = (
                metrics["renewals"].get(names[result.run_id], 0) + 1
            )
            return result

        def commit_generation_text(self, job_id, **kwargs):
            result = super().commit_generation_text(job_id, **kwargs)
            metrics["committed_at"][names[result.job.run_id]] = time.monotonic()
            return result

    if args.database_url:
        import sqlalchemy as sa
        from tests.test_split_run_repository_contract import postgres_contract_repository

        from relationship_quest_chat.adapters.storage.postgres.repository import (
            PostgresChapterRunRepository,
        )

        class Repository(RecordingRepository, PostgresChapterRunRepository):
            pass

        engine = sa.create_engine(args.database_url)
        repo = postgres_contract_repository(engine)
        repo._inner = Repository(engine)
    else:

        class Repository(RecordingRepository, InMemoryChapterRunRepository):
            pass

        repo = Repository()
    for run in run_ids.values():
        _created(repo, run, user_id="probe-" + run)

    class Text:
        def stream(self, job):
            class Stream:
                def __init__(self):
                    self.index = 0
                    self.closed = False

                def __aiter__(self):
                    return self

                async def __anext__(self):
                    count = args.chunks if names[job.run_id] == "slow" else 2
                    if self.index < count:
                        self.index += 1
                        await asyncio.sleep(0.002 if names[job.run_id] == "slow" else 0.01)
                        return "x" * 7000 if names[job.run_id] == "slow" else "hello "
                    if self.index == count:
                        self.index += 1
                        persisted = repo.load_run(job.run_id)
                        text = "Synthetic provider completed successfully."
                        return GeneratedTurnText(
                            segments=character_text_segments(text),
                            dialogue=text,
                            snapshot=persisted.snapshot,
                            persist_before=persisted.snapshot,
                            state_version=persisted.state_version,
                        )
                    raise StopAsyncIteration

                async def aclose(self):
                    if not self.closed:
                        self.closed = True
                        metrics["provider_closed"][names[job.run_id]] = time.monotonic()

            return Stream()

    calls = BoundedCallRunner(4)
    capacity = InlineGenerationCapacity(max_in_flight=2, max_waiters=2, wait_timeout=0.2)
    service = InlineGenerationService(
        repo,
        text=Text(),
        calls=calls,
        capacity=capacity,
        lease_seconds=1.0,
        provider_timeout_seconds=30,
        heartbeat_seconds=0.05,
        process_owned=True,
        observer_write_timeout_seconds=0.3,
        execution_owner_max_executions=2,
    )

    @asynccontextmanager
    async def lifespan(app):
        yield
        await service.aclose()
        await calls.close()
        await capacity.close()

    app = FastAPI(lifespan=lifespan)

    @app.post("/stream/{run_id}")
    async def stream(run_id: str, request: Request):
        session = await service.open(run_ids[run_id], "message", "hello")
        metrics["sessions"][run_id] = session
        return InlineStreamingResponse(
            session,
            inline_generation_stream(request=request, session=session),
            media_type="text/event-stream",
        )

    @app.get("/metrics")
    async def status():
        for protocol in tuple(protocols):
            path = getattr(protocol, "scope", {}).get("path", "")
            if path in {"/stream/slow", "/stream/normal"}:
                name = path.rsplit("/", 1)[-1]
                metrics["stream_transports"][name] = {
                    "is_closing": protocol.transport.is_closing(),
                    "connection_lost": False,
                    "detached_before_close": bool(
                        metrics["sessions"].get(name)
                        and metrics["sessions"][name]._subscription.reason
                    ),
                }
        jobs = {}
        for run_id in ("slow", "normal"):
            job = repo.generation_job_for_message(run_ids[run_id], "message")
            if job is not None:
                events = repo.generation_events_after(run_ids[run_id], after_event_id=0)
                jobs[run_id] = {
                    "run_id": job.run_id,
                    "status": job.status.value,
                    "attempts": job.attempts,
                    "committed_turns": len(repo.load_run(run_ids[run_id]).snapshot.dialogue_turns),
                    "terminal_events": [
                        e.event_type for e in events if e.event_type in {"output_ready", "failed"}
                    ],
                }
        owner = service._execution_owner
        return {
            **{k: v for k, v in metrics.items() if k != "sessions"},
            "jobs": jobs,
            "capacity_active": capacity.active,
            "owner_active": owner.active_count,
            "owner_tasks": owner.retained_tasks,
            "queued_bytes": owner.queued_bytes,
            "detach_reasons": {
                run: session._subscription.reason for run, session in metrics["sessions"].items()
            },
        }

    async def measured(scope, receive, send):
        async def measured_send(message):
            started = time.monotonic()
            try:
                await send(message)
            except asyncio.CancelledError:
                metrics["cancelled_sends"] += 1
                raise
            finally:
                if scope.get("path") == "/stream/slow":
                    metrics["max_send_wait_seconds"] = max(
                        metrics["max_send_wait_seconds"], time.monotonic() - started
                    )

        await app(scope, receive, measured_send)

    uvicorn.run(
        measured,
        host="127.0.0.1",
        port=args.port,
        http=Protocol,
        loop="asyncio",
        log_level="warning",
        access_log=False,
    )


def request_json(base):
    with urllib.request.urlopen(base + "/metrics", timeout=2) as response:
        return json.load(response)


def probe(args):
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    args.output.parent.mkdir(parents=True, exist_ok=True)
    log_path = args.output.with_suffix(".server.log")
    command = [
        sys.executable,
        str(Path(__file__).resolve()),
        "--serve",
        "--port",
        str(port),
        "--repo-root",
        str(args.repo_root),
        "--chunks",
        str(args.chunks),
    ]
    if args.database_url:
        command.extend(["--database-url", args.database_url])
    tested_revision = subprocess.check_output(
        ["git", "rev-parse", "HEAD"], cwd=args.repo_root, text=True
    ).strip()
    with log_path.open("w") as log:
        child = subprocess.Popen(
            command, stdout=log, stderr=subprocess.STDOUT, cwd=args.repo_root, env=os.environ.copy()
        )
        slow = None
        try:
            base = f"http://127.0.0.1:{port}"
            deadline = time.monotonic() + 20
            while True:
                if child.poll() is not None:
                    raise RuntimeError(f"server exited; see {log_path}")
                try:
                    request_json(base)
                    break
                except OSError:
                    if time.monotonic() >= deadline:
                        raise
                    time.sleep(0.05)
            slow = socket.socket()
            slow.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4096)
            slow.connect(("127.0.0.1", port))
            slow.sendall(
                b"POST /stream/slow HTTP/1.1\r\nHost: localhost\r\nContent-Length: 0\r\n\r\n"
            )
            # Intentionally never recv() from this socket, including response headers.
            blocked = None
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                state = request_json(base)
                if state["pause_writing"] > 0:
                    blocked = state
                    break
                if state["jobs"].get("slow", {}).get("status") in {"READY", "FAILED"}:
                    break
                time.sleep(0.02)
            started = time.monotonic()
            request = urllib.request.Request(base + "/stream/normal", data=b"", method="POST")
            with urllib.request.urlopen(request, timeout=5) as response:
                normal_body = response.read().decode()
            normal_seconds = time.monotonic() - started
            after_normal = request_json(base)
            deadline = time.monotonic() + 30
            while time.monotonic() < deadline:
                state = request_json(base)
                if (
                    state["jobs"].get("slow", {}).get("status") in {"READY", "FAILED"}
                    and not state["owner_active"]
                ):
                    break
                time.sleep(0.05)
            exercised = bool(
                blocked
                and state["max_send_wait_seconds"] >= 0.005
                and state["max_write_buffer"] >= 16384
            )
            checks = {
                "tcp_backpressure_exercised": exercised,
                "slow_transport_close_requested_after_detach": bool(
                    state["stream_transports"].get("slow", {}).get("is_closing")
                    and state["stream_transports"]["slow"]["detached_before_close"]
                ),
                "slow_transport_connection_lost": bool(
                    state["stream_transports"].get("slow", {}).get("connection_lost")
                ),
                "normal_completed_while_slow_owned": bool(
                    blocked
                    and blocked["owner_active"] == 1
                    and normal_seconds < 2
                    and "event: output_ready" in normal_body
                    and after_normal["jobs"].get("slow", {}).get("status") == "GENERATING_TEXT"
                    and after_normal["owner_active"] >= 1
                ),
                "both_canonical_ready_once": all(
                    state["jobs"].get(run, {}).get("status") == "READY"
                    and state["jobs"][run]["committed_turns"] == 1
                    and state["jobs"][run]["terminal_events"] == ["output_ready"]
                    for run in ("slow", "normal")
                ),
                "sdk_close_before_commit": all(
                    state["provider_closed"].get(run, float("inf"))
                    <= state["committed_at"].get(run, 0)
                    for run in ("slow", "normal")
                ),
                "lease_renewed": state["renewals"].get("slow", 0) >= 2,
                "all_ownership_released": state["capacity_active"]
                == state["owner_active"]
                == state["owner_tasks"]
                == state["queued_bytes"]
                == 0,
            }
            database_rows = None
            if args.database_url:
                import sqlalchemy as sa

                engine = sa.create_engine(args.database_url)
                with engine.connect() as conn:
                    database_rows = []
                    for name in ("slow", "normal"):
                        run = state["jobs"][name]["run_id"]
                        row = (
                            conn.execute(
                                sa.text(
                                    "SELECT status,attempts,committed_turn_no, "
                                    "lease_expires_at IS NULL AS lease_released "
                                    "FROM runtime.generation_jobs "
                                    "WHERE run_id=:run AND client_message_id='message'"
                                ),
                                {"run": run},
                            )
                            .mappings()
                            .one()
                        )
                        dialogues = conn.scalar(
                            sa.text(
                                "SELECT count(*) FROM runtime.dialogue_turns "
                                "WHERE run_id=:run AND route='NORMAL'"
                            ),
                            {"run": run},
                        )
                        credit_state = conn.scalar(
                            sa.text(
                                "SELECT state FROM runtime.assessment_admission_credits "
                                "WHERE run_id=:run AND turn_no=1"
                            ),
                            {"run": run},
                        )
                        database_rows.append(
                            dict(
                                name=name,
                                **row,
                                canonical_dialogues=dialogues,
                                assessment_credit_state=credit_state,
                            )
                        )
                engine.dispose()
                checks["postgres_independent_canonical_read"] = all(
                    row["status"] == "READY"
                    and row["attempts"] == 1
                    and row["committed_turn_no"] == row["canonical_dialogues"] == 1
                    and row["lease_released"] is True
                    and row["assessment_credit_state"] == "ASSESSMENT"
                    for row in database_rows
                )
            result = {
                "result": "PASS"
                if all(checks.values())
                else ("NOT_EXERCISED" if not exercised else "FAIL"),
                "scope": (
                    "real loopback TCP + product inline service/response; "
                    + (
                        "PostgreSQL repository; synthetic provider"
                        if args.database_url
                        else "in-memory repository; synthetic provider"
                    )
                ),
                "postgres_independent_read": database_rows,
                "draft_bytes": args.chunks * 7000,
                "normal_seconds": normal_seconds,
                "socket_receive_buffer_requested": 4096,
                "server_send_buffer_requested": 8192,
                "transport_high_water": 16384,
                "checks": checks,
                "final": state,
                "at_first_pause": blocked,
                "after_normal": after_normal,
                "tested_revision": tested_revision,
                "server_log": str(log_path),
            }
            args.output.write_text(json.dumps(result, indent=2))
            print(json.dumps(result, indent=2))
            return 0 if result["result"] == "PASS" else 1
        finally:
            if slow is not None:
                slow.close()
            child.terminate()
            try:
                child.wait(timeout=5)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo-root", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--output", type=Path, default=Path("/tmp/inline-tcp-backpressure.json"))
    parser.add_argument("--chunks", type=int, default=2000)
    parser.add_argument(
        "--database-url", help="Optional migrated disposable loopback rqc_test_* DB"
    )
    parser.add_argument("--serve", action="store_true")
    parser.add_argument("--port", type=int, default=0)
    args = parser.parse_args()
    args.repo_root = args.repo_root.resolve()
    if args.database_url:
        from sqlalchemy.engine import make_url

        database = make_url(args.database_url)
        if database.host not in {"127.0.0.1", "localhost"} or not (
            database.database or ""
        ).startswith("rqc_test_"):
            parser.error("database must be a disposable loopback rqc_test_* database")
    return serve(args) if args.serve else probe(args)


if __name__ == "__main__":
    raise SystemExit(main())
