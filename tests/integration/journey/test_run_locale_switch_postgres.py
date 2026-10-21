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


def _open_run(repository, content, run_id: str, *, locale: str, owner: str = OWNER) -> None:
    snapshot = ChapterRuntime().start(
        run_id,
        contract=content.chapter.contract,
        assets=content.chapter.assets,
        initial_state=content.chapter.definition.initial_state,
    )
    repository.create_run(
        NewRun(
            run_id=run_id,
            user_id=owner,
            character_uid=ACTIVE_CHARACTER_UID,
            chapter_uid=ACTIVE_CH1_UID,
            meeting_context=None,
            carryover_from_run_id=None,
            content=content,
            voice_id=f"voice-{locale}",
            locale=locale,
        ),
        initial_snapshot=snapshot,
    )


def test_turn_preparation_reads_the_pinned_locale_content(
    pg_clean, pg_content_clean, tmp_path
) -> None:
    """en run 의 일반 턴 프롬프트는 run 이 pin 한 en 사본으로 조립된다.

    캐릭터·챕터 UID 로 콘텐츠를 다시 고르면 언어 기본값(ko)이 끼어들어 pin 과 어긋나고,
    en·ja·hi·es run 은 접수 뒤 모델 호출 전에 ContentReleaseInvalid 로 끝났다(dev 2026-10-22).
    """
    from relationship_quest_chat.application.dialogue import PipelineTextGenerator
    from relationship_quest_chat.domain.turn_output import GenerationExecutionMode

    publish(
        data_dir=build_multi_locale_tree(tmp_path, localized_prompt_chain=True),
        engine=pg_clean,
    )
    repository = PostgresChapterRunRepository(pg_clean)
    korean, english = _contents(repository)
    assert korean.ref != english.ref
    # 한 사용자는 캐릭터당 열린 run 하나다 — 두 언어는 다른 주인으로 연다.
    _open_run(repository, english, "run-en", locale="en", owner=f"{OWNER}-en")
    _open_run(repository, korean, "run-ko", locale="ko", owner=f"{OWNER}-ko")

    made: list[object] = []

    class Factory:
        user_display_name = "display"

        def make(self, *, content, background):
            made.append(content.ref)
            return object()

    generator = PipelineTextGenerator(repository, Factory())
    for run_id, expected in (("run-en", english), ("run-ko", korean)):
        started = repository.start_generation_attempt(
            run_id,
            f"{run_id}-line",
            "hello there",
            execution_mode=GenerationExecutionMode.INLINE,
            tts_client_id=None,
            lease_seconds=30,
        )
        state, _pipeline, persona, prompt = generator._prepare_execution(started.job)
        assert state.content_ref == expected.ref
        assert made[-1] == expected.ref
        assert persona == expected.character.persona
        assert prompt.observation_locale == ("en" if run_id == "run-en" else "ko")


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
