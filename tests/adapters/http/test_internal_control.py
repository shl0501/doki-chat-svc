import importlib
from types import SimpleNamespace
from uuid import UUID

from fastapi.testclient import TestClient

from relationship_quest_chat.domain.chapter.models import ChapterStatus
from relationship_quest_chat.domain.content.aggregates import AggregateVersionRef
from relationship_quest_chat.domain.run_control import RunControlState


def test_control_route_requires_both_internal_token_and_owner(monkeypatch):
    module = importlib.import_module("relationship_quest_chat.adapters.http.app")
    monkeypatch.setenv("RQC_INTERNAL_AUTH_TOKEN", "synthetic-control-token")
    calls = []

    def read(run_id, user_id):
        calls.append((run_id, user_id))
        return RunControlState(
            run_id,
            user_id,
            UUID(int=1),
            UUID(int=2),
            3,
            False,
            ChapterStatus.ACTIVE,
            None,
            10,
            9,
            None,
            AggregateVersionRef("release", 1, 2, 3),
        )

    monkeypatch.setattr(module, "_database_engine", lambda: object())
    monkeypatch.setattr(
        module, "_store", SimpleNamespace(_query=SimpleNamespace(read_run_control=read))
    )
    client = TestClient(module.app)
    url = "/internal/v2/runs/run/control"
    assert client.get(url).status_code == 401
    assert (
        client.get(url, headers={"X-RQC-Internal-Token": "synthetic-control-token"}).status_code
        == 401
    )
    response = client.get(
        url,
        headers={
            "X-RQC-Internal-Token": "synthetic-control-token",
            "X-User-Id": "owner",
        },
    )
    assert response.status_code == 200
    assert calls == [("run", "owner")]
    assert response.json()["turnLimit"] is None
    assert response.json()["ownerId"] == "owner"
    assert "transcript" not in response.json()
    assert response.json()["contentRef"] == {
        "releaseId": "release",
        "characterVersionId": 1,
        "chapterVersionId": 2,
        "generationProfileVersionId": 3,
    }


def test_run_event_routes_use_internal_auth_even_in_local_mode(monkeypatch):
    module = importlib.import_module("relationship_quest_chat.adapters.http.app")
    monkeypatch.setenv("RQC_INTERNAL_AUTH_TOKEN", "synthetic-feed-token")
    client = TestClient(module.app)
    for action in ("claim", "ack", "release", "resolve"):
        response = client.post("/internal/run-events:" + action, json={})
        assert response.status_code == 401
