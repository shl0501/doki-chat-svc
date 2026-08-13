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

from tests.conftest import pg_content_clean, truncate_content_tables

pytestmark = pytest.mark.pg

FIXTURE_REVISION = "fixture-pg-clean-quest-v1"
FIXTURE_KEY = "fixture-pg-clean-character"
FIXTURE_SESSION_ID = "fixture-pg-clean-session"
FIXTURE_RUN_ID = "fixture-pg-clean-run"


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
    """`pg_content_clean`이 아닌 chat 스키마 경로로 `chapter_runs` 행을 하나 심는다.

    `chapter_runs.quest_session_id`가 `quest_sessions.id`를 참조하는 FK라 부모 행부터
    넣는다. `pg_clean`이 먼저 chat 테이블 전체를 TRUNCATE하므로 이 fixture가 실행될 때
    시작 상태는 항상 비어 있고, 여기서 심은 한 행만 존재하게 된다. `_dirtied_content_store`
    와 같은 순서 규칙으로 `pg_content_clean`보다 앞서 요청되면 시딩이 콘텐츠 정리보다
    먼저 끝난다.
    """

    with pg_clean.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO quest_sessions (id, user_id, character_id) "
                "VALUES (:id, 'fixture-user', 'fixture-character')"
            ),
            {"id": FIXTURE_SESSION_ID},
        )
        conn.execute(
            sa.text(
                "INSERT INTO chapter_runs "
                "(id, quest_session_id, user_id, chapter_id, persona_revision, "
                "prompt_versions, model_configs) "
                "VALUES (:id, :session_id, 'fixture-user', 'FIRST_MEETING_CAFE', "
                "'fixture-r0', '{}'::jsonb, '{}'::jsonb)"
            ),
            {"id": FIXTURE_RUN_ID, "session_id": FIXTURE_SESSION_ID},
        )


def test_chat_tables_are_untouched_by_the_content_cleanup(
    _seeded_chapter_run, pg_content_clean
) -> None:
    """콘텐츠 정리가 chat 테이블에 손대지 않음을, "애초에 비어 있었다"와 구분해 검증한다.

    seed 없이 count == 0만 보면 "정리가 건드리지 않았다"와 "chapter_runs가 원래
    비어 있었다"를 구분할 수 없다(리뷰 지적, Minor). `_seeded_chapter_run`으로 실제 행을
    먼저 심고, `pg_content_clean`의 콘텐츠 정리가 끝난 뒤에도 그 행이 살아남는지 확인한다.
    """

    with pg_content_clean.connect() as conn:
        runs = conn.execute(sa.text("SELECT count(*) FROM chapter_runs")).scalar_one()
    assert runs == 1
