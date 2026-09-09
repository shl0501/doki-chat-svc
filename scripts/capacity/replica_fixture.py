"""Owned real API process topologies with fixed resource allocation."""

from __future__ import annotations

import json


def api_allocations(replicas):
    if type(replicas) is not int or replicas not in (1, 2, 4):
        raise ValueError("http replicas must be 1, 2 or 4")
    http = dict(
        name="http",
        role="http",
        replicas=replicas,
        workers=1,
        surge=replicas,
        draining=0,
        request_slots=100 // replicas,
        preparing_slots=100 // replicas,
        binding_slots=32 // replicas,
        active_stream_slots=100 // replicas,
        end_observers=128 // replicas,
        stream_http_connections=100 // replicas,
        rest_http_connections=16 // replicas,
        rest_short_slots=4 // replicas,
        history_slots=4 // replicas,
        control_http_slots=8 // replicas,
        control_execution_slots=0,
        db_pool=8 // replicas,
        db_overflow=0,
        relay_bytes=8 * 1024**2 // replicas,
        frame_bytes=262144,
        provider_slots=4 // replicas,
        fd_baseline=64,
        fd_limit=1024,
    )
    control = dict(
        http,
        name="control",
        role="control",
        replicas=1,
        surge=0,
        request_slots=0,
        preparing_slots=0,
        binding_slots=0,
        active_stream_slots=0,
        end_observers=0,
        stream_http_connections=0,
        rest_http_connections=8,
        rest_short_slots=2,
        history_slots=2,
        control_http_slots=4,
        control_execution_slots=4,
        db_pool=6,
        relay_bytes=0,
        frame_bytes=0,
        provider_slots=0,
    )
    manifest = dict(
        version=1,
        groups=[http, control],
        limits=dict(
            db_connections=80,
            provider_slots=64,
            queue_bytes=128 * 1024**2,
            control_execution_slots=4,
            reserved_db_connections=58,
            reserved_provider_slots=44,
        ),
    )
    configs = []
    for group in [http] * replicas + [control]:
        config = dict(
            API_PROCESS_ROLE=group["role"],
            API_FLEET_PROCESS_GROUP=group["name"],
            API_FLEET_BUDGET_MANIFEST=json.dumps(manifest, separators=(",", ":")),
            DB_POOL_SIZE=group["db_pool"],
            DB_MAX_OVERFLOW=0,
            CHAT_REST_HTTP_MAX_CONNECTIONS=group["rest_http_connections"],
            CHAT_REST_SHORT_CONCURRENCY=group["rest_short_slots"],
            CHAT_HISTORY_LOOKUP_CONCURRENCY=group["history_slots"],
            CHAT_FINALIZATION_HTTP_CONCURRENCY=group["control_http_slots"],
            CALL_FINALIZATION_CONCURRENCY=min(4, group["control_http_slots"]),
            API_PROVIDER_MAX_CONCURRENT=max(1, group["provider_slots"]),
        )
        if group["role"] == "http":
            config.update(
                CHAT_STREAM_MAX_CONCURRENT_STREAMS=group["request_slots"],
                CHAT_STREAM_MAX_PREPARING_REQUESTS=group["preparing_slots"],
                CHAT_STREAM_MAX_BINDING_WAITERS=group["binding_slots"],
                CHAT_STREAM_MAX_ACTIVE_STREAMS=group["active_stream_slots"],
                CALL_FINALIZATION_MAX_OBSERVERS=group["end_observers"],
                CHAT_STREAM_HTTP_MAX_CONNECTIONS=group["stream_http_connections"],
                CHAT_STREAM_HTTP_MAX_KEEPALIVE_CONNECTIONS=min(
                    20, group["stream_http_connections"]
                ),
                CHAT_STREAM_RELAY_PROCESS_MAX_BYTES=group["relay_bytes"],
            )
        configs.append(config)
    return configs, manifest


def assert_replay_identity(original, current, terminal, api_turn_id):
    fields = ("api_turn_id", "run_id", "job_id", "attempt", "turn_no", "client_message_id")
    if (
        any(current.get(key) != original.get(key) for key in fields)
        or not api_turn_id
        or api_turn_id != original["api_turn_id"]
    ):
        raise ValueError("immutable replay binding changed")
    if (terminal.get("generationJobId"), terminal.get("attempt"), terminal.get("turnNo")) != (
        original["job_id"],
        original["attempt"],
        original["turn_no"],
    ):
        raise ValueError("immutable public replay identity changed")


def durable_identity(runtime_path, api_turn_id, user, client_message_id):
    from scripts.capacity.audit import _connection, _rows

    if not api_turn_id:
        raise ValueError("original API turn identity required; POST fallback forbidden")
    with _connection(runtime_path, "api") as conn:
        rows = _rows(
            conn,
            "SELECT "
            "id,member_id,character_id,chat_svc_run_id,generation_job_id,"
            "generation_attempt,client_message_id,status,committed_turn_no,terminal_event_id "
            "FROM chat_stream_turn WHERE id=%s",
            (api_turn_id,),
        )
    if (
        len(rows) != 1
        or rows[0]["member_id"] != user.member_id
        or rows[0]["character_id"] != user.character_id
        or rows[0]["client_message_id"] != client_message_id
    ):
        raise ValueError("original API owner/operation binding missing")
    row = rows[0]
    with _connection(runtime_path, "chat") as conn:
        jobs = _rows(
            conn,
            "SELECT job_id,run_id,client_message_id,attempts,turn_no FROM "
            "runtime.generation_jobs WHERE run_id=%s AND client_message_id=%s",
            (row["chat_svc_run_id"], client_message_id),
        )
    if len(jobs) != 1 or (jobs[0]["job_id"], jobs[0]["attempts"]) != (
        row["generation_job_id"],
        row["generation_attempt"],
    ):
        raise ValueError("one exact canonical job/attempt required")
    return dict(
        api_turn_id=str(row["id"]),
        run_id=row["chat_svc_run_id"],
        job_id=row["generation_job_id"],
        attempt=row["generation_attempt"],
        turn_no=jobs[0]["turn_no"],
        client_message_id=client_message_id,
    )


def assert_terminal_source(runtime_path, original, terminal):
    from scripts.capacity.audit import _connection, _rows

    with _connection(runtime_path, "api") as conn:
        local = _rows(
            conn,
            "SELECT terminal_event_id,committed_turn_no FROM chat_stream_turn WHERE id=%s",
            (original["api_turn_id"],),
        )
    with _connection(runtime_path, "chat") as conn:
        ready = _rows(
            conn,
            "SELECT event_id,run_id,payload->>'attempt' AS attempt FROM "
            "runtime.generation_events WHERE job_id=%s AND event_type='output_ready' AND "
            "(payload->>'attempt')::bigint=%s",
            (original["job_id"], original["attempt"]),
        )
        accepted = _rows(
            conn,
            "SELECT event_id FROM runtime.generation_events WHERE job_id=%s AND "
            "event_type='accepted' AND (payload->>'attempt')::bigint=%s",
            (original["job_id"], original["attempt"]),
        )
    if (
        len(local) != 1
        or len(ready) != 1
        or len(accepted) != 1
        or str(accepted[0]["event_id"]) != original["accepted_event_id"]
    ):
        raise ValueError("exactly one original acceptance and terminal required")
    if (
        str(ready[0]["event_id"]),
        ready[0]["run_id"],
        local[0]["terminal_event_id"],
        local[0]["committed_turn_no"],
    ) != (terminal.get("id"), original["run_id"], ready[0]["event_id"], original["turn_no"]):
        raise ValueError("canonical terminal/API marker mismatch")


class OwnedFleet:
    """Only signal Popen objects retained by this run, with generation fencing."""

    def __init__(self, processes, descriptors, launch):
        self.processes, self.descriptors, self.launch = processes, descriptors, launch
        self.events = []
        self.deadline = None
        self.resource_pids = {label: process.pid for label, process in processes.items()}

    def _owned(self, label, generation):
        descriptor = self.descriptors.get(label)
        process = self.processes.get(label)
        if descriptor is None or process is None or descriptor.generation != generation:
            raise ValueError("owned process generation mismatch")
        return descriptor, process

    def stop(self, label, generation, *, kill):
        import signal
        import subprocess
        import time

        from scripts.capacity.runtime import remaining_seconds

        descriptor, process = self._owned(label, generation)
        if process.poll() is not None:
            raise ValueError("owned target already exited")
        event = dict(
            label=label,
            generation=generation,
            pid=process.pid,
            signal="SIGKILL" if kill else "SIGTERM",
            signalled_at=time.time(),
        )
        process.send_signal(signal.SIGKILL if kill else signal.SIGTERM)
        try:
            process.wait(timeout=remaining_seconds(self.deadline, 10))
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)
            event["forced_kill"] = True
        event["exited_at"] = time.time()
        event["exit_code"] = process.poll()
        self.events.append(event)
        if not kill:
            marker = descriptor.runtime_path.parent / f"{label}-{generation}-shutdown.json"
            shutdown = json.loads(marker.read_text()) if marker.exists() else {}
            event["application_shutdown_complete"] = (
                shutdown.get("application_shutdown_complete") is True
                and (shutdown.get("pid"), shutdown.get("label"), shutdown.get("generation"))
                == (process.pid, label, generation)
                and event["signalled_at"] <= shutdown.get("at", 0) <= event["exited_at"]
            )
        self.assert_signal_outcomes()

    def signal_outcomes_valid(self):
        signals = [event for event in self.events if "signal" in event]
        return bool(signals) and all(
            event["exit_code"] == -9
            if event["signal"] == "SIGKILL"
            else event["exit_code"] in (0, -15)
            and not event.get("forced_kill")
            and event.get("application_shutdown_complete") is True
            for event in signals
        )

    def assert_signal_outcomes(self):
        if not self.signal_outcomes_valid():
            raise RuntimeError("owned signal outcome mismatch")

    def replace(self, label, generation):
        import time
        from dataclasses import replace

        descriptor, process = self._owned(label, generation)
        if process.poll() is None:
            raise ValueError("replacement cannot overlap a live owned process")
        descriptor = replace(descriptor, generation=generation + 1)
        self.descriptors[label] = descriptor
        replacement = self.launch(descriptor, deadline=self.deadline)
        self.resource_pids[label] = replacement.pid
        self.events.append(
            dict(
                label=label,
                generation=descriptor.generation,
                pid=replacement.pid,
                ready_at=time.time(),
                action="replacement",
            )
        )
        return replacement


class FrameObservedClient:
    def __init__(self, client, event_name, hook):
        self.client, self.event_name, self.hook = client, event_name, hook

    def __getattr__(self, name):
        return getattr(self.client, name)

    def stream(self, *args, **kwargs):
        from contextlib import asynccontextmanager

        from scripts.capacity.driver import decode_frame

        owner = self

        @asynccontextmanager
        async def stream():
            async with owner.client.stream(*args, **kwargs) as response:

                class Response:
                    def __getattr__(self, name):
                        return getattr(response, name)

                    async def aiter_lines(self):
                        pending, fired, accepted = [], False, None
                        async for line in response.aiter_lines():
                            if line:
                                pending.append(line)
                            else:
                                frame = decode_frame(pending)
                                pending = []
                                if frame and frame["event"] == "accepted":
                                    accepted = frame
                                if frame and frame["event"] == owner.event_name and not fired:
                                    fired = True
                                    await owner.hook(
                                        frame, response.headers.get("X-Chat-Turn-Id"), accepted
                                    )
                            yield line

                yield Response()

        return stream()


class ReplayClient:
    def __init__(self, client, user, turn_id, cursor):
        self.client, self.user, self.turn_id, self.cursor = client, user, turn_id, cursor

    def stream(self, method, path, **kwargs):
        if self.turn_id is None:
            raise ValueError("original API turn required; POST fallback forbidden")
        headers = dict(kwargs["headers"])
        if self.cursor is not None:
            headers["Last-Event-ID"] = self.cursor
        return self.client.stream(
            "GET",
            f"/api/v1/conversations/{self.user.character_id}/turns/{self.turn_id}/events",
            headers=headers,
        )


async def control_crash(owner, output, original, driver, user):
    import asyncio
    import time

    from scripts.capacity.audit import _connection, _rows

    target = original["job_id"]
    barrier = output / "control-barrier.reached.json"
    deadline = time.monotonic() + 20
    while not barrier.exists():
        if time.monotonic() >= deadline:
            raise RuntimeError("NOT_EXERCISED")
        await asyncio.sleep(0.05)
    evidence = json.loads(barrier.read_text())
    claims = [claim for claim in evidence["claims"] if claim.get("jobId") == target]
    if len(claims) != 1 or evidence["pid"] != owner.processes["api-control"].pid:
        raise RuntimeError("NOT_EXERCISED")
    claim = claims[0]

    def local_receipt():
        with _connection(output / "runtime.json", "api") as conn:
            return _rows(
                conn,
                "SELECT state,digest,ack_pending FROM chat_run_event_receipt WHERE event_id=%s",
                (claim["eventId"],),
            )

    def before_apply_proof():
        import hashlib
        from datetime import datetime

        with _connection(output / "runtime.json", "api") as conn:
            rows = _rows(
                conn,
                "SELECT status,committed_turn_no,terminal_event_id,(SELECT count(*) FROM "
                "chatting_history WHERE chat_stream_turn_id=t.id) AS history_count FROM "
                "chat_stream_turn t WHERE id=%s",
                (original["api_turn_id"],),
            )
        if (
            len(rows) != 1
            or rows[0]["status"] not in ("pending", "streaming")
            or rows[0]["committed_turn_no"] is not None
            or rows[0]["terminal_event_id"] is not None
            or rows[0]["history_count"] != 0
        ):
            raise RuntimeError("NOT_EXERCISED")
        with _connection(output / "runtime.json", "chat") as conn:
            source = _rows(
                conn,
                "SELECT run_id,payload,digest,claim_token,claim_until FROM "
                "runtime.run_events WHERE event_id=%s",
                (claim["eventId"],),
            )
            accepted = _rows(
                conn,
                "SELECT job_id,run_id,event_type,payload FROM runtime.generation_events "
                "WHERE event_id=%s",
                (int(original["accepted_event_id"]),),
            )
        if len(source) != 1 or len(accepted) != 1:
            raise RuntimeError("NOT_EXERCISED")
        row = source[0]
        event = row["payload"]
        admission = accepted[0]
        if (
            row["run_id"],
            row["digest"],
            hashlib.sha256((row["claim_token"] or "").encode()).hexdigest(),
            row["claim_until"],
        ) != (
            original["run_id"],
            claim["digest"],
            claim["claimTokenHash"],
            datetime.fromisoformat(claim["claimDeadline"]),
        ):
            raise RuntimeError("NOT_EXERCISED")
        if (
            event.get("jobId"),
            event.get("attempt"),
            event.get("turnNo"),
            event.get("ownerId"),
        ) != (original["job_id"], original["attempt"], original["turn_no"], str(user.member_id)):
            raise RuntimeError("NOT_EXERCISED")
        if (
            admission["job_id"],
            admission["run_id"],
            admission["event_type"],
            admission["payload"].get("attempt"),
        ) != (original["job_id"], original["run_id"], "accepted", original["attempt"]):
            raise RuntimeError("NOT_EXERCISED")
        return {
            "api_turn_pending": True,
            "api_history_count": 0,
            "source_claim_exact": True,
            "source_accepted_exact": True,
        }

    proof = await asyncio.to_thread(before_apply_proof)
    before = await asyncio.to_thread(local_receipt)
    if any(row["state"] == "applied" for row in before):
        raise RuntimeError("NOT_EXERCISED")
    await asyncio.to_thread(owner.stop, "api-control", 1, kill=True)
    # Exercise the documented finite pending response while the only control process is down.
    if await driver.end(user):
        raise RuntimeError("end completed before claimed content apply")
    pending = driver.m.requests[-1]
    if pending["status"] != 503 or pending["code"] != "CHAT_SETTLEMENT_UNAVAILABLE":
        raise RuntimeError("unexpected control-down end response")
    await asyncio.to_thread(owner.replace, "api-control", 1)
    deadline = time.monotonic() + 150
    while True:
        rows = await asyncio.to_thread(local_receipt)
        if (
            len(rows) == 1
            and rows[0]["state"] == "applied"
            and not rows[0]["ack_pending"]
            and rows[0]["digest"] == claim["digest"]
        ):
            break
        if time.monotonic() >= deadline:
            raise RuntimeError("claimed receipt did not redeliver and ACK")
        await asyncio.sleep(0.2)
    (output / "control-redelivery.json").write_text(
        json.dumps(
            {
                **proof,
                "before_api_apply": True,
                "source_claim_deadline": claim["claimDeadline"],
                "digest": claim["digest"],
                "reapplied_and_acked": True,
                "recovered_at": time.time(),
            }
        )
    )


async def smoke_case(*, config, output, processes, inventory, descriptors, launch):
    import asyncio
    import time
    from types import SimpleNamespace

    import httpx

    from scripts.capacity.audit import audit_expected, audit_history_responses, audit_run_inventory
    from scripts.capacity.driver import Driver, User, capture_audit, persist_observations
    from scripts.capacity.final_history import wait_for_final_history_boundary
    from scripts.capacity.measure import Measurements, sample_resources

    seed = json.loads((output / "seed.json").read_text())
    users = [
        User(
            int(row.get("member_id", row.get("id"))),
            row.get("token", row.get("access_token")),
            int(seed["character_id"]),
        )
        for row in seed["members"][:8]
    ]
    if len(users) != 8 or len({user.member_id for user in users}) != 8:
        raise ValueError("exactly eight distinct seeded members required")
    measurements = Measurements(output / "wire")
    clients = [
        httpx.AsyncClient(base_url=url, timeout=50, trust_env=False) for url in config["API_URLS"]
    ]
    drivers = [
        Driver(clients[index % len(clients)], measurements, SimpleNamespace(stream_deadline=30))
        for index in range(8)
    ]
    observations, errors = [], []
    fault = config["PROFILE"].get("replica_fault")
    owner = OwnedFleet(processes, descriptors, launch)
    fault_reached = False
    database_fault_verified = False
    eventual_recovery = None
    final_flow_completed = False
    observe_eventual = config["PROFILE"].get("observe_eventual_recovery", False)
    from scripts.capacity.eventual_outage_recovery import validate_option

    validate_option(observe_eventual, fault)
    case_deadline = (
        240
        if fault in ("control-claim-kill", "control-after-apply-kill", "control-ack-db-outage")
        else 90
    )
    owner.deadline = time.monotonic() + case_deadline
    stop = asyncio.Event()
    sampler = asyncio.create_task(
        sample_resources(
            stop,
            owner.resource_pids,
            output / "resources.jsonl",
            interval=1,
        )
    )

    async def sample():
        async with httpx.AsyncClient(timeout=2, trust_env=False) as client:
            for label, descriptor in descriptors.items():
                if descriptor.module != "api_server":
                    continue
                response = await client.get(
                    f"http://127.0.0.1:{descriptor.port}/internal/capacity",
                    headers={"X-RQC-Internal-Token": config["INTERNAL_TOKEN"]},
                )
                response.raise_for_status()
                row = response.json()
                if row["process_id"] != processes[label].pid or row["role"] != (
                    "control" if label == "api-control" else "http"
                ):
                    raise ValueError("owned role/PID mismatch")
                if row["role"] == "http" and row["control"] is not None:
                    raise ValueError("HTTP process unexpectedly owns control execution")
                tasks = row.get("harness_control_tasks")
                if not isinstance(tasks, dict):
                    raise ValueError("actual task inventory unavailable")
                controls = sum(
                    tasks[name]
                    for name in (
                        "generation_finalizers",
                        "completion_consumers",
                        "receipt_consumers",
                        "recovery_consumers",
                    )
                )
                if (row["role"] == "http" and controls != 0) or (
                    row["role"] == "control" and (controls != 10 or tasks["observation_loops"] != 0)
                ):
                    raise ValueError("actual control task allocation mismatch")
                observations.append({"label": label, "generation": descriptor.generation, **row})

    try:
        async with asyncio.timeout(case_deadline):
            await sample()
            if not all(
                await asyncio.gather(
                    *(driver.begin(user) for driver, user in zip(drivers, users, strict=True))
                )
            ):
                raise RuntimeError("initialization failed")
            bodies = [
                {
                    "message": "오늘은 서로의 생각을 차분하게 나누고 싶어요.",
                    "client_message_id": f"replica-smoke-{user.member_id}",
                }
                for user in users
            ]
            if fault:
                original = None

                async def hook(frame, api_turn_id, accepted):
                    nonlocal fault_reached, original
                    if accepted is None:
                        raise ValueError("original accepted frame missing")
                    original = await asyncio.to_thread(
                        durable_identity,
                        output / "runtime.json",
                        api_turn_id,
                        users[0],
                        bodies[0]["client_message_id"],
                    )
                    assert_replay_identity(original, original, accepted["data"], api_turn_id)
                    original["accepted_event_id"] = accepted.get("id")
                    fault_reached = True
                    if fault in (
                        "control-claim-kill",
                        "control-after-apply-kill",
                        "control-ack-db-outage",
                    ):
                        from scripts.capacity.runtime import private_json

                        private_json(
                            output / "control-barrier.arm",
                            {"jobId": original["job_id"], "attempt": original["attempt"]},
                        )
                    else:
                        await asyncio.to_thread(
                            owner.stop, "api-http-0", 1, kill=fault == "http-kill"
                        )

                drivers[0].client = FrameObservedClient(
                    clients[0], "draft_delta" if fault == "http-drain" else "accepted", hook
                )
                target = await drivers[0].stream(
                    users[0],
                    f"/api/v1/conversations/{users[0].character_id}/messages:stream",
                    bodies[0],
                    "message",
                    bodies[0]["client_message_id"],
                    disconnect_after="accepted"
                    if fault
                    in ("control-claim-kill", "control-after-apply-kill", "control-ack-db-outage")
                    else None,
                )
                if not fault_reached or original is None:
                    raise RuntimeError("NOT_EXERCISED")
                if fault in (
                    "control-claim-kill",
                    "control-after-apply-kill",
                    "control-ack-db-outage",
                ):
                    if fault == "control-ack-db-outage":
                        from scripts.capacity.ack_db_outage import outage

                        await outage(owner, config, output, original)
                        database_fault_verified = True
                    elif fault == "control-after-apply-kill":
                        from scripts.capacity.after_apply_fault import crash

                        await crash(owner, output, original)
                    else:
                        await control_crash(owner, output, original, drivers[0], users[0])
                else:
                    owner.assert_signal_outcomes()
                    await asyncio.to_thread(owner.replace, "api-http-0", 1)
                survivor = clients[1] if len(clients) > 1 else clients[0]
                if target[0]:
                    recovered = target
                else:
                    cursor = next(
                        (frame["id"] for frame in reversed(target[1]) if frame.get("id")), None
                    )
                    if target[2].get("api_turn_id") != original["api_turn_id"]:
                        raise ValueError("original response turn identity changed")
                    drivers[0].client = ReplayClient(
                        survivor, users[0], original["api_turn_id"], cursor
                    )
                    recovered = await drivers[0].stream(
                        users[0],
                        f"/api/v1/conversations/{users[0].character_id}/messages:stream",
                        bodies[0],
                        "message_reconnect",
                        bodies[0]["client_message_id"],
                    )
                drivers[0].client = survivor
                if not recovered[0]:
                    raise RuntimeError("immutable reconnect failed")
                current = await asyncio.to_thread(
                    durable_identity,
                    output / "runtime.json",
                    original["api_turn_id"],
                    users[0],
                    bodies[0]["client_message_id"],
                )
                terminal = next(frame for frame in recovered[1] if frame["event"] == "output_ready")
                assert_replay_identity(
                    original, current, terminal["data"], recovered[2].get("api_turn_id")
                )
                await asyncio.to_thread(
                    assert_terminal_source, output / "runtime.json", original, terminal
                )
                (output / "immutable-replay-proof.json").write_text(
                    json.dumps(
                        {
                            "original": original,
                            "current": current,
                            "terminal_event_id": terminal.get("id"),
                            "unchanged": True,
                        }
                    )
                )
                results = await asyncio.gather(
                    *(
                        driver.stream(
                            user,
                            f"/api/v1/conversations/{user.character_id}/messages:stream",
                            body,
                            "message",
                            body["client_message_id"],
                        )
                        for driver, user, body in zip(
                            drivers[1:], users[1:], bodies[1:], strict=True
                        )
                    )
                )
            else:
                results = await asyncio.gather(
                    *(
                        driver.stream(
                            user,
                            f"/api/v1/conversations/{user.character_id}/messages:stream",
                            body,
                            "message",
                            body["client_message_id"],
                        )
                        for driver, user, body in zip(drivers, users, bodies, strict=True)
                    )
                )
            if not all(result[0] for result in results):
                raise RuntimeError("message failed")
            await sample()
            end_results = await asyncio.gather(
                *(driver.end(user) for driver, user in zip(drivers, users, strict=True))
            )
            if not all(end_results):
                if not observe_eventual:
                    raise RuntimeError("end failed")
                from scripts.capacity.eventual_outage_recovery import load_claim, observe
                from scripts.capacity.eventual_outage_recovery import (
                    snapshot as assessment_snapshot,
                )

                errors.append(dict(error_type="RuntimeError", code="end failed"))
                before_assessment = load_claim(output / "assessment-before-outage.json")

                async def read_assessment():
                    return await asyncio.to_thread(
                        assessment_snapshot, output / "runtime.json", original
                    )

                async def retry_ends():
                    return await asyncio.gather(
                        *(
                            driver.end(user)
                            for driver, user, ok in zip(drivers, users, end_results, strict=True)
                            if not ok
                        )
                    )

                eventual_recovery = await observe(
                    errors=errors,
                    before=before_assessment,
                    deadline=owner.deadline,
                    read=read_assessment,
                    retry=retry_ends,
                )
            boundaries = await asyncio.gather(
                *(
                    wait_for_final_history_boundary(
                        client,
                        config | {"API_URL": url},
                        output / "runtime.json",
                        timeout_seconds=15,
                    )
                    for client, url in zip(clients, config["API_URLS"], strict=True)
                )
            )
            if not all(boundary["ok"] for boundary in boundaries):
                raise RuntimeError("final history boundary failed")
            for index, (driver, user) in enumerate(zip(drivers, users, strict=True)):
                driver.final_history_boundary = boundaries[index % len(boundaries)]
                ok, _ = await driver.json_request(
                    user,
                    "GET",
                    f"/api/v1/conversations/{user.character_id}/messages?limit=50",
                    "final_history",
                )
                if not ok:
                    raise RuntimeError("history failed")
            await sample()
            final_flow_completed = True
    except Exception as exc:
        error = {"error_type": type(exc).__name__}
        if isinstance(exc, RuntimeError) and str(exc) in {
            "NOT_EXERCISED",
            "initialization failed",
            "message failed",
            "end failed",
            "history failed",
            "final history boundary failed",
            "immutable reconnect failed",
            "end completed before claimed content apply",
            "claimed receipt did not redeliver and ACK",
        }:
            error["code"] = str(exc)
        errors.append(error)
    finally:
        stop.set()
        await sampler
        for client in clients:
            await client.aclose()
        measurements.output.close()
    aggregate = SimpleNamespace(
        calls=[call for driver in drivers for call in driver.calls],
        histories=[history for driver in drivers for history in driver.histories],
        background_errors=[error for driver in drivers for error in driver.background_errors],
    )
    persist_observations(output / "wire", measurements, aggregate)
    audits = {
        "canonical": await capture_audit(
            audit_expected,
            [row for row in measurements.expected if row["status"] == "committed"],
            output / "runtime.json",
        ),
        "history": await capture_audit(
            audit_history_responses, aggregate.histories, output / "runtime.json"
        ),
        "inventory": await capture_audit(
            audit_run_inventory, aggregate.calls, output / "runtime.json"
        ),
    }
    if eventual_recovery is not None:
        eventual_recovery["final_audits_ok"] = final_flow_completed and all(
            audit.get("ok") for audit in audits.values()
        )
        from scripts.capacity.runtime import private_json

        private_json(
            output / "eventual-recovery.json",
            json.loads(json.dumps(eventual_recovery, default=str)),
        )
    report = dict(
        schema_version=1,
        eventual_recovery=eventual_recovery,
        http_replicas=len(clients),
        calls=8,
        fault=fault,
        fault_exercised=fault_reached if fault else None,
        fault_events=owner.events,
        database_fault_verified=database_fault_verified,
        case_deadline_seconds=case_deadline,
        errors=errors,
        audits=audits,
        observations=observations,
        direct_routing=True,
        fault_probe_scope=(
            "one target among eight initialized calls; remaining messages after "
            "recovery; not residual availability or N-1 capacity"
        )
        if fault
        else None,
        route_assignments=[
            {"member_index": index, "process_label": f"api-http-{index % len(clients)}"}
            for index in range(8)
        ],
        capacity_qualified=False,
        observed_at=time.time(),
        passed=not errors
        and all(audit.get("ok") for audit in audits.values())
        and (
            not fault
            or (
                database_fault_verified
                if fault == "control-ack-db-outage"
                else owner.signal_outcomes_valid()
            )
        )
        and (bool(fault) or all(row["ok"] for row in measurements.requests))
        and len([row for row in measurements.expected if row["status"] == "committed"]) == 16,
    )
    (output / "replica-report.json").write_text(json.dumps(report, indent=2, default=str))
    return 0 if report["passed"] else 1


def main():
    import argparse
    import asyncio
    from pathlib import Path

    from scripts.capacity.profiles import load_profile
    from scripts.capacity.runtime import execute

    parser = argparse.ArgumentParser()
    parser.add_argument("--http-replicas", type=int, choices=(1, 2, 4), required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--api-source", type=Path, required=True)
    parser.add_argument(
        "--fault",
        choices=(
            "http-kill",
            "http-drain",
            "control-claim-kill",
            "control-after-apply-kill",
            "control-ack-db-outage",
        ),
    )
    parser.add_argument("--observe-eventual-recovery", action="store_true")
    args = parser.parse_args()
    from scripts.capacity.eventual_outage_recovery import validate_option

    validate_option(args.observe_eventual_recovery, args.fault)
    profile = load_profile("normal-1000-probe")
    profile.update(
        name=f"api-replicas-{args.http_replicas}-smoke",
        users=8,
        active_users=8,
        rate=0.15,
        duration=1,
        lifecycle_overhead_seconds=90,
        api_http_replicas=args.http_replicas,
        replica_fault=args.fault,
        observe_eventual_recovery=args.observe_eventual_recovery,
        execution_state=True,
        process_owned_generation=True,
        run_events=True,
        session_heads=True,
        bound_run_admission=True,
        event_driven_recovery=True,
    )
    raise SystemExit(
        execute(
            profile,
            api_source=args.api_source,
            output=args.output,
            case_runner=lambda **kwargs: asyncio.run(smoke_case(**kwargs)),
        )
    )


if __name__ == "__main__":
    main()
