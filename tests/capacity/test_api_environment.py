"""The launcher's API budgets must survive its child environment boundary."""

import sys
from types import ModuleType, SimpleNamespace
from unittest.mock import Mock

import pytest

from scripts.capacity import api_server, fake_provider, runtime


@pytest.mark.parametrize("invalid_override", [False, True])
@pytest.mark.parametrize("profile_name", [None, "normal-1000-probe"])
def test_actual_runtime_api_budget_passes_only_capacity_environment(
    monkeypatch, invalid_override, profile_name
):
    from scripts.capacity.profiles import load_profile

    profile = load_profile(profile_name) if profile_name else None
    overrides = runtime.api_capacity_environment(profile)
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
    if invalid_override:
        with pytest.raises(ValueError, match="capacity settings only"):
            api_server.prepare_environment()
        assert os.environ.get("OPENAI_API_KEY") != "must-not-be-installed"
    else:
        api_server.prepare_environment()
        assert all(os.environ[key] == value for key, value in overrides.items())
        module.get_settings.cache_clear.assert_called_once()
        assert module.Settings.model_config["env_file"] is None
