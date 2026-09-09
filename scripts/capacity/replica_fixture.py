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
    stop = asyncio.Event()
    sampler = asyncio.create_task(
        sample_resources(
            stop,
            {label: proc.pid for label, proc in processes.items()},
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
        async with asyncio.timeout(90):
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
            if not all(
                await asyncio.gather(
                    *(driver.end(user) for driver, user in zip(drivers, users, strict=True))
                )
            ):
                raise RuntimeError("end failed")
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
    except Exception as exc:
        errors.append({"error_type": type(exc).__name__})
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
            audit_expected, measurements.expected, output / "runtime.json"
        ),
        "history": await capture_audit(
            audit_history_responses, aggregate.histories, output / "runtime.json"
        ),
        "inventory": await capture_audit(
            audit_run_inventory, aggregate.calls, output / "runtime.json"
        ),
    }
    report = dict(
        schema_version=1,
        http_replicas=len(clients),
        calls=8,
        fault=None,
        errors=errors,
        audits=audits,
        observations=observations,
        direct_routing=True,
        route_assignments=[
            {"member_index": index, "process_label": f"api-http-{index % len(clients)}"}
            for index in range(8)
        ],
        capacity_qualified=False,
        observed_at=time.time(),
        passed=not errors
        and all(audit.get("ok") for audit in audits.values())
        and all(row["ok"] for row in measurements.requests),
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
    parser.add_argument("--fault", choices=("http-kill", "http-drain", "control-claim-kill"))
    args = parser.parse_args()
    if args.fault is not None:
        parser.error("fault cases are not implemented yet")
    profile = load_profile("normal-1000-probe")
    profile.update(
        name=f"api-replicas-{args.http_replicas}-smoke",
        users=8,
        active_users=8,
        rate=0.15,
        duration=1,
        lifecycle_overhead_seconds=90,
        api_http_replicas=args.http_replicas,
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
