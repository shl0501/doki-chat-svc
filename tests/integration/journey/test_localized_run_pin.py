"""en으로 연 run은 en 캐릭터 버전을 스냅샷에 pin한다(migration 0026).

persona·name·tagline은 캐릭터 버전 payload에 실린다. 캐릭터 membership에 언어 축이
없던 동안에는 locale="en" run도 ko 캐릭터 버전을 골랐고, 영어 run이 한국어 persona로
말했다. 여기서는 발행부터 run 생성까지 실제 PostgreSQL을 관통시켜, 스냅샷 행이 그
언어의 (release, character_uid, locale, character_version_id)를 pin하는지 본다.
"""

from __future__ import annotations

import pytest
import sqlalchemy as sa

from relationship_quest_chat.adapters.storage.postgres.repository import (
    PostgresChapterRunRepository,
)
from relationship_quest_chat.application.chapter_runtime import ChapterRuntime
from relationship_quest_chat.content_cli.publish import publish
from relationship_quest_chat.ports.chapter_run_repository import NewRun
from tests.support.content import ACTIVE_CH1_UID, ACTIVE_CHARACTER_UID
from tests.support.content_tree import (
    LOCALE_FIXTURE_PERSONA_REVISION,
    build_multi_locale_tree,
)

pytestmark = pytest.mark.pg


def _open_run(repository, content, *, run_id: str, locale: str) -> None:
    runtime = ChapterRuntime()
    snapshot = runtime.start(
        run_id,
        contract=content.chapter.contract,
        assets=content.chapter.assets,
        initial_state=content.chapter.definition.initial_state,
    )
    repository.create_run(
        NewRun(
            run_id=run_id,
            user_id="locale-owner",
            character_uid=ACTIVE_CHARACTER_UID,
            chapter_uid=ACTIVE_CH1_UID,
            meeting_context=None,
            carryover_from_run_id=None,
            content=content,
            locale=locale,
        ),
        initial_snapshot=snapshot,
    )


def test_an_english_run_snapshots_the_english_character_version(
    pg_clean, pg_content_clean, tmp_path
) -> None:
    # 발행 게이트는 프롬프트 체인까지 저작된 트리만 통과시킨다(콘텐츠 존재 게이트).
    publish(
        data_dir=build_multi_locale_tree(tmp_path, localized_prompt_chain=True),
        engine=pg_clean,
    )
    repository = PostgresChapterRunRepository(pg_clean)
    content = repository.content_repository

    english = content.run_content(
        character_uid=ACTIVE_CHARACTER_UID, chapter_uid=ACTIVE_CH1_UID, locale="en"
    )
    korean = content.run_content(
        character_uid=ACTIVE_CHARACTER_UID, chapter_uid=ACTIVE_CH1_UID, locale="ko"
    )
    _open_run(repository, english, run_id="run-en", locale="en")

    with pg_clean.connect() as connection:
        row = (
            connection.execute(
                sa.text(
                    "SELECT locale, character_version_id, chapter_version_id "
                    "FROM runtime.run_content_snapshots WHERE run_id = 'run-en'"
                )
            )
            .mappings()
            .one()
        )

    assert row["locale"] == "en"
    assert row["character_version_id"] == english.ref.character_version_id
    assert row["character_version_id"] != korean.ref.character_version_id
    persisted = repository.load_run("run-en", user_id="locale-owner")
    assert persisted.locale == "en"
    assert persisted.content.character.persona.revision == LOCALE_FIXTURE_PERSONA_REVISION
