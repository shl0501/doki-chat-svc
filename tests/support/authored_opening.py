"""저작 첫 마디를 지운 콘텐츠 프록시 — turn 0 **생성** 경로를 검증하는 테스트용.

활성 CHAPTER 콘텐츠는 이제 `chapterDefinition.opening`을 가지므로, 그대로 두면 run 생성이
첫 마디를 pin하고 `opening:stream`은 준비된 턴으로 끝난다. 생성 경로(accepted → draft →
output_ready, safety fallback, worker claim)를 보려면 이 프록시로 저작본을 벗겨야 한다.
"""

from __future__ import annotations

from dataclasses import replace
from typing import Any


def strip_authored_opening(content: Any) -> Any:
    definition = replace(content.chapter.definition, opening=None)
    return replace(content, chapter=replace(content.chapter, definition=definition))


class WithoutAuthoredOpening:
    def __init__(self, base: Any) -> None:
        self._base = base

    def __getattr__(self, name: str) -> Any:
        return getattr(self._base, name)

    def run_content(self, **kwargs: Any) -> Any:
        return strip_authored_opening(self._base.run_content(**kwargs))

    def pinned_run_content(self, ref: Any) -> Any:
        return strip_authored_opening(self._base.pinned_run_content(ref))


__all__ = ["WithoutAuthoredOpening", "strip_authored_opening"]
