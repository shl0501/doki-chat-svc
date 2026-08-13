"""`poc_api.chapters`는 이제 모듈 registry 위임 층이다 — 위임만 고정한다.

시작 상태의 Golden pin 대조와 계약 값 일치는 `tests/test_chapter_module_registry.py`가
소유한다. 정본이 옮겨갔으므로 단언도 함께 옮겼고, 여기서 두 벌로 유지하면 이 태스크가
없애려는 중복이 그대로 남는다.
"""

from __future__ import annotations

import pytest

from relationship_quest_chat.domain.chapter.module_registry import (
    ChapterModule,
    chapter_module,
    chapter_module_ids,
)
from relationship_quest_chat.domain.relationship.models import Stage
from relationship_quest_chat.poc_api.chapters import CHAPTERS, PocChapterSpec, chapter_spec


def test_poc_chapter_spec_is_the_chapter_module_type() -> None:
    """별도 dataclass를 두면 두 정본이 갈라진다 — 별칭으로 붙여 그 여지를 없앤다."""

    assert PocChapterSpec is ChapterModule


def test_catalog_delegates_to_the_module_registry() -> None:
    assert tuple(CHAPTERS) == chapter_module_ids()
    for chapter_id, spec in CHAPTERS.items():
        assert spec is chapter_module(chapter_id)
        assert spec.contract_factory().chapter_id == chapter_id


def test_chapter_spec_returns_the_registry_object() -> None:
    assert chapter_spec("SOME_DATE_YAJANG") is chapter_module("SOME_DATE_YAJANG")


def test_chapter_spec_still_exposes_the_five_fields_its_callers_read() -> None:
    """`service.py`의 `create`/`_dto`와 `generation.py`의 `make`가 읽는 필드들."""

    spec = chapter_spec("SOME_DATE_YAJANG")
    assert spec.chapter_id == "SOME_DATE_YAJANG"
    assert spec.title == "야장 술자리"
    assert spec.goal_summary == "고백으로 연인 관계를 확정한다"
    assert spec.initial_state.stage is Stage.FLIRTING
    assert spec.contract_factory().chapter_id == "SOME_DATE_YAJANG"


def test_unknown_chapter_rejected() -> None:
    with pytest.raises(ValueError, match="unknown chapterId: UNKNOWN"):
        chapter_spec("UNKNOWN")
