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


def test_owned_signals_require_matching_generation_and_no_live_replacement(tmp_path):
    from scripts.capacity.replica_fixture import OwnedFleet
    from scripts.capacity.runtime import ProcessDescriptor

    class Process:
        pid = 123
        signals = []

        def poll(self):
            return None

        def send_signal(self, value):
            self.signals.append(value)

    proc = Process()
    descriptor = ProcessDescriptor(
        "api-http-0", "api_server", tmp_path, tmp_path / "runtime.json", 12000, 1
    )
    owner = OwnedFleet({"api-http-0": proc}, {"api-http-0": descriptor}, lambda _: None)
    with pytest.raises(ValueError):
        owner.stop("api-http-0", 2, kill=True)
    with pytest.raises(ValueError):
        owner.replace("api-http-0", 1)
    assert not proc.signals


def test_task_metrics_wrap_actual_nested_fastapi_router():
    from fastapi import APIRouter, FastAPI
    from fastapi.testclient import TestClient

    from scripts.capacity.api_server import instrument_capacity_tasks

    router = APIRouter()

    @router.get("/internal/capacity")
    async def capacity():
        return {"schema_version": 1}

    app = FastAPI()
    app.include_router(router)
    instrument_capacity_tasks(app)
    with TestClient(app) as client:
        response = client.get("/internal/capacity")
    assert response.status_code == 200
    assert response.json()["harness_control_tasks"]["receipt_consumers"] == 0


@pytest.mark.parametrize(
    "field", ["api_turn_id", "run_id", "job_id", "attempt", "turn_no", "client_message_id"]
)
def test_replay_oracle_rejects_every_changed_immutable_identity(field):
    from scripts.capacity.replica_fixture import assert_replay_identity

    original = dict(
        api_turn_id="turn",
        run_id="run",
        job_id="job",
        attempt=1,
        turn_no=1,
        client_message_id="key",
    )
    current = dict(original)
    current[field] = 2 if field in {"attempt", "turn_no"} else "changed"
    terminal = dict(generationJobId="job", attempt=1, turnNo=1)
    with pytest.raises(ValueError):
        assert_replay_identity(original, current, terminal, "turn")


def test_replay_requires_original_api_turn_and_same_public_attempt():
    from scripts.capacity.replica_fixture import assert_replay_identity

    original = dict(
        api_turn_id="turn",
        run_id="run",
        job_id="job",
        attempt=1,
        turn_no=1,
        client_message_id="key",
    )
    with pytest.raises(ValueError):
        assert_replay_identity(
            original, original, dict(generationJobId="job", attempt=2, turnNo=1), "turn"
        )
    with pytest.raises(ValueError):
        assert_replay_identity(
            original, original, dict(generationJobId="job", attempt=1, turnNo=1), None
        )


@pytest.mark.parametrize(
    "kill,exit_code,forced", [(True, 0, False), (False, -9, True), (False, 1, False)]
)
def test_fault_signal_oracle_rejects_wrong_exit_or_forced_drain(tmp_path, kill, exit_code, forced):
    import subprocess

    from scripts.capacity.replica_fixture import OwnedFleet
    from scripts.capacity.runtime import ProcessDescriptor

    class Process:
        pid = 123
        finished = False

        def poll(self):
            return exit_code if self.finished else None

        def send_signal(self, value):
            pass

        def wait(self, *, timeout):
            if forced and not self.finished:
                raise subprocess.TimeoutExpired("owned", timeout)
            self.finished = True

        def kill(self):
            self.finished = True

    descriptor = ProcessDescriptor(
        "api-http-0", "api_server", tmp_path, tmp_path / "r.json", 12000, 1
    )
    owner = OwnedFleet({"api-http-0": Process()}, {"api-http-0": descriptor}, lambda _: None)
    with pytest.raises(RuntimeError, match="signal outcome"):
        owner.stop("api-http-0", 1, kill=kill)


def test_expired_replacement_budget_never_waits_full_readiness(monkeypatch):
    from scripts.capacity.runtime import remaining_seconds

    monkeypatch.setattr("scripts.capacity.runtime.time.monotonic", lambda: 20)
    assert remaining_seconds(23, 120) == 3
    with pytest.raises(TimeoutError):
        remaining_seconds(19, 120)
