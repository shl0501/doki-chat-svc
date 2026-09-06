"""runtime 스키마의 제약이 실제로 행을 거부하는지 — 모양이 아니라 동작으로 본다.

표·컬럼·인덱스·FK 의 존재와 형태는 `tests/test_fresh_migration_path.py` 의 compare_metadata
테스트 하나가 마이그레이션 head 와 메타데이터를 통째로 대조한다. 여기 남는 것은 그 비교가
보지 못하는 CHECK 와 partial unique 술어를 위반 행으로 확인하는 테스트뿐이다.
"""

from __future__ import annotations

from uuid import UUID

import pytest
import sqlalchemy as sa

from relationship_quest_chat.adapters.storage.postgres.repository import OPEN_RUN_CONSTRAINT

pytestmark = pytest.mark.pg

_OWNER_CHARACTER = UUID("11111111-1111-4111-8111-111111111111")
_OTHER_CHARACTER = UUID("31111111-1111-4111-8111-111111111111")
_CHAPTER = UUID("21111111-1111-4111-8111-111111111111")


def _insert_run(
    conn: sa.Connection, run_id: str, *, character_uid: UUID = _OWNER_CHARACTER
) -> None:
    # `chapter_runs.content_release_id` 는 FK 가 없어 콘텐츠 시드 없이 넣을 수 있다.
    conn.execute(
        sa.text(
            "INSERT INTO runtime.chapter_runs "
            "(id, user_id, character_uid, content_release_id, chapter_uid) "
            "VALUES (:id, 'user', :character_uid, 'release-open-run', :chapter_uid)"
        ),
        {"id": run_id, "character_uid": character_uid, "chapter_uid": _CHAPTER},
    )


def _set_status(conn: sa.Connection, run_id: str, status: str) -> None:
    conn.execute(
        sa.text("UPDATE runtime.chapter_runs SET status = :status WHERE id = :id"),
        {"id": run_id, "status": status},
    )


def test_one_open_run_per_owner_and_character_including_resolving(pg_clean) -> None:
    """`uq_chapter_runs_open` 은 사용자×캐릭터당 열린 run 하나를 강제하고, RESOLVING 도 열린 것이다.

    ACTIVE 만 걸려 있으면 proposal 을 낸 RESOLVING run 이 정산되기 전에 같은 계보로 새 run 이
    열린다. 이름이 아니라 술어를 위반해 봐야 그 회귀를 잡는다. 제약 이름은 repository 가
    `OpenRunExists` 를 판별하는 데 쓰므로(코드가 의존하는 유일한 제약 이름) 함께 고정한다.
    """

    with pg_clean.begin() as conn:
        _insert_run(conn, "run-open-a")
        _set_status(conn, "run-open-a", "RESOLVING")
        # 범위는 소유자×캐릭터다 — 같은 사용자라도 다른 캐릭터는 열 수 있다.
        _insert_run(conn, "run-open-other-character", character_uid=_OTHER_CHARACTER)

        with pytest.raises(sa.exc.IntegrityError) as error:
            with conn.begin_nested():
                _insert_run(conn, "run-open-b")
        assert error.value.orig.diag.constraint_name == OPEN_RUN_CONSTRAINT

        # 닫힌 run 은 자리를 비운다.
        _set_status(conn, "run-open-a", "COMPLETED")
        _insert_run(conn, "run-open-b")


def test_postgres_accepts_abandoned_and_rejects_aborted(pg_clean) -> None:
    """abandon 쓰기가 CHECK에서 막히지 않는지, 옛 철자는 거부하는지."""

    with pg_clean.begin() as conn:
        release_id = conn.execute(
            sa.text("SELECT release_id FROM content.content_release_head WHERE singleton = 1")
        ).scalar_one_or_none()
        if release_id is None:
            release_id = "fixture-status-release"
            conn.execute(
                sa.text(
                    "INSERT INTO content.content_releases "
                    "(id, manifest_hash, published_by) "
                    "VALUES (:id, repeat('0', 64), 'test')"
                ),
                {"id": release_id},
            )
        conn.execute(
            sa.text(
                # 소유자는 run 이 직접 든다(0004) — 회차 표는 0006 이 지웠다.
                "INSERT INTO runtime.chapter_runs "
                "(id, user_id, character_uid, content_release_id, chapter_uid) "
                "VALUES ('run_abandoned_status', 'user', "
                ":owner_character_uid, :release_id, :chapter_uid)"
            ),
            {
                "chapter_uid": UUID("21111111-1111-4111-8111-111111111111"),
                "owner_character_uid": UUID("11111111-1111-4111-8111-111111111111"),
                "release_id": release_id,
            },
        )
        conn.execute(
            sa.text("UPDATE runtime.chapter_runs SET status = 'ABANDONED' WHERE id = :id"),
            {"id": "run_abandoned_status"},
        )
        stored = conn.execute(
            sa.text("SELECT status FROM runtime.chapter_runs WHERE id = :id"),
            {"id": "run_abandoned_status"},
        ).scalar_one()
    assert stored == "ABANDONED"

    with pytest.raises(sa.exc.IntegrityError):
        with pg_clean.begin() as conn:
            conn.execute(
                sa.text("UPDATE runtime.chapter_runs SET status = 'ABORTED' WHERE id = :id"),
                {"id": "run_abandoned_status"},
            )
