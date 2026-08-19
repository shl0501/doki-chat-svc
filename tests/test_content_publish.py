from __future__ import annotations

import json
from pathlib import Path

import pytest
import sqlalchemy as sa

from relationship_quest_chat.content_cli.loader import ContentLoadError
from relationship_quest_chat.content_cli.publish import (
    DriftFinding,
    ImmutableContentChanged,
    publish,
    verify,
)
from tests.content_fixtures import (
    FIXTURE_CHARACTER_ID,
    FIXTURE_DEFINITION_COUNT,
    FIXTURE_QUEST_PAYLOAD,
    FIXTURE_QUEST_REVISION,
    build_fixture_data_tree,
    write_json,
)

pytestmark = pytest.mark.pg


@pytest.fixture()
def tree(tmp_path: Path) -> Path:
    return build_fixture_data_tree(tmp_path)


def _counts(engine) -> tuple[int, int]:
    with engine.connect() as conn:
        return (
            conn.execute(sa.text("SELECT count(*) FROM content_definitions")).scalar_one(),
            conn.execute(sa.text("SELECT count(*) FROM content_pointers")).scalar_one(),
        )


def test_first_publish_creates_every_definition_and_pointer(pg_content_clean, tree: Path) -> None:
    report = publish(data_dir=tree, engine=pg_content_clean)

    # COPIED_FILES 각 kind + quest 1개(FIXTURE_DEFINITION_COUNT 참조).
    assert report.created == FIXTURE_DEFINITION_COUNT
    assert report.unchanged == 0
    assert report.pointers_updated == 4  # quest 1 + chapter_asset 3
    assert _counts(pg_content_clean) == (FIXTURE_DEFINITION_COUNT, 4)


def test_second_publish_is_idempotent(pg_content_clean, tree: Path) -> None:
    publish(data_dir=tree, engine=pg_content_clean)

    report = publish(data_dir=tree, engine=pg_content_clean)

    assert (report.created, report.unchanged, report.pointers_updated) == (
        0,
        FIXTURE_DEFINITION_COUNT,
        0,
    )


def test_stored_bytes_round_trip_to_the_source_digest(pg_content_clean, tree: Path) -> None:
    publish(data_dir=tree, engine=pg_content_clean)

    with pg_content_clean.connect() as conn:
        content, content_hash = conn.execute(
            sa.text(
                "SELECT content, content_hash FROM content_definitions "
                "WHERE kind = 'persona' AND revision = 'han-seoyun-musical-r5'"
            )
        ).one()
    import hashlib

    assert hashlib.sha256(content.encode("utf-8")).hexdigest() == content_hash
    assert json.loads(content)["personaId"] == "han-seoyun-musical"


def test_changing_a_published_revision_aborts_everything(pg_content_clean, tree: Path) -> None:
    publish(data_dir=tree, engine=pg_content_clean)
    profile_path = tree / "relationship_profiles" / "han-seoyun-first-meeting-r1.json"
    payload = json.loads(profile_path.read_text(encoding="utf-8"))
    payload["disclosureCeiling"] = "changed in place"
    write_json(profile_path, payload)
    # `CONTENT_KINDS` 순서는 (persona, relationship_profile, quest, chapter_asset,
    # model_config)다 — persona가 relationship_profile보다 먼저 처리되므로, 여기서 신규
    # persona revision을 하나 섞으면 그 INSERT는 위 hash 불일치를 만나기 **전에** 실제로
    # 실행된다. 이게 없으면(quest만 섞으면) quest는 profile보다 뒤에 있는 kind라서 예외가
    # quest 처리에 도달하기도 전에 이미 발생한다 — Python 제어 흐름만으로도 통과하는
    # assertion이 되어 트랜잭션 롤백을 전혀 증명하지 못한다.
    new_persona_revision = "fixture-han-seoyun-rollback-check-r1"
    write_json(
        tree / "personas" / f"{new_persona_revision}.json",
        {"revision": new_persona_revision},
    )
    # quest도 함께 섞어 두지만, 이건 참고용이다 — profile보다 뒤 kind라 애초에 처리되지
    # 않으므로 이 assertion만으로는 롤백을 증명하지 못한다(위 persona assertion이 그 역할).
    new_quest = dict(FIXTURE_QUEST_PAYLOAD)
    new_quest["questRevision"] = "fixture-han-seoyun-quest-v9"
    write_json(tree / "quests" / "fixture-han-seoyun-quest-v9.json", new_quest)
    (tree / "quests" / f"{FIXTURE_QUEST_REVISION}.json").unlink()

    with pytest.raises(ImmutableContentChanged, match="han-seoyun-first-meeting-r1"):
        publish(data_dir=tree, engine=pg_content_clean)

    with pg_content_clean.connect() as conn:
        persona_rows = conn.execute(
            sa.text(
                "SELECT count(*) FROM content_definitions "
                "WHERE kind = 'persona' AND revision = :revision"
            ),
            {"revision": new_persona_revision},
        ).scalar_one()
        quest_rows = conn.execute(
            sa.text(
                "SELECT count(*) FROM content_definitions "
                "WHERE revision = 'fixture-han-seoyun-quest-v9'"
            )
        ).scalar_one()
    # 이 assertion이 실제로 롤백을 증명한다 — persona INSERT는 예외 전에 실행됐었다.
    assert persona_rows == 0
    # 참고용 — quest는 애초에 도달하지 않으므로 이 assertion은 롤백과 무관하게 항상 0이다.
    assert quest_rows == 0


def test_cross_reference_failure_writes_nothing(pg_content_clean, tmp_path: Path) -> None:
    # Archive quest-v1 no longer gates on module_registry chapterId; missing profile
    # FK still aborts publish before any DB write.
    quest = dict(FIXTURE_QUEST_PAYLOAD)
    quest["chapters"] = [
        {
            "chapterId": "FIRST_MEETING_CAFE",
            "profileRevision": "fixture-missing-profile-r1",
        }
    ]
    data_dir = build_fixture_data_tree(tmp_path, quest=quest)

    with pytest.raises(ContentLoadError, match="unknown profileRevision"):
        publish(data_dir=data_dir, engine=pg_content_clean)

    assert _counts(pg_content_clean) == (0, 0)


def test_pointer_moves_when_the_tree_points_elsewhere(pg_content_clean, tree: Path) -> None:
    publish(data_dir=tree, engine=pg_content_clean)
    moved = dict(FIXTURE_QUEST_PAYLOAD)
    moved["questRevision"] = "fixture-han-seoyun-quest-v2"
    write_json(tree / "quests" / "fixture-han-seoyun-quest-v2.json", moved)
    (tree / "quests" / f"{FIXTURE_QUEST_REVISION}.json").unlink()

    report = publish(data_dir=tree, engine=pg_content_clean)

    assert (report.created, report.pointers_updated) == (1, 1)
    with pg_content_clean.connect() as conn:
        current = conn.execute(
            sa.text("SELECT revision FROM content_pointers WHERE kind = 'quest' AND key = :key"),
            {"key": FIXTURE_CHARACTER_ID},
        ).scalar_one()
    assert current == "fixture-han-seoyun-quest-v2"
    # 롤백 경로: 옛 revision 행은 그대로 있으므로 git을 되돌려 다시 publish하면 pointer만 돌아온다.
    with pg_content_clean.connect() as conn:
        kept = conn.execute(
            sa.text("SELECT count(*) FROM content_definitions WHERE kind = 'quest'")
        ).scalar_one()
    assert kept == 2


def test_verify_reports_nothing_after_a_publish(pg_content_clean, tree: Path) -> None:
    publish(data_dir=tree, engine=pg_content_clean)

    assert verify(data_dir=tree, engine=pg_content_clean) == ()


def test_verify_reports_missing_rows(pg_content_clean, tree: Path) -> None:
    findings = verify(data_dir=tree, engine=pg_content_clean)

    assert len(findings) == FIXTURE_DEFINITION_COUNT
    assert {finding.reason for finding in findings} == {"missing_in_db"}


def test_verify_reports_hash_and_pointer_drift(pg_content_clean, tree: Path) -> None:
    publish(data_dir=tree, engine=pg_content_clean)
    with pg_content_clean.begin() as conn:
        conn.execute(
            sa.text(
                "UPDATE content_definitions SET content_hash = repeat('0', 64) "
                "WHERE kind = 'persona' AND revision = 'han-seoyun-musical-r5'"
            )
        )
        conn.execute(
            sa.text(
                "UPDATE content_pointers SET revision = revision "
                "WHERE kind = 'quest' AND key = :key"
            ),
            {"key": FIXTURE_CHARACTER_ID},
        )
        conn.execute(sa.text("DELETE FROM content_pointers WHERE kind = 'chapter_asset'"))

    findings = verify(data_dir=tree, engine=pg_content_clean)

    assert DriftFinding("persona", "han-seoyun-musical-r5", "hash_mismatch") in findings
    assert (
        DriftFinding("chapter_asset", "FIRST_MEETING_CAFE", "pointer_mismatch") in findings
    )


def test_revisions_only_in_the_database_are_not_drift(pg_content_clean, tree: Path) -> None:
    publish(data_dir=tree, engine=pg_content_clean)
    with pg_content_clean.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO content_definitions (kind, revision, content, content_hash) "
                "VALUES ('persona', 'fixture-history-only-r1', '{}', repeat('0', 64))"
            )
        )

    # append-only 이력과 테스트 픽스처 발행이 정상적으로 만드는 상태다(설계 §7.1).
    assert verify(data_dir=tree, engine=pg_content_clean) == ()
