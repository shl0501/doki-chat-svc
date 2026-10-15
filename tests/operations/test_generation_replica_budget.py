from dataclasses import asdict, replace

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


def test_runtime_validation_rejects_manifest_that_understates_actual_pool():
    from relationship_quest_chat.config import RuntimeSettings
    from relationship_quest_chat.operations.generation_replica_budget import validate_runtime_budget
    settings = RuntimeSettings.from_env({'RQC_ENV': 'local',
                                         'RQC_PROCESS_OWNED_GENERATION_ENABLED': 'true'})
    data = dict(plan=asdict(plan()),
                limits=asdict(ResourceLimits(80, 64, 128 * 1024 * 1024)))
    with pytest.raises(ValueError, match='runtime'):
        validate_runtime_budget(data, settings, execution_slots=4, queue_bytes=8 * 1024 * 1024)


def test_runtime_validation_accepts_exact_actual_allocation_without_capacity_claim():
    from relationship_quest_chat.config import RuntimeSettings
    from relationship_quest_chat.operations.generation_replica_budget import validate_runtime_budget
    settings = RuntimeSettings.from_env({'RQC_ENV': 'local',
                                         'RQC_PROCESS_OWNED_GENERATION_ENABLED': 'true',
                                         'RQC_DB_POOL_SIZE': '5', 'RQC_DB_MAX_OVERFLOW': '1',
                                         'RQC_INLINE_DB_MAX_CONCURRENCY': '6',
                                         'RQC_PROVIDER_MAX_CONCURRENCY': '4'})
    data = dict(plan=asdict(plan()),
                limits=asdict(ResourceLimits(80, 64, 128 * 1024 * 1024)))
    report = validate_runtime_budget(data, settings, execution_slots=4, queue_bytes=8 * 1024 * 1024)
    assert report['capacity_validated'] is False


def test_http_startup_rejects_underdeclared_manifest_before_starting_workers(monkeypatch, tmp_path):
    import asyncio
    import json
    from types import SimpleNamespace

    from relationship_quest_chat.adapters.http import app as app_module
    from relationship_quest_chat.config import RuntimeSettings

    profile = tmp_path / 'fleet.json'
    limits = asdict(ResourceLimits(80, 64, 128 * 1024 * 1024))
    profile.write_text(json.dumps(dict(plan=asdict(plan()), limits=limits)))
    settings = RuntimeSettings.from_env({'RQC_ENV': 'local',
                                         'RQC_PROCESS_OWNED_GENERATION_ENABLED': 'true',
                                        'RQC_GENERATION_FLEET_BUDGET_PATH': str(profile)})
    monkeypatch.setattr(app_module.RuntimeSettings, 'from_env', lambda: settings)
    monkeypatch.setattr(app_module._inline_generation, '_execution_owner',
                        SimpleNamespace(max_executions=4,
                                        _budget=SimpleNamespace(max_bytes=8 * 1024 * 1024)))
    def unexpected_start():
        pytest.fail('workers started before validating fleet allocation')
    monkeypatch.setattr(app_module, '_start_lifecycle_drain', unexpected_start)
    async def start():
        async with app_module._lifespan(app_module.app):
            pytest.fail('invalid allocation became ready')
    with pytest.raises(ValueError, match='runtime'):
        asyncio.run(start())
