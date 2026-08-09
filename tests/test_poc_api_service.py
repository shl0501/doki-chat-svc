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
from relationship_quest_chat.poc_api.chapters import chapter_spec
from relationship_quest_chat.poc_api.service import PocRunStore
from tests.test_poc_live_generation import (
    ScriptedPipeline,
    ScriptedPipelineFactory,
    StubAssessment,
    StubDialogue,
    simple_assessment,
)


def _settled_run() -> dict:
    pipeline = ScriptedPipeline(
        dialogue_script=[StubDialogue("저도 뮤지컬을 자주 보러 가요.")],
        assess_script=[StubAssessment(simple_assessment())],
        final_script=[StubDialogue("아직은 잘 모르겠어요. 조금만 더 이야기해 봐요.")],
    )
    store = PocRunStore(pipeline_factory=ScriptedPipelineFactory(pipeline))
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
    """`_dto` now reads title/goalSummary from `chapters.py`'s catalog by
    chapter_id (the CHAPTER_META duplicate was deleted) — a contract rename that
    misses a catalog entry must raise here (`chapter_spec` raises `ValueError`
    for an unknown id) instead of silently describing a chapter that no longer
    exists."""
    assert chapter_spec(first_date_contract().chapter_id).chapter_id == (
        first_date_contract().chapter_id
    )
    assert chapter_spec(some_date_contract().chapter_id).chapter_id == (
        some_date_contract().chapter_id
    )


def test_dto_chapter_title_and_goal_summary_come_from_the_catalog() -> None:
    """The DTO's `chapter.title`/`chapter.goalSummary` must be byte-identical to
    `chapters.py`'s catalog entry — pins the I2 fix that removed the duplicated,
    drifted `CHAPTER_META` dict (ch3's goalSummary there still carried the stale
    "(POC 미배선)" suffix) in favor of a single catalog source."""
    pipeline = ScriptedPipeline()
    store = PocRunStore(pipeline_factory=ScriptedPipelineFactory(pipeline))
    run = store.create(character_id="han-seoyun", chapter_id="SOME_DATE_YAJANG")

    spec = chapter_spec("SOME_DATE_YAJANG")
    assert run["chapter"]["title"] == spec.title
    assert run["chapter"]["goalSummary"] == spec.goal_summary
    assert "POC 미배선" not in run["chapter"]["goalSummary"]


def test_chapter_three_create_and_normal_turn_work_with_stub_pipeline() -> None:
    """`create` now resolves every chapter through `chapter_spec`, so ch3 is no
    longer hardcoded-rejected. Real ch3 PASS needs a real pipeline (Task 7); here a
    stub pipeline stands in to confirm create and a normal turn still work."""
    pipeline = ScriptedPipeline(
        dialogue_script=[StubDialogue("여기 분위기 좋죠. 자주 오시나요?")],
        assess_script=[StubAssessment(simple_assessment())],
    )
    store = PocRunStore(pipeline_factory=ScriptedPipelineFactory(pipeline))
    run = store.create(
        character_id="han-seoyun",
        chapter_id=some_date_contract().chapter_id,
    )

    dto = store.send_message(run["runId"], "오늘 여기 분위기 좋네요.")

    assert dto["chapterId"] == some_date_contract().chapter_id
    assert dto["chapter"]["status"] == "ACTIVE"
