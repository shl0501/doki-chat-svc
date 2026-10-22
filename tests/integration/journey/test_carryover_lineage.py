"""계보(lineage) 모델 — RunRecord 확장, PASS archive, carryover 자격.

Task 4에서 합성 대사/assessment 경로가 삭제됐으므로, 여기서도 stub pipeline을 주입해
실배선과 같은 계약(`generate_dialogue`/`assess_turn` → commit/project)으로 ch1 PASS를
유도한다. 이 파일이 고정하는 것은 여전히 계보 규약이다 — PASS run이
`ChapterDialogueArchive`로 저장되고, 후속 챕터 create가 그 archive를
`required_predecessor_chapter_ids`와 정확히 대조해서만 carryover를 받아들인다.
"""

from __future__ import annotations

import pytest

from relationship_quest_chat.application.run_support import DEFAULT_LOCAL_USER_ID
from relationship_quest_chat.domain.relationship.models import Stage
from relationship_quest_chat.ports.chapter_run_repository import NewRun
from tests.support.content import (
    ACTIVE_CH1_UID,
    ACTIVE_CH2_UID,
    ACTIVE_CH3_UID,
    ACTIVE_CHARACTER_UID,
    OTHER_ACTIVE_CH2_UID,
    OTHER_ACTIVE_CHARACTER_UID,
)
from tests.support.pass_snapshot import completed_pass_snapshot
from tests.support.scripted_pipeline import (
    pass_ch1_run,
    store_for_ch1_pass,
)


def test_second_open_run_for_same_user_character_is_rejected() -> None:
    store = store_for_ch1_pass()

    run_a = store.create(character_uid=ACTIVE_CHARACTER_UID, chapter_uid=ACTIVE_CH1_UID)
    with pytest.raises(ValueError, match="open run"):
        store.create(character_uid=ACTIVE_CHARACTER_UID, chapter_uid=ACTIVE_CH1_UID)
    assert run_a["runId"]


def test_ch1_pass_records_archive() -> None:
    store = store_for_ch1_pass()

    final = pass_ch1_run(store)

    rec = store._handle.require(final["runId"])
    assert rec.pass_archive is not None
    assert rec.pass_archive.chapter_uid == ACTIVE_CH1_UID
    assert rec.pass_archive.resulting_stage == Stage.ACQUAINTANCE
    assert rec.pass_archive.messages[-2].content == "다음에 같이 뮤지컬 보러 가실래요?"
    assert rec.pass_archive.messages[-1].content == final["characterDialogue"]


def test_ch2_create_with_carryover_inherits_lineage() -> None:
    store = store_for_ch1_pass()
    final = pass_ch1_run(store)
    ch1_run_id = final["runId"]
    ch1_archive = store._handle.require(ch1_run_id).pass_archive

    ch2 = store.create(
        character_uid=ACTIVE_CHARACTER_UID,
        chapter_uid=ACTIVE_CH2_UID,
        carryover_from_run_id=ch1_run_id,
    )

    ch2_rec = store._handle.require(ch2["runId"])
    assert ch2_rec.carryover_from_run_id == ch1_run_id
    assert ch2_rec.prior_archives == (ch1_archive,)
    assert ch2["debug"]["carryover"] == {
        "fromRunId": ch1_run_id,
        "priorChapterUids": [str(ACTIVE_CH1_UID)],
    }


def test_carryover_rejects_non_pass_run() -> None:
    store = store_for_ch1_pass()
    ch1 = store.create(character_uid=ACTIVE_CHARACTER_UID, chapter_uid=ACTIVE_CH1_UID)

    with pytest.raises(ValueError):
        store.create(
            character_uid=ACTIVE_CHARACTER_UID,
            chapter_uid=ACTIVE_CH2_UID,
            carryover_from_run_id=ch1["runId"],
        )


def test_carryover_rejects_wrong_predecessor() -> None:
    store = store_for_ch1_pass()
    final = pass_ch1_run(store)

    with pytest.raises(ValueError):
        store.create(
            character_uid=ACTIVE_CHARACTER_UID,
            chapter_uid=ACTIVE_CH3_UID,
            carryover_from_run_id=final["runId"],
        )


def test_carryover_rejects_for_ch1() -> None:
    store = store_for_ch1_pass()
    final = pass_ch1_run(store)

    with pytest.raises(ValueError):
        store.create(
            character_uid=ACTIVE_CHARACTER_UID,
            chapter_uid=ACTIVE_CH1_UID,
            carryover_from_run_id=final["runId"],
        )


def test_carryover_rejects_and_hides_a_different_characters_pass_run() -> None:
    store = store_for_ch1_pass()
    han_final = pass_ch1_run(store)
    han_run_id = han_final["runId"]

    with pytest.raises(ValueError, match="different characterUid"):
        store.create(
            character_uid=OTHER_ACTIVE_CHARACTER_UID,
            chapter_uid=OTHER_ACTIVE_CH2_UID,
            carryover_from_run_id=han_run_id,
        )

    other_options = store.carryover_options(
        OTHER_ACTIVE_CHARACTER_UID, OTHER_ACTIVE_CH2_UID
    )
    assert all(option["runId"] != han_run_id for option in other_options["options"])
    assert all(entry["runId"] != han_run_id for entry in other_options["ineligible"])


def test_carryover_options_lists_eligible_and_reasons() -> None:
    store = store_for_ch1_pass()
    final = pass_ch1_run(store)
    ch1_pass_run_id = final["runId"]

    non_pass_run_id = store.create(
        character_uid=ACTIVE_CHARACTER_UID, chapter_uid=ACTIVE_CH1_UID
    )["runId"]
    store.abandon(non_pass_run_id)

    # A persisted legacy/corrupt PASS with no predecessor memory must be listed
    # as ineligible. Seed storage, never a process-only projection.
    fabricated_run_id = "run_fabricated_ch2_no_memory"
    content = store._handle.current_content(ACTIVE_CHARACTER_UID, ACTIVE_CH2_UID, locale="ko")
    store._repository.create_run(
        NewRun(
            run_id=fabricated_run_id,
            user_id=DEFAULT_LOCAL_USER_ID,
            character_uid=ACTIVE_CHARACTER_UID,
            chapter_uid=ACTIVE_CH2_UID,
            meeting_context=None,
            carryover_from_run_id=None,
            content=content,
        ),
        initial_snapshot=completed_pass_snapshot(
            content.chapter.contract, run_id=fabricated_run_id, assets=content.chapter.assets
        ),
    )

    ch2_options = store.carryover_options(ACTIVE_CHARACTER_UID, ACTIVE_CH2_UID)
    assert ch2_options["chapterUid"] == str(ACTIVE_CH2_UID)
    eligible_ids = {o["runId"] for o in ch2_options["options"]}
    ineligible_ids = {i["runId"] for i in ch2_options["ineligible"]}
    assert ch1_pass_run_id in eligible_ids
    assert non_pass_run_id in ineligible_ids
    not_pass_reason = next(
        i["reason"] for i in ch2_options["ineligible"] if i["runId"] == non_pass_run_id
    )
    assert not_pass_reason

    ch3_options = store.carryover_options(ACTIVE_CHARACTER_UID, ACTIVE_CH3_UID)
    ch3_ineligible_ids = {i["runId"] for i in ch3_options["ineligible"]}
    assert fabricated_run_id in ch3_ineligible_ids
    incomplete_chain_reason = next(
        i["reason"] for i in ch3_options["ineligible"] if i["runId"] == fabricated_run_id
    )
    # Distinct reason family from "not a PASS run" — this run *is* a PASS run, it
    # just carries no predecessor memory, so the chain is short of what ch3 needs.
    assert incomplete_chain_reason != not_pass_reason
    assert "predecessors" in incomplete_chain_reason
