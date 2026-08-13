"""pg 콘텐츠 source — 캐시 정책이 핵심이다 (설계 §8.3).

정의 행은 불변이라 `(kind, revision)`으로 프로세스 캐시하고, pointer는 매 호출 조회한다.
정의를 매번 읽으면 rehydration 경로마다 질의가 붙고, pointer를 캐시하면 새로 publish된
캐릭터가 프로세스 수명 동안 보이지 않는다. 이 테스트는 publish CLI를 거치지 않고 행을 직접
넣어 adapter만 고정한다.
"""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest
import sqlalchemy as sa

from relationship_quest_chat.adapters.content.pg_source import PostgresContentSource
from relationship_quest_chat.ports.content_registry import (
    UnknownContentPointer,
    UnknownContentRevision,
)

pytestmark = pytest.mark.pg

DATA = Path(__file__).parents[1] / "data"
ASSET_FILE = DATA / "chapters" / "first-date-musical-v1.json"
ASSET_REVISION = "first-date-musical-context-v1"


def _insert(engine, *, kind: str, revision: str, raw: bytes) -> str:
    digest = hashlib.sha256(raw).hexdigest()
    with engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO content_definitions (kind, revision, content, content_hash) "
                "VALUES (:kind, :revision, :content, :hash)"
            ),
            {
                "kind": kind,
                "revision": revision,
                "content": raw.decode("utf-8"),
                "hash": digest,
            },
        )
    return digest


def _point(engine, *, kind: str, key: str, revision: str) -> None:
    with engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO content_releases (id, manifest_hash, published_by) "
                "VALUES ('fixture-source-release', repeat('0', 64), 'test') "
                "ON CONFLICT (id) DO NOTHING"
            )
        )
        conn.execute(
            sa.text(
                "INSERT INTO content_pointers "
                "(kind, key, state, revision, updated_by_release_id) "
                "VALUES (:kind, :key, 'ACTIVE', :revision, 'fixture-source-release') "
                "ON CONFLICT (kind, key) DO UPDATE SET "
                "state = EXCLUDED.state, revision = EXCLUDED.revision, "
                "updated_by_release_id = EXCLUDED.updated_by_release_id"
            ),
            {"kind": kind, "key": key, "revision": revision},
        )


def test_raw_returns_the_stored_hash_as_the_digest(pg_content_clean) -> None:
    raw = ASSET_FILE.read_bytes()
    digest = _insert(pg_content_clean, kind="chapter_asset", revision=ASSET_REVISION, raw=raw)

    payload, returned = PostgresContentSource(pg_content_clean).raw("chapter_asset", ASSET_REVISION)

    assert payload["chapterId"] == "FIRST_DATE_MUSICAL"
    # 재직렬화로 다시 계산하지 않는다 — 저장된 content_hash 그대로다(설계 §5.2/§14-1).
    assert returned == digest
    assert returned == hashlib.sha256(raw).hexdigest()


def test_unknown_revision_raises(pg_content_clean) -> None:
    with pytest.raises(UnknownContentRevision, match="nope-v1"):
        PostgresContentSource(pg_content_clean).raw("persona", "nope-v1")


def test_definitions_are_cached_per_kind_and_revision(pg_content_clean) -> None:
    raw = ASSET_FILE.read_bytes()
    _insert(pg_content_clean, kind="chapter_asset", revision=ASSET_REVISION, raw=raw)
    source = PostgresContentSource(pg_content_clean)
    first = source.raw("chapter_asset", ASSET_REVISION)

    # 행을 지워도 캐시가 답한다 — 불변 행이므로 무효화가 필요 없다는 정책의 관측 가능한 형태다.
    with pg_content_clean.begin() as conn:
        conn.execute(sa.text("DELETE FROM content_definitions"))

    assert source.raw("chapter_asset", ASSET_REVISION) == first


def test_pointers_are_read_on_every_call(pg_content_clean) -> None:
    raw = ASSET_FILE.read_bytes()
    _insert(pg_content_clean, kind="chapter_asset", revision=ASSET_REVISION, raw=raw)
    _insert(
        pg_content_clean,
        kind="chapter_asset",
        revision="fixture-first-date-context-v2",
        raw=raw.replace(b"first-date-musical-context-v1", b"fixture-first-date-context-v2"),
    )
    source = PostgresContentSource(pg_content_clean)
    _point(
        pg_content_clean, kind="chapter_asset", key="FIRST_DATE_MUSICAL", revision=ASSET_REVISION
    )
    assert source.pointer("chapter_asset", "FIRST_DATE_MUSICAL") == ASSET_REVISION

    _point(
        pg_content_clean,
        kind="chapter_asset",
        key="FIRST_DATE_MUSICAL",
        revision="fixture-first-date-context-v2",
    )

    # publish 즉시 반영의 근거 — 재시작 없이 새 pointer가 보인다(§8.3).
    assert source.pointer("chapter_asset", "FIRST_DATE_MUSICAL") == "fixture-first-date-context-v2"


def test_unknown_pointer_raises(pg_content_clean) -> None:
    with pytest.raises(UnknownContentPointer, match="NOPE"):
        PostgresContentSource(pg_content_clean).pointer("chapter_asset", "NOPE")


def test_list_pointers_is_empty_on_an_empty_store_and_sorted_otherwise(
    pg_content_clean,
) -> None:
    source = PostgresContentSource(pg_content_clean)
    assert source.list_pointers("quest") == ()

    raw = ASSET_FILE.read_bytes()
    _insert(pg_content_clean, kind="chapter_asset", revision=ASSET_REVISION, raw=raw)
    for key in ("Z_CHAPTER", "A_CHAPTER"):
        _point(pg_content_clean, kind="chapter_asset", key=key, revision=ASSET_REVISION)

    assert source.list_pointers("chapter_asset") == (
        ("A_CHAPTER", ASSET_REVISION),
        ("Z_CHAPTER", ASSET_REVISION),
    )
