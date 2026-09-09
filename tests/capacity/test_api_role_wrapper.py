"""The local wrapper preserves the product control-only routing boundary."""
import sys
from types import ModuleType
from unittest.mock import Mock

import pytest
from fastapi import FastAPI

from scripts.capacity import api_server


@pytest.mark.parametrize('role', ['http', 'control', 'combined'])
def test_control_wrapper_does_not_install_public_fixture_routes(monkeypatch, role):
    import scripts.capacity.telemetry as telemetry
    app = FastAPI()
    main = ModuleType('app.main')
    main.create_app = lambda: app
    monkeypatch.setitem(sys.modules, 'app.main', main)
    monkeypatch.setattr(api_server, 'prepare_environment', lambda: None)
    monkeypatch.setattr(api_server, 'runtime', lambda: {})
    barrier = Mock()
    monkeypatch.setattr(api_server, 'install_control_claim_barrier', barrier)
    monkeypatch.setattr(telemetry, 'install_api_instrumentation', lambda: None)
    monkeypatch.setenv('API_PROCESS_ROLE', role)
    routes, clips = Mock(return_value=app), Mock()
    monkeypatch.setattr(api_server, 'add_capacity_routes', routes)
    monkeypatch.setattr(api_server, 'install_delayed_clip_client', clips)
    assert api_server.create_capacity_app() is app
    assert routes.call_count == clips.call_count == int(role != 'control')
    assert barrier.call_count == int(role == 'control')
