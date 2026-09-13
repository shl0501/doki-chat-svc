"""Check service capacity and finite backlog independently of test outcomes."""

from __future__ import annotations

import json
import math
from pathlib import Path

from relationship_quest_chat.operations.provider_fleet_budget import validate_fleet


def load_profile(name: str, *, workers: int | None = None) -> dict:
    profiles = json.loads(Path(__file__).with_name("profiles.json").read_text())
    if name not in profiles:
        raise ValueError(f"unknown capacity profile: {name}")
    result = {
        "name": name,
        "expected_overload": False,
        "worker_slots": 4,
        "worker_poll_seconds": 0.25,
        "dialogue_seconds": 0.5,
        "assessment_seconds": 1.0,
        "clip_seconds": 0.1,
        "target_utilization": 0.7,
        "global_limit": 200,
        "member_limit": 10,
        "worker_pool": 6,
        "worker_overflow": 0,
        "chat_pool": 6,
        "chat_overflow": 2,
        "api_pool": 5,
        "api_overflow": 10,
        "db_connection_budget": 80,
        "admin_connection_reserve": 8,
        "process_rss_mib": 512,
        "fleet_rss_mib": 4096,
        "api_provider_slots": 4,
        "api_finalization_slots": 8,
        "api_finalization_http_slots": 16,
        # Threads in the Chat lifecycle runner. Two was hard-coded in the
        # launcher until R04, so every frozen measurement ran with it; it is a
        # profile value now so a run can state the number it measured under.
        "chat_lifecycle_slots": 2,
        "turns_per_call": 8,
        "opening_source": "pinned",
        "lifecycle_overhead_seconds": 300,
        "synthetic_provider_concurrency": 32,
        "synthetic_provider_rpm": 100000,
        "synthetic_provider_tpm": 100000000,
        "chat_provider_rpm": 10000,
        "chat_provider_tpm": 10000000,
        "worker_provider_rpm": 10000,
        "worker_provider_tpm": 10000000,
        "api_provider_rpm": 10000,
        "api_provider_tpm": 10000000,
        "planned_generation_reserved_tokens": None,
        **profiles[name],
    }
    if workers is not None:
        result["workers"] = workers
    return result


def validate_profile(profile: dict, *, require_confirmed: bool = False) -> dict:
    for name in (
        "workers",
        "worker_slots",
        "generation_slots",
        "global_limit",
        "member_limit",
        "api_provider_slots",
        "api_finalization_slots",
        "api_finalization_http_slots",
        "turns_per_call",
        "lifecycle_overhead_seconds",
        "synthetic_provider_concurrency",
        "synthetic_provider_rpm",
        "synthetic_provider_tpm",
        "chat_provider_rpm",
        "chat_provider_tpm",
        "worker_provider_rpm",
        "worker_provider_tpm",
        "api_provider_rpm",
        "api_provider_tpm",
    ):
        value = profile[name]
        if type(value) is not int or value <= 0:
            raise ValueError(f"{name} must be a positive integer")
    for name in ("dialogue_seconds", "assessment_seconds", "clip_seconds", "worker_poll_seconds"):
        value = profile[name]
        if type(value) not in (int, float) or not math.isfinite(value) or value <= 0:
            raise ValueError(f"{name} must be finite and positive")
    if profile["opening_source"] not in {"pinned", "generated"}:
        raise ValueError("opening_source must explicitly be pinned or generated")
    # Execution slots are not sockets; the API bounds them separately. Only the
    # lane totals must still fit the REST pool the fixture configures.
    if profile["api_finalization_http_slots"] < 1:
        raise ValueError("API finalization HTTP reserve must be at least one")
    if 16 + 16 + profile["api_finalization_http_slots"] > 64:
        raise ValueError("API REST pool must retain short/history/finalization reserve")
    # 5 + 10 is the API engine's own default and the floor every saved profile
    # measured under. A larger pool is allowed now that the request that
    # commits an intent performs its own dispatch: the pool was sized for four
    # background consumers, and what it must carry has changed. It is still
    # fenced by the fleet connection budget below.
    if (
        type(profile["api_pool"]) is not int
        or type(profile["api_overflow"]) is not int
        or profile["api_pool"] < 5
        or profile["api_overflow"] < 10
    ):
        raise ValueError("API engine requires api_pool>=5 and api_overflow>=10")
    rate = profile["rate"]
    if not math.isfinite(rate) or rate <= 0:
        raise ValueError("rate must be finite and positive")
    utilization = profile["target_utilization"]
    if not 0 < utilization < 1:
        raise ValueError("target utilization must leave headroom")
    opening_rate = rate / profile["turns_per_call"]
    opening_model_calls = int(profile["opening_source"] == "generated")
    generation_multiplier = 1 + opening_model_calls / profile["turns_per_call"]
    roles = {
        "generation": (
            profile["generation_slots"],
            profile["dialogue_seconds"],
            generation_multiplier,
        ),
        "assessment": (
            profile["workers"] * profile["worker_slots"],
            profile["assessment_seconds"] + profile["worker_poll_seconds"],
            1,
        ),
        "clip": (profile["api_provider_slots"], profile["clip_seconds"], 1),
    }
    summaries = {}
    for role, (slots, seconds, multiplier) in roles.items():
        required = math.ceil(rate * multiplier * seconds / utilization)
        if not profile["expected_overload"] and slots < required:
            raise ValueError(f"{role} capacity needs {required} slots; configured {slots}")
        summaries[role] = {
            "slots": slots,
            "required_slots": required,
            "theoretical_tps": slots / (seconds * multiplier),
            "operation_requests_per_second": rate * multiplier,
        }
    summaries["generation"]["conservative_generated_opening_required_slots"] = math.ceil(
        rate * (1 + 1 / profile["turns_per_call"]) * profile["dialogue_seconds"] / utilization
    )
    for role, prefix, replicas in (
        ("generation", "chat", 1),
        ("assessment", "worker", profile["workers"]),
        ("clip", "api", 1),
    ):
        required_rpm = math.ceil(
            summaries[role]["operation_requests_per_second"] * 60 / utilization
        )
        allocated_rpm = profile[f"{prefix}_provider_rpm"] * replicas
        summaries[role].update(required_rpm=required_rpm, allocated_rpm=allocated_rpm)
        if not profile["expected_overload"] and allocated_rpm < required_rpm:
            raise ValueError(
                f"{role} RPM capacity needs {required_rpm}; configured {allocated_rpm}"
            )
    planned_tokens = profile["planned_generation_reserved_tokens"]
    if planned_tokens is not None and (type(planned_tokens) is not int or planned_tokens <= 0):
        raise ValueError("planned_generation_reserved_tokens must be a positive integer or null")
    planned_tpm = (
        rate * generation_multiplier * 60 * planned_tokens if planned_tokens is not None else None
    )
    required_tpm = math.ceil(planned_tpm / utilization) if planned_tpm is not None else None
    if (
        required_tpm is not None
        and not profile["expected_overload"]
        and profile["chat_provider_tpm"] < required_tpm
    ):
        raise ValueError(
            f"generation planned TPM needs {required_tpm}; "
            f"configured {profile['chat_provider_tpm']}"
        )
    summaries["generation"]["token_plan"] = {
        "reserved_tokens_per_request": planned_tokens,
        "planned_reservation_tokens_per_minute": planned_tpm,
        "required_tpm_at_target_utilization": required_tpm,
        "configured_tpm": profile["chat_provider_tpm"],
        "billed_tokens": False,
        "note": (
            "Conservative input/output reservation planning, not billed usage or provider quota; "
            "later history/retries and per-worker/API token demand still require observation."
        ),
    }
    if profile["member_limit"] > profile["global_limit"]:
        raise ValueError("member work budget must fit global budget")
    if profile["worker_pool"] + profile["worker_overflow"] < profile["worker_slots"] + 2:
        raise ValueError("worker DB budget must reserve control and projection connections")
    connections = (
        profile["chat_pool"]
        + profile["chat_overflow"]
        + profile["workers"] * (profile["worker_pool"] + profile["worker_overflow"])
        + profile["api_pool"]
        + profile["api_overflow"]
        + profile["admin_connection_reserve"]
    )
    if connections > profile["db_connection_budget"]:
        raise ValueError("fleet DB connections exceed allocated budget")
    # These are deliberately synthetic local allowances. The existing release
    # gate must continue refusing them as confirmed account quotas.
    fleet = {
        "confirmed": False,
        "quota": {
            "concurrency": profile["synthetic_provider_concurrency"],
            "rpm": profile["synthetic_provider_rpm"],
            "tpm": profile["synthetic_provider_tpm"],
        },
        "allocations": [],
    }
    for name, assigned, replicas, slots in (
        ("chat", ["generation"], 1, profile["generation_slots"]),
        ("worker", ["assessment", "repair"], profile["workers"], profile["worker_slots"]),
        ("api", ["clip", "classification"], 1, profile["api_provider_slots"]),
    ):
        fleet["allocations"].append(
            {
                "name": name,
                "roles": assigned,
                "max_replicas": replicas,
                "surge_replicas": 0,
                "draining_replicas": 0,
                "processes_per_replica": 1,
                "concurrency": slots,
                "rpm": profile[f"{name}_provider_rpm"],
                "tpm": profile[f"{name}_provider_tpm"],
                "rate_mode": "enforce",
            }
        )
    allocation = validate_fleet(fleet, require_confirmed=require_confirmed)
    return {
        "profile": profile["name"],
        "target_turns_per_second": rate,
        "expected_overload": profile["expected_overload"],
        "external_requests": 0,
        "admission": {key: profile[key] for key in ("global_limit", "member_limit")},
        "db_connections": connections,
        "provider_allocation": allocation,
        "confirmed_provider_quota": False,
        "synthetic_provider_quota": dict(fleet["quota"]),
        "opening": {
            "source": profile["opening_source"],
            "model_calls_per_call": opening_model_calls,
            "calls_per_second": opening_rate,
            "note": "Pinned openings still consume inline admission and lifecycle work.",
        },
        "lifecycle": {
            "execution_slots": profile["api_finalization_slots"],
            "http_reserved_slots": profile["api_finalization_http_slots"],
            "session_requests_per_second": opening_rate,
            "end_requests_per_second": opening_rate,
            "combined_requests_per_second": 2 * opening_rate,
            "initial_sessions": profile["users"],
            "measured_service_p95_seconds": None,
            "capacity_proven": False,
            "overhead_timeout_seconds": profile["lifecycle_overhead_seconds"],
            "note": "Churn averages are not a burst bound; session/end service time is unmeasured.",
        },
        **summaries,
    }
