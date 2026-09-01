"""계보(lineage) 모델 — RunRecord 확장, PASS archive, carryover 자격.

Task 4에서 합성 대사/assessment 경로가 삭제됐으므로, 여기서도 stub pipeline을 주입해
실배선과 같은 계약(`generate_dialogue`/`assess_turn` → commit/project)으로 ch1 PASS를
유도한다. 이 파일이 고정하는 것은 여전히 계보 규약이다 — PASS run이
`ChapterDialogueArchive`로 저장되고, 후속 챕터 create가 그 archive를
`required_predecessor_chapter_ids`와 정확히 대조해서만 carryover를 받아들인다.
"""

from __future__ import annotations

import pytest

from relationship_quest_chat.adapters.http.service import RunRecord
from relationship_quest_chat.domain.relationship.models import RelationshipAxis, Stage
from tests.content_contracts import (
    ACTIVE_CH1_UID,
    ACTIVE_CH2_UID,
    ACTIVE_CH3_UID,
    ACTIVE_CHARACTER_UID,
    OTHER_ACTIVE_CH2_UID,
    OTHER_ACTIVE_CHARACTER_UID,
    chapter_content,
    quest_spec,
)
from tests.support.archives import make_pass_archive
from tests.support.uid_run_store import UidRunStore as RunStore
from tests.test_poc_live_generation import (
    ScriptedPipeline,
    ScriptedPipelineFactory,
    StubAssessment,
    StubDialogue,
    musical_preference_disclosed,
    simple_assessment,
)
from tests.test_poc_quest_wiring import dict_source_from_data

# 결정론적 스크립트로 ch1 PASS를 유도하는 시퀀스. 홀수 턴 RESPECTFUL_CURIOSITY/
# FAMILIARITY, 짝수 턴 THOUGHTFUL_SELF_DISCLOSURE/TRUST를 배정하므로 4턴이면
# positiveMeaningfulTurns>=4와 distinctPositiveReasons>=2가 모두 채워진다. 3턴째
# 캐릭터 대사가 뮤지컬을 언급하며 `CHARACTER_PREFERENCE_DISCLOSED:MUSICAL` topic
# 이벤트를 실어 prerequisite disclosure도 채운다 — 옛 `_synthetic_assessment`/
# `_stub_dialogue`가 하던 일을 스크립트로 고정한 것.
_CH1_PASS_MESSAGES = (
    "안녕하세요, 만나서 반가워요.",
    "저는 평소에 조용한 카페에서 책 읽는 걸 즐기는 편이에요.",
    "이 동네에는 자주 오시는 편인가요?",
    "저는 주말마다 이 근처를 산책하곤 해요.",
)

_MUSICAL_LINE = "저는 뮤지컬을 자주 보러 가요. 같은 장면도 배우마다 달라서 재미있더라고요."


def _ch1_pass_pipeline() -> ScriptedPipeline:
    """대표 활성 캐릭터 ch1을 PASS까지 끌고 가는 결정론적 스크립트."""

    return ScriptedPipeline(
        dialogue_script=[
            StubDialogue("아, 그런 생각 자주 해요. 오늘은 날도 괜찮네요."),
            StubDialogue("음… 듣고 보니 그렇네요. 조금 더 이야기해 볼래요?"),
            StubDialogue(_MUSICAL_LINE),
            StubDialogue("그 말, 의외로 마음에 남네요. 계속해 주실래요?"),
        ],
        assess_script=[
            StubAssessment(simple_assessment("RESPECTFUL_CURIOSITY", RelationshipAxis.FAMILIARITY)),
            StubAssessment(simple_assessment("THOUGHTFUL_SELF_DISCLOSURE", RelationshipAxis.TRUST)),
            StubAssessment(
                simple_assessment(
                    "RESPECTFUL_CURIOSITY",
                    RelationshipAxis.FAMILIARITY,
                    topics=(musical_preference_disclosed("뮤지컬을 자주 보러 가요"),),
                )
            ),
            StubAssessment(simple_assessment("THOUGHTFUL_SELF_DISCLOSURE", RelationshipAxis.TRUST)),
        ],
        final_script=[StubDialogue("좋아요. 작품이랑 일정은 맞춰 봐요.")],
    )


def _store_for_ch1_pass() -> RunStore:
    return RunStore(pipeline_factory=ScriptedPipelineFactory(_ch1_pass_pipeline()))


def _pass_ch1_run(store: RunStore) -> dict:
    run = store.create(
        character_uid=ACTIVE_CHARACTER_UID,
        chapter_uid=ACTIVE_CH1_UID,
        meeting_context="ARRANGED_INTRODUCTION",
    )
    for message in _CH1_PASS_MESSAGES:
        store.send_message(run["runId"], message)
    final = store.send_message(run["runId"], "다음에 같이 뮤지컬 보러 가실래요?")
    assert final["settlement"] is not None
    assert final["settlement"]["outcome"] == "PASS", final["settlement"]
    return final


def test_second_open_run_for_same_user_character_is_rejected() -> None:
    store = _store_for_ch1_pass()

    run_a = store.create(character_uid=ACTIVE_CHARACTER_UID, chapter_uid=ACTIVE_CH1_UID)
    with pytest.raises(ValueError, match="open run"):
        store.create(character_uid=ACTIVE_CHARACTER_UID, chapter_uid=ACTIVE_CH1_UID)
    assert run_a["debug"]["questSessionId"]


def test_ch1_pass_records_archive() -> None:
    store = _store_for_ch1_pass()

    final = _pass_ch1_run(store)

    rec = store._runs[final["runId"]]
    assert rec.pass_archive is not None
    assert rec.pass_archive.chapter_uid == ACTIVE_CH1_UID
    assert rec.pass_archive.resulting_stage == Stage.ACQUAINTANCE
    assert rec.pass_archive.messages[-2].content == "다음에 같이 뮤지컬 보러 가실래요?"
    assert rec.pass_archive.messages[-1].content == final["characterDialogue"]


def test_ch2_create_with_carryover_inherits_lineage() -> None:
    store = _store_for_ch1_pass()
    final = _pass_ch1_run(store)
    ch1_run_id = final["runId"]
    ch1_archive = store._runs[ch1_run_id].pass_archive

    ch2 = store.create(
        character_uid=ACTIVE_CHARACTER_UID,
        chapter_uid=ACTIVE_CH2_UID,
        carryover_from_run_id=ch1_run_id,
    )

    ch2_rec = store._runs[ch2["runId"]]
    assert ch2_rec.quest_session_id == store._runs[ch1_run_id].quest_session_id
    assert ch2_rec.prior_archives == (ch1_archive,)
    assert ch2["debug"]["carryover"] == {
        "fromRunId": ch1_run_id,
        "priorChapterUids": [str(ACTIVE_CH1_UID)],
    }


def test_carryover_rejects_non_pass_run() -> None:
    store = _store_for_ch1_pass()
    ch1 = store.create(character_uid=ACTIVE_CHARACTER_UID, chapter_uid=ACTIVE_CH1_UID)

    with pytest.raises(ValueError):
        store.create(
            character_uid=ACTIVE_CHARACTER_UID,
            chapter_uid=ACTIVE_CH2_UID,
            carryover_from_run_id=ch1["runId"],
        )


def test_carryover_rejects_wrong_predecessor() -> None:
    store = _store_for_ch1_pass()
    final = _pass_ch1_run(store)

    with pytest.raises(ValueError):
        store.create(
            character_uid=ACTIVE_CHARACTER_UID,
            chapter_uid=ACTIVE_CH3_UID,
            carryover_from_run_id=final["runId"],
        )


def test_carryover_rejects_for_ch1() -> None:
    store = _store_for_ch1_pass()
    final = _pass_ch1_run(store)

    with pytest.raises(ValueError):
        store.create(
            character_uid=ACTIVE_CHARACTER_UID,
            chapter_uid=ACTIVE_CH1_UID,
            carryover_from_run_id=final["runId"],
        )


def test_carryover_rejects_and_hides_a_different_characters_pass_run() -> None:
    store = _store_for_ch1_pass()
    han_final = _pass_ch1_run(store)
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
    store = _store_for_ch1_pass()
    quest = quest_spec(ACTIVE_CHARACTER_UID)
    final = _pass_ch1_run(store)
    ch1_pass_run_id = final["runId"]

    in_progress_run_id = "run_fabricated_in_progress"
    store._runs[in_progress_run_id] = RunRecord(
        run_id=in_progress_run_id,
        character_uid=ACTIVE_CHARACTER_UID,
        chapter_uid=ACTIVE_CH1_UID,
        chapter_key=chapter_content(
            ACTIVE_CHARACTER_UID, ACTIVE_CH1_UID
        ).definition.chapter_key,
        quest=quest,
        quest_session_id="quest_fabricated_in_progress",
        snapshot=None,
        pipeline=None,
        persona=store._pipeline_factory.persona,
        meeting_context=None,
    )

    # ch2 PASS with no carried-over memory — injected directly per the task brief
    # (internal dict access is explicitly allowed for this case).
    fabricated_archive = make_pass_archive(
        ACTIVE_CH2_UID, Stage.FLIRTING, quest_session_id="quest_fabricated"
    )
    fabricated = RunRecord(
        run_id="run_fabricated_ch2_no_memory",
        character_uid=ACTIVE_CHARACTER_UID,
        chapter_uid=ACTIVE_CH2_UID,
        chapter_key=chapter_content(
            ACTIVE_CHARACTER_UID, ACTIVE_CH2_UID
        ).definition.chapter_key,
        quest=quest,
        quest_session_id="quest_fabricated",
        snapshot=None,  # unused by carryover resolution
        pipeline=None,  # unused by carryover resolution
        persona=store._pipeline_factory.persona,
        meeting_context=None,
        pass_archive=fabricated_archive,
    )
    store._runs[fabricated.run_id] = fabricated

    ch2_options = store.carryover_options(ACTIVE_CHARACTER_UID, ACTIVE_CH2_UID)
    assert ch2_options["chapterUid"] == str(ACTIVE_CH2_UID)
    eligible_ids = {o["runId"] for o in ch2_options["options"]}
    ineligible_ids = {i["runId"] for i in ch2_options["ineligible"]}
    assert ch1_pass_run_id in eligible_ids
    assert in_progress_run_id in ineligible_ids
    not_pass_reason = next(
        i["reason"] for i in ch2_options["ineligible"] if i["runId"] == in_progress_run_id
    )
    assert not_pass_reason

    ch3_options = store.carryover_options(ACTIVE_CHARACTER_UID, ACTIVE_CH3_UID)
    ch3_ineligible_ids = {i["runId"] for i in ch3_options["ineligible"]}
    assert fabricated.run_id in ch3_ineligible_ids
    incomplete_chain_reason = next(
        i["reason"] for i in ch3_options["ineligible"] if i["runId"] == fabricated.run_id
    )
    # Distinct reason family from "not a PASS run" — this run *is* a PASS run, it
    # just carries no predecessor memory, so the chain is short of what ch3 needs.
    assert incomplete_chain_reason != not_pass_reason
    assert "predecessors" in incomplete_chain_reason


def test_carryover_requirements_come_from_the_quest_sequence() -> None:
    """ch2 carryover 요구는 quest 배열의 앞쪽 전부다 — 글로벌 테이블이 아니라."""

    source = dict_source_from_data()
    quest_revision = quest_spec(ACTIVE_CHARACTER_UID).quest_revision
    quest, digest = source.raw("quest", quest_revision)
    # ch1을 뺀 quest: ch2가 시퀀스의 첫 항목이 되므로 선행이 없어져야 한다.
    trimmed = {
        **quest,
        "questRevision": "fixture-active-quest-ch2-first",
        "chapters": quest["chapters"][1:],
    }
    source = source.with_definition(
        "quest", "fixture-active-quest-ch2-first", trimmed, digest
    ).with_pointer(
        "quest", str(ACTIVE_CHARACTER_UID), "fixture-active-quest-ch2-first"
    )
    store = RunStore(
        pipeline_factory=ScriptedPipelineFactory(_ch1_pass_pipeline()),
        content_source=source,
    )

    with pytest.raises(ValueError, match="this chapter does not accept carryover"):
        store._resolve_carryover(
            ACTIVE_CHARACTER_UID, ACTIVE_CH2_UID, "run_whatever"
        )
