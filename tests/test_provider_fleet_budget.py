import copy

import pytest

from relationship_quest_chat.operations.provider_fleet_budget import validate_fleet


def profile():
    return {
        "confirmed": False,
        "quota": {"concurrency": 100, "rpm": 1000, "tpm": 1000000},
        "allocations": [
            {
                "name": "chat-inline",
                "rate_mode": "enforce",
                "roles": ["generation"],
                "processes_per_replica": 2,
                "max_replicas": 2,
                "surge_replicas": 1,
                "draining_replicas": 1,
                "concurrency": 4,
                "rpm": 20,
                "tpm": 20000,
            },
            {
                "name": "chat-assessment",
                "rate_mode": "enforce",
                "roles": ["assessment", "repair"],
                "processes_per_replica": 1,
                "max_replicas": 2,
                "surge_replicas": 1,
                "draining_replicas": 1,
                "concurrency": 4,
                "rpm": 20,
                "tpm": 20000,
            },
            {
                "name": "api",
                "rate_mode": "enforce",
                "roles": ["clip", "classification"],
                "processes_per_replica": 2,
                "max_replicas": 2,
                "surge_replicas": 1,
                "draining_replicas": 1,
                "concurrency": 4,
                "rpm": 20,
                "tpm": 20000,
            },
        ],
    }


def test_fleet_counts_processes_surge_draining_and_shared_api_once():
    assert validate_fleet(profile()) == {
        "processes": 20,
        "concurrency": 80,
        "rpm": 400,
        "tpm": 400000,
    }


@pytest.mark.parametrize("field,value", [("concurrency", 79), ("rpm", 399), ("tpm", 399999)])
def test_fleet_rejects_overallocated_provider(field, value):
    data = profile()
    data["quota"][field] = value
    with pytest.raises(ValueError, match="exceeds"):
        validate_fleet(data)


def test_live_validation_requires_confirmed_quota_and_all_provider_roles():
    with pytest.raises(ValueError, match="confirmed"):
        validate_fleet(profile(), require_confirmed=True)
    data = copy.deepcopy(profile())
    data["confirmed"] = True
    data["allocations"][-1]["roles"] = ["clip"]
    with pytest.raises(ValueError, match="classification"):
        validate_fleet(data, require_confirmed=True)


@pytest.mark.parametrize("value", [0, -1, True, 0.5])
def test_fleet_rejects_unbounded_or_invalid_rate_allocation(value):
    data = profile()
    data["allocations"][0]["rpm"] = value
    with pytest.raises(ValueError):
        validate_fleet(data)


def test_groups_cannot_borrow_quota_from_another_account_and_bind_all_roles():
    data = profile()
    groups = {
        "confirmed": True,
        "groups": [
            {"id": "chat-account", "quota": data["quota"], "allocations": data["allocations"][:2]},
            {"id": "api-account", "quota": data["quota"], "allocations": data["allocations"][2:]},
        ],
    }
    result = validate_fleet(groups, require_confirmed=True)
    assert result["groups"]["chat-account"]["concurrency"] == 48
    assert result["groups"]["api-account"]["concurrency"] == 32
    groups["groups"][1]["quota"] = {"concurrency": 31, "rpm": 1000, "tpm": 1000000}
    with pytest.raises(ValueError, match="exceeds"):
        validate_fleet(groups)


def test_groups_require_secret_free_unique_ids_and_global_role_coverage():
    data = profile()
    group = {"id": "chat-account", "quota": data["quota"], "allocations": data["allocations"][:2]}
    with pytest.raises(ValueError, match="classification"):
        validate_fleet({"confirmed": True, "groups": [group]})
    with pytest.raises(ValueError, match="unique"):
        validate_fleet({"confirmed": True, "groups": [group, group]})


def test_production_fleet_gate_rejects_shadow_rate_mode_despite_numeric_allocations():
    data = profile()
    data["confirmed"] = True
    for allocation in data["allocations"]:
        allocation["rate_mode"] = "enforce"
    data["allocations"][-1]["rate_mode"] = "shadow"
    with pytest.raises(ValueError, match="enforce"):
        validate_fleet(data, require_confirmed=True)
