from dataclasses import replace

import pytest

from relationship_quest_chat.operations.generation_replica_budget import (
    GenerationReplicaBudget,
    ResourceLimits,
    validate_budget,
)


def plan():
    return GenerationReplicaBudget(
        replicas=2,
        workers_per_replica=2,
        surge=1,
        draining_replicas=1,
        execution_slots=4,
        observer_slots=100,
        db_pool=5,
        db_overflow=1,
        provider_slots=4,
        queue_bytes=8 * 1024 * 1024,
    )


def test_surge_and_draining_are_counted_until_actual_process_exit():
    report = validate_budget(
        plan(), ResourceLimits(db_connections=80, provider_slots=64, queue_bytes=128 * 1024 * 1024)
    )
    assert report["peak_processes"] == 8
    assert report["peak"]["execution_slots"] == 32
    assert report["peak"]["db_connections"] == 48
    assert report["peak"]["observer_slots"] == 800
    assert report["capacity_validated"] is False
    assert report["surviving_operating_connections"] is None


def test_adding_workers_does_not_inherit_one_worker_capacity_measurement():
    evidence = {
        "workers_per_replica": 1,
        "operating_connections_per_replica": 100,
        "worst_to_mean": 1.2,
    }
    with pytest.raises(ValueError, match="worker topology"):
        validate_budget(plan(), ResourceLimits(80, 64, 128 * 1024 * 1024), evidence=evidence)


def test_fixed_total_database_budget_rejects_scaling_instead_of_multiplying():
    with pytest.raises(ValueError, match="db_connections"):
        validate_budget(
            replace(plan(), workers_per_replica=4), ResourceLimits(80, 64, 128 * 1024 * 1024)
        )


def test_replica_loss_capacity_accounts_for_observed_imbalance():
    report = validate_budget(
        plan(),
        ResourceLimits(80, 64, 128 * 1024 * 1024),
        evidence={
            "workers_per_replica": 2,
            "operating_connections_per_replica": 140,
            "worst_to_mean": 1.4,
        },
        target_connections=101,
    )
    assert report["surviving_operating_connections"] == 100
    assert report["target_survives_replica_loss"] is False


@pytest.mark.parametrize("value", [True, 0, -1, float("inf")])
def test_invalid_counts_are_rejected(value):
    with pytest.raises(ValueError):
        validate_budget(replace(plan(), replicas=value), ResourceLimits(80, 64, 128 * 1024 * 1024))
