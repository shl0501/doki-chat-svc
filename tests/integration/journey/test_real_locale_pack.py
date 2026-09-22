"""실제 locale 팩의 발행 → HTTP run 생성 → DB 재수화 계약."""

from __future__ import annotations

import re

import pytest

from relationship_quest_chat.adapters.http.service import DEFAULT_LOCAL_USER_ID, RunStore
from relationship_quest_chat.adapters.storage.postgres.repository import (
    PostgresChapterRunRepository,
)
from relationship_quest_chat.content_cli.publish import publish, verify
from tests.support.content import (
    ACTIVE_CH1_UID,
    ACTIVE_CHARACTER_UID,
    OTHER_ACTIVE_CH1_UID,
    OTHER_ACTIVE_CHARACTER_UID,
)
from tests.support.http_app import LOCAL_ENV, install_app
from tests.support.paths import DATA_DIR
from tests.support.scripted_pipeline import ScriptedPipeline, ScriptedPipelineFactory

pytestmark = pytest.mark.pg


def test_real_pack_creates_english_run_and_rejects_unpublished_locales(
    pg_clean, pg_content_clean, monkeypatch
):
    publish(data_dir=DATA_DIR, engine=pg_clean)
    verify(data_dir=DATA_DIR, engine=pg_clean, locale="en")
    repository = PostgresChapterRunRepository(pg_clean)
    store = RunStore(
        repository=repository,
        content_repository=repository.content_repository,
        pipeline_factory=ScriptedPipelineFactory(ScriptedPipeline()),
    )
    client = install_app(monkeypatch, store=store, env=LOCAL_ENV)
    body = {
        "characterUid": str(ACTIVE_CHARACTER_UID),
        "chapterUid": str(ACTIVE_CH1_UID),
        "locale": "en",
    }
    response = client.post("/v1/runs", json=body)
    assert response.status_code == 200, response.text
    run_id = response.json()["runId"]
    persisted = repository.load_run(run_id, user_id=DEFAULT_LOCAL_USER_ID)
    assert persisted.locale == "en"
    assert persisted.content.character.persona.display_name == "Lee Seoyeon"
    opening = persisted.content.chapter.definition.opening
    assert opening is not None and opening.text
    assert re.search("[가-힣]", opening.text) is None
    assert persisted.content.character.persona.revision == "lee-seoyeon-en-r4"
    for request in [
        {**body, "locale": "ja"},
        {
            **body,
            "characterUid": str(OTHER_ACTIVE_CHARACTER_UID),
            "chapterUid": str(OTHER_ACTIVE_CH1_UID),
        },
    ]:
        failure = client.post("/v1/runs", json=request)
        assert failure.status_code == 409, failure.text
        assert failure.json()["detail"]["error"]["code"] == "LOCALE_NOT_AVAILABLE"
    catalog = client.get("/v1/characters").json()
    locales = {row["characterUid"]: row["availableLocales"] for row in catalog["items"]}
    assert locales[str(ACTIVE_CHARACTER_UID)] == ["en", "ko"]
    assert locales[str(OTHER_ACTIVE_CHARACTER_UID)] == ["ko"]
