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
        **profiles[name],
    }
    if workers is not None:
        result["workers"] = workers
    return result


def validate_profile(profile: dict, *, require_confirmed: bool = False) -> dict:
    for name in ("workers", "worker_slots", "generation_slots", "global_limit", "member_limit"):
        value = profile[name]
        if type(value) is not int or value <= 0:
            raise ValueError(f"{name} must be a positive integer")
    rate = profile["rate"]
    if not math.isfinite(rate) or rate <= 0:
        raise ValueError("rate must be finite and positive")
    utilization = profile["target_utilization"]
    if not 0 < utilization < 1:
        raise ValueError("target utilization must leave headroom")
    roles = {
        "generation": (profile["generation_slots"], profile["dialogue_seconds"]),
        "assessment": (
            profile["workers"] * profile["worker_slots"],
            profile["assessment_seconds"] + profile["worker_poll_seconds"],
        ),
    }
    summaries = {}
    for role, (slots, seconds) in roles.items():
        required = math.ceil(rate * seconds / utilization)
        if not profile["expected_overload"] and slots < required:
            raise ValueError(f"{role} capacity needs {required} slots; configured {slots}")
        summaries[role] = {
            "slots": slots,
            "required_slots": required,
            "theoretical_tps": slots / seconds,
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
        "quota": {"concurrency": 32, "rpm": 100000, "tpm": 100000000},
        "allocations": [],
    }
    for name, assigned, replicas, slots in (
        ("chat", ["generation"], 1, profile["generation_slots"]),
        ("worker", ["assessment", "repair"], profile["workers"], profile["worker_slots"]),
        ("api", ["clip", "classification"], 1, 4),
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
                "rpm": 10000,
                "tpm": 10000000,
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
        **summaries,
    }
