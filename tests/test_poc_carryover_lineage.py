"""계보(lineage) 모델 — RunRecord 확장, PASS archive, carryover 자격.

이 Task는 여전히 합성 대사/assessment 위에서 동작한다(실배선은 Task 4). 여기서 고정하는
것은 PASS run이 `ChapterDialogueArchive`로 저장되고, 후속 챕터 create가 그 archive를
`required_predecessor_chapter_ids`와 정확히 대조해서만 carryover를 받아들인다는 계보
규약이다.
"""

from __future__ import annotations

import pytest

from relationship_quest_chat.domain.relationship.models import Stage
from relationship_quest_chat.poc_api.service import PocRunStore, RunRecord
from tests.test_poc_generation import make_pass_archive

# 순수 결정론적 synthetic 흐름으로 ch1 PASS를 유도하는 시퀀스. `_synthetic_assessment`는
# 홀수 턴 RESPECTFUL_CURIOSITY/FAMILIARITY, 짝수 턴 THOUGHTFUL_SELF_DISCLOSURE/TRUST를
# 기본으로 배정하므로(좋/재미/웃 override 회피), 4턴이면 positiveMeaningfulTurns>=4와
# distinctPositiveReasons>=2가 모두 채워진다. turn_no>=3부터는 캐릭터 대사가 자동으로
# 뮤지컬을 언급해(`_stub_dialogue`) prerequisite disclosure도 함께 채워진다.
_CH1_PASS_MESSAGES = (
    "안녕하세요, 만나서 반가워요.",
    "저는 평소에 조용한 카페에서 책 읽는 걸 즐기는 편이에요.",
    "이 동네에는 자주 오시는 편인가요?",
    "저는 주말마다 이 근처를 산책하곤 해요.",
)


def _pass_ch1_run(store: PocRunStore) -> dict:
    run = store.create(
        character_id="han-seoyun",
        chapter_id="FIRST_MEETING_CAFE",
        meeting_context="ARRANGED_INTRODUCTION",
    )
    for message in _CH1_PASS_MESSAGES:
        store.send_message(run["runId"], message)
    final = store.send_message(run["runId"], "다음에 같이 뮤지컬 보러 가실래요?")
    assert final["settlement"] is not None
    assert final["settlement"]["outcome"] == "PASS", final["settlement"]
    return final


def test_fresh_run_opens_new_quest_session() -> None:
    store = PocRunStore()

    run_a = store.create(character_id="han-seoyun", chapter_id="FIRST_MEETING_CAFE")
    run_b = store.create(character_id="han-seoyun", chapter_id="FIRST_MEETING_CAFE")

    assert run_a["debug"]["questSessionId"]
    assert run_b["debug"]["questSessionId"]
    assert run_a["debug"]["questSessionId"] != run_b["debug"]["questSessionId"]


def test_ch1_pass_records_archive() -> None:
    store = PocRunStore()

    final = _pass_ch1_run(store)

    rec = store._runs[final["runId"]]
    assert rec.pass_archive is not None
    assert rec.pass_archive.chapter_id == "FIRST_MEETING_CAFE"
    assert rec.pass_archive.resulting_stage == Stage.ACQUAINTANCE
    assert rec.pass_archive.messages[-2].content == "다음에 같이 뮤지컬 보러 가실래요?"
    assert rec.pass_archive.messages[-1].content == final["characterDialogue"]


def test_ch2_create_with_carryover_inherits_lineage() -> None:
    store = PocRunStore()
    final = _pass_ch1_run(store)
    ch1_run_id = final["runId"]
    ch1_archive = store._runs[ch1_run_id].pass_archive

    ch2 = store.create(
        character_id="han-seoyun",
        chapter_id="FIRST_DATE_MUSICAL",
        carryover_from_run_id=ch1_run_id,
    )

    ch2_rec = store._runs[ch2["runId"]]
    assert ch2_rec.quest_session_id == store._runs[ch1_run_id].quest_session_id
    assert ch2_rec.prior_archives == (ch1_archive,)
    assert ch2["debug"]["carryover"] == {
        "fromRunId": ch1_run_id,
        "priorChapterIds": ["FIRST_MEETING_CAFE"],
    }


def test_carryover_rejects_non_pass_run() -> None:
    store = PocRunStore()
    ch1 = store.create(character_id="han-seoyun", chapter_id="FIRST_MEETING_CAFE")

    with pytest.raises(ValueError):
        store.create(
            character_id="han-seoyun",
            chapter_id="FIRST_DATE_MUSICAL",
            carryover_from_run_id=ch1["runId"],
        )


def test_carryover_rejects_wrong_predecessor() -> None:
    store = PocRunStore()
    final = _pass_ch1_run(store)

    with pytest.raises(ValueError):
        store.create(
            character_id="han-seoyun",
            chapter_id="SOME_DATE_YAJANG",
            carryover_from_run_id=final["runId"],
        )


def test_carryover_rejects_for_ch1() -> None:
    store = PocRunStore()
    final = _pass_ch1_run(store)

    with pytest.raises(ValueError):
        store.create(
            character_id="han-seoyun",
            chapter_id="FIRST_MEETING_CAFE",
            carryover_from_run_id=final["runId"],
        )


def test_carryover_options_lists_eligible_and_reasons() -> None:
    store = PocRunStore()
    final = _pass_ch1_run(store)
    ch1_pass_run_id = final["runId"]

    in_progress = store.create(character_id="han-seoyun", chapter_id="FIRST_MEETING_CAFE")
    in_progress_run_id = in_progress["runId"]

    # ch2 PASS with no carried-over memory — injected directly per the task brief
    # (internal dict access is explicitly allowed for this case).
    fabricated_archive = make_pass_archive(
        "FIRST_DATE_MUSICAL", Stage.FLIRTING, quest_session_id="quest_fabricated"
    )
    fabricated = RunRecord(
        run_id="run_fabricated_ch2_no_memory",
        character_id="han-seoyun",
        chapter_id="FIRST_DATE_MUSICAL",
        quest_session_id="quest_fabricated",
        snapshot=None,  # unused by carryover resolution
        pass_archive=fabricated_archive,
    )
    store._runs[fabricated.run_id] = fabricated

    ch2_options = store.carryover_options("FIRST_DATE_MUSICAL")
    assert ch2_options["chapterId"] == "FIRST_DATE_MUSICAL"
    eligible_ids = {o["runId"] for o in ch2_options["options"]}
    ineligible_ids = {i["runId"] for i in ch2_options["ineligible"]}
    assert ch1_pass_run_id in eligible_ids
    assert in_progress_run_id in ineligible_ids
    not_pass_reason = next(
        i["reason"] for i in ch2_options["ineligible"] if i["runId"] == in_progress_run_id
    )
    assert not_pass_reason

    ch3_options = store.carryover_options("SOME_DATE_YAJANG")
    ch3_ineligible_ids = {i["runId"] for i in ch3_options["ineligible"]}
    assert fabricated.run_id in ch3_ineligible_ids
    incomplete_chain_reason = next(
        i["reason"] for i in ch3_options["ineligible"] if i["runId"] == fabricated.run_id
    )
    # Distinct reason family from "not a PASS run" — this run *is* a PASS run, it
    # just carries no predecessor memory, so the chain is short of what ch3 needs.
    assert incomplete_chain_reason != not_pass_reason
    assert "predecessors" in incomplete_chain_reason
