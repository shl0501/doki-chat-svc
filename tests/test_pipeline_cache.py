"""파이프라인 캐시는 통화 수만큼 자라지 않는다 — 65번째 키가 가장 오래된 것을 밀어낸다.

키에는 계보 archive digest가 들어간다. 통화를 한 번 더 끝낼 때마다 계보가 하나 길어지므로
키 공간이 프로세스 수명 내내 커진다 — 상한이 없으면 캐시는 절대 줄지 않는다.
"""

from __future__ import annotations

import pytest

from relationship_quest_chat.application.pipeline_cache import (
    PIPELINE_CACHE_MAX_ENTRIES,
    LruCache,
)
from relationship_quest_chat.application.run_handle import AppContext
from relationship_quest_chat.chat_generation_worker.dialogue import PipelineTextGenerator


def test_the_65th_key_evicts_the_oldest() -> None:
    cache: LruCache[int, str] = LruCache()
    for index in range(PIPELINE_CACHE_MAX_ENTRIES):
        cache[index] = f"pipeline-{index}"

    assert len(cache) == PIPELINE_CACHE_MAX_ENTRIES
    assert cache.get(0) == "pipeline-0"

    cache[PIPELINE_CACHE_MAX_ENTRIES] = "pipeline-new"

    assert len(cache) == PIPELINE_CACHE_MAX_ENTRIES
    # 0은 방금 읽어서 가장 최근이 됐으므로 살아남고, 그다음으로 오래된 1이 밀려난다.
    assert cache.get(0) == "pipeline-0"
    assert cache.get(1) is None
    assert cache.get(PIPELINE_CACHE_MAX_ENTRIES) == "pipeline-new"


def test_a_repeated_key_does_not_grow_the_cache() -> None:
    cache: LruCache[str, str] = LruCache()
    for _ in range(PIPELINE_CACHE_MAX_ENTRIES * 2):
        cache["same"] = "pipeline"

    assert len(cache) == 1


def test_max_entries_must_be_positive() -> None:
    with pytest.raises(ValueError, match="at least 1"):
        LruCache(max_entries=0)


def test_both_pipeline_holders_use_the_bounded_cache() -> None:
    """상한은 두 캐시 모두에 걸린다 — api 경로와 생성 워커."""

    ctx = AppContext(
        repository=object(),  # type: ignore[arg-type]
        pipeline_factory=object(),  # type: ignore[arg-type]
        content_repository=object(),  # type: ignore[arg-type]
        runtime=object(),  # type: ignore[arg-type]
        runs={},
        final_barrier_timeout_seconds=1.0,
        include_debug=False,
        generated_session_opening_enabled=False,
    )
    generator = PipelineTextGenerator(
        object(),  # type: ignore[arg-type]
        object(),  # type: ignore[arg-type]
    )

    assert isinstance(ctx.pipelines, LruCache)
    assert isinstance(generator._pipelines, LruCache)
