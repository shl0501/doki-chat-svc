"""POC 챕터 카탈로그 — `domain.chapter.module_registry`로 위임하는 얇은 호환 층.

정본은 `domain/chapter/module_registry.py`다(설계 §9.1). 이 모듈은 기존 호출처
(`poc_api/service.py`, `poc_api/generation.py`, 테스트)가 쓰는 이름 세 개만 남긴다.
`PocChapterSpec`이 갖던 다섯 필드는 `ChapterModule`의 부분집합이라 별도 dataclass를
유지하면 같은 사실의 두 번째 정본이 된다 — 그래서 별칭으로 붙인다.

페이즈 4에서 `GET /v1/characters`가 모듈 registry를 직접 읽게 되면 이 파일은 사라진다.
"""

from __future__ import annotations

from relationship_quest_chat.domain.chapter.module_registry import (
    ChapterModule,
    chapter_module,
    chapter_module_ids,
)

PocChapterSpec = ChapterModule

CHAPTERS: dict[str, ChapterModule] = {
    chapter_id: chapter_module(chapter_id) for chapter_id in chapter_module_ids()
}


def chapter_spec(chapter_id: str) -> ChapterModule:
    """`chapter_module`의 별칭. 미등록 chapterId는 `UnknownChapterModule`(=`ValueError`)."""

    return chapter_module(chapter_id)


__all__ = ["CHAPTERS", "PocChapterSpec", "chapter_spec"]
