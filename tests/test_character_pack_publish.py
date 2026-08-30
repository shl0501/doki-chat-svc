from __future__ import annotations

import json
from pathlib import Path
from uuid import UUID

import pytest
import sqlalchemy as sa

from relationship_quest_chat.adapters.content.file_source import FileContentSource
from relationship_quest_chat.adapters.content.pg_source import PostgresContentSource
from relationship_quest_chat.adapters.http.service import RunStore
from relationship_quest_chat.adapters.storage.postgres.repository import (
    PostgresChapterRunRepository,
)
from relationship_quest_chat.adapters.storage.postgres.schema import metadata
from relationship_quest_chat.content_cli.publish import (
    ImmutableContentChanged,
    publish,
    verify,
)
from relationship_quest_chat.domain.chapter.contract import TerminalActionType
from relationship_quest_chat.domain.content.character_pack import (
    CharacterPackValidationError,
    active_shared_prompt_frame_revision,
    resolve_character_pack,
)
from relationship_quest_chat.domain.content.resolvers import (
    quest_for_character_uid,
    resolve_quest_chapter,
)
from relationship_quest_chat.domain.relationship.models import Stage
from tests.support.character_pack_template import (
    TemplateCharacterIds,
    materialize_character_pack_template,
)

pytestmark = pytest.mark.pg

DATA = Path(__file__).parents[1] / "data"
THIRD_CHARACTER_IDS = TemplateCharacterIds(
    character_id="fixture-z-post-deployment-character",
    persona_revision="fixture-z-post-deployment-persona-r1",
    quest_revision="fixture-z-post-deployment-quest-r1",
    chapter_ids=(
        "FIXTURE_Z_FIRST_MEETING",
        "FIXTURE_Z_FIRST_DATE",
        "FIXTURE_Z_SOME_DATE",
    ),
    profile_revisions=(
        "fixture-z-first-meeting-profile-r1",
        "fixture-z-first-date-profile-r1",
        "fixture-z-some-date-profile-r1",
    ),
    chapter_definition_revisions=(
        "fixture-z-first-meeting-definition-r1",
        "fixture-z-first-date-definition-r1",
        "fixture-z-some-date-definition-r1",
    ),
    chapter_asset_revisions=(
        "fixture-z-first-meeting-asset-r1",
        "fixture-z-first-date-asset-r1",
        "fixture-z-some-date-asset-r1",
    ),
    character_uid=UUID("30000000-0000-4000-8000-000000000001"),
    chapter_uids=(
        UUID("30000000-0000-4000-8000-000000000101"),
        UUID("30000000-0000-4000-8000-000000000102"),
        UUID("30000000-0000-4000-8000-000000000103"),
    ),
)
V3_CHARACTER_UID = "b505a441-2f48-4616-9c87-d6a16589d7b5"
V3_CHAPTER_UIDS = (
    "495aea8d-fd46-474b-a1b3-62d718020e03",
    "e9558ae6-4120-4e5c-a683-9d578d428cf6",
    "75a6e87b-601b-4a5b-90bc-4dd8e71dd9d1",
)

OLD_RUN_PINS = {
    "quest": "lee-seoyeon-quest-v4",
    "persona": "lee-seoyeon-r6",
    "relationship_profile": "lee-seoyeon-first-meeting-cafe-r1",
    "chapter_definition": "lee-seoyeon-first-meeting-cafe-v3",
    "chapter_asset": "lee-seoyeon-first-meeting-cafe-context-r1",
    "split_prompt_bundle": "lee-seoyeon-first-meeting-cafe-r2",
    "dialogue_model_config": "dialogue-gemini-3-6-flash-native-minimal-v1",
    "assessor_model_config": "assessor-gemini-3-6-flash-low-v1",
    "final_model_config": "final-dialogue-gemini-3-6-flash-minimal-v1",
    "prompt_frame": "split-frame-r5-v9",
}

NEW_RUN_PINS = {
    "quest": "fixture-z-post-deployment-quest-r1",
    "persona": "fixture-z-post-deployment-persona-r1",
    "relationship_profile": "fixture-z-first-meeting-profile-r1",
    "chapter_definition": "fixture-z-first-meeting-definition-r1",
    "chapter_asset": "fixture-z-first-meeting-asset-r1",
    "scene_activity": "musical-v1",
    "terminal_activity": "musical-v1",
    "prerequisite_activity": "musical-v1",
    "split_prompt_bundle": "first-meeting-generic-r5-v10",
    "dialogue_model_config": "dialogue-gemini-3-6-flash-native-minimal-v1",
    "assessor_model_config": "assessor-gemini-3-6-flash-low-v1",
    "final_model_config": "final-dialogue-gemini-3-6-flash-minimal-v1",
    "prompt_frame": "split-frame-r5-v9",
}


def _release_head_and_definition_count(engine) -> tuple[str, int]:
    with engine.connect() as conn:
        release_id = conn.execute(
            sa.text("SELECT release_id FROM content.content_release_head WHERE singleton = 1")
        ).scalar_one()
        definition_count = conn.execute(
            sa.text("SELECT count(*) FROM content.content_definitions")
        ).scalar_one()
    return release_id, definition_count


def _write_json(path: Path, payload: dict) -> None:
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def _materialize_v3_pack(tmp_path: Path) -> tuple[FileContentSource, Path]:
    data_root = materialize_character_pack_template(tmp_path, ids=THIRD_CHARACTER_IDS)
    quest_path = data_root / "quests" / f"{THIRD_CHARACTER_IDS.quest_revision}.json"
    quest = json.loads(quest_path.read_text(encoding="utf-8"))
    quest["schemaVersion"] = "character-quest-v3"
    quest["characterUid"] = V3_CHARACTER_UID
    quest["characterId"] = quest.pop("characterSlug")
    for binding, chapter_uid, chapter_id in zip(
        quest["chapters"], V3_CHAPTER_UIDS, THIRD_CHARACTER_IDS.chapter_ids, strict=True
    ):
        binding["chapterUid"] = chapter_uid
        binding["chapterId"] = binding.pop("chapterSlug")
        assert binding["chapterId"] == chapter_id
    _write_json(quest_path, quest)
    return FileContentSource(data_root), quest_path


@pytest.fixture()
def pg_character_pack_clean(pg_content_clean):
    """Nest runtime cleanup inside content cleanup to preserve release-pin FKs."""

    tables = ", ".join(
        f'"{table.schema}"."{table.name}"' for table in metadata.sorted_tables
    )
    with pg_content_clean.begin() as conn:
        conn.execute(sa.text(f"TRUNCATE {tables} CASCADE"))
    yield pg_content_clean
    with pg_content_clean.begin() as conn:
        conn.execute(sa.text(f"TRUNCATE {tables} CASCADE"))


def test_pack_rejects_quest_v3(tmp_path: Path) -> None:
    source, _ = _materialize_v3_pack(tmp_path)

    with pytest.raises(CharacterPackValidationError, match="schemaVersion"):
        resolve_character_pack(
            source,
            THIRD_CHARACTER_IDS.quest_revision,
            "split-frame-r5-v9",
        )


def test_pack_rejects_quest_v3_without_character_uid(tmp_path: Path) -> None:
    source, quest_path = _materialize_v3_pack(tmp_path)
    quest = json.loads(quest_path.read_text(encoding="utf-8"))
    del quest["characterUid"]
    _write_json(quest_path, quest)

    with pytest.raises(CharacterPackValidationError):
        resolve_character_pack(
            source,
            THIRD_CHARACTER_IDS.quest_revision,
            "split-frame-r5-v9",
        )


def test_post_deployment_publish_preserves_old_runs_and_is_atomic(
    pg_character_pack_clean, tmp_path: Path
) -> None:
    from tests.test_poc_live_generation import ScriptedPipeline, ScriptedPipelineFactory

    engine = pg_character_pack_clean
    first = publish(data_dir=DATA, engine=engine)
    old_source = PostgresContentSource(engine)
    old_quest_revision, old_pointer_release = old_source.pointer_with_release(
        "quest", "lee-seoyeon"
    )
    assert old_quest_revision == OLD_RUN_PINS["quest"]
    assert old_pointer_release == first.release_id

    repository = PostgresChapterRunRepository(engine)
    store = RunStore(
        pipeline_factory=ScriptedPipelineFactory(ScriptedPipeline()),
        repository=repository,
        content_source=old_source,
    )
    created = store.create(
        character_id="lee-seoyeon",
        chapter_id="LEE_SEOYEON_FIRST_MEETING_CAFE",
        run_id="run_task_4_old_release",
    )
    old_run = repository.load_run(created["runId"])
    assert old_run.content_release_id == old_pointer_release
    assert dict(old_run.content_revisions) == OLD_RUN_PINS

    expanded = materialize_character_pack_template(tmp_path, ids=THIRD_CHARACTER_IDS)
    expanded_source = FileContentSource(expanded)
    closure = resolve_character_pack(
        expanded_source,
        THIRD_CHARACTER_IDS.quest_revision,
        active_shared_prompt_frame_revision(expanded_source),
    )
    assert closure.character_uid == THIRD_CHARACTER_IDS.character_uid

    second = publish(data_dir=expanded, engine=engine)

    assert second.release_id != first.release_id
    assert verify(data_dir=expanded, engine=engine) == ()
    new_source = PostgresContentSource(engine)
    assert new_source.pointer("quest", str(THIRD_CHARACTER_IDS.character_uid)) == (
        THIRD_CHARACTER_IDS.quest_revision
    )
    assert new_source.pointer_with_release(
        "quest", str(THIRD_CHARACTER_IDS.character_uid)
    )[1] == second.release_id

    quest = quest_for_character_uid(new_source, THIRD_CHARACTER_IDS.character_uid)
    resolved_chapters = tuple(
        resolve_quest_chapter(new_source, quest, chapter_id)
        for chapter_id in THIRD_CHARACTER_IDS.chapter_uids
    )
    assert tuple(content.contract.entry_stage for content in resolved_chapters) == (
        Stage.STRANGER,
        Stage.ACQUAINTANCE,
        Stage.FLIRTING,
    )
    assert tuple(content.contract.terminal_action for content in resolved_chapters) == (
        TerminalActionType.USER_PROPOSE_ACTIVITY,
        TerminalActionType.USER_CONFIRM_MUTUAL_INTEREST,
        TerminalActionType.USER_CONFESS,
    )

    new_repository = PostgresChapterRunRepository(engine, content_source=new_source)
    new_store = RunStore(
        pipeline_factory=ScriptedPipelineFactory(ScriptedPipeline()),
        repository=new_repository,
        content_source=new_source,
    )
    catalog = new_store.character_catalog(THIRD_CHARACTER_IDS.character_id)
    assert catalog["characterId"] == THIRD_CHARACTER_IDS.character_id
    assert [chapter["chapterId"] for chapter in catalog["chapters"]] == list(
        THIRD_CHARACTER_IDS.chapter_ids
    )
    assert [chapter["number"] for chapter in catalog["chapters"]] == [1, 2, 3]

    new_created = new_store.create(
        character_id=THIRD_CHARACTER_IDS.character_id,
        chapter_id=THIRD_CHARACTER_IDS.chapter_ids[0],
        run_id="run_task_4_new_release",
    )
    new_run = new_repository.load_run(new_created["runId"])
    assert new_run.character_id == THIRD_CHARACTER_IDS.character_id
    assert new_run.chapter_id == THIRD_CHARACTER_IDS.chapter_ids[0]
    assert new_run.content_release_id == second.release_id
    assert dict(new_run.content_revisions) == NEW_RUN_PINS

    reloaded = PostgresChapterRunRepository(
        engine, content_source=new_source
    ).load_run(created["runId"])
    assert reloaded.content_release_id == old_pointer_release
    assert reloaded.content_release_id != second.release_id
    assert dict(reloaded.content_revisions) == OLD_RUN_PINS

    repeat = publish(data_dir=expanded, engine=engine)
    assert repeat.release_id == second.release_id
    assert repeat.pointers_updated == 0

    before_failed_publish = _release_head_and_definition_count(engine)
    earlier_persona_revision = "fixture-a-rollback-probe-r1"
    synthetic_persona_path = (
        expanded / "personas" / f"{THIRD_CHARACTER_IDS.persona_revision}.json"
    )
    earlier_persona = json.loads(synthetic_persona_path.read_text(encoding="utf-8"))
    earlier_persona["personaId"] = "fixture-a-rollback-probe"
    earlier_persona["revision"] = earlier_persona_revision
    _write_json(
        expanded / "personas" / f"{earlier_persona_revision}.json",
        earlier_persona,
    )
    drifted_persona = json.loads(synthetic_persona_path.read_text(encoding="utf-8"))
    drifted_persona["displayName"] = "immutable byte drift"
    _write_json(synthetic_persona_path, drifted_persona)

    with pytest.raises(
        ImmutableContentChanged, match=THIRD_CHARACTER_IDS.persona_revision
    ):
        publish(data_dir=expanded, engine=engine)

    assert _release_head_and_definition_count(engine) == before_failed_publish
    with engine.connect() as conn:
        assert conn.execute(
            sa.text(
                "SELECT count(*) FROM content.content_definitions "
                "WHERE kind = 'persona' AND revision = :revision"
            ),
            {"revision": earlier_persona_revision},
        ).scalar_one() == 0
