"""열린 run의 언어 전환이 snapshot pin과 run 행을 한 트랜잭션으로 갈아 끼우는지(PostgreSQL)."""

from __future__ import annotations

import pytest
import sqlalchemy as sa

from relationship_quest_chat.adapters.storage.postgres.repository import (
    PostgresChapterRunRepository,
)
from relationship_quest_chat.application.chapter_runtime import ChapterRuntime
from relationship_quest_chat.content_cli.publish import publish
from relationship_quest_chat.ports.chapter_run_repository import (
    NewRun,
    RunLocaleSwitchBusy,
    RunLocaleSwitchRejected,
)
from tests.support.content import ACTIVE_CH1_UID, ACTIVE_CHARACTER_UID
from tests.support.content_tree import build_multi_locale_tree

pytestmark = pytest.mark.pg

OWNER = "locale-switch-owner"


def _open_ko_run(repository, content, run_id: str) -> None:
    snapshot = ChapterRuntime().start(
        run_id,
        contract=content.chapter.contract,
        assets=content.chapter.assets,
        initial_state=content.chapter.definition.initial_state,
    )
    repository.create_run(
        NewRun(
            run_id=run_id,
            user_id=OWNER,
            character_uid=ACTIVE_CHARACTER_UID,
            chapter_uid=ACTIVE_CH1_UID,
            meeting_context=None,
            carryover_from_run_id=None,
            content=content,
            voice_id="voice-ko",
            locale="ko",
        ),
        initial_snapshot=snapshot,
    )


def _contents(repository):
    content = repository.content_repository
    korean = content.run_content(
        character_uid=ACTIVE_CHARACTER_UID, chapter_uid=ACTIVE_CH1_UID, locale="ko"
    )
    english = content.run_content(
        character_uid=ACTIVE_CHARACTER_UID, chapter_uid=ACTIVE_CH1_UID, locale="en"
    )
    return korean, english


def test_switch_repins_snapshot_and_run_in_place(pg_clean, pg_content_clean, tmp_path) -> None:
    publish(
        data_dir=build_multi_locale_tree(tmp_path, localized_prompt_chain=True),
        engine=pg_clean,
    )
    repository = PostgresChapterRunRepository(pg_clean)
    korean, english = _contents(repository)
    _open_ko_run(repository, korean, "run-switch")

    persisted = repository.switch_run_locale(
        "run-switch",
        user_id=OWNER,
        expected_ref=korean.ref,
        content=english,
        locale="en",
        voice_id="voice-en",
    )

    assert persisted.locale == "en"
    assert persisted.voice_id == "voice-en"
    assert persisted.content.ref == english.ref
    with pg_clean.connect() as connection:
        row = connection.execute(
            sa.text(
                "SELECT s.locale, s.character_version_id, s.chapter_version_id, r.locale, "
                "r.voice_id, r.state_version FROM runtime.run_content_snapshots s "
                "JOIN runtime.chapter_runs r ON r.id = s.run_id WHERE s.run_id = 'run-switch'"
            )
        ).one()
    assert row[0] == "en" and row[3] == "en" and row[4] == "voice-en"
    assert (row[1], row[2]) == (
        english.ref.character_version_id,
        english.ref.chapter_version_id,
    )
    # 같은 run: 낙관 잠금 카운터는 대화·전이의 것이고 언어 전환이 건드리지 않는다.
    assert row[5] == 0

    # 이미 바뀐 pin을 옛 기대값으로 다시 바꾸려 하면 거절한다(동시 전환).
    with pytest.raises(RunLocaleSwitchRejected):
        repository.switch_run_locale(
            "run-switch",
            user_id=OWNER,
            expected_ref=korean.ref,
            content=korean,
            locale="ko",
            voice_id="voice-ko",
        )


def test_unassessed_turn_keeps_the_old_pins(pg_clean, pg_content_clean, tmp_path) -> None:
    publish(
        data_dir=build_multi_locale_tree(tmp_path, localized_prompt_chain=True),
        engine=pg_clean,
    )
    repository = PostgresChapterRunRepository(pg_clean)
    korean, english = _contents(repository)
    _open_ko_run(repository, korean, "run-busy")
    with pg_clean.begin() as connection:
        connection.execute(
            sa.text("UPDATE runtime.chapter_runs SET current_turn_no = 1 WHERE id = 'run-busy'")
        )

    with pytest.raises(RunLocaleSwitchBusy):
        repository.switch_run_locale(
            "run-busy",
            user_id=OWNER,
            expected_ref=korean.ref,
            content=english,
            locale="en",
            voice_id=None,
        )
    assert repository.load_run("run-busy", user_id=OWNER).locale == "ko"
