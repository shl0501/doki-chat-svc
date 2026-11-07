"""api-svc(소비자)가 이 서비스에 보내고 읽는 것을 이 앱에 대조한다.

정본은 api-svc `tests/contracts/downstream/chat-svc.json` 이고, 여기 있는 것은 복사본이다
(`tests/fixtures/api_svc_contract/`). `DIGEST` 는 정본 레포의 것을 그대로 옮긴 것이라 복사본을
손으로 고치면 첫 테스트가 실패한다. 계약이 바뀌면 api-svc 쪽을 먼저 고치고 두 파일을 함께 옮긴다.

엔드포인트마다 보는 것:

- 경로: 메서드·경로 틀이 이 앱 라우트에 있다.
- 요청: 계약의 본문·쿼리 예를 실제로 보내면 검증(422)에 걸리지 않는다. 본문이 객체가 아니면
  422 인 것도 같이 본다 — 검증하지 않는 라우트라 통과한 것이 아님을 보이려고.
- 응답: 메모리 저장소로 200 을 낼 수 있는 엔드포인트는 실제 응답에 api-svc 가 읽는 칸이 있다.
  계약의 오류 코드(`errorCodes`)도 낼 수 있는 것은 실제로 낸다.
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
import re
from pathlib import Path
from urllib.parse import urlencode

import pytest
from starlette.routing import Route

from relationship_quest_chat.adapters.http import app as app_module
from relationship_quest_chat.adapters.http.service import RunStore
from tests.support.content import ACTIVE_CH1_UID, ACTIVE_CHARACTER_UID
from tests.support.http_app import deployed_env, install_app
from tests.support.scripted_pipeline import ScriptedPipeline, ScriptedPipelineFactory

HERE = Path(__file__).resolve().parents[2] / "fixtures" / "api_svc_contract"
TOKEN = "platform-secret"
MEMBER = "7"
MISSING_RUN = "run_api_svc_contract_missing"


def _raw(name: str) -> bytes:
    return (HERE / name).read_bytes().replace(b"\r\n", b"\n")


CONTRACT = json.loads(_raw("chat-svc.json"))
ENDPOINTS = {endpoint["id"]: endpoint for endpoint in CONTRACT["endpoints"]}


def test_copy_matches_the_consumer_digest() -> None:
    lines = dict(
        reversed(line.split("  ", 1)) for line in _raw("DIGEST").decode().splitlines() if line
    )
    assert hashlib.sha256(_raw("chat-svc.json")).hexdigest() == lines["chat-svc.json"], (
        "복사본이 api-svc 정본과 다르다 — api-svc 쪽 파일과 DIGEST 를 함께 옮긴다"
    )
    assert CONTRACT["consumer"] == "api-svc" and CONTRACT["provider"] == "chat-svc"


def _template(path: str) -> str:
    return re.sub(r"\{[^}]+\}", "{}", path)


def _routes() -> set[tuple[str, str]]:
    found: set[tuple[str, str]] = set()

    def walk(routes, prefix: str) -> None:
        for route in routes:
            if isinstance(route, Route):
                for method in route.methods or ():
                    found.add((method, _template(prefix + route.path)))
            included = getattr(route, "original_router", None)
            if included is not None:  # FastAPI 가 include_router 로 붙인 라우터를 감싼 것
                walk(included.routes, prefix + route.include_context.prefix)

    walk(app_module.app.routes, "")
    return found


@pytest.mark.parametrize("endpoint_id", sorted(ENDPOINTS))
def test_route_exists(endpoint_id: str) -> None:
    endpoint = ENDPOINTS[endpoint_id]
    assert (endpoint["method"], _template(endpoint["path"])) in _routes(), (
        f"{endpoint_id}: api-svc 가 부르는 {endpoint['method']} {endpoint['path']} 가 이 앱에 없다"
    )


@pytest.fixture
def client(monkeypatch):
    store = RunStore(pipeline_factory=ScriptedPipelineFactory(ScriptedPipeline()))
    # 추천 답변 라우터는 내부 토큰을 import 때 읽은 설정에서 본다 — 배포처럼 같은 토큰을 싣는다.
    monkeypatch.setattr(
        app_module,
        "_inline_settings",
        dataclasses.replace(app_module._inline_settings, internal_auth_token=TOKEN),
    )
    return install_app(
        monkeypatch, store=store, env=deployed_env(TOKEN), raise_server_exceptions=False
    )


def _headers(endpoint: dict) -> dict[str, str]:
    headers = {"X-RQC-Internal-Token": TOKEN}
    required = endpoint["headers"]["required"]
    if "X-User-Id" in required:
        headers["X-User-Id"] = MEMBER
    if "Idempotency-Key" in required:
        headers["Idempotency-Key"] = "api-svc-contract"
    if endpoint["kind"] == "sse":
        headers["Accept"] = "text/event-stream"
    return headers


def _url(endpoint: dict, *, run_id: str) -> str:
    path = (
        endpoint["path"]
        .replace("{runId}", run_id)
        .replace("{characterUid}", str(ACTIVE_CHARACTER_UID))
        .replace("{chapterUid}", str(ACTIVE_CH1_UID))
    )
    if endpoint["query"]:
        path = f"{path}?{urlencode(endpoint['query'])}"
    return path


def _send(client, endpoint: dict, *, run_id: str = MISSING_RUN, json_body=...):
    body = endpoint["request"] if json_body is ... else json_body
    kwargs = {"headers": _headers(endpoint)}
    if endpoint["method"] != "GET":
        kwargs["json"] = body
    return client.request(endpoint["method"], _url(endpoint, run_id=run_id), **kwargs)


@pytest.mark.parametrize("endpoint_id", sorted(ENDPOINTS))
def test_request_example_passes_validation(client, endpoint_id: str) -> None:
    endpoint = ENDPOINTS[endpoint_id]
    response = _send(client, endpoint)
    # 없는 run 으로 보내므로 404·503 등은 괜찮다. 검증 실패·인증 거절·라우트 없음은 계약 어긋남이다
    # (인증 헤더도 계약이다 — 거절되면 본문 검증까지 가지 않아 아래 판정이 비게 된다).
    assert response.status_code not in (401, 403, 405, 422), (
        endpoint_id, response.status_code, response.text[:300]
    )
    if response.status_code == 404:
        assert "error" in response.json().get("detail", {}), (
            f"{endpoint_id}: 앱 오류가 아닌 404 — 라우트가 없다", response.text[:300]
        )
    # 빈 본문({})은 본문을 받지 않는 명령이다.
    if endpoint["method"] != "GET" and endpoint["request"]:
        rejected = _send(client, endpoint, json_body=[])
        assert rejected.status_code in (400, 422), (
            f"{endpoint_id}: 객체가 아닌 본문을 받아들인다 — "
            "위 통과가 검증을 거친 것인지 알 수 없다",
            rejected.status_code,
        )


def _present(value: object, path: str) -> bool:
    return _walk(value, path.rstrip("?").split("."))


def _walk(value: object, parts: list[str]) -> bool:
    if not parts or value is None:
        return True
    head, rest = parts[0], parts[1:]
    is_list = head.endswith("[]")
    key = head[:-2] if is_list else head
    if not isinstance(value, dict) or key not in value:
        return False
    child = value[key]
    if not is_list:
        return _walk(child, rest)
    if child is None:
        return True
    return isinstance(child, list) and all(_walk(item, rest) for item in child)


def _missing_reads(endpoint: dict, body: object) -> list[str]:
    return [p for p in endpoint["reads"] if not p.endswith("?") and not _present(body, p)]


def _open_session(client) -> str:
    endpoint = ENDPOINTS["session.open"]
    skipped = ("carryoverFromRunId", "background")
    request = {k: v for k, v in endpoint["request"].items() if k not in skipped}
    response = _send(client, {**endpoint, "request": request})
    assert response.status_code in (200, 201), response.text[:300]
    assert not _missing_reads(endpoint, response.json())
    return response.json()["runId"]


# 메모리 저장소로 200 을 낼 수 있는 것. 나머지는 PostgreSQL·생성 파이프라인이 있어야 200 이 나서
# 여기서는 경로·요청만 본다(응답 칸은 각 라우트의 기존 테스트가 고정한다).
LIVE = ("catalog.character", "journey.read", "run.read", "run.locale", "run.abandon")


@pytest.mark.parametrize("endpoint_id", LIVE)
def test_live_response_carries_what_api_svc_reads(client, endpoint_id: str) -> None:
    run_id = _open_session(client)
    endpoint = ENDPOINTS[endpoint_id]
    request = endpoint["request"]
    if endpoint_id == "run.locale":
        request = {**request, "locale": "ko"}  # 같은 언어 — 바꾸지 않고 run 을 돌려준다(멱등)
    response = _send(client, {**endpoint, "request": request}, run_id=run_id)
    assert response.status_code == 200, (endpoint_id, response.text[:300])
    missing = _missing_reads(endpoint, response.json())
    assert not missing, f"{endpoint_id}: api-svc 가 읽는 칸이 응답에 없다: {missing}"


def test_run_not_found_error_code(client) -> None:
    endpoint = ENDPOINTS["run.read"]
    assert endpoint["errorCodes"] == ["RUN_NOT_FOUND"]
    response = _send(client, endpoint)
    assert response.status_code == 404
    assert response.json()["detail"]["error"]["code"] == "RUN_NOT_FOUND"
