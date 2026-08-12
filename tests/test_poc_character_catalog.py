"""§10.1 — `GET /v1/characters`가 돌려줄 카탈로그를 store가 조립한다.

quest 정의(콘텐츠)가 캐릭터 표시 문구와 챕터 **순서·number**를, 챕터 모듈 registry(코드)가
챕터 메타(`title`/`goal_summary`/`turn_limit`/`entry_stage`/`kernel_ready`)를 소유한다.
평가·테스트는 파일 adapter를 쓰므로(D6) 이 파일은 DB를 요구하지 않는다.
"""

from __future__ import annotations

from pathlib import Path

from relationship_quest_chat.adapters.content.file_source import FileContentSource
from relationship_quest_chat.domain.chapter.module_registry import chapter_module
from relationship_quest_chat.poc_api.service import PocRunStore
from tests.test_poc_live_generation import ScriptedPipeline, ScriptedPipelineFactory

REPO = Path(__file__).resolve().parents[1]


def _store() -> PocRunStore:
    """파일 콘텐츠 source 위의 store. provider client는 한 번도 만들지 않는다."""

    return PocRunStore(
        pipeline_factory=ScriptedPipelineFactory(ScriptedPipeline()),
        content_source=FileContentSource(REPO / "data"),
    )


def test_catalog_lists_authored_characters_in_deterministic_order() -> None:
    catalog = _store().list_characters()

    # 정렬 정본은 quest `display.order` 오름차순(없으면 characterId 사전순) —
    # `list_quests()`가 이미 그 순서로 돌려주고 `list_characters()`는 재정렬하지 않는다.
    assert [entry["characterId"] for entry in catalog] == ["han-seoyun", "wang-dagyeong"]
    assert [entry["name"] for entry in catalog] == ["한서윤", "왕다경"]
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
    """문구 정본은 백엔드 모듈 registry의 `title`/`goal_summary`다(§10.1).
    프론트가 쓰던 축약 문구("상호 호감 확인")는 폐기된다."""

    catalog = _store().list_characters()
    chapters = catalog[0]["chapters"]

    assert chapters[0] == {
        "chapterId": "FIRST_MEETING_CAFE",
        "number": 1,
        "title": "카페 첫 만남",
        "goal": "사용자가 뮤지컬 애프터를 신청하고 수락받는다",
        "turnLimit": 15,
        "entryStage": "STRANGER",
        "kernelReady": True,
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
