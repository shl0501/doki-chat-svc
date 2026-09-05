"""Canonical cross-chapter settlement and archive identity.

Retired donor content is inspected only through immutable revisions. Runtime
progression uses the active v4 Quest binding, persisted chapter UIDs, and the exact
chapter content pinned by the created run.
"""

from __future__ import annotations

import pytest

from relationship_quest_chat.application.chapter_progression import (
    ChapterProgressionStore,
    ChapterProgressionViolation,
)
from relationship_quest_chat.application.chapter_runtime import ChapterRuntime
from relationship_quest_chat.domain.assessment.models import TurnAssessment
from relationship_quest_chat.domain.chapter.models import ChapterOutcome
from relationship_quest_chat.domain.chapter.router_registry import router_for
from relationship_quest_chat.domain.objective.models import ObjectiveAct
from relationship_quest_chat.domain.relationship.models import (
    Direction,
    ImpactProposal,
    Magnitude,
    RelationshipAxis,
)
from relationship_quest_chat.domain.topic.models import (
    TopicActivity,
    TopicActor,
    TopicEventCandidate,
    TopicEventKind,
)
from tests.content_contracts import (
    ACTIVE_CH1_UID,
    ACTIVE_CH2_UID,
    ACTIVE_CH3_UID,
    ACTIVE_CHARACTER_UID,
    ARCHIVED_HAN_QUEST_REVISION,
    archived_chapter_content,
    archived_quest_spec,
    quest_spec,
)
from tests.test_poc_carryover_lineage import _pass_ch1_run, _store_for_ch1_pass


def test_archived_han_assertions_use_its_exact_quest_revision() -> None:
    quest = archived_quest_spec(ARCHIVED_HAN_QUEST_REVISION)

    assert quest.quest_revision == ARCHIVED_HAN_QUEST_REVISION
    assert tuple(
        archived_chapter_content(
            ARCHIVED_HAN_QUEST_REVISION,
            chapter_key,
        ).definition.chapter_key
        for chapter_key in (
            "FIRST_MEETING_CAFE",
            "FIRST_DATE_MUSICAL",
            "SOME_DATE_YAJANG",
        )
    ) == (
        "FIRST_MEETING_CAFE",
        "FIRST_DATE_MUSICAL",
        "SOME_DATE_YAJANG",
    )


def test_settlement_no_longer_names_the_next_chapter() -> None:
    """엔진은 다음에 뭘 열지 지목하지 않는다(api-svc ADR-0017).

    그 계산은 편성 배열에서의 **위치**를 읽는 것이었고, 위치는 제품 지식이다. 필드는
    계약 호환을 위해 남기되 늘 null 이다 — 여는 쪽이 자기 카탈로그로 정한다.
    """
    store = _store_for_ch1_pass()

    final = _pass_ch1_run(store)

    settlement = final["settlement"]
    assert settlement is not None
    assert settlement["nextChapterUid"] is None
    assert final["unlockedChapterUid"] is None
    assert "nextChapterId" not in settlement
    assert "unlockedChapterId" not in final


def test_progression_records_and_reads_the_persisted_chapter_uid() -> None:
    store = _store_for_ch1_pass()
    final = _pass_ch1_run(store)
    rec = store._runs[final["runId"]]
    progression = ChapterProgressionStore()
    quest = quest_spec(ACTIVE_CHARACTER_UID)

    archive = progression.record(
        rec.snapshot,
        rec.quest_session_id,
        chapter_uid=rec.chapter_uid,
        quest=quest,
    )

    assert archive.chapter_uid == ACTIVE_CH1_UID
    assert progression.archive_for_next_chapter(
        rec.quest_session_id,
        ACTIVE_CH2_UID,
        quest=quest,
    ) == (archive,)


def test_progression_rejects_a_uid_outside_the_pinned_quest() -> None:
    store = _store_for_ch1_pass()
    final = _pass_ch1_run(store)
    rec = store._runs[final["runId"]]

    with pytest.raises(
        ChapterProgressionViolation,
        match="unsupported chapter progression target",
    ):
        ChapterProgressionStore().archive_for_next_chapter(
            rec.quest_session_id,
            ACTIVE_CH3_UID,
            quest=archived_quest_spec(ARCHIVED_HAN_QUEST_REVISION),
        )


_POSITIVE_SIGNALS = (
    ("SHARED_INTEREST", RelationshipAxis.FAMILIARITY),
    ("THOUGHTFUL_SELF_DISCLOSURE", RelationshipAxis.TRUST),
    ("EMPATHETIC_RESPONSE", RelationshipAxis.COMFORT),
    ("RESPECTFUL_CURIOSITY", RelationshipAxis.TRUST),
)


def _settle_first_chapter(*, disclose_prerequisite: bool):
    content = archived_chapter_content(
        ARCHIVED_HAN_QUEST_REVISION,
        "FIRST_MEETING_CAFE",
    )
    runtime = ChapterRuntime()
    snapshot = runtime.start(
        "run-prerequisite-pass" if disclose_prerequisite else "run-prerequisite-decline",
        contract=content.contract,
        assets=content.assets,
        initial_state=content.definition.initial_state,
    )
    for turn_no, (reason_code, axis) in enumerate(_POSITIVE_SIGNALS, start=1):
        user_message = f"현재 대화의 긍정 신호 {turn_no}"
        prerequisite_line = "저는 뮤지컬을 자주 보러 가요."
        character_dialogue = (
            prerequisite_line
            if disclose_prerequisite and turn_no == 1
            else f"현재 캐릭터 응답 {turn_no}"
        )
        snapshot = runtime.commit_dialogue(
            snapshot,
            user_message=user_message,
            character_dialogue=character_dialogue,
        )
        snapshot = runtime.submit_assessment(
            snapshot,
            turn_no=turn_no,
            assessment=TurnAssessment(
                impacts=(
                    ImpactProposal(
                        axis=axis,
                        direction=Direction.UP,
                        magnitude=Magnitude.SMALL,
                        reason_code=reason_code,
                        evidence=user_message,
                    ),
                ),
                topic_event_candidates=(
                    (
                        TopicEventCandidate(
                            activity=TopicActivity.MUSICAL,
                            kind=TopicEventKind.PREFERENCE_DISCLOSED,
                            actor=TopicActor.CHARACTER,
                            evidence=prerequisite_line,
                        ),
                    )
                    if disclose_prerequisite and turn_no == 1
                    else ()
                ),
            ),
        )
    proposal = "다음에 저랑 같이 뮤지컬 보러 가실래요?"
    route = router_for(content.contract.terminal_action).route(proposal)
    assert route.evidence is not None
    snapshot = runtime.begin_final_proposal(
        snapshot,
        user_message=proposal,
        evidence=route.evidence,
    )
    return runtime, runtime.settle(snapshot)


def test_prerequisite_decline_then_retry_executes_exact_archived_runtime() -> None:
    declined_runtime, declined = _settle_first_chapter(disclose_prerequisite=False)
    assert declined.settlement is not None
    assert declined.settlement.outcome is ChapterOutcome.FAIL
    assert declined.settlement.required_character_act is ObjectiveAct.DECLINE
    assert declined.settlement.reason_codes == (
        declined.contract.gate_table.fail_prerequisite_code,
    )
    declined = declined_runtime.complete(
        declined,
        final_character_dialogue="미안하지만 그 제안은 받아들일 수 없어요.",
    )
    assert declined.status.value == "COMPLETED"

    passed_runtime, passed = _settle_first_chapter(disclose_prerequisite=True)
    assert passed.settlement is not None
    assert passed.settlement.outcome is ChapterOutcome.PASS
    assert passed.settlement.next_chapter_uid is None
    passed = passed_runtime.complete(
        passed,
        final_character_dialogue="좋아요. 일정과 작품은 같이 골라봐요.",
    )
    assert passed.status.value == "COMPLETED"
