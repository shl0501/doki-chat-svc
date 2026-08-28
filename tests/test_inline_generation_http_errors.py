from fastapi import FastAPI
from fastapi.testclient import TestClient

from relationship_quest_chat.adapters.http.http_errors import register_exception_handlers
from relationship_quest_chat.application.errors import AssessmentBacklog, GenerationCapacityExceeded


def test_retryable_inline_errors_include_retry_after() -> None:
    app = FastAPI()
    register_exception_handlers(app)

    @app.get("/{kind}")
    def fail(kind: str) -> None:
        if kind == "capacity":
            raise GenerationCapacityExceeded()
        raise AssessmentBacklog()

    with TestClient(app, raise_server_exceptions=False) as client:
        capacity = client.get("/capacity")
        backlog = client.get("/backlog")
    assert (capacity.status_code, capacity.headers["Retry-After"]) == (429, "1")
    assert capacity.json()["detail"]["error"]["code"] == "GENERATION_CAPACITY_EXCEEDED"
    assert (backlog.status_code, backlog.headers["Retry-After"]) == (409, "1")
