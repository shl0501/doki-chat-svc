import pytest


@pytest.mark.parametrize("replicas", [1, 2, 4])
def test_topologies_keep_identical_steady_and_peak_budgets(replicas):
    from scripts.capacity.replica_fixture import api_allocations

    allocations, manifest = api_allocations(replicas)
    assert len(allocations) == replicas + 1
    groups = manifest["groups"]
    assert sum(g["replicas"] * g["db_pool"] for g in groups) == 14
    assert (
        sum((g["replicas"] + g["surge"] + g["draining"]) * g["db_pool"] for g in groups)
        + manifest["limits"]["reserved_db_connections"]
        == 80
    )
    assert sum(g["replicas"] * g["control_execution_slots"] for g in groups) == 4
    assert sum(g["replicas"] * g["provider_slots"] for g in groups) == 4
    assert sum(g["replicas"] * g["request_slots"] for g in groups) == 100
    assert sum(g["replicas"] * g["relay_bytes"] for g in groups) == 8 * 1024**2
    assert all(g["db_overflow"] == 0 for g in groups)
    assert allocations[-1]["API_PROCESS_ROLE"] == "control"


@pytest.mark.parametrize("replicas", [0, 3, True, 8])
def test_only_supported_physical_topologies(replicas):
    from scripts.capacity.replica_fixture import api_allocations

    with pytest.raises(ValueError):
        api_allocations(replicas)


def test_descriptors_are_explicit_and_generation_fenced(tmp_path):
    from scripts.capacity.runtime import ProcessDescriptor

    descriptor = ProcessDescriptor(
        "api-http-0", "api_server", tmp_path, tmp_path / "http.json", 12345, 1
    )
    assert descriptor.module == "api_server"
    with pytest.raises(ValueError):
        ProcessDescriptor("api-http-0", "chat_worker", tmp_path, tmp_path / "http.json", 12345, 1)
    with pytest.raises(ValueError):
        ProcessDescriptor("arbitrary", "api_server", tmp_path, tmp_path / "http.json", 12345, 1)


def test_task_inventory_uses_fixed_coroutine_labels_only():
    from types import SimpleNamespace

    from scripts.capacity.api_server import task_inventory

    class Task:
        def get_coro(self):
            return SimpleNamespace(__qualname__="FinalizationWorker._consume")

    result = task_inventory([Task(), Task()])
    assert result["generation_finalizers"] == 2
    assert result["receipt_consumers"] == 0
    assert "tasks_total" not in result
