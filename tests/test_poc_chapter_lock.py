"""챕터 잠금은 create 경로에서 서버가 집행한다.

선행 챕터 PASS 없이 후속 챕터를 여는 것은 carryover를 고르지 않은 경우에도
거절해야 한다. 잠금이 풀린 뒤에는 canonical playthrough에 이어 붙이며 선행 PASS
archive를 복원한다.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from relationship_quest_chat.adapters.http import app as app_module
from relationship_quest_chat.adapters.http.service import CHAPTER_LOCKED, PocRunStore
from tests.test_poc_carryover_lineage import _pass_ch1_run, _store_for_ch1_pass
from tests.test_poc_live_generation import ScriptedPipeline, ScriptedPipelineFactory


def test_create_rejects_later_chapter_when_predecessors_are_not_cleared() -> None:
    store = PocRunStore(pipeline_factory=ScriptedPipelineFactory(ScriptedPipeline()))

    with pytest.raises(ValueError, match="locked"):
        store.create(character_id="han-seoyun", chapter_id="SOME_DATE_YAJANG")


def test_create_rejects_chapter_two_without_a_cleared_chapter_one() -> None:
    store = PocRunStore(pipeline_factory=ScriptedPipelineFactory(ScriptedPipeline()))

    with pytest.raises(ValueError, match="locked"):
        store.create(character_id="han-seoyun", chapter_id="FIRST_DATE_MUSICAL")


def test_create_allows_chapter_one_with_no_history() -> None:
    store = PocRunStore(pipeline_factory=ScriptedPipelineFactory(ScriptedPipeline()))

    run = store.create(character_id="han-seoyun", chapter_id="FIRST_MEETING_CAFE")

    assert run["chapterId"] == "FIRST_MEETING_CAFE"
    assert run["chapter"]["status"] == "ACTIVE"


def test_create_joins_canonical_playthrough_once_unlocked() -> None:
    store = _store_for_ch1_pass()
    ch1 = _pass_ch1_run(store)

    ch2 = store.create(character_id="han-seoyun", chapter_id="FIRST_DATE_MUSICAL")

    rec = store._runs[ch2["runId"]]
    assert [archive.chapter_id for archive in rec.prior_archives] == [
        "FIRST_MEETING_CAFE"
    ]
    assert rec.quest_session_id == store._runs[ch1["runId"]].quest_session_id
    assert rec.carryover_from_run_id is None


def test_http_create_rejects_locked_chapter(monkeypatch) -> None:
    store = PocRunStore(pipeline_factory=ScriptedPipelineFactory(ScriptedPipeline()))
    monkeypatch.setattr(app_module, "_store", store)
    client = TestClient(app_module.app)

    response = client.post(
        "/v1/runs",
        json={"characterId": "han-seoyun", "chapterId": "SOME_DATE_YAJANG"},
    )

    assert response.status_code == 400
    error = response.json()["detail"]["error"]
    assert error["code"] == "BAD_REQUEST"
    assert error["message"] == CHAPTER_LOCKED
