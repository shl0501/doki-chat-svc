from __future__ import annotations

import json
import shutil
from pathlib import Path
from uuid import UUID

import pytest
import sqlalchemy as sa

from relationship_quest_chat.adapters.storage.postgres.content_schema import (
    chapter_versions,
    chapters,
    character_versions,
    characters,
    content_releases,
    generation_profile_versions,
    release_chapters,
    release_characters,
)
from relationship_quest_chat.content_cli.publish import (
    DriftFinding,
    ImmutableContentChanged,
    publish,
    verify,
)
from relationship_quest_chat.domain.content.aggregates import GenerationModelConfigSelection

pytestmark = pytest.mark.pg
DATA = Path(__file__).parents[1] / "data"


def _copy_tree(tmp_path: Path) -> Path:
    target = tmp_path / "data"
    shutil.copytree(DATA, target, ignore=shutil.ignore_patterns("evaluation", "evaluators"))
    return target


def _counts(engine: sa.Engine) -> tuple[int, ...]:
    with engine.connect() as conn:
        return tuple(
            conn.execute(sa.select(sa.func.count()).select_from(table)).scalar_one()
            for table in (
                character_versions,
                chapter_versions,
                generation_profile_versions,
                content_releases,
                release_characters,
                release_chapters,
            )
        )


def _alternate_selection() -> GenerationModelConfigSelection:
    return GenerationModelConfigSelection(
        dialogue_revision="dialogue-gemini-3-6-flash-low-v1",
        assessor_revision="assessor-gemini-3-6-flash-medium-v1",
        final_revision="final-dialogue-gemini-3-6-flash-low-v1",
        user_final_revision="dialogue-gemini-3-6-flash-low-v1",
    )


def test_first_publish_materializes_complete_aggregate_release(pg_content_clean) -> None:
    report = publish(data_dir=DATA, engine=pg_content_clean, allow_placeholder_uids=True)

    assert report.release_created is True
    # 박세라 FREE_CHAT 영상통화 챕터가 4번째로 붙어 챕터 15→16, version 35→37이다.
    assert (report.versions_created, report.versions_reused) == (37, 0)
    assert (report.characters, report.chapters) == (5, 16)
    assert _counts(pg_content_clean) == (5, 16, 16, 1, 5, 16)


def test_same_manifest_at_head_is_idempotent(pg_content_clean) -> None:
    first = publish(data_dir=DATA, engine=pg_content_clean, allow_placeholder_uids=True)

    repeat = publish(data_dir=DATA, engine=pg_content_clean, allow_placeholder_uids=True)

    assert repeat.release_id == first.release_id
    assert repeat.release_created is False
    # 박세라 FREE_CHAT 영상통화 챕터가 4번째로 붙어 챕터 15→16, version 35→37이다.
    assert (repeat.versions_created, repeat.versions_reused) == (0, 37)
    assert _counts(pg_content_clean) == (5, 16, 16, 1, 5, 16)


def test_persona_revision_creates_only_a_new_character_version(
    pg_content_clean, tmp_path: Path
) -> None:
    tree = _copy_tree(tmp_path)
    first = publish(data_dir=tree, engine=pg_content_clean, allow_placeholder_uids=True)
    # pointer manifest가 ACTIVE로 고른 quest여야 편집이 발행에 반영된다.
    quest_path = tree / "quests" / "lee-seoyeon-quest-v10.json"
    quest = json.loads(quest_path.read_text())
    old_revision = quest["personaRevision"]
    new_revision = f"{old_revision}-task3"
    persona = json.loads((tree / "personas" / f"{old_revision}.json").read_text())
    persona["revision"] = new_revision
    (tree / "personas" / f"{new_revision}.json").write_text(
        json.dumps(persona, ensure_ascii=False, indent=2) + "\n"
    )
    quest["personaRevision"] = new_revision
    quest_path.write_text(json.dumps(quest, ensure_ascii=False, indent=2) + "\n")

    second = publish(
        data_dir=tree,
        engine=pg_content_clean,
        expected_release_id=first.release_id,
        allow_placeholder_uids=True,
    )

    # 박세라 FREE_CHAT 영상통화 챕터가 4번째로 붙어 챕터 15→16, 재사용 34→36이다.
    assert (second.versions_created, second.versions_reused) == (1, 36)
    assert _counts(pg_content_clean)[:4] == (6, 16, 16, 2)


def test_model_config_selection_creates_generation_profiles_only(pg_content_clean) -> None:
    first = publish(data_dir=DATA, engine=pg_content_clean, allow_placeholder_uids=True)

    second = publish(
        data_dir=DATA,
        engine=pg_content_clean,
        expected_release_id=first.release_id,
        model_configs=_alternate_selection(),
        allow_placeholder_uids=True,
    )

    # 박세라 FREE_CHAT 영상통화 챕터가 4번째로 붙어 챕터당 프로필이 15→16개다.
    assert (second.versions_created, second.versions_reused) == (16, 21)
    assert _counts(pg_content_clean)[:4] == (5, 16, 32, 2)


def test_historic_manifest_creates_successor_reusing_every_version(
    pg_content_clean,
) -> None:
    first = publish(data_dir=DATA, engine=pg_content_clean, allow_placeholder_uids=True)
    second = publish(
        data_dir=DATA,
        engine=pg_content_clean,
        expected_release_id=first.release_id,
        model_configs=_alternate_selection(),
        allow_placeholder_uids=True,
    )

    rolled_back = publish(
        data_dir=DATA,
        engine=pg_content_clean,
        expected_release_id=second.release_id,
        allow_placeholder_uids=True,
    )

    assert rolled_back.release_id not in {first.release_id, second.release_id}
    assert rolled_back.release_created is True
    # 박세라 FREE_CHAT 영상통화 챕터가 4번째로 붙어 version 35→37이다.
    assert (rolled_back.versions_created, rolled_back.versions_reused) == (0, 37)
    assert _counts(pg_content_clean)[3] == 3


def test_same_version_key_with_different_hash_rolls_back_every_write(
    pg_content_clean, tmp_path: Path
) -> None:
    tree = _copy_tree(tmp_path)
    first = publish(data_dir=tree, engine=pg_content_clean, allow_placeholder_uids=True)
    persona_path = tree / "personas" / "lee-seoyeon-r6.json"
    persona = json.loads(persona_path.read_text())
    persona["displayName"] = "same-key-different-payload"
    persona_path.write_text(json.dumps(persona, ensure_ascii=False, indent=2) + "\n")
    before = _counts(pg_content_clean)

    with pytest.raises(ImmutableContentChanged):
        publish(
            data_dir=tree,
            engine=pg_content_clean,
            expected_release_id=first.release_id,
            allow_placeholder_uids=True,
        )

    assert _counts(pg_content_clean) == before


def test_verify_compares_head_hashes_and_membership_without_payloads(pg_content_clean) -> None:
    report = publish(data_dir=DATA, engine=pg_content_clean, allow_placeholder_uids=True)
    assert verify(data_dir=DATA, engine=pg_content_clean) == ()
    with pg_content_clean.begin() as conn:
        character_id = conn.execute(sa.select(character_versions.c.id).limit(1)).scalar_one()
        chapter_uid = conn.execute(
            sa.select(release_chapters.c.chapter_uid)
            .where(release_chapters.c.release_id == report.release_id)
            .limit(1)
        ).scalar_one()
        conn.execute(
            sa.update(character_versions)
            .where(character_versions.c.id == character_id)
            .values(payload_hash="f" * 64)
        )
        conn.execute(
            sa.delete(release_chapters).where(
                release_chapters.c.release_id == report.release_id,
                release_chapters.c.chapter_uid == chapter_uid,
            )
        )

    findings = verify(data_dir=DATA, engine=pg_content_clean)

    assert any(f.reason == "hash_mismatch" for f in findings)
    assert any(f.reason == "membership_mismatch" for f in findings)
    assert all(not hasattr(f, "payload") for f in findings)


def test_verify_reports_missing_head(pg_content_clean) -> None:
    assert verify(data_dir=DATA, engine=pg_content_clean) == (
        DriftFinding("release", "head", "head_missing"),
    )


def test_verify_reports_an_unexpected_release_character_membership(
    pg_content_clean,
) -> None:
    report = publish(data_dir=DATA, engine=pg_content_clean, allow_placeholder_uids=True)
    unexpected_uid = UUID("90000000-0000-4000-8000-000000000001")
    with pg_content_clean.begin() as conn:
        conn.execute(sa.insert(characters).values(character_uid=unexpected_uid))
        version_id = conn.execute(
            sa.insert(character_versions)
            .values(
                character_uid=unexpected_uid,
                revision="unexpected-character-r1",
                slug="unexpected-character",
                name="Unexpected",
                tagline="Unexpected membership fixture",
                display_order=999,
                persona={},
                payload_hash="a" * 64,
            )
            .returning(character_versions.c.id)
        ).scalar_one()
        conn.execute(
            sa.insert(release_characters).values(
                release_id=report.release_id,
                character_uid=unexpected_uid,
                character_version_id=version_id,
                display_order=999,
            )
        )

    findings = verify(data_dir=DATA, engine=pg_content_clean)

    assert DriftFinding("character", str(unexpected_uid), "membership_mismatch") in findings


def test_verify_reports_an_unexpected_release_chapter_membership(
    pg_content_clean,
) -> None:
    report = publish(data_dir=DATA, engine=pg_content_clean, allow_placeholder_uids=True)
    unexpected_uid = UUID("90000000-0000-4000-8000-000000000101")
    with pg_content_clean.begin() as conn:
        character_uid = conn.execute(
            sa.select(release_characters.c.character_uid)
            .where(release_characters.c.release_id == report.release_id)
            .limit(1)
        ).scalar_one()
        generation_profile_version_id = conn.execute(
            sa.select(release_chapters.c.generation_profile_version_id)
            .where(release_chapters.c.release_id == report.release_id)
            .limit(1)
        ).scalar_one()
        conn.execute(
            sa.insert(chapters).values(
                chapter_uid=unexpected_uid,
                character_uid=character_uid,
            )
        )
        chapter_version_id = conn.execute(
            sa.insert(chapter_versions)
            .values(
                chapter_uid=unexpected_uid,
                revision="unexpected-chapter-r1",
                source_chapter_revision="unexpected-source-chapter-r1",
                slug="unexpected-chapter",
                number=999,
                title="Unexpected",
                goal="Unexpected membership fixture",
                turn_limit=1,
                entry_stage="STRANGER",
                kernel_ready=False,
                payload={},
                payload_hash="b" * 64,
            )
            .returning(chapter_versions.c.id)
        ).scalar_one()
        conn.execute(
            sa.insert(release_chapters).values(
                release_id=report.release_id,
                character_uid=character_uid,
                chapter_uid=unexpected_uid,
                chapter_version_id=chapter_version_id,
                generation_profile_version_id=generation_profile_version_id,
                number=999,
            )
        )

    findings = verify(data_dir=DATA, engine=pg_content_clean)

    assert DriftFinding("chapter", str(unexpected_uid), "membership_mismatch") in findings
