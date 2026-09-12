"""One owned end-path acceptance case on a standalone API and Chat pair."""

from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path
from types import SimpleNamespace


def profile_for(users=100, rate=1.5, duration=40):
    from scripts.capacity.profiles import load_profile

    if type(users) is not int or not 1 <= users <= 1000:
        raise ValueError("bounded synthetic user count required before fixture creation")
    if type(rate) not in (int, float) or not 0 < rate <= 20:
        raise ValueError("bounded end arrival rate required")
    if type(duration) not in (int, float) or not 5 <= duration <= 120:
        raise ValueError("bounded measurement window required")
    profile = load_profile("end-throughput-100", workers=1)
    profile.update(
        name="lifecycle-end-probe",
        users=users,
        active_users=users,
        rate=rate,
        duration=duration,
        lifecycle_overhead_seconds=180,
        # Single API + single Chat. Never grow the probe into a fleet topology.
        execution_state=True,
        process_owned_generation=True,
        run_events=True,
        session_heads=True,
        bound_run_admission=True,
        event_driven_recovery=True,
    )
    return profile


def _base_url(config):
    # A standalone probe has no replica topology, so runtime.py never publishes
    # API_URLS. Driver.run uses the same fallback shape.
    return config.get("API_URLS", [config["API_URL"]])[0]


async def case(*, config, output, processes, inventory, descriptors, launch):
    import httpx

    from scripts.capacity.driver import Driver, User
    from scripts.capacity.measure import Measurements
    from scripts.capacity.telemetry import read_telemetry, telemetry_offset
    from scripts.capacity.transport_probe import private_report

    users_wanted = config["PROFILE"]["users"]
    seed = json.loads((output / "seed.json").read_text())
    rows = seed["members"][:users_wanted]
    users = [
        User(int(row.get("member_id", row.get("id"))),
             row.get("token", row.get("access_token")),
             int(seed["character_id"]))
        for row in rows
    ]
    measurements = Measurements(output / "preparation")
    api_telemetry = output / "api.telemetry.jsonl"
    chat_telemetry = output / "chat.telemetry.jsonl"
    api_start = telemetry_offset(api_telemetry)
    chat_start = telemetry_offset(chat_telemetry)
    try:
        async with (
            asyncio.timeout(config["PROFILE"]["duration"] + 120),
            httpx.AsyncClient(
                base_url=_base_url(config), timeout=60, trust_env=False
            ) as client,
        ):
            driver = Driver(
                client, measurements, SimpleNamespace(stream_deadline=60, workload="end_throughput")
            )
            for user in users:
                if not await driver.begin(user):
                    raise ValueError("end probe preparation requires a ready opening")
            results = await asyncio.gather(*(driver.end(user) for user in users))
            ended = await _wait_until_settled(measurements, len(users))
        # read_telemetry returns an evidence dict; the rejection scan wants events.
        api_events = read_telemetry(api_telemetry, start_byte=api_start)["events"]
        chat_events = read_telemetry(chat_telemetry, start_byte=chat_start)["events"]
        report = _verdict(
            output, measurements, results, ended, api_events, chat_events
        )
        private_report(output / "end-probe.json", report)
        return 0 if report["functional_passed"] else 1
    except Exception as exc:
        private_report(
            output / "preparation-failure.json",
            {"result": "FAIL", "error_type": type(exc).__name__},
        )
        return 1
    finally:
        measurements.close()


def _verdict(output, measurements, results, ended, api_events, chat_events):
    ends = [row for row in measurements.requests if row["operation"] in {"end", "repeat_end"}]
    elapsed = sorted(row["elapsed"] for row in ends)
    p95 = elapsed[min(len(elapsed) - 1, int(len(elapsed) * 0.95))] if elapsed else None
    rejected = [row for row in ends if not row["ok"]]
    reasons = {}
    for event in api_events:
        reason = event.get("reason")
        if reason in {
            "observer_capacity_full",
            "capacity_queue_full",
            "capacity_wait_expired",
            "binding_wait_capacity_full",
        }:
            reasons[reason] = reasons.get(reason, 0) + 1
    chat_rejections = [
        event for event in chat_events
        if str(event.get("event", "")).endswith(("_rejected", "_exceeded"))
    ]
    gates = {
        "end_p95_under_three_seconds": p95 is not None and p95 <= 3.0,
        "end_503_is_zero": not rejected,
        "observer_capacity_full_is_zero": reasons.get("observer_capacity_full", 0) == 0,
        "capacity_queue_full_is_zero": reasons.get("capacity_queue_full", 0) == 0,
        "capacity_wait_expired_is_zero": reasons.get("capacity_wait_expired", 0) == 0,
        "rest_lane_rejections_are_zero": reasons.get("binding_wait_capacity_full", 0) == 0,
        "chat_admission_rejections_are_zero": not chat_rejections,
        "every_request_ended": ended == len(results) and all(results),
    }
    return {
        "result": "PASS" if all(gates.values()) else "FAIL",
        "functional_passed": all(gates.values()),
        "end_latency_ms": {
            "p50": _percentile(elapsed, 0.50),
            "p90": _percentile(elapsed, 0.90),
            "p95": _percentile(elapsed, 0.95),
            "max": elapsed[-1] if elapsed else None,
        },
        "end_counts": {"total": len(ends), "rejected": len(rejected)},
        "api_reject_reasons": reasons,
        "chat_rejection_events": len(chat_rejections),
        "gates": gates,
    }


def _percentile(values, fraction):
    if not values:
        return None
    return values[min(len(values) - 1, int(len(values) * fraction))]


async def _wait_until_settled(measurements, expected):
    # Preparation also writes rows, so wait on end operations only. Counting
    # every ok row would make the every_request_ended gate unreachable.
    def settled():
        return [
            row for row in measurements.requests
            if row["operation"] in {"end", "repeat_end"}
        ]

    for _ in range(600):
        if len(settled()) >= expected:
            break
        await asyncio.sleep(0.1)
    return sum(1 for row in settled() if row.get("ok"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--api-source", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--users", type=int, default=100)
    parser.add_argument("--rate", type=float, default=1.5)
    parser.add_argument("--duration", type=float, default=40)
    args = parser.parse_args()
    profile = profile_for(args.users, args.rate, args.duration)
    from scripts.capacity.runtime import execute

    return execute(
        profile,
        api_source=args.api_source,
        output=args.output,
        case_runner=lambda **kwargs: asyncio.run(case(**kwargs)),
    )


if __name__ == "__main__":
    raise SystemExit(main())
