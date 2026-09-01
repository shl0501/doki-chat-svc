"""콘텐츠 전용 정리 fixture (설계 §11.3).

`pg_clean`은 chat `metadata.sorted_tables`만 TRUNCATE하고 콘텐츠 테이블은 **별도 metadata**라
자동으로 제외된다. 아무도 비우지 않으면 서로 다른 픽스처가 같은 revision을 쓸 때 두 번째
테스트가 §7.2-4a의 hash 불일치로 죽고, "빈 DB에서 빈 목록" 계열은 실행 순서에 따라 결과가
갈린다. 삭제 순서는 FK 방향(pointer → definition)이고, 이 테스트가 그 순서가 우연이 아님을
고정한다.
"""

from __future__ import annotations

from uuid import UUID

import pytest
import sqlalchemy as sa

from tests.conftest import pg_content_clean, truncate_content_tables

pytestmark = pytest.mark.pg

FIXTURE_REVISION = "fixture-pg-clean-quest-v1"
FIXTURE_KEY = "fixture-pg-clean-character"
FIXTURE_SESSION_ID = "fixture-pg-clean-session"
FIXTURE_RUN_ID = "fixture-pg-clean-run"
FIXTURE_CHARACTER_UID = UUID("11111111-1111-4111-8111-111111111111")
FIXTURE_CHAPTER_UID = UUID("21111111-1111-4111-8111-111111111111")


def _seed(engine) -> None:
    with engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO content_releases (id, manifest_hash, published_by) "
                "VALUES ('fixture-clean-release', repeat('0', 64), 'test')"
            )
        )
        conn.execute(
            sa.text(
                "INSERT INTO content_definitions (kind, revision, content, content_hash) "
                "VALUES ('quest', :revision, '{}', repeat('0', 64))"
            ),
            {"revision": FIXTURE_REVISION},
        )
        conn.execute(
            sa.text(
                "INSERT INTO content_pointers "
                "(kind, key, state, revision, updated_by_release_id) "
                "VALUES ('quest', :key, 'ACTIVE', :revision, 'fixture-clean-release')"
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


@pytest.fixture()
def _dirtied_content_store(pg_engine):
    """`pg_content_clean`이 관여하지 않는 경로로 콘텐츠 테이블을 먼저 시드해 더럽힌다.

    같은 스코프(function)에서 서로 의존 관계가 없는 fixture는 요청 함수 시그니처에
    나열된 순서대로 인스턴스화된다(pytest 공식 fixture 순서 규칙 4번째 항목:
    "Fixtures are executed in the order they are requested in the test function").
    이 fixture를 `pg_content_clean`보다 앞에 요청하면, `pg_content_clean`의 setup
    (=`truncate_content_tables` 호출)이 실행되는 시점에 콘텐츠 저장소가 실제로 지저분한
    상태였음을 보장할 수 있다 — 실행 순서가 우연히 비어 있던 상태에 기대지 않는다.
    """

    _seed(pg_engine)


def test_fixture_starts_from_an_empty_content_store(pg_content_clean) -> None:
    assert _counts(pg_content_clean) == (0, 0)


def test_pg_content_clean_removes_rows_seeded_before_its_setup(
    _dirtied_content_store, pg_content_clean
) -> None:
    """`pg_content_clean`이 setup 시점에 실제로 정리를 수행함을 증명한다.

    위 `test_fixture_starts_from_an_empty_content_store`는 테이블이 애초에 비어 있는
    상태에서 시작하므로, fixture 본문에서 `truncate_content_tables(pg_engine)` 호출이
    통째로 사라져도 통과한다 — 리뷰에서 지적된 갭이다. 이 테스트는 `_dirtied_content_store`
    로 먼저 실제 행을 심어 둔 뒤 `pg_content_clean`을 요청하므로, 정리 호출이 없으면
    (1, 1)이 그대로 남아 assertion이 실패한다.
    """

    assert _counts(pg_content_clean) == (0, 0)


def test_pg_content_clean_also_truncates_after_the_test_body(pg_engine) -> None:
    """`pg_content_clean`이 setup뿐 아니라 teardown에서도 정리함을 고정한다.

    `@pytest.fixture`를 통해서만 요청하면 pytest가 teardown 시점을 알아서 정하므로, 대상
    fixture가 setup만 정리하고 teardown에서는 아무것도 안 해도(수정 전 실제 상태) 다음에
    실행되는 테스트가 우연히 빈 상태에서 시작하면 이 결함이 드러나지 않는다. 이 테스트는
    `pg_content_clean`의 원본 제너레이터 함수(`__wrapped__`)를 이 테스트 안에서 직접
    구동해 setup과 teardown을 모두 관측한다 — teardown에서 `truncate_content_tables` 호출이
    빠지면(즉 setup 전용 `return`으로 되돌아가면) 이 assertion이 즉시 실패한다.
    """

    generator = pg_content_clean.__wrapped__(pg_engine)
    next(generator)  # setup: truncate 이전

    _seed(pg_engine)
    assert _counts(pg_engine) == (1, 1)

    with pytest.raises(StopIteration):
        next(generator)  # teardown: truncate 이후

    assert _counts(pg_engine) == (0, 0)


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


@pytest.fixture()
def _seeded_chapter_run(pg_clean):
    """Seed a release-owned playthrough and one chapter run."""

    with pg_clean.begin() as conn:
        release_id = conn.execute(
            sa.text("SELECT release_id FROM content.content_release_head WHERE singleton = 1")
        ).scalar_one_or_none()
        if release_id is None:
            release_id = "fixture-runtime-release"
            conn.execute(
                sa.text(
                    "INSERT INTO content.content_releases "
                    "(id, manifest_hash, published_by) "
                    "VALUES (:id, repeat('0', 64), 'test') ON CONFLICT (id) DO NOTHING"
                ),
                {"id": release_id},
            )
            conn.execute(
                sa.text(
                    "INSERT INTO content.content_release_head (singleton, release_id) "
                    "VALUES (1, :id)"
                ),
                {"id": release_id},
            )
        conn.execute(
            sa.text(
                "INSERT INTO runtime.quest_playthroughs "
                "(id, user_id, character_uid, content_release_id) "
                "VALUES (:id, 'fixture-user', :character_uid, :release_id)"
            ),
            {
                "id": FIXTURE_SESSION_ID,
                "character_uid": FIXTURE_CHARACTER_UID,
                "release_id": release_id,
            },
        )
        conn.execute(
            sa.text(
                "INSERT INTO runtime.chapter_runs "
                "(id, playthrough_id, content_release_id, chapter_uid) "
                "VALUES (:id, :playthrough_id, :release_id, :chapter_uid)"
            ),
            {
                "id": FIXTURE_RUN_ID,
                "playthrough_id": FIXTURE_SESSION_ID,
                "chapter_uid": FIXTURE_CHAPTER_UID,
                "release_id": release_id,
            },
        )


def test_referenced_release_cannot_be_removed_by_content_cleanup(
    _seeded_chapter_run, pg_engine
) -> None:
    """Runtime provenance makes published content deletion fail closed."""

    with pytest.raises(sa.exc.IntegrityError):
        truncate_content_tables(pg_engine)

    with pg_engine.connect() as conn:
        runs = conn.execute(
            sa.text("SELECT count(*) FROM runtime.chapter_runs")
        ).scalar_one()
    assert runs == 1
