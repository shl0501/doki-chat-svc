"""`publish`가 원장이 발급하지 않은 placeholder chapterUid를 기본 거절하는지 본다."""

from __future__ import annotations

from pathlib import Path
from uuid import UUID

import pytest

from relationship_quest_chat.content_cli.compiler import AggregateCompiler
from relationship_quest_chat.content_cli.loader import load_data_tree
from relationship_quest_chat.content_cli.placeholders import (
    PLACEHOLDER_CHAPTER_UIDS,
    placeholder_chapter_uids,
)
from relationship_quest_chat.content_cli.publish import (
    ContentPublishError,
    PlaceholderChapterUid,
    publish,
)
from relationship_quest_chat.domain.content.aggregates import GenerationModelConfigSelection

DATA = Path(__file__).parents[1] / "data"
VIDEO_CALL_UID = UUID("a7c0f1e2-5d3b-4c9e-9f21-7b6e2d4c8a10")


class _ExplodingEngine:
    """DB 접근이 일어나면 즉시 실패한다 — 가드는 어떤 쓰기보다 먼저다."""

    def begin(self):  # pragma: no cover - 호출되면 그 자체가 실패다
        raise AssertionError("publish touched the database before the placeholder guard")

    connect = begin


def test_real_tree_still_binds_the_video_call_placeholder() -> None:
    compiled = AggregateCompiler(DATA).compile(
        load_data_tree(DATA), GenerationModelConfigSelection.defaults()
    )

    assert placeholder_chapter_uids(compiled) == (VIDEO_CALL_UID,)
    assert VIDEO_CALL_UID in PLACEHOLDER_CHAPTER_UIDS


def test_publish_refuses_the_real_tree_without_the_flag() -> None:
    with pytest.raises(PlaceholderChapterUid) as raised:
        publish(data_dir=DATA, engine=_ExplodingEngine())  # type: ignore[arg-type]

    message = str(raised.value)
    assert isinstance(raised.value, ContentPublishError)
    assert "placeholder chapterUid(s) not issued by the api-svc ledger" in message
    assert str(VIDEO_CALL_UID) in message
    assert "--allow-placeholder-uids" in message


@pytest.mark.pg
def test_publish_accepts_the_real_tree_with_the_flag(pg_content_clean) -> None:
    report = publish(data_dir=DATA, engine=pg_content_clean, allow_placeholder_uids=True)

    assert report.release_created is True
    assert report.chapters > 0
