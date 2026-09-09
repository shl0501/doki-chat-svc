"""The launcher's API budgets must survive its child environment boundary."""

import sys
from collections import deque
from dataclasses import dataclass
from types import ModuleType, SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

from scripts.capacity import api_server, fake_provider, runtime


@pytest.mark.parametrize("reserved_slot", [None, False, True])
@pytest.mark.parametrize("invalid_override", [False, True])
@pytest.mark.parametrize("profile_name", [None, "normal-1000-probe"])
def test_actual_runtime_api_budget_passes_only_capacity_environment(
    monkeypatch, invalid_override, profile_name, reserved_slot
):
    from scripts.capacity.profiles import load_profile

    profile = load_profile(profile_name) if profile_name else None
    profile = dict(profile or {}, reserve_receipt_slot=reserved_slot)
    overrides = runtime.api_capacity_environment(profile)
    if reserved_slot is None:
        overrides.pop("CHAT_RECEIPT_RESERVED_SLOT_ENABLED")
    assert overrides["CHAT_STREAM_MAX_UNFINISHED_PER_PAIR"] == "64"
    if invalid_override:
        overrides["OPENAI_API_KEY"] = "must-not-be-installed"
    data = {
        "API_DATABASE_URL": "postgresql+asyncpg://unit@127.0.0.1:34003/unit_fixture",
        "CHAT_URL": "http://127.0.0.1:34001",
        "INTERNAL_TOKEN": "synthetic-unit-token",
        "API_ENV": overrides,
    }
    module = ModuleType("app.config")
    module.Settings = SimpleNamespace(model_config={})
    module.get_settings = Mock()
    package = ModuleType("app")
    package.config = module
    monkeypatch.setitem(sys.modules, "app", package)
    monkeypatch.setitem(sys.modules, "app.config", module)
    monkeypatch.setattr(api_server, "runtime", lambda: data)
    monkeypatch.setattr(api_server, "_ensure_source_path", lambda: None)
    monkeypatch.setattr(fake_provider, "loopback_network_guard", lambda: None)
    # Restore environment mutations from this function after the test.
    import os

    monkeypatch.setattr(os, "environ", dict(os.environ))
    os.environ["CHAT_RECEIPT_RESERVED_SLOT_ENABLED"] = "true"
    if invalid_override:
        with pytest.raises(ValueError, match="capacity settings only"):
            api_server.prepare_environment()
        assert os.environ.get("OPENAI_API_KEY") != "must-not-be-installed"
    else:
        api_server.prepare_environment()
        assert os.environ["CHAT_RECEIPT_RESERVED_SLOT_ENABLED"] == str(reserved_slot is True).lower()
        assert all(os.environ[key] == value for key, value in overrides.items())
        module.get_settings.cache_clear.assert_called_once()
        assert module.Settings.model_config["env_file"] is None


def test_candidate_exercises_history_batch_without_changing_capacity_budgets():
    from scripts.capacity.profiles import load_profile

    profile = load_profile("normal-1000-probe")
    overrides = runtime.api_capacity_environment(profile)
    assert overrides["CHAT_HISTORY_BATCH_ENABLED"] == "true"
    assert overrides["CALL_FINALIZATION_CONCURRENCY"] == str(profile["api_finalization_slots"])
    assert overrides["CHAT_FINALIZATION_HTTP_CONCURRENCY"] == str(
        profile["api_finalization_http_slots"]
    )
    assert overrides["API_PROVIDER_MAX_CONCURRENT"] == str(profile["api_provider_slots"])


def test_candidate_exercises_durable_lifecycle_in_both_services():
    from scripts.capacity.profiles import load_profile

    profile = load_profile("normal-1000-probe")
    assert runtime.api_capacity_environment(profile)["CHAT_LIFECYCLE_COMMANDS_ENABLED"] == "true"
    assert runtime.capacity_environment(profile)["RQC_LIFECYCLE_COMMANDS_ENABLED"] == "true"


def test_capacity_clip_metrics_exposes_bounded_api_lifecycle_health(monkeypatch):
    @dataclass(frozen=True)
    class CapacityEvent:
        lane: str
        purpose: str | None
        active: int
        waiting: int
        wait_ms: float
        outcome: str
        reason: str | None

    @dataclass(frozen=True)
    class StreamEvent:
        phase: str
        request_owners: int
        binding_waiters: int
        active_streams: int
        duration_ms: float
        outcome: str
        reason: str | None

    @dataclass(frozen=True)
    class LifecycleExecutionEvent:
        purpose: str
        active: int
        waiting: int
        due_age_ms: float
        claim_wait_ms: float
        execution_ms: float
        outcome: str
        reason: str | None

    @dataclass(frozen=True)
    class CompletionExecutionEvent:
        purpose: str
        active: int
        waiting: int
        acquire_wait_ms: float
        claim_ms: float
        execution_ms: float
        outcome: str
        reason: str | None

    @dataclass(frozen=True)
    class ObserverEvent:
        purpose: str
        active: int
        waiting: int
        wait_ms: float
        outcome: str
        reason: str | None

    data = {
        "API_DATABASE_URL": "postgresql+asyncpg://unit@127.0.0.1:34003/unit_fixture",
        "CHAT_URL": "http://127.0.0.1:34001",
        "INTERNAL_TOKEN": "synthetic-unit-token",
        "SOURCE_API": "/tmp/api",
    }
    monkeypatch.setattr(api_server, "runtime", lambda: data)
    monkeypatch.setattr(api_server, "_ensure_source_path", lambda: None)

    app_package = ModuleType("app")
    services_package = ModuleType("app.services")
    character_package = ModuleType("app.services.character")
    common_package = ModuleType("app.services.common")
    conversation_package = ModuleType("app.services.conversation")
    clip_picker = ModuleType("app.services.character.clip_picker")
    config = ModuleType("app.config")
    capacity = ModuleType("app.services.common.capacity")
    provider_capacity = ModuleType("app.services.common.provider_capacity")
    finalization_worker = ModuleType("app.services.conversation.finalization_worker")

    class ClipClient:
        def snapshot(self):
            return {"model": "clip", "calls": 1, "capacity_admissions": 1}

    clip_picker._client = lambda: ClipClient()
    config.get_settings = lambda: SimpleNamespace(
        chat_stream_max_unfinished_per_pair=64,
        call_finalization_concurrency=2,
    )
    finalization_lane = SimpleNamespace(
        active=0,
        waiting=0,
        limit=2,
        events=deque(
            [
                CapacityEvent(
                    "finalization",
                    "end",
                    0,
                    0,
                    2.5,
                    "completed",
                    None,
                )
            ],
            maxlen=512,
        ),
    )
    capacity.get_budgets = lambda: SimpleNamespace(lanes={"finalization": finalization_lane})
    provider_capacity.get_provider_budget = lambda _settings: SimpleNamespace(
        concurrent=SimpleNamespace(
            active=0,
            waiting=0,
            events=deque(
                [CapacityEvent("unnamed", None, 0, 0, 1.0, "completed", None)],
                maxlen=512,
            ),
        )
    )
    finalization_worker.lifecycle_events = deque(
        [LifecycleExecutionEvent("end", 0, 0, 1.0, 2.0, 3.0, "completed", None)],
        maxlen=512,
    )
    finalization_worker.completion_events = deque(
        [CompletionExecutionEvent("end", 0, 0, 0.5, 1.5, 7.0, "completed", None)],
        maxlen=512,
    )
    finalization_worker._execution = SimpleNamespace(
        active=0,
        waiting=0,
        limit=2,
        events=deque(
            [CapacityEvent("lifecycle_execution", "end", 0, 0, 1.0, "completed", None)],
            maxlen=512,
        ),
    )
    finalization_worker._workers = {
        "unit": SimpleNamespace(
            _observer_count=0,
            observations={},
            observer_events=deque(
                [ObserverEvent("check", 0, 0, 4.0, "completed", None)],
                maxlen=512,
            ),
        )
    }

    modules = {
        "app": app_package,
        "app.services": services_package,
        "app.services.character": character_package,
        "app.services.character.clip_picker": clip_picker,
        "app.config": config,
        "app.services.common": common_package,
        "app.services.common.capacity": capacity,
        "app.services.common.provider_capacity": provider_capacity,
        "app.services.conversation": conversation_package,
        "app.services.conversation.finalization_worker": finalization_worker,
    }
    for name, module in modules.items():
        monkeypatch.setitem(sys.modules, name, module)

    app = api_server.create_bootstrap_app()
    app.state.chat_stream_capacity = SimpleNamespace(
        active=0,
        active_streams=0,
        _limit=64,
        _binding_wait_limit=32,
        request_owners=0,
        binding_waiters=0,
        events=deque(
            [StreamEvent("stream", 0, 0, 0, 5.0, "released", "stream_owner_released")],
            maxlen=512,
        ),
    )

    response = TestClient(app).get(
        "/capacity-local/v1/clip-metrics",
        headers={"X-Capacity-Internal-Token": "synthetic-unit-token"},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["capacity_health_schema"] == 1
    assert body["provider"]["events"]["items"][0]["outcome"] == "completed"
    assert body["stream_capacity"]["request_owners"] == 0
    assert body["stream_capacity"]["binding_waiters"] == 0
    assert body["stream_capacity"]["events"]["retained"] == 1
    assert body["rest_lanes"]["finalization"]["events"]["items"][0] == {
        "lane": "finalization",
        "purpose": "end",
        "active": 0,
        "waiting": 0,
        "wait_ms": 2.5,
        "outcome": "completed",
        "reason": None,
    }
    assert body["lifecycle_execution"]["events"]["items"][0]["execution_ms"] == 3.0
    assert body["lifecycle_execution"]["budget_events"]["items"][0]["lane"] == (
        "lifecycle_execution"
    )
    assert body["lifecycle_completion"]["events"]["items"][0]["claim_ms"] == 1.5
    assert body["lifecycle_observers"]["active"] == 0
    assert body["lifecycle_observers"]["observed_runs"] == 0
    assert body["lifecycle_observers"]["events"]["items"][0]["purpose"] == "check"
