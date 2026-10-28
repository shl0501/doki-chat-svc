"""Replace four corrected characters in a live release while preserving other memberships.

Dry-run is the default and rolls the entire transaction back. An explicit expected
head is mandatory for both dry-run and apply. Do not use the full-tree publisher
while the live release contains characters absent from this repository's data/.
"""

from __future__ import annotations

import argparse
import hashlib
import os
import uuid
from collections import Counter
from pathlib import Path

import sqlalchemy as sa

from relationship_quest_chat.adapters.storage.postgres.content_schema import (
    chapter_versions,
    character_versions,
    content_release_head,
    content_releases,
    generation_profile_versions,
    release_chapters,
    release_characters,
)
from relationship_quest_chat.adapters.storage.postgres.engine import build_postgres_engine
from relationship_quest_chat.config import RuntimeSettings
from relationship_quest_chat.content_cli import publish as publisher
from relationship_quest_chat.domain.content.aggregates import (
    CompiledReleaseChapter,
    CompiledReleaseCharacter,
    GenerationModelConfigSelection,
)

TARGET_SLUGS = frozenset({"seo-jian", "lee-haeun", "han-somin", "park-sera"})
LOCALES = frozenset({"ko", "en", "ja", "hi", "es"})
FOREIGN_LOCALES = LOCALES - {"ko"}


def _selected(compiled):
    slug_by_uid = {
        item.character_uid: item.character_slug for item in compiled.characters
        if item.character_slug in TARGET_SLUGS
    }
    target_uids = set(slug_by_uid)
    if len(target_uids) != len(TARGET_SLUGS):
        raise RuntimeError("compiled content does not contain all four target characters")
    chars = [
        item for item in compiled.memberships
        if isinstance(item, CompiledReleaseCharacter)
        and item.character_uid in target_uids
        and (slug_by_uid[item.character_uid] == "seo-jian" or item.locale in FOREIGN_LOCALES)
    ]
    chapters = [
        item for item in compiled.memberships
        if isinstance(item, CompiledReleaseChapter)
        and item.character_uid in target_uids
        and (
            (slug_by_uid[item.character_uid] == "seo-jian"
             and (item.locale in FOREIGN_LOCALES or item.number <= 3))
            or (slug_by_uid[item.character_uid] in {"lee-haeun", "han-somin"}
                and item.locale in FOREIGN_LOCALES and item.number == 1)
        )
    ]
    if len(chars) != 17 or len(chapters) != 27:
        raise RuntimeError(
            f"target closure changed: characters={len(chars)}, chapters={len(chapters)}"
        )
    expected_chars = {
        (uid, locale)
        for uid, slug in slug_by_uid.items()
        for locale in (LOCALES if slug == "seo-jian" else FOREIGN_LOCALES)
    }
    if Counter((item.character_uid, item.locale) for item in chars) != Counter(
        {key: 1 for key in expected_chars}
    ):
        raise RuntimeError("target character locales are incomplete")
    for uid, slug in slug_by_uid.items():
        for locale in LOCALES:
            expected = (3 if locale == "ko" else 4) if slug == "seo-jian" else (
                1 if slug in {"lee-haeun", "han-somin"} and locale in FOREIGN_LOCALES else 0
            )
            actual = len([x for x in chapters if x.character_uid == uid and x.locale == locale])
            if actual != expected:
                raise RuntimeError(f"target chapter locale is incomplete: {slug} {locale}")
    return target_uids, chars, chapters


def _rows(conn, table, release_id):
    columns = [col for col in table.c if col.name != "release_id"]
    return {
        tuple(row)
        for row in conn.execute(sa.select(*columns).where(table.c.release_id == release_id))
    }


def run(*, expected_head: str, apply: bool, data_dir: Path = Path("data")) -> None:
    compiled = publisher._compile(data_dir, GenerationModelConfigSelection.application_policy())
    publisher._reject_incomplete_locales(compiled)
    publisher._reject_shared_default_locale_content(compiled)
    publisher._reject_structural_mismatches(compiled)
    target_uids, wanted_chars, wanted_chapters = _selected(compiled)
    character_keys = {(item.character_uid, item.locale) for item in wanted_chars}
    chapter_keys = {(item.chapter_uid, item.locale) for item in wanted_chapters}
    characters_by_key = {(item.character_uid, item.revision): item for item in compiled.characters}
    chapters_by_key = {(item.chapter_uid, item.revision): item for item in compiled.chapters}
    generations_by_key = {item.revision: item for item in compiled.generation_profiles}

    settings = RuntimeSettings.from_env(dict(os.environ))
    settings.validate_job("content")
    engine = build_postgres_engine(settings, role="content")
    conn = engine.connect()
    tx = conn.begin()
    try:
        conn.execute(
            sa.text("SELECT pg_advisory_xact_lock(hashtext('relationship-quest-content-publish'))")
        )
        head = conn.execute(
            sa.select(content_release_head.c.release_id, content_releases.c.manifest_hash)
            .select_from(content_release_head.join(
                content_releases, content_releases.c.id == content_release_head.c.release_id
            ))
            .where(content_release_head.c.singleton == 1)
            .with_for_update()
        ).one()
        if head.release_id != expected_head:
            raise RuntimeError(f"head changed: expected {expected_head}, actual {head.release_id}")
        before_chars = _rows(conn, release_characters, expected_head)
        before_chapters = _rows(conn, release_chapters, expected_head)
        live_char_keys = {
            (r.character_uid, r.locale) for r in conn.execute(
                sa.select(release_characters.c.character_uid, release_characters.c.locale)
                .where(release_characters.c.release_id == expected_head)
            )
        }
        live_chapter_owner = {
            (r.chapter_uid, r.locale): r.character_uid for r in conn.execute(
                sa.select(release_chapters.c.chapter_uid, release_chapters.c.locale,
                          release_chapters.c.character_uid)
                .where(release_chapters.c.release_id == expected_head)
            )
        }
        if not character_keys <= live_char_keys or not chapter_keys <= live_chapter_owner.keys():
            raise RuntimeError("target is absent from the live head; refusing to alter coverage")
        if any(live_chapter_owner[m.chapter_uid, m.locale] != m.character_uid
               for m in wanted_chapters):
            raise RuntimeError("target chapter owner differs from the live head")
        existing_uids = {r[0] for r in conn.execute(sa.select(
            release_characters.c.character_uid
        ).where(release_characters.c.release_id == expected_head).distinct())}
        if len(existing_uids - target_uids) < 6:
            raise RuntimeError("live head no longer has the six preserved characters")

        character_ids = {}
        chapter_ids = {}
        generation_ids = {}
        for key in {(m.character_uid, m.character_revision) for m in wanted_chars}:
            item = characters_by_key[key]
            version_id, _ = publisher._reuse_or_insert_version(
                conn, table=character_versions,
                key={"character_uid": item.character_uid, "revision": item.revision},
                values={"slug": item.character_slug, "name": item.name,
                        "tagline": item.tagline, "display_order": item.display_order,
                        "persona": item.persona},
                payload_hash=item.payload_hash,
            )
            character_ids[key] = version_id
        for key in {(m.chapter_uid, m.chapter_revision) for m in wanted_chapters}:
            item = chapters_by_key[key]
            version_id, _ = publisher._reuse_or_insert_version(
                conn, table=chapter_versions,
                key={"chapter_uid": item.chapter_uid, "revision": item.revision},
                values={"source_chapter_revision": item.source_chapter_revision,
                        "slug": item.chapter_slug, "number": item.number, "title": item.title,
                        "goal": item.goal, "turn_limit": item.turn_limit,
                        "entry_stage": item.entry_stage, "kernel_ready": item.kernel_ready,
                        "payload": item.payload},
                payload_hash=item.payload_hash,
            )
            chapter_ids[key] = version_id
        for revision in {m.generation_profile_revision for m in wanted_chapters}:
            item = generations_by_key[revision]
            version_id, _ = publisher._reuse_or_insert_version(
                conn, table=generation_profile_versions,
                key={"revision": item.revision}, values={"payload": item.payload},
                payload_hash=item.payload_hash,
            )
            generation_ids[revision] = version_id

        release_id = f"release-{uuid.uuid4().hex}"
        manifest_hash = hashlib.sha256(
            f"{head.manifest_hash}|replace-four|{compiled.manifest_hash}".encode()
        ).hexdigest()
        conn.execute(sa.insert(content_releases).values(
            id=release_id, previous_release_id=expected_head,
            source_commit=os.environ.get("RQC_CONTENT_SOURCE_COMMIT"),
            manifest_hash=manifest_hash, published_by="replace-corrected-character-content",
        ))
        conn.execute(sa.text("""INSERT INTO content.release_characters
            (release_id, character_uid, locale, character_version_id, display_order)
            SELECT :new, character_uid, locale, character_version_id, display_order
            FROM content.release_characters WHERE release_id = :old"""),
            {"new": release_id, "old": expected_head})
        conn.execute(sa.text("""INSERT INTO content.release_chapters
            (release_id, character_uid, chapter_uid, locale, chapter_version_id,
             generation_profile_version_id, number)
            SELECT :new, character_uid, chapter_uid, locale, chapter_version_id,
                   generation_profile_version_id, number
            FROM content.release_chapters WHERE release_id = :old"""),
            {"new": release_id, "old": expected_head})
        for m in wanted_chars:
            conn.execute(sa.update(release_characters).where(
                release_characters.c.release_id == release_id,
                release_characters.c.character_uid == m.character_uid,
                release_characters.c.locale == m.locale,
            ).values(
                character_version_id=character_ids[m.character_uid, m.character_revision],
                display_order=m.display_order,
            ))
        for m in wanted_chapters:
            conn.execute(sa.update(release_chapters).where(
                release_chapters.c.release_id == release_id,
                release_chapters.c.chapter_uid == m.chapter_uid,
                release_chapters.c.locale == m.locale,
            ).values(
                chapter_version_id=chapter_ids[m.chapter_uid, m.chapter_revision],
                generation_profile_version_id=generation_ids[m.generation_profile_revision],
                number=m.number,
            ))

        after_chars = _rows(conn, release_characters, release_id)
        after_chapters = _rows(conn, release_chapters, release_id)
        if len(after_chars) != len(before_chars) or len(after_chapters) != len(before_chapters):
            raise RuntimeError("membership count changed")
        if {row for row in before_chars if row[:2] not in character_keys} != {
            row for row in after_chars if row[:2] not in character_keys
        }:
            raise RuntimeError("untouched character membership changed")
        if {row for row in before_chapters if row[1:3] not in chapter_keys} != {
            row for row in after_chapters if row[1:3] not in chapter_keys
        }:
            raise RuntimeError("untouched chapter membership changed")
        print(f"expected_head={expected_head} new_head={release_id}")
        print(f"replaced_characters={len(character_keys)} replaced_chapters={len(chapter_keys)}")
        print(f"preserved_characters={len(before_chars) - len(character_keys)} "
              f"preserved_chapters={len(before_chapters) - len(chapter_keys)}")
        if apply:
            conn.execute(sa.update(content_release_head).where(
                content_release_head.c.singleton == 1
            ).values(release_id=release_id))
            tx.commit()
            print("COMMITTED")
        else:
            tx.rollback()
            print("DRY-RUN: rolled back; database unchanged")
    except BaseException:
        if tx.is_active:
            tx.rollback()
        raise
    finally:
        conn.close()
        engine.dispose()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--expected-head", required=True)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--data-dir", type=Path, default=Path("data"))
    args = parser.parse_args()
    run(expected_head=args.expected_head, apply=args.apply, data_dir=args.data_dir)


if __name__ == "__main__":
    main()
