"""Offline resource arithmetic; configured slots are never measured SSE capacity."""

from __future__ import annotations

import argparse
import json
import math
from dataclasses import asdict, dataclass
from pathlib import Path


@dataclass(frozen=True)
class GenerationReplicaBudget:
    replicas: int
    workers_per_replica: int
    surge: int
    draining_replicas: int
    execution_slots: int
    observer_slots: int
    db_pool: int
    db_overflow: int
    provider_slots: int
    queue_bytes: int


@dataclass(frozen=True)
class ResourceLimits:
    db_connections: int
    provider_slots: int
    queue_bytes: int
    reserved_db_connections: int = 0
    reserved_provider_slots: int = 0
    reserved_queue_bytes: int = 0


def _count(value, name, *, zero=False):
    if type(value) is not int or value < (0 if zero else 1):
        raise ValueError(f"{name} must be a {'nonnegative' if zero else 'positive'} integer")
    return value


def validate_budget(plan, limits, *, evidence=None, target_connections=None):
    for name, value in asdict(plan).items():
        _count(value, name, zero=name in {"surge", "draining_replicas", "db_overflow"})
    for name, value in asdict(limits).items():
        _count(value, name, zero=name.startswith("reserved_"))
    if target_connections is not None:
        _count(target_connections, "target_connections")
    steady = plan.replicas * plan.workers_per_replica
    peak = (plan.replicas + plan.surge + plan.draining_replicas) * plan.workers_per_replica

    def totals(processes):
        return {
            "execution_slots": processes * plan.execution_slots,
            "observer_slots": processes * plan.observer_slots,
            "db_connections": processes * (plan.db_pool + plan.db_overflow)
            + limits.reserved_db_connections,
            "provider_slots": processes * plan.provider_slots + limits.reserved_provider_slots,
            "queue_bytes": processes * plan.queue_bytes + limits.reserved_queue_bytes,
        }

    peak_totals = totals(peak)
    for resource in ("db_connections", "provider_slots", "queue_bytes"):
        if peak_totals[resource] > getattr(limits, resource):
            raise ValueError(f"{resource} peak allocation exceeds fixed fleet budget")
    surviving = None
    if evidence is not None:
        workers = _count(evidence["workers_per_replica"], "measured workers")
        if workers != plan.workers_per_replica:
            raise ValueError("capacity evidence must match the measured worker topology")
        operating = _count(evidence["operating_connections_per_replica"], "operating capacity")
        imbalance = evidence["worst_to_mean"]
        if type(imbalance) not in (float, int) or not math.isfinite(imbalance) or imbalance < 1:
            raise ValueError("worst_to_mean must be finite and at least 1")
        # A whole-replica measurement already includes shared CPU/RSS and all P
        # workers. Never multiply a one-process measurement by the worker count.
        surviving = math.floor((plan.replicas - 1) * operating / imbalance)
    return {
        "steady_processes": steady,
        "peak_processes": peak,
        "steady": totals(steady),
        "peak": peak_totals,
        "resources_feasible": True,
        "capacity_validated": False,
        "measurement_supplied": evidence is not None,
        "surviving_operating_connections": surviving,
        "target_survives_replica_loss": (
            None
            if surviving is None or target_connections is None
            else surviving >= target_connections
        ),
        "scope": "declared resource arithmetic; live capacity and distribution require V-CAP",
    }


def validate_runtime_budget(data, settings, *, execution_slots, queue_bytes):
    """Check declared deployment allocation against this process's real settings."""
    if not settings.process_owned_generation_enabled:
        raise ValueError("runtime fleet manifest requires process-owned generation")
    plan = GenerationReplicaBudget(**data["plan"])
    actual = dict(execution_slots=execution_slots, queue_bytes=queue_bytes,
                  db_pool=settings.db_pool_size, db_overflow=settings.db_max_overflow,
                  provider_slots=settings.provider_max_concurrency)
    for name, value in actual.items():
        if getattr(plan, name) != value:
            raise ValueError(f"runtime {name} differs from deployment manifest")
    report = validate_budget(plan, ResourceLimits(**data["limits"]),
                             evidence=data.get("evidence"),
                             target_connections=data.get("target_connections"))
    report["runtime_allocation_checked"] = True
    return report


def validate_runtime_manifest(path, settings, *, execution_slots, queue_bytes):
    with Path(path).open("rb") as source:
        payload = source.read(65537)
    if len(payload) > 65536:
        raise ValueError("fleet manifest exceeds 64KiB")
    return validate_runtime_budget(json.loads(payload), settings,
                                   execution_slots=execution_slots, queue_bytes=queue_bytes)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("profile", type=Path)
    args = parser.parse_args(argv)
    try:
        data = json.loads(args.profile.read_text())
        report = validate_budget(
            GenerationReplicaBudget(**data["plan"]),
            ResourceLimits(**data["limits"]),
            evidence=data.get("evidence"),
            target_connections=data.get("target_connections"),
        )
    except (KeyError, TypeError, ValueError, OSError) as error:
        parser.exit(1, f"generation fleet budget invalid: {error}\n")
    print(json.dumps(report, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
