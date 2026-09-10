from __future__ import annotations

from fastapi.testclient import TestClient

from relationship_quest_chat.adapters.http import app as app_module


def test_live_is_process_only_and_health_is_a_deprecated_alias(monkeypatch) -> None:
    def fail() -> None:
        raise AssertionError("liveness must not check dependencies")

    monkeypatch.setattr(app_module, "_assert_ready", fail)
    client = TestClient(app_module.app)

    assert client.get("/live").json() == {"status": "ok"}
    assert client.get("/health").json()["deprecated"] == "use /live"


def test_ready_checks_dependencies_without_auth_and_hides_failure_details(monkeypatch) -> None:
    calls: list[str] = []
    monkeypatch.setattr(app_module, "_assert_ready", lambda: calls.append("checked"))
    client = TestClient(app_module.app)

    ready = client.get("/ready")
    assert ready.status_code == 200
    assert ready.json() == {"status": "ok"}
    assert calls == ["checked"]

    monkeypatch.setattr(
        app_module,
        "_assert_ready",
        lambda: (_ for _ in ()).throw(RuntimeError("postgres://secret")),
    )
    failed = client.get("/ready")
    assert failed.status_code == 503
    assert failed.json()["detail"]["error"]["code"] == "NOT_READY"
    assert "secret" not in failed.text
