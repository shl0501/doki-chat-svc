from __future__ import annotations

from pathlib import Path

import pytest
import sqlalchemy as sa

from relationship_quest_chat.adapters.content.file_source import FileContentSource
from relationship_quest_chat.adapters.content.pg_source import PostgresContentSource
from relationship_quest_chat.adapters.storage.postgres.repository import (
    PostgresChapterRunRepository,
)
from relationship_quest_chat.adapters.storage.postgres.schema import metadata
from relationship_quest_chat.content_cli.publish import publish
from relationship_quest_chat.domain.content.resolvers import quest_for_character_uid
from tests.conftest import truncate_content_tables
from tests.content_contracts import ACTIVE_CH1_UID, ACTIVE_CHARACTER_UID
from tests.support.uid_run_store import UidRunStore as RunStore
from tests.test_poc_live_generation import ScriptedPipeline, ScriptedPipelineFactory

pytestmark = pytest.mark.pg

DATA = Path(__file__).parents[1] / "data"


def test_pg_run_dual_writes_and_reads_the_v2_pin_contract(pg_engine) -> None:
    tables = ", ".join(f'"{table.schema}"."{table.name}"' for table in metadata.sorted_tables)
    with pg_engine.begin() as conn:
        conn.execute(sa.text(f"TRUNCATE {tables} CASCADE"))
    truncate_content_tables(pg_engine)
    try:
        report = publish(data_dir=DATA, engine=pg_engine)
        source = PostgresContentSource(pg_engine)
        repository = PostgresChapterRunRepository(pg_engine, content_source=source)
        store = RunStore(
            pipeline_factory=ScriptedPipelineFactory(ScriptedPipeline()),
            content_source=source,
            repository=repository,
        )

        created = store.create(
            character_uid=ACTIVE_CHARACTER_UID,
            chapter_uid=ACTIVE_CH1_UID,
        )
        persisted = repository.load_run(created["runId"])

        # pointer-현행 quest revision에서 파생한다 — 다음 콘텐츠 재발급이 이 리터럴을
        # 다시 건드리지 않아도 되게 한다.
        expected_quest_revision = quest_for_character_uid(
            FileContentSource(DATA), ACTIVE_CHARACTER_UID
        ).quest_revision
        assert persisted.content_pin_version == 2
        assert persisted.content_release_id == report.release_id
        assert persisted.content_revisions["quest"] == expected_quest_revision
        # 활성 lee-seoyeon 챕터는 activity 슬롯이 없다 — 필수 pin은 번들로 검증한다.
        assert "split_prompt_bundle" in persisted.content_revisions
        assert set(persisted.generation_pins) == {"dialogue", "assessor", "final"}
        assert persisted.generation_pins["assessor"]["validator_rule_set_version"] == (
            "relationship-rules-v2"
        )

        with pg_engine.connect() as conn:
            content_count = conn.execute(
                sa.text("SELECT count(*) FROM runtime.run_content_pins WHERE run_id = :run_id"),
                {"run_id": created["runId"]},
            ).scalar_one()
            generation_count = conn.execute(
                sa.text("SELECT count(*) FROM runtime.run_generation_pins WHERE run_id = :run_id"),
                {"run_id": created["runId"]},
            ).scalar_one()
        assert content_count == len(persisted.content_revisions)
        assert generation_count == 3
    finally:
        with pg_engine.begin() as conn:
            conn.execute(sa.text(f"TRUNCATE {tables} CASCADE"))
        truncate_content_tables(pg_engine)


def test_prompt_frame_is_an_optional_v2_slot() -> None:
    from relationship_quest_chat.domain.content.run_pins import PIN_SLOT_KINDS, REQUIRED_V2_SLOTS

    assert PIN_SLOT_KINDS["prompt_frame"] == "prompt_frame"
    assert "prompt_frame" not in REQUIRED_V2_SLOTS
