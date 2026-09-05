"""Reconcile only the five reviewed local chapter catalogs; dry-run by default.

Run inside the existing dokilabs-clean API container. Preserve chapter identities,
character metadata, user progression, and all other characters. Apply requires the
deployed chat catalog to exactly equal the reviewed proposal.
"""

import argparse
import asyncio
import hashlib
import json
import logging
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlparse
from uuid import UUID

import httpx
from app.config import get_settings
from app.db.session import AsyncSessionLocal, engine
from app.models.character.character import Character
from app.models.character.character_chapter import CharacterChapter
from app.services.character.availability import is_chat_ready
from sqlalchemy import select
from sqlalchemy.orm import selectinload

EXPECTED = {"lee-seoyeon", "lee-haeun", "han-somin", "park-sera", "seo-jian"}
FIELDS = {
    "mode": "mode",
    "entry_stage": "entryStage",
    "chapter_slug": "chapterSlug",
    "title": "title",
    "goal": "goal",
    "turn_limit": "turnLimit",
    "chat_chapter_revision": "chapterRevision",
}


def fingerprint(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, default=str).encode()).hexdigest()


async def main(args):
    engine.echo = False
    logging.getLogger("sqlalchemy.engine").setLevel(logging.WARNING)
    catalogs = json.loads(Path(args.catalog).read_text())["catalogs"]
    assert len(catalogs) == 5
    assert {c["characterSlug"] for c in catalogs} == EXPECTED
    settings = get_settings()
    assert urlparse(settings.chat_svc_base_url).hostname == "chat-api", "local target required"
    if args.apply:
        async with httpx.AsyncClient(timeout=15) as client:
            for catalog in catalogs:
                response = await client.get(
                    settings.chat_svc_base_url.rstrip("/")
                    + "/v1/characters/"
                    + catalog["characterUid"],
                    headers={
                        "X-RQC-Internal-Token": settings.chat_svc_internal_token,
                        "X-User-Id": "rp-catalog-sync",
                    },
                )
                response.raise_for_status()
                assert response.json() == catalog, "deployed catalog differs from reviewed proposal"

    async with AsyncSessionLocal() as db:
        chars = list(
            await db.scalars(
                select(Character)
                .options(selectinload(Character.chapters))
                .where(Character.handle.in_(EXPECTED))
                .with_for_update()
            )
        )
        assert len(chars) == 5
        by_handle = {c.handle: c for c in chars}
        plans, before = [], []
        for catalog in catalogs:
            character = by_handle[catalog["characterSlug"]]
            assert str(character.character_uid) == catalog["characterUid"]
            slots = {c.number: c for c in character.chapters}
            assert sorted(slots) in ([1, 2, 3], [1, 2, 3, 4])
            rows = sorted(catalog["chapters"], key=lambda c: c["number"])
            assert [r["number"] for r in rows] == [1, 2, 3, 4]
            before.append(
                {
                    "handle": character.handle,
                    "chapters": [
                        {
                            "number": n,
                            "uid": str(c.chapter_uid),
                            **{field: getattr(c, field) for field in FIELDS},
                            "synced_at": c.synced_at,
                        }
                        for n, c in sorted(slots.items())
                    ],
                }
            )
            simulated = []
            for row in rows:
                number = row["number"]
                uid = UUID(row["chapterUid"])
                assert row["kernelReady"] is True
                assert row["mode"] == ("CHAPTER" if number <= 3 else "FREE_CHAT")
                assert (
                    row["entryStage"]
                    == ["STRANGER", "ACQUAINTANCE", "FLIRTING", "DATING"][number - 1]
                )
                assert (
                    (isinstance(row["turnLimit"], int) and row["turnLimit"] > 0)
                    if number <= 3
                    else row["turnLimit"] is None
                )
                for key in ("title", "goal", "chapterRevision"):
                    assert isinstance(row[key], str) and row[key].strip()
                assert len(row["title"]) <= 200 and len(row["chapterRevision"]) <= 200
                existing = slots.get(number)
                owner = await db.scalar(
                    select(CharacterChapter).where(CharacterChapter.chapter_uid == uid)
                )
                if existing:
                    assert existing.chapter_uid == uid and owner.id == existing.id
                else:
                    assert number == 4 and owner is None, (
                        "new UID already belongs to another chapter"
                    )
                attrs = {field: row[key] for field, key in FIELDS.items()}
                simulated.append(
                    CharacterChapter(
                        character_id=character.id,
                        chapter_uid=uid,
                        number=number,
                        synced_at=datetime.now(UTC),
                        **attrs,
                    )
                )
                plans.append((character, existing, uid, number, attrs))
            assert is_chat_ready(simulated)

        before_digest = fingerprint(before)
        if args.expected_before:
            assert before_digest == args.expected_before, "catalog changed after preflight"
        if args.apply:
            assert args.expected_before, "apply requires the preflight fingerprint"
            now = datetime.now(UTC)
            for character, existing, uid, number, attrs in plans:
                row = existing
                if row is None:
                    row = CharacterChapter(
                        character_id=character.id, chapter_uid=uid, number=number
                    )
                    db.add(row)
                for field, value in attrs.items():
                    setattr(row, field, value)
                row.synced_at = now
            await db.flush()
            for character in chars:
                rows = list(
                    await db.scalars(
                        select(CharacterChapter).where(
                            CharacterChapter.character_id == character.id
                        )
                    )
                )
                assert is_chat_ready(rows)
            await db.commit()
        else:
            await db.rollback()
        print(
            json.dumps(
                {
                    "applied": args.apply,
                    "characters": len(chars),
                    "chapters": len(plans),
                    "existingChapters": sum(row is not None for _, row, *_ in plans),
                    "newFreeChatChapters": sum(row is None for _, row, *_ in plans),
                    "beforeDigest": before_digest,
                    "catalogDigest": fingerprint(catalogs),
                    "expectedReady": 5,
                }
            )
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--catalog", required=True)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--expected-before")
    asyncio.run(main(parser.parse_args()))
