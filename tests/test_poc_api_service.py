"""POC API regression cover for the domain seams it reads through.

`PocRunStore` reads `FinalSettlementMetrics` and the chapter contracts directly, but
had no test of its own: the ch3 merge renamed `musical_preference_disclosed` to
`prerequisite_disclosed` and the settlement payload kept the old attribute, an
`AttributeError` reachable in two API calls that the whole suite stayed green through.
These tests pin the two seams that broke.
"""

from __future__ import annotations

from relationship_quest_chat.domain.chapter.contract import (
    first_date_contract,
    some_date_contract,
)
from relationship_quest_chat.poc_api.service import CHAPTER_META, PocRunStore


def _settled_run() -> dict:
    store = PocRunStore()
    run = store.create(
        character_id="han-seoyun",
        chapter_id="FIRST_MEETING_CAFE",
        meeting_context="ARRANGED_INTRODUCTION",
    )
    store.send_message(run["runId"], "뮤지컬 좋아하세요? 어떤 작품 보셨어요?")
    return store.send_message(run["runId"], "다음에 같이 뮤지컬 보러 가실래요?")


def test_settlement_payload_exposes_prerequisite_metric() -> None:
    settlement = _settled_run()["settlement"]

    assert settlement is not None
    assert isinstance(settlement["metrics"]["prerequisiteSatisfied"], bool)
    assert settlement["outcome"] in {"PASS", "HOLD", "FAIL"}


def test_chapter_ids_match_the_live_contracts() -> None:
    """CHAPTER_META names chapters by id; a contract rename that misses it leaves
    the API describing a chapter that no longer exists."""
    assert first_date_contract().chapter_id in CHAPTER_META
    assert some_date_contract().chapter_id in CHAPTER_META


def test_chapter_three_create_and_normal_turn_work_synthetically() -> None:
    """`create` now resolves every chapter through `chapter_spec`, so ch3 is no
    longer hardcoded-rejected. A synthetic ch3 PASS stays unreachable (the
    vulnerability prerequisite is never produced by the synthetic assessor), but
    create and a normal turn must work."""
    store = PocRunStore()
    run = store.create(
        character_id="han-seoyun",
        chapter_id=some_date_contract().chapter_id,
    )

    dto = store.send_message(run["runId"], "오늘 여기 분위기 좋네요.")

    assert dto["chapterId"] == some_date_contract().chapter_id
    assert dto["chapter"]["status"] == "ACTIVE"
