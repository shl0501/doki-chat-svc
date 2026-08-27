"""§10.1 — `GET /v1/characters`가 돌려줄 카탈로그를 store가 조립한다.

quest 정의(콘텐츠)가 캐릭터 표시 문구와 챕터 **순서·number**를, 챕터 모듈 registry(코드)가
챕터 메타(`title`/`goal_summary`/`turn_limit`/`entry_stage`/`kernel_ready`)를 소유한다.
평가·테스트는 파일 adapter를 쓰므로(D6) 이 파일은 DB를 요구하지 않는다.
"""

from __future__ import annotations

from pathlib import Path

from relationship_quest_chat.adapters.content.file_source import FileContentSource
from relationship_quest_chat.adapters.http.service import RunStore
from relationship_quest_chat.domain.chapter.module_registry import chapter_module
from tests.test_poc_live_generation import ScriptedPipeline, ScriptedPipelineFactory

REPO = Path(__file__).resolve().parents[1]


def _store() -> RunStore:
    """파일 콘텐츠 source 위의 store. provider client는 한 번도 만들지 않는다."""

    return RunStore(
        pipeline_factory=ScriptedPipelineFactory(ScriptedPipeline()),
        content_source=FileContentSource(REPO / "data"),
    )


def test_catalog_lists_authored_characters_in_deterministic_order() -> None:
    catalog = _store().list_characters()

    # 정렬 정본은 quest `display.order` 오름차순(없으면 characterId 사전순) —
    # `list_quests()`가 이미 그 순서로 돌려주고 `list_characters()`는 재정렬하지 않는다.
    assert [entry["characterId"] for entry in catalog] == [
        "han-seoyun",
        "wang-dagyeong",
        "moon-haewon",
    ]
    assert [entry["name"] for entry in catalog] == ["한서윤", "왕다경", "문해원"]
    assert all(entry["tagline"] for entry in catalog)


def test_catalog_chapter_order_and_number_come_from_the_quest_array() -> None:
    catalog = _store().list_characters()
    chapters = catalog[0]["chapters"]

    assert [chapter["chapterId"] for chapter in chapters] == [
        "FIRST_MEETING_CAFE",
        "FIRST_DATE_MUSICAL",
        "SOME_DATE_YAJANG",
    ]
    assert [chapter["number"] for chapter in chapters] == [1, 2, 3]


def test_catalog_chapter_meta_is_the_backend_canon() -> None:
    """문구 정본은 quest가 pin한 DB chapter definition이다."""

    catalog = _store().list_characters()
    chapters = catalog[0]["chapters"]

    assert chapters[0] == {
        "chapterId": "FIRST_MEETING_CAFE",
        "number": 1,
        "title": "카페 첫 만남",
        "goal": "뮤지컬 취향을 나눈 뒤 애프터를 제안하고 수락받는다",
        "turnLimit": 10,
        "entryStage": "STRANGER",
        "kernelReady": True,
    }
    assert {chapter["chapterId"]: chapter["turnLimit"] for chapter in chapters} == {
        "FIRST_MEETING_CAFE": 10,
        "FIRST_DATE_MUSICAL": 10,
        "SOME_DATE_YAJANG": 10,
    }
    assert chapters[1]["title"] == chapter_module("FIRST_DATE_MUSICAL").title
    assert chapters[1]["goal"] == chapter_module("FIRST_DATE_MUSICAL").goal_summary
    assert chapters[2]["entryStage"] == "FLIRTING"


def test_catalog_chapter_meta_matches_the_run_dto_strings() -> None:
    """§12.3 — 카탈로그와 run DTO가 같은 문자열을 쓴다(D5: run DTO 문자열 불변)."""

    store = _store()
    created = store.create(character_id="han-seoyun", chapter_id="FIRST_MEETING_CAFE")
    entry = next(e for e in store.list_characters() if e["characterId"] == "han-seoyun")
    chapter = next(
        c for c in entry["chapters"] if c["chapterId"] == "FIRST_MEETING_CAFE"
    )

    assert created["chapter"]["title"] == chapter["title"]
    assert created["chapter"]["goalSummary"] == chapter["goal"]
    assert created["chapter"]["turnLimit"] == chapter["turnLimit"]
    assert created["chapter"]["entryStage"] == chapter["entryStage"]


# --- 라우트 계약 (§10.1, §10.3) ---------------------------------------------

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from relationship_quest_chat.adapters.content.pg_source import (  # noqa: E402
    PostgresContentSource,
)
from relationship_quest_chat.adapters.http import app as app_module  # noqa: E402
from relationship_quest_chat.adapters.http.app import _LazyPipelineFactory  # noqa: E402
from relationship_quest_chat.application.errors import CharacterNotFound  # noqa: E402
from relationship_quest_chat.ports.content_registry import (  # noqa: E402
    UnknownContentPointer,
)


class _CatalogStubStore:
    """라우트만 검증하는 `RunStore` 모양 더블."""

    def __init__(
        self,
        payload: list[dict[str, object]] | None = None,
        failure: Exception | None = None,
    ) -> None:
        self._payload = payload if payload is not None else []
        self._failure = failure

    def list_characters(self) -> list[dict[str, object]]:
        if self._failure is not None:
            raise self._failure
        return self._payload


class _OneCharacterStub(_CatalogStubStore):
    def character_catalog(self, character_id: str) -> dict[str, object]:
        if self._failure is not None:
            raise self._failure
        match = next(
            (row for row in self._payload if row["characterId"] == character_id),
            None,
        )
        if match is None:
            raise CharacterNotFound(character_id)
        return match


def test_catalog_route_returns_the_store_payload(monkeypatch) -> None:
    payload = [
        {
            "characterId": "han-seoyun",
            "name": "한서윤",
            "tagline": "뮤지컬을 좋아하는 북 디자이너",
            "chapters": [
                {
                    "chapterId": "FIRST_MEETING_CAFE",
                    "number": 1,
                    "title": "카페 첫 만남",
                    "goal": "사용자가 뮤지컬 애프터를 신청하고 수락받는다",
                    "turnLimit": 10,
                    "entryStage": "STRANGER",
                    "kernelReady": True,
                }
            ],
        }
    ]
    monkeypatch.setattr(app_module, "_store", _CatalogStubStore(payload))

    response = TestClient(app_module.app).get("/v1/characters")

    assert response.status_code == 200
    assert response.json() == payload


def test_catalog_route_fails_loudly_when_content_cannot_be_resolved(monkeypatch) -> None:
    monkeypatch.setattr(
        app_module,
        "_store",
        _CatalogStubStore(failure=UnknownContentPointer("quest pointer missing: ghost")),
    )

    response = TestClient(app_module.app).get("/v1/characters")

    assert response.status_code == 500
    assert response.json()["detail"]["error"]["code"] == "CATALOG_UNRESOLVABLE"


def test_catalog_route_never_builds_provider_clients(monkeypatch) -> None:
    """§10.3 — 카탈로그 응답 경로가 `PipelineFactory`를 만들면 안 된다.

    `tests/test_poc_app.py:28`이 고정한 import-시점 불변식의 요청-시점 짝이다.
    이 라우트가 파이프라인을 건드리면 `GEMINI_API_KEY` 없는 환경에서 카탈로그가
    503으로 죽는다.
    """

    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    lazy = app_module._LazyPipelineFactory(FileContentSource(REPO / "data"))
    monkeypatch.setattr(
        app_module,
        "_store",
        RunStore(
            pipeline_factory=lazy,
            content_source=FileContentSource(REPO / "data"),
        ),
    )

    response = TestClient(app_module.app).get("/v1/characters")

    assert response.status_code == 200
    assert [entry["characterId"] for entry in response.json()] == [
        "han-seoyun",
        "wang-dagyeong",
        "moon-haewon",
    ]
    assert lazy._factory is None


@pytest.mark.pg
def test_catalog_is_empty_and_run_creation_fails_clearly_before_publish(
    pg_content_clean, monkeypatch
) -> None:
    """§12.3 — 발행 전 상태의 관측 가능한 동작을 고정한다.

    배포 순서(`alembic upgrade head` → `publish` → 서빙, §7.3)를 어겼을 때 운영자가 가장
    먼저 만나는 화면이다. 카탈로그는 500이 아니라 **빈 목록**이어야 한다 — quest pointer가
    0개인 것은 해석 실패가 아니라 미발행 상태이기 때문이다(§10.1의 500은 pointer가 있는데
    가리키는 정의를 못 읽는 경우에만 해당한다). run 생성은 원인을 알아볼 수 있는 메시지로
    실패해야 한다.
    """

    store = RunStore(
        pipeline_factory=_LazyPipelineFactory(PostgresContentSource(pg_content_clean)),
        content_source=PostgresContentSource(pg_content_clean),
    )
    monkeypatch.setattr(app_module, "_store", store)
    client = TestClient(app_module.app)

    assert store.list_characters() == []
    assert client.get("/v1/characters").json() == []

    created = client.post(
        "/v1/runs", json={"characterId": "han-seoyun", "chapterId": "FIRST_MEETING_CAFE"}
    )

    assert created.status_code == 404
    # 브리프 원문은 `created.json()["message"]`이지만 실제 응답 바디는
    # `create_run`의 KeyError 처리기가 만드는 `{"detail": {"error": {"message": ...}}}`
    # 포맷이다(§FastAPI HTTPException). 실제 JSON 모양에 맞춰 정정.
    assert "publish" in created.json()["detail"]["error"]["message"]


def test_character_catalog_returns_one_pack() -> None:
    body = _store().character_catalog("han-seoyun")
    assert body["characterId"] == "han-seoyun"
    assert [c["chapterId"] for c in body["chapters"]] == [
        "FIRST_MEETING_CAFE",
        "FIRST_DATE_MUSICAL",
        "SOME_DATE_YAJANG",
    ]
    catalog = _store().list_characters()
    assert body == next(e for e in catalog if e["characterId"] == "han-seoyun")


def test_character_catalog_unknown_id_is_key_error() -> None:
    with pytest.raises(KeyError):
        _store().character_catalog("no-such-character")


def test_character_catalog_route_returns_one_pack(monkeypatch) -> None:
    payload = [
        {
            "characterId": "wang-dagyeong",
            "name": "왕다경",
            "tagline": "x",
            "chapters": [],
        }
    ]
    monkeypatch.setattr(app_module, "_store", _OneCharacterStub(payload))
    response = TestClient(app_module.app).get("/v1/characters/wang-dagyeong")
    assert response.status_code == 200
    assert response.json()["characterId"] == "wang-dagyeong"


def test_character_catalog_route_404(monkeypatch) -> None:
    monkeypatch.setattr(app_module, "_store", _OneCharacterStub([]))
    response = TestClient(app_module.app).get("/v1/characters/missing")
    assert response.status_code == 404
    assert response.json()["detail"]["error"]["code"] == "CHARACTER_NOT_FOUND"


def test_carryover_options_require_character_id() -> None:
    client = TestClient(app_module.app)
    missing = client.get("/v1/carryover-options", params={"chapterId": "FIRST_DATE_MUSICAL"})
    assert missing.status_code == 422
