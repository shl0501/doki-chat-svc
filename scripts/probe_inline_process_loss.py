#!/usr/bin/env python3
"""SIGKILL an owned Chat process after accepted; recover/retry against disposable PG.

Use RQC_PROCESS_LOSS_DATABASE_URL pointing to an already migrated local disposable
rqc_test_process_loss database. No API receipt/end or vendor behavior is claimed.
"""

import argparse
import asyncio
import json
import os
import socket
import subprocess
import sys
from pathlib import Path
from uuid import uuid4


def evaluate(e):
    failed, final = e["failed"], e["final"]
    return {
        "actual_sigkill": e["killed_returncode"] == -9,
        "accepted_reserved_attempt_one": e["accepted_database"]["status"] == "GENERATING_TEXT"
        and e["accepted_database"]["attempts"] == 1
        and e["accepted_database"]["credit"] == "RESERVED"
        and e["accepted_database"]["dialogues"] == 0
        and not e["accepted_database"]["lease_released"],
        "wire_failure_observed": bool(e["wire_failure"]),
        "sweep_exactly_once": e["recovered"] == 1 and e["recovered_again"] == 0,
        "failed_attempt_released": failed["status"] == "FAILED"
        and failed["attempts"] == 1
        and failed["last_error_code"] == "INLINE_LEASE_EXPIRED"
        and failed["credit"] == "RELEASED"
        and failed["lease_released"],
        "exact_terminal_attempts": [tuple(v) for v in failed["terminals"]] == [("failed", 1)]
        and [tuple(v) for v in final["terminals"]] == [("failed", 1), ("output_ready", 2)],
        "retry_same_job_attempt_two": e["same_job"]
        and e["retry_ready"]
        and final["status"] == "READY"
        and final["attempts"] == 2,
        "one_canonical_dialogue": final["dialogues"] == 1
        and final["dialogue_rows"]
        == [{"turn_no": 1, "user_message": "hello", "character_dialogue": "Recovered response."}],
        "assessment_credit_owned": final["credit"] == "ASSESSMENT"
        and final["credit_attempt"] == 2
        and failed["credit_attempt"] == 1,
        "stale_attempt_fenced": e["stale_commit_rejected"]
        and e["active_before_stale"] == e["active_after_stale"]
        and e["active_before_stale"]["status"] == "GENERATING_TEXT"
        and e["active_before_stale"]["attempts"] == 2
        and e["active_before_stale"]["credit"] == "RESERVED"
        and e["active_before_stale"]["credit_attempt"] == 2,
        "wire_terminal_matches_database": e["wire_terminal_matches_database"],
        "lease_and_process_ownership_released": final["lease_released"] and e["released"],
    }


def repository():
    import sqlalchemy as sa

    from relationship_quest_chat.adapters.storage.postgres.repository import (
        PostgresChapterRunRepository,
    )

    url = os.environ["RQC_PROCESS_LOSS_DATABASE_URL"]
    parsed = sa.engine.make_url(url)
    if parsed.host not in {"localhost", "127.0.0.1"} or parsed.database != "rqc_test_process_loss":
        raise ValueError("probe requires local dedicated rqc_test_process_loss database")
    engine = sa.create_engine(
        url, connect_args={"options": "-c statement_timeout=5000 -c lock_timeout=500"}
    )
    return engine, PostgresChapterRunRepository(engine)


def database_action(args):
    import sqlalchemy as sa

    engine, repo = repository()
    try:
        if args.action == "setup":
            from tests.test_split_run_repository_contract import (
                _created,
                postgres_contract_repository,
            )

            _created(postgres_contract_repository(engine), args.run_id, user_id=args.run_id)
            return {"created": args.run_id}
        if args.action == "sweep":
            return {
                "recovered": repo.recover_expired_inline_generation_leases(args.run_id, batch=1)
            }
        if args.action == "stale":
            from relationship_quest_chat.application.chapter_runtime import ChapterRuntime
            from relationship_quest_chat.domain.turn_output import character_text_segments
            from relationship_quest_chat.ports.chapter_run_repository import StaleGenerationClaim

            job = repo.generation_job_for_message(args.run_id, "immutable-message")
            before = repo.load_run(args.run_id)
            after = ChapterRuntime().commit_dialogue(
                before.snapshot, user_message="hello", character_dialogue="stale"
            )
            try:
                repo.commit_generation_text(
                    job.job_id,
                    before=before.snapshot,
                    after=after,
                    expected_state_version=before.state_version,
                    claim_attempt=1,
                    segments=character_text_segments("stale"),
                )
            except StaleGenerationClaim:
                return {"stale_commit_rejected": True}
            return {"stale_commit_rejected": False}
        with engine.connect() as conn:
            row = dict(
                conn.execute(
                    sa.text(
                        "SELECT job_id,status,attempts,last_error_code, "
                        "lease_expires_at IS NULL AS lease_released FROM runtime.generation_jobs "
                        "WHERE run_id=:run AND client_message_id='immutable-message'"
                    ),
                    {"run": args.run_id},
                )
                .mappings()
                .one()
            )
            row["credit"] = conn.scalar(
                sa.text(
                    "SELECT state FROM runtime.assessment_admission_credits "
                    "WHERE run_id=:run AND turn_no=1"
                ),
                {"run": args.run_id},
            )
            row["credit_attempt"] = conn.scalar(
                sa.text(
                    "SELECT generation_attempt FROM runtime.assessment_admission_credits "
                    "WHERE run_id=:run AND turn_no=1"
                ),
                {"run": args.run_id},
            )
            row["dialogues"] = conn.scalar(
                sa.text(
                    "SELECT count(*) FROM runtime.dialogue_turns "
                    "WHERE run_id=:run AND route='NORMAL'"
                ),
                {"run": args.run_id},
            )
            row["dialogue_rows"] = [
                dict(value)
                for value in conn.execute(
                    sa.text(
                        "SELECT turn_no,user_message,character_dialogue "
                        "FROM runtime.dialogue_turns "
                        "WHERE run_id=:run AND route='NORMAL' ORDER BY turn_no"
                    ),
                    {"run": args.run_id},
                ).mappings()
            ]
        # The public replay query filters obsolete attempts. This audit must read
        # the immutable ledger directly to retain the recovered failed attempt.
        with engine.connect() as conn:
            terminals = (
                conn.execute(
                    sa.text(
                        "SELECT event_id,event_type,(payload->>'attempt')::int AS attempt "
                        "FROM runtime.generation_events WHERE job_id=:job "
                        "AND event_type IN ('failed','output_ready') ORDER BY event_id"
                    ),
                    {"job": row["job_id"]},
                )
                .mappings()
                .all()
            )
        row["terminal_ids"] = [event["event_id"] for event in terminals]
        row["terminals"] = [(event["event_type"], event["attempt"]) for event in terminals]
        return row
    finally:
        engine.dispose()


def serve(args):
    from contextlib import asynccontextmanager

    import uvicorn
    from fastapi import FastAPI, Request

    from relationship_quest_chat.adapters.http.bounded_calls import BoundedCallRunner
    from relationship_quest_chat.adapters.http.generation_sse import (
        InlineStreamingResponse,
        inline_generation_stream,
    )
    from relationship_quest_chat.adapters.http.inline_capacity import InlineGenerationCapacity
    from relationship_quest_chat.application.inline_generation import InlineGenerationService
    from relationship_quest_chat.chat_generation_worker.dialogue import GeneratedTurnText
    from relationship_quest_chat.domain.turn_output import character_text_segments

    engine, repo = repository()
    closed = []
    provider_release = asyncio.Event()

    class Text:
        def stream(self, job):
            async def generate():
                try:
                    if args.held:
                        await provider_release.wait()
                    persisted = repo.load_run(job.run_id)
                    yield GeneratedTurnText(
                        segments=character_text_segments("Recovered response."),
                        dialogue="Recovered response.",
                        snapshot=persisted.snapshot,
                        persist_before=persisted.snapshot,
                        state_version=persisted.state_version,
                    )
                finally:
                    closed.append(job.attempts)

            return generate()

    calls = BoundedCallRunner(2, max_waiters=2, wait_timeout=0.25)
    capacity = InlineGenerationCapacity(max_in_flight=1, max_waiters=1, wait_timeout=0.25)
    service = InlineGenerationService(
        repo,
        text=Text(),
        calls=calls,
        capacity=capacity,
        lease_seconds=2,
        provider_timeout_seconds=20,
        heartbeat_seconds=0.25,
        process_owned=True,
        execution_owner_max_executions=1,
    )

    @asynccontextmanager
    async def lifespan(app):
        yield
        await service.aclose()
        await calls.close()
        await capacity.close()
        engine.dispose()

    app = FastAPI(lifespan=lifespan)

    @app.get("/metrics")
    async def metrics():
        owner = service._execution_owner
        return dict(
            owners=owner.active_count,
            tasks=owner.retained_tasks,
            capacity=capacity.active,
            queued=owner.queued_bytes,
            provider_closed=closed,
        )

    @app.post("/release")
    async def release():
        provider_release.set()
        return {"released": True}

    @app.post("/stream")
    async def stream(request: Request):
        session = await service.open(args.run_id, "immutable-message", "hello")
        return InlineStreamingResponse(
            session,
            inline_generation_stream(request=request, session=session),
            media_type="text/event-stream",
        )

    uvicorn.run(app, host="127.0.0.1", port=args.port, log_level="warning", access_log=False)


async def wire(port, accepted, state):
    import httpx

    try:
        async with httpx.AsyncClient(timeout=15, trust_env=False) as http:
            async with http.stream("POST", f"http://127.0.0.1:{port}/stream") as response:
                response.raise_for_status()
                event, data, event_id = "", [], None
                async for line in response.aiter_lines():
                    if not line:
                        if data:
                            payload = json.loads("\n".join(data))
                            state["events"].append(dict(event=event, id=event_id, payload=payload))
                            if event == "accepted":
                                accepted.set()
                        event, data, event_id = "", [], None
                    elif line.startswith("event:"):
                        event = line[6:].strip()
                    elif line.startswith("data:"):
                        data.append(line[5:].lstrip())
                    elif line.startswith("id:"):
                        event_id = line[3:].strip()
    except Exception as exc:
        state["error"] = f"{type(exc).__name__}: {exc}"


async def probe(args):
    import httpx

    args.output.mkdir(parents=True, exist_ok=False)
    base = [
        sys.executable,
        str(Path(__file__).resolve()),
        "--repo-root",
        str(args.repo_root),
        "--run-id",
        args.run_id,
    ]

    def action(name):
        completed = subprocess.run(
            base + ["--action", name], capture_output=True, text=True, timeout=10
        )
        if completed.returncode:
            raise RuntimeError(f"{name}: {completed.stderr}")
        return json.loads(completed.stdout)

    processes, logs, tasks = [], [], []
    result = dict(
        scope=(
            "actual SIGKILL + local PostgreSQL + product inline HTTP; "
            "synthetic provider; no API scope"
        ),
        deadlines=dict(lease_seconds=2, sweep_seconds=5, cleanup_seconds=10),
        revision=subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=args.repo_root, text=True
        ).strip(),
        source_dirty=bool(
            subprocess.check_output(["git", "status", "--porcelain"], cwd=args.repo_root, text=True)
        ),
        run_id=args.run_id,
    )

    async def launch(held):
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        log = (args.output / f"server-{len(processes)}.log").open("x")
        logs.append(log)
        process = subprocess.Popen(
            base + ["--action", "serve", "--port", str(port)] + (["--held"] if held else []),
            stdout=log,
            stderr=subprocess.STDOUT,
            cwd=args.repo_root,
        )
        processes.append(process)
        result.setdefault("child_pids", []).append(process.pid)
        async with asyncio.timeout(10):
            async with httpx.AsyncClient(trust_env=False) as http:
                while True:
                    if process.poll() is not None:
                        raise RuntimeError("server exited before readiness")
                    try:
                        (await http.get(f"http://127.0.0.1:{port}/metrics")).raise_for_status()
                        break
                    except httpx.ConnectError:
                        await asyncio.sleep(0.05)
        return process, port

    try:
        await asyncio.to_thread(action, "setup")
        process, port = await launch(True)
        first, signal = {"events": []}, asyncio.Event()
        reader = asyncio.create_task(wire(port, signal, first))
        tasks.append(reader)
        await asyncio.wait_for(signal.wait(), 5)
        result["accepted_database"] = await asyncio.to_thread(action, "inspect")
        accepted_payload = first["events"][0]["payload"]
        if (
            first["events"][0]["event"] != "accepted"
            or accepted_payload.get("generationJobId") != result["accepted_database"]["job_id"]
            or accepted_payload.get("attempt") != 1
            or accepted_payload.get("runId") != args.run_id
        ):
            raise ValueError("accepted identity does not match durable attempt")
        process.kill()
        result["killed_returncode"] = await asyncio.to_thread(process.wait, 5)
        await asyncio.wait_for(reader, 5)
        result["first_wire"] = first
        result["wire_failure"] = first.get("error")
        recovered = 0
        async with asyncio.timeout(5):
            while not recovered:
                recovered = (await asyncio.to_thread(action, "sweep"))["recovered"]
                if not recovered:
                    await asyncio.sleep(0.2)
        result["recovered"] = recovered
        result["recovered_again"] = (await asyncio.to_thread(action, "sweep"))["recovered"]
        result["failed"] = await asyncio.to_thread(action, "inspect")
        _, port = await launch(True)
        second, signal = {"events": []}, asyncio.Event()
        reader = asyncio.create_task(wire(port, signal, second))
        tasks.append(reader)
        await asyncio.wait_for(signal.wait(), 5)
        result["active_before_stale"] = await asyncio.to_thread(action, "inspect")
        result.update(await asyncio.to_thread(action, "stale"))
        result["active_after_stale"] = await asyncio.to_thread(action, "inspect")
        async with httpx.AsyncClient(trust_env=False) as http:
            (await http.post(f"http://127.0.0.1:{port}/release")).raise_for_status()
        await asyncio.wait_for(reader, 10)
        result["retry_wire"] = second
        ready = [e for e in second["events"] if e["event"] == "output_ready"]
        result["final"] = await asyncio.to_thread(action, "inspect")
        result["same_job"] = result["failed"]["job_id"] == result["final"]["job_id"]
        result["retry_ready"] = (
            len(ready) == 1
            and ready[0]["payload"].get("attempt") == 2
            and ready[0]["payload"].get("generationJobId") == result["final"]["job_id"]
        )
        result["wire_terminal_matches_database"] = bool(ready) and (
            int(ready[0]["id"]) == result["final"]["terminal_ids"][-1]
            and ready[0]["payload"].get("runId") == args.run_id
            and ready[0]["payload"].get("turnNo") == 1
        )
        async with httpx.AsyncClient(trust_env=False) as http:
            async with asyncio.timeout(5):
                while True:
                    state = (await http.get(f"http://127.0.0.1:{port}/metrics")).json()
                    if all(state[k] == 0 for k in ("owners", "tasks", "capacity", "queued")):
                        break
                    await asyncio.sleep(0.05)
        result["ownership"] = state
        result["released"] = state["provider_closed"] == [2]
        result["checks"] = evaluate(result)
        result["result"] = "PASS" if all(result["checks"].values()) else "FAIL"
    except Exception as exc:
        result.update(result="FAIL", error=f"{type(exc).__name__}: {exc}")
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        for process in processes:
            if process.poll() is None:
                process.terminate()
                try:
                    await asyncio.to_thread(process.wait, 5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    await asyncio.to_thread(process.wait, 5)
        for log in logs:
            log.close()
        result["child_returncodes"] = [p.returncode for p in processes]
        (args.output / "report.json").write_text(json.dumps(result, indent=2))
    print(json.dumps(result))
    return 0 if result["result"] == "PASS" else 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo-root", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--output", type=Path, default=Path("/private/tmp/rqc-process-loss"))
    parser.add_argument("--run-id", default="process-loss-" + uuid4().hex)
    parser.add_argument("--action", choices=["setup", "sweep", "inspect", "stale", "serve"])
    parser.add_argument("--held", action="store_true")
    parser.add_argument("--port", type=int, default=0)
    args = parser.parse_args()
    sys.path[:0] = [str(args.repo_root / "src"), str(args.repo_root)]
    if args.action == "serve":
        serve(args)
        return 0
    if args.action:
        print(json.dumps(database_action(args)))
        return 0
    return asyncio.run(probe(args))


if __name__ == "__main__":
    raise SystemExit(main())
