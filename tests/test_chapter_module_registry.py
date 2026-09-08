"""챕터 모듈 registry — 흩어진 챕터 dict의 유일한 정본.

`poc_api/chapters.py:CHAPTERS`와 `application/chapter_progression.py:_CONTRACT_BUILDERS`가
같은 사실을 두 벌 들고 있던 것을 여기로 수렴한다(설계 §9.1). 시작 상태 수치의 Golden pin
대조는 원래 `tests/test_poc_chapter_catalog.py`가 갖고 있었고, 정본이 옮겨왔으므로 단언도
함께 옮겨왔다.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from relationship_quest_chat.adapters.content.chapter_files import load_chapter_assets
from relationship_quest_chat.application.run_support import CHAPTER_OPENING_LINE
from relationship_quest_chat.domain.chapter.module_registry import (
    ChapterModule,
    UnknownChapterModule,
    chapter_module,
    chapter_module_ids,
)
from relationship_quest_chat.domain.chapter.template_assets import ChapterPromptAssets
from relationship_quest_chat.domain.relationship.models import Stage

REPO = Path(__file__).resolve().parents[1]
ROUTER_FIXTURES = REPO / "tests" / "fixtures" / "router_scenarios"


def _pinned_initial(dataset_dir: str) -> dict:
    line = (
        (ROUTER_FIXTURES / f"{dataset_dir}.jsonl")
        .read_text(encoding="utf-8")
        .splitlines()[0]
    )
    return json.loads(line)["initialRelationshipState"]


def test_every_chapter_module_pins_the_same_opening_line() -> None:
    """Catch a chapter that starts without the authored greeting."""
    assert CHAPTER_OPENING_LINE == "안녕하세요, 반가워요."
    for chapter_id in chapter_module_ids():
        assert chapter_module(chapter_id).opening_line == CHAPTER_OPENING_LINE


def test_registry_order_is_the_authored_chapter_order() -> None:
    assert chapter_module_ids() == (
        "FIRST_MEETING_CAFE",
        "FIRST_DATE_MUSICAL",
        "SOME_DATE_YAJANG",
    )


def test_every_module_builds_its_own_contract() -> None:
    for chapter_id in chapter_module_ids():
        module = chapter_module(chapter_id)
        assert isinstance(module, ChapterModule)
        assert module.chapter_key == chapter_id
        assert module.contract_factory(
            assets=load_chapter_assets(chapter_id)
        ).chapter_key == chapter_id


def test_turn_limit_and_entry_stage_literals_match_the_contract() -> None:
    """리터럴로 소유하는 대가는 드리프트 위험이다 — 그 위험을 이 테스트가 없앤다.

    카탈로그 응답이 계약을 만들면 ch2·ch3 빌더가 매 요청 `load_chapter_assets()`로
    파일(나중엔 DB)을 읽으므로 리터럴을 둔다(설계 §9.1).
    """

    for chapter_id in chapter_module_ids():
        module = chapter_module(chapter_id)
        contract = module.contract_factory(assets=load_chapter_assets(chapter_id))
        assert module.turn_limit == 10
        assert module.turn_limit == contract.turn_limit
        assert module.entry_stage is contract.entry_stage


def test_initial_state_stage_matches_the_entry_stage() -> None:
    for chapter_id in chapter_module_ids():
        module = chapter_module(chapter_id)
        assert module.initial_state.stage is module.entry_stage


def test_ch1_initial_state_is_the_default_stranger_state() -> None:
    state = chapter_module("FIRST_MEETING_CAFE").initial_state
    assert state.stage is Stage.STRANGER
    assert (state.familiarity, state.trust, state.comfort, state.attraction) == (
        10,
        10,
        10,
        5,
    )


def test_ch2_initial_state_matches_pinned_golden() -> None:
    pinned = _pinned_initial("core-first-date-golden-v0.2.0")
    state = chapter_module("FIRST_DATE_MUSICAL").initial_state
    assert state.stage is Stage.ACQUAINTANCE
    assert (state.familiarity, state.trust, state.comfort, state.attraction) == (
        pinned["familiarity"],
        pinned["trust"],
        pinned["comfort"],
        pinned["attraction"],
    )


def test_ch3_initial_state_matches_pinned_golden() -> None:
    pinned = _pinned_initial("core-some-date-golden-v0.2.0")
    state = chapter_module("SOME_DATE_YAJANG").initial_state
    assert state.stage is Stage.FLIRTING
    assert (state.familiarity, state.trust, state.comfort, state.attraction) == (
        pinned["familiarity"],
        pinned["trust"],
        pinned["comfort"],
        pinned["attraction"],
    )


def test_display_meta_is_byte_identical_to_the_current_catalog_strings() -> None:
    """D5(기존 거동 불변): run DTO의 `chapter.title`/`goalSummary`가 이 값들이다."""

    assert chapter_module("FIRST_MEETING_CAFE").title == "카페 첫 만남"
    assert chapter_module("FIRST_MEETING_CAFE").goal_summary == (
        "사용자가 뮤지컬 애프터를 신청하고 수락받는다"
    )
    assert chapter_module("FIRST_DATE_MUSICAL").title == "뮤지컬 첫 데이트"
    assert chapter_module("FIRST_DATE_MUSICAL").goal_summary == (
        "상호 호감을 확인하고 썸 단계로 진입한다"
    )
    assert chapter_module("SOME_DATE_YAJANG").title == "야장 술자리"
    assert chapter_module("SOME_DATE_YAJANG").goal_summary == "고백으로 연인 관계를 확정한다"


def test_all_three_modules_are_kernel_ready() -> None:
    assert [chapter_module(cid).kernel_ready for cid in chapter_module_ids()] == [
        True,
        True,
        True,
    ]


def test_contract_factory_accepts_the_assets_keyword_for_every_module() -> None:
    """`contract_factory`가 챕터 분기 없이 자산을 주입받는다 — Phase 3의 주입 seam 전제."""

    injected = ChapterPromptAssets(
        chapter_asset_id="injected-context-v1",
        chapter_key="INJECTED_CHAPTER",
        scene_facts=("주입된 장면 사실",),
        relationship_canon=("주입된 관계 정본",),
        activity_candidates=(),
    )

    for chapter_id in chapter_module_ids():
        contract = chapter_module(chapter_id).contract_factory(assets=injected)
        assert contract.chapter_key == chapter_id


def test_unknown_chapter_id_raises_unknown_chapter_module() -> None:
    with pytest.raises(UnknownChapterModule, match="unknown chapterId: UNKNOWN"):
        chapter_module("UNKNOWN")


def test_unknown_chapter_module_is_a_value_error() -> None:
    """`poc_api/service.py:516`과 `_resolve_carryover`가 `ValueError`를 잡는다 —
    예외 타입을 좁히면 그 호출처의 거동이 바뀐다."""

    assert issubclass(UnknownChapterModule, ValueError)
