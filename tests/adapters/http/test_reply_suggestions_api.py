from fastapi import FastAPI
from fastapi.testclient import TestClient

from relationship_quest_chat.adapters.http.reply_suggestions import create_reply_suggestions_router
from relationship_quest_chat.application.reply_suggestions import ReplySuggestionResponse


class Service:
    async def request(self, **kwargs):
        self.kwargs = kwargs
        return ReplySuggestionResponse(
            kwargs["run_id"], kwargs["based_on_turn_no"], "generating", retry_after_ms=250
        )

    get = request


def client():
    service = Service()
    app = FastAPI()
    app.include_router(
        create_reply_suggestions_router(lambda: service, internal_token=lambda: "secret")
    )
    return TestClient(app), service


def test_auth_is_required_even_without_platform_middleware():
    http, _ = client()
    assert http.post("/v1/runs/r/reply-suggestions", json={"basedOnTurnNo": 0}).status_code == 401
    assert (
        http.get(
            "/v1/runs/r/reply-suggestions?basedOnTurnNo=0",
            headers={"X-RQC-Internal-Token": "secret"},
        ).status_code
        == 401
    )


def test_strict_body_and_post_get_status():
    http, service = client()
    headers = {"X-RQC-Internal-Token": "secret", "X-User-Id": "owner"}
    for value in [True, -1, 2**31, "0"]:
        assert (
            http.post(
                "/v1/runs/r/reply-suggestions", json={"basedOnTurnNo": value}, headers=headers
            ).status_code
            == 422
        )
    post = http.post("/v1/runs/r/reply-suggestions", json={"basedOnTurnNo": 2}, headers=headers)
    assert post.status_code == 202
    assert post.headers["cache-control"] == "no-store"
    assert service.kwargs == {"run_id": "r", "user_id": "owner", "based_on_turn_no": 2}
    assert (
        http.get("/v1/runs/r/reply-suggestions?basedOnTurnNo=2", headers=headers).status_code == 200
    )
    for query in ["true", "1.0", "-1", "2147483648", "2&basedOnTurnNo=3", "2&extra=x"]:
        assert (
            http.get(
                "/v1/runs/r/reply-suggestions?basedOnTurnNo=" + query, headers=headers
            ).status_code
            == 422
        )


def test_storage_capacity_has_the_same_public_capacity_code():
    from relationship_quest_chat.application.errors import BoundedCallCapacityExceeded

    http, service = client()

    async def full(**kwargs):
        raise BoundedCallCapacityExceeded("full")

    service.request = full
    response = http.post(
        "/v1/runs/r/reply-suggestions",
        json={"basedOnTurnNo": 0},
        headers={"X-RQC-Internal-Token": "secret", "X-User-Id": "owner"},
    )
    assert response.status_code == 503
    assert response.json()["detail"]["error"]["code"] == "SUGGESTIONS_CAPACITY_EXCEEDED"
