"""Placeholder chapter UIDs that the api-svc ledger has not issued yet.

A `chapterUid` is issued by the api-svc ledger, never invented locally — the two
services join runs to content on that UID, so a locally minted one would bind a
release to an identifier nothing else knows. The FREE_CHAT 통화 챕터 was authored
before its ledger entry existed, so its UID sits here until the real one lands;
`relationship-quest-content publish` refuses any release that still contains one
unless the operator passes `--allow-placeholder-uids`.
"""

from __future__ import annotations

from uuid import UUID

from relationship_quest_chat.domain.content.aggregates import CompiledRelease

PLACEHOLDER_CHAPTER_UIDS = frozenset({UUID("a7c0f1e2-5d3b-4c9e-9f21-7b6e2d4c8a10")})


def placeholder_chapter_uids(compiled: CompiledRelease) -> tuple[UUID, ...]:
    """Return, sorted, the placeholder chapter UIDs this compiled release binds."""

    found = {
        item.chapter_uid
        for item in compiled.chapters
        if item.chapter_uid in PLACEHOLDER_CHAPTER_UIDS
    }
    return tuple(sorted(found, key=str))


__all__ = ["PLACEHOLDER_CHAPTER_UIDS", "placeholder_chapter_uids"]
