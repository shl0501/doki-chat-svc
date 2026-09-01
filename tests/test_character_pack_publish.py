from __future__ import annotations

import json
import shutil
from pathlib import Path
from uuid import UUID

import pytest
import sqlalchemy as sa

from relationship_quest_chat.adapters.content.file_source import FileContentSource
from relationship_quest_chat.adapters.content.pg_source import PostgresContentSource
from relationship_quest_chat.adapters.storage.postgres.content_schema import (
    content_definitions,
    content_pointers,
    content_release_definitions,
    content_release_head,
    content_release_pointers,
    content_releases,
)
from relationship_quest_chat.adapters.storage.postgres.schema import metadata
from relationship_quest_chat.content_cli.bump import apply_bump, plan_bump
from relationship_quest_chat.content_cli.loader import load_data_tree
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
    list_quests,
    quest_for_character_uid,
    resolve_quest_chapter,
)
from relationship_quest_chat.domain.relationship.models import Stage
from tests.support.character_pack_template import (
    TemplateCharacterIds,
    materialize_character_pack_template,
)
from tests.test_content_bump import (
    ACTIVE_CHARACTER_UIDS,
    LEGACY_ACTIVE_QUESTS,
    materialize_legacy_slug_release,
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


def _seed_historical_slug_release(engine, data_dir: Path) -> str:
    """Insert the one pre-UID release into an empty disposable test database."""

    tree = load_data_tree(data_dir)
    release_id = "release-historical-slug-fixture"
    pointer_rows = [
        {"kind": kind, "key": key, "state": "ACTIVE", "revision": revision}
        for kind, key, revision in tree.pointers
    ] + [
        {"kind": kind, "key": key, "state": "RETIRED", "revision": None}
        for kind, key in tree.retired_pointers
    ]
    with engine.begin() as connection:
        connection.execute(
            sa.insert(content_definitions),
            [
                {
                    "kind": item.kind,
                    "revision": item.revision,
                    "content": item.content_text,
                    "content_hash": item.content_hash,
                }
                for item in tree.definitions
            ],
        )
        connection.execute(
            sa.insert(content_releases).values(
                id=release_id,
                previous_release_id=None,
                manifest_hash="0" * 64,
                published_by="historical-test-fixture",
            )
        )
        connection.execute(
            sa.insert(content_release_definitions),
            [
                {
                    "release_id": release_id,
                    "kind": item.kind,
                    "revision": item.revision,
                }
                for item in tree.definitions
            ],
        )
        connection.execute(
            sa.insert(content_release_pointers),
            [{"release_id": release_id, **row} for row in pointer_rows],
        )
        connection.execute(
            sa.insert(content_pointers),
            [
                {**row, "updated_by_release_id": release_id}
                for row in pointer_rows
            ],
        )
        connection.execute(
            sa.insert(content_release_head).values(singleton=1, release_id=release_id)
        )
    return release_id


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


def test_post_deployment_publish_uses_uid_pointers_and_is_atomic(
    pg_character_pack_clean, tmp_path: Path
) -> None:
    engine = pg_character_pack_clean
    first = publish(data_dir=DATA, engine=engine)
    old_source = PostgresContentSource(engine)
    old_quest_revision, old_pointer_release = old_source.pointer_with_release(
        "quest", "c6fca6ba-406f-4ec2-a3dd-9677f7215dfe"
    )
    assert old_quest_revision == "lee-seoyeon-quest-v5"
    assert old_pointer_release == first.release_id

    expanded = materialize_character_pack_template(tmp_path, ids=THIRD_CHARACTER_IDS)
    expanded_source = FileContentSource(expanded)
    closure = resolve_character_pack(
        expanded_source,
        THIRD_CHARACTER_IDS.quest_revision,
        active_shared_prompt_frame_revision(expanded_source),
    )
    assert closure.character_uid == THIRD_CHARACTER_IDS.character_uid
    assert closure.chapter_uids == THIRD_CHARACTER_IDS.chapter_uids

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


def test_slug_key_release_transitions_to_retired_history_and_active_uid_pointers(
    pg_content_clean, tmp_path: Path
) -> None:
    legacy = materialize_legacy_slug_release(tmp_path)
    first_release_id = _seed_historical_slug_release(pg_content_clean, legacy)
    apply_bump(plan_bump(legacy, uid_canonical=True), legacy)
    second = publish(data_dir=legacy, engine=pg_content_clean)

    assert first_release_id != second.release_id
    with pg_content_clean.connect() as connection:
        current = {
            (row.key, row.state, row.revision)
            for row in connection.execute(
                sa.text(
                    "SELECT key, state, revision FROM content.content_pointers "
                    "WHERE kind = 'quest'"
                )
            )
        }
        first_snapshot = {
            (row.key, row.state, row.revision)
            for row in connection.execute(
                sa.text(
                    "SELECT key, state, revision FROM content.content_release_pointers "
                    "WHERE release_id = :release_id AND kind = 'quest'"
                ),
                {"release_id": first_release_id},
            )
        }
    for slug, (revision, _generated) in LEGACY_ACTIVE_QUESTS.items():
        assert (slug, "ACTIVE", revision) in first_snapshot
        assert (slug, "RETIRED", None) in current
    assert {
        key for key, state, _revision in current if state == "ACTIVE"
    } == ACTIVE_CHARACTER_UIDS


@pytest.mark.parametrize("slug_variant", ("omitted", "null", "duplicate", "changed"))
def test_publish_accepts_all_active_quest_slug_variants(
    pg_content_clean, tmp_path: Path, slug_variant: str
) -> None:
    root = tmp_path / "data"
    shutil.copytree(DATA, root)
    manifest = json.loads(
        (root / "pointers" / "content-pointers-v1.json").read_text(encoding="utf-8")
    )
    revisions = [
        item["revision"]
        for item in manifest["pointers"]
        if item["kind"] == "quest" and item["state"] == "ACTIVE"
    ]
    for index, revision in enumerate(revisions):
        path = root / "quests" / f"{revision}.json"
        payload = json.loads(path.read_text(encoding="utf-8"))
        if slug_variant == "omitted":
            payload.pop("characterSlug", None)
            for binding in payload["chapters"]:
                binding.pop("chapterSlug", None)
        elif slug_variant == "null":
            payload["characterSlug"] = None
            for binding in payload["chapters"]:
                binding["chapterSlug"] = None
        elif slug_variant == "duplicate":
            payload["characterSlug"] = "duplicate"
            for binding in payload["chapters"]:
                binding["chapterSlug"] = "duplicate"
        else:
            payload["characterSlug"] = f"changed-{index}"
            for chapter_index, binding in enumerate(payload["chapters"]):
                binding["chapterSlug"] = f"changed-{index}-{chapter_index}"
        _write_json(path, payload)

    baseline_source = FileContentSource(DATA)
    baseline_quests = list_quests(baseline_source)
    expected_identity_and_revisions = tuple(
        (
            quest.character_uid,
            quest.persona_revision,
            tuple(
                (
                    binding.chapter_uid,
                    binding.chapter_revision,
                    binding.profile_revision,
                    resolve_quest_chapter(
                        baseline_source, quest, binding.chapter_uid
                    ).definition.scene.chapter_asset_revision,
                )
                for binding in quest.chapters
                if binding.chapter_uid is not None
            ),
        )
        for quest in baseline_quests
    )

    report = publish(data_dir=root, engine=pg_content_clean)
    assert report.release_id is not None
    published_source = PostgresContentSource(pg_content_clean)
    assert published_source.list_pointers("quest") == tuple(
        sorted(
            (
                item["key"],
                item["revision"],
            )
            for item in manifest["pointers"]
            if item["kind"] == "quest" and item["state"] == "ACTIVE"
        )
    )
    published_quests = list_quests(published_source)
    assert tuple(quest.character_uid for quest in published_quests) == tuple(
        quest.character_uid for quest in baseline_quests
    )
    assert tuple(
        (
            quest.character_uid,
            quest.persona_revision,
            tuple(
                (
                    binding.chapter_uid,
                    binding.chapter_revision,
                    binding.profile_revision,
                    resolve_quest_chapter(
                        published_source, quest, binding.chapter_uid
                    ).definition.scene.chapter_asset_revision,
                )
                for binding in quest.chapters
                if binding.chapter_uid is not None
            ),
        )
        for quest in published_quests
    ) == expected_identity_and_revisions
    assert sum(len(quest.chapters) for quest in published_quests) == 15
