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
    active_persona_revision,
)
from tests.support.http_app import LOCAL_ENV, install_app
from tests.support.paths import DATA_DIR
from tests.support.scripted_pipeline import ScriptedPipeline, ScriptedPipelineFactory

pytestmark = pytest.mark.pg


def test_real_pack_creates_english_and_japanese_runs(pg_clean, pg_content_clean, monkeypatch):
    publish(data_dir=DATA_DIR, engine=pg_clean)
    verify(data_dir=DATA_DIR, engine=pg_clean, locale="en")
    verify(data_dir=DATA_DIR, engine=pg_clean, locale="ja")
    repository = PostgresChapterRunRepository(pg_clean)
    store = RunStore(
        repository=repository,
        content_repository=repository.content_repository,
        pipeline_factory=ScriptedPipelineFactory(ScriptedPipeline()),
    )
    client = install_app(monkeypatch, store=store, env=LOCAL_ENV)
    # 같은 사용자·챕터에는 열린 run이 하나뿐이라 언어마다 다른 캐릭터로 연다.
    cases = (
        (ACTIVE_CHARACTER_UID, ACTIVE_CH1_UID, "en", "Lee Seoyeon"),
        (OTHER_ACTIVE_CHARACTER_UID, OTHER_ACTIVE_CH1_UID, "ja", "イ・ハウン"),
    )
    for character_uid, chapter_uid, locale, display_name in cases:
        response = client.post(
            "/v1/runs",
            json={
                "characterUid": str(character_uid),
                "chapterUid": str(chapter_uid),
                "locale": locale,
            },
        )
        assert response.status_code == 200, response.text
        run_id = response.json()["runId"]
        persisted = repository.load_run(run_id, user_id=DEFAULT_LOCAL_USER_ID)
        assert persisted.locale == locale
        assert persisted.content.character.persona.display_name == display_name
        opening = persisted.content.chapter.definition.opening
        assert opening is not None and opening.text
        assert re.search("[가-힣]", opening.text) is None
        assert persisted.content.character.persona.revision == active_persona_revision(
            character_uid, locale
        )
    catalog = client.get("/v1/characters").json()
    locales = {row["characterUid"]: row["availableLocales"] for row in catalog["items"]}
    # 활성 다섯 명 전원이 세 언어를 제공한다. 미제공 언어 거절은 합성 팩 테스트가 본다.
    assert all(value == ["en", "ja", "ko"] for value in locales.values()), locales
