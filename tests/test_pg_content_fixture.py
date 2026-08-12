"""콘텐츠 전용 정리 fixture (설계 §11.3).

`pg_clean`은 chat `metadata.sorted_tables`만 TRUNCATE하고 콘텐츠 테이블은 **별도 metadata**라
자동으로 제외된다. 아무도 비우지 않으면 서로 다른 픽스처가 같은 revision을 쓸 때 두 번째
테스트가 §7.2-4a의 hash 불일치로 죽고, "빈 DB에서 빈 목록" 계열은 실행 순서에 따라 결과가
갈린다. 삭제 순서는 FK 방향(pointer → definition)이고, 이 테스트가 그 순서가 우연이 아님을
고정한다.
"""

from __future__ import annotations

import pytest
import sqlalchemy as sa

from tests.conftest import truncate_content_tables

pytestmark = pytest.mark.pg

FIXTURE_REVISION = "fixture-pg-clean-quest-v1"
FIXTURE_KEY = "fixture-pg-clean-character"


def _seed(engine) -> None:
    with engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO content_definitions (kind, revision, content, content_hash) "
                "VALUES ('quest', :revision, '{}', 'deadbeef')"
            ),
            {"revision": FIXTURE_REVISION},
        )
        conn.execute(
            sa.text(
                "INSERT INTO content_pointers (kind, key, revision) "
                "VALUES ('quest', :key, :revision)"
            ),
            {"key": FIXTURE_KEY, "revision": FIXTURE_REVISION},
        )


def _counts(engine) -> tuple[int, int]:
    with engine.connect() as conn:
        pointers = conn.execute(sa.text("SELECT count(*) FROM content_pointers")).scalar_one()
        definitions = conn.execute(
            sa.text("SELECT count(*) FROM content_definitions")
        ).scalar_one()
    return pointers, definitions


def test_fixture_starts_from_an_empty_content_store(pg_content_clean) -> None:
    assert _counts(pg_content_clean) == (0, 0)


def test_deleting_definitions_first_violates_the_foreign_key(pg_content_clean) -> None:
    _seed(pg_content_clean)

    with pytest.raises(sa.exc.IntegrityError):  # noqa: PT012 - DELETE 자체가 터진다
        with pg_content_clean.begin() as conn:
            conn.execute(sa.text("DELETE FROM content_definitions"))

    assert _counts(pg_content_clean) == (1, 1)


def test_truncate_helper_empties_both_tables(pg_content_clean) -> None:
    _seed(pg_content_clean)

    truncate_content_tables(pg_content_clean)

    assert _counts(pg_content_clean) == (0, 0)


def test_chat_tables_are_untouched_by_the_content_cleanup(pg_clean, pg_content_clean) -> None:
    # 두 fixture는 서로 다른 metadata를 담당한다 — 함께 요청해도 충돌하지 않는다.
    with pg_content_clean.connect() as conn:
        runs = conn.execute(sa.text("SELECT count(*) FROM chapter_runs")).scalar_one()
    assert runs == 0
