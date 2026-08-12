"""저장소 adapter가 재수화 때 챕터 자산을 해석하는 규칙(§9.3).

pin이 권위다: run 행의 `content_revisions["chapter_asset"]`이 있으면 그 revision을
해석하고, 없을 때만(0002 이전 행) 현행 pointer로 폴백한다. 콘텐츠 source가 아예
주입되지 않은 구성(평가·테스트)에서는 `None`을 돌려주고, 그러면
`snapshot_from_rows`가 기존 파일 폴백을 그대로 탄다.

`content_definitions` 행은 불변이라 `(kind, revision)` 단위로 프로세스 캐시된다(§8.3).
그래서 `load_run`/`list_runs`/`send_message`마다 호출돼도 pin이 있는 경로는 추가
질의를 만들지 않는다 — pointer 폴백만 매번 조회한다.
"""

from __future__ import annotations

from collections.abc import Mapping

from relationship_quest_chat.domain.chapter.template_assets import ChapterPromptAssets
from relationship_quest_chat.domain.content.resolvers import (
    chapter_assets_for_chapter,
    resolve_chapter_assets,
)
from relationship_quest_chat.ports.content_registry import ContentDefinitionSource

CHAPTER_ASSET_PIN_KEY = "chapter_asset"


def resolve_run_chapter_assets(
    source: ContentDefinitionSource | None,
    *,
    chapter_id: str,
    content_revisions: Mapping[str, str],
) -> ChapterPromptAssets | None:
    if source is None:
        return None
    revision = content_revisions.get(CHAPTER_ASSET_PIN_KEY)
    if revision:
        return resolve_chapter_assets(source, revision)
    assets, _ = chapter_assets_for_chapter(source, chapter_id)
    return assets


__all__ = ["CHAPTER_ASSET_PIN_KEY", "resolve_run_chapter_assets"]
