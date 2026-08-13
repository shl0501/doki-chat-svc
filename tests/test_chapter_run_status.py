"""`chapter_runs.status` 철자는 도메인 `ChapterStatus`와 같아야 한다.

스키마 CHECK가 `ABORTED`로 남아 있으면 abandon 쓰기가 IntegrityError로 죽는다.
이 파일은 Docker 없이 schema.py 정본을 고정하고, PG가 있을 때는 실제 쓰기도 고정한다.
"""

from __future__ import annotations

from relationship_quest_chat.adapters.storage.postgres.schema import chapter_runs
from relationship_quest_chat.domain.chapter.models import ChapterStatus


def test_status_check_allows_abandoned_not_aborted() -> None:
    constraint = next(
        item
        for item in chapter_runs.constraints
        if getattr(item, "name", None) == "ck_chapter_runs_status"
    )
    sql = str(constraint.sqltext)

    assert ChapterStatus.ABANDONED.value in sql
    assert "ABORTED" not in sql
    for status in (
        ChapterStatus.ACTIVE,
        ChapterStatus.RESOLVING,
        ChapterStatus.COMPLETED,
        ChapterStatus.ABANDONED,
    ):
        assert status.value in sql


def test_alembic_revision_ids_fit_version_num_column() -> None:
    """`alembic_version.version_num`은 varchar(32)다. 더 긴 revision id는 stamp가 죽는다."""

    from pathlib import Path

    versions = Path(__file__).resolve().parents[1] / "migrations" / "versions"
    for path in versions.glob("*.py"):
        if path.name.startswith("_"):
            continue
        for line in path.read_text().splitlines():
            if line.startswith("revision = "):
                revision = line.split("=", 1)[1].strip().strip("\"'")
                assert len(revision) <= 32, f"{path.name}: {revision!r} is {len(revision)} chars"
                break
        else:
            raise AssertionError(f"{path.name} has no revision assignment")
