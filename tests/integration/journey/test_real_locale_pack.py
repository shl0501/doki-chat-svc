"""실제 locale 팩의 발행 → HTTP run 생성 → DB 재수화 계약."""

from __future__ import annotations

import re

import pytest

from relationship_quest_chat.adapters.http.service import RunStore
from relationship_quest_chat.adapters.storage.postgres.repository import (
    PostgresChapterRunRepository,
)
from relationship_quest_chat.content_cli.loader import load_data_tree
from relationship_quest_chat.content_cli.publish import publish, verify
from tests.support.active_content import active_persona_revision, active_quest_revisions
from tests.support.content import (
    ACTIVE_CH1_UID,
    ACTIVE_CHARACTER_UID,
)
from tests.support.http_app import LOCAL_ENV, install_app
from tests.support.paths import DATA_DIR
from tests.support.scripted_pipeline import ScriptedPipeline, ScriptedPipelineFactory

pytestmark = pytest.mark.pg


def test_real_pack_creates_and_rehydrates_each_localized_run(
    pg_clean, pg_content_clean, monkeypatch
):
    publish(data_dir=DATA_DIR, engine=pg_clean)
    active_locales = load_data_tree(DATA_DIR).locales
    for locale in active_locales:
        verify(data_dir=DATA_DIR, engine=pg_clean, locale=locale)
    repository = PostgresChapterRunRepository(pg_clean)
    store = RunStore(
        repository=repository,
        content_repository=repository.content_repository,
        pipeline_factory=ScriptedPipelineFactory(ScriptedPipeline()),
    )
    client = install_app(monkeypatch, store=store, env=LOCAL_ENV)
    # 사용자마다 열린 run을 분리해 같은 캐릭터·챕터의 언어 pin을 비교한다.
    for locale in active_locales:
        if locale == "ko":
            continue
        character_uid, chapter_uid = ACTIVE_CHARACTER_UID, ACTIVE_CH1_UID
        user_id = f"locale-probe-{locale}"
        response = client.post(
            "/v1/runs",
            headers={"X-User-Id": user_id},
            json={
                "characterUid": str(character_uid),
                "chapterUid": str(chapter_uid),
                "locale": locale,
            },
        )
        assert response.status_code == 200, response.text
        run_id = response.json()["runId"]
        persisted = repository.load_run(run_id, user_id=user_id)
        assert persisted.locale == locale
        display_name = persisted.content.character.persona.display_name
        assert display_name and re.search("[가-힣]", display_name) is None
        opening = persisted.content.chapter.definition.opening
        assert opening is not None and opening.text
        assert re.search("[가-힣]", opening.text) is None
        assert persisted.content.character.persona.revision == active_persona_revision(
            character_uid, locale=locale
        )
    catalog = client.get("/v1/characters").json()
    locales = {row["characterUid"]: row["availableLocales"] for row in catalog["items"]}
    # 카탈로그 언어는 포인터 매니페스트의 ACTIVE quest 언어와 같아야 한다. 미제공 언어
    # 거절은 합성 팩 테스트(tests/adapters/http/test_exception_system.py)가 본다.
    expected: dict[str, list[str]] = {}
    for locale in active_locales:
        for character_uid in active_quest_revisions(locale=locale):
            expected.setdefault(character_uid, []).append(locale)
    assert locales == expected
