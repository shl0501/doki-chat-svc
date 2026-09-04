"""Content cleanup fixtures target the immutable aggregate schema."""

from pathlib import Path

import pytest
import sqlalchemy as sa

from relationship_quest_chat.content_cli.publish import publish
from tests.conftest import pg_content_clean, truncate_content_tables

pytestmark = pytest.mark.pg
DATA = Path(__file__).parents[1] / "data"


def _counts(engine) -> tuple[int, int, int]:
    with engine.connect() as connection:
        return (
            connection.exec_driver_sql(
                "SELECT count(*) FROM content.content_releases"
            ).scalar_one(),
            connection.exec_driver_sql(
                "SELECT count(*) FROM content.character_versions"
            ).scalar_one(),
            connection.exec_driver_sql(
                "SELECT count(*) FROM content.chapter_versions"
            ).scalar_one(),
        )


@pytest.fixture()
def _dirtied_content_store(pg_engine):
    publish(data_dir=DATA, engine=pg_engine, allow_placeholder_uids=True)


def test_fixture_starts_from_an_empty_aggregate_store(pg_content_clean) -> None:
    assert _counts(pg_content_clean) == (0, 0, 0)


def test_pg_content_clean_removes_aggregate_rows_seeded_before_setup(
    _dirtied_content_store, pg_content_clean
) -> None:
    assert _counts(pg_content_clean) == (0, 0, 0)


def test_pg_content_clean_also_truncates_after_the_test_body(pg_engine) -> None:
    generator = pg_content_clean.__wrapped__(pg_engine)
    next(generator)
    publish(data_dir=DATA, engine=pg_engine, allow_placeholder_uids=True)
    assert all(value > 0 for value in _counts(pg_engine))

    with pytest.raises(StopIteration):
        next(generator)

    assert _counts(pg_engine) == (0, 0, 0)


def test_release_memberships_prevent_deleting_a_published_character_version(
    pg_content_clean,
) -> None:
    publish(data_dir=DATA, engine=pg_content_clean, allow_placeholder_uids=True)

    with pytest.raises(sa.exc.IntegrityError):
        with pg_content_clean.begin() as connection:
            connection.exec_driver_sql("DELETE FROM content.character_versions")

    assert _counts(pg_content_clean)[1] > 0


def test_truncate_helper_empties_the_aggregate_store(pg_content_clean) -> None:
    publish(data_dir=DATA, engine=pg_content_clean, allow_placeholder_uids=True)

    truncate_content_tables(pg_content_clean)

    assert _counts(pg_content_clean) == (0, 0, 0)
