"""Build a COMPLETED PASS snapshot for an arbitrary gated chapter.

`create()` 는 조상을 지정하지 않은 재시도에서도 저장소의 PASS run 들로 기억을 다시 모은다
(ADR-0017 4단계). 그래서 "선행을 통과한 것으로 해 두는" 테스트 준비는 장부용 기록이 아니라
**진짜 완료된 run** 이어야 하고, 그 run 이 담을 스냅샷을 여기서 만든다.

게이트 표를 읽어 필요한 만큼만 긍정 턴을 넣으므로 챕터에 종속되지 않는다.
"""

from __future__ import annotations

from relationship_quest_chat.adapters.content.chapter_files import load_chapter_assets
from relationship_quest_chat.application.chapter_runtime import (
    ChapterRuntime,
    ChapterSnapshot,
)
from relationship_quest_chat.domain.assessment.models import TurnAssessment
from relationship_quest_chat.domain.chapter.contract import ChapterContract
from relationship_quest_chat.domain.chapter.models import ChapterOutcome
from relationship_quest_chat.domain.chapter.template_assets import ChapterPromptAssets
from relationship_quest_chat.domain.relationship.models import (
    Direction,
    ImpactProposal,
    Magnitude,
    RelationshipState,
)
from relationship_quest_chat.domain.topic.models import (
    TopicActivity,
    TopicActor,
    TopicEventCandidate,
    TopicEventKind,
)
from tests.support.affinity import PASSING_REASON_CYCLE, PASSING_TURNS

#: 다섯 카테고리를 고루 쌓는 공용 주기 — `affinity` 게이트를 든 챕터의 목표를 넘긴다.
_POSITIVE_IMPACTS = PASSING_REASON_CYCLE


def completed_pass_snapshot(
    contract: ChapterContract,
    *,
    run_id: str,
    assets: ChapterPromptAssets | None = None,
) -> ChapterSnapshot:
    runtime = ChapterRuntime()
    initial_state = RelationshipState(stage=contract.entry_stage)
    snapshot = runtime.start(
        run_id,
        contract=contract,
        assets=assets if assets is not None else load_chapter_assets(contract.chapter_key),
        initial_state=initial_state,
    )
    turn_count = max(
        contract.gate_table.min_positive_meaningful,
        (
            contract.gate_table.phase_gate.max_proposal_turn
            if contract.gate_table.phase_gate is not None
            else 0
        ),
        # 공략도 게이트는 긍정 턴 수가 아니라 점수를 본다(SDD 09 §5). 주기를 한 바퀴
        # 다 돌아야 다섯 카테고리가 모두 쌓여 1·2장 50과 3장 55를 함께 넘는다.
        PASSING_TURNS if contract.gate_table.affinity is not None else 0,
    )
    topic_kind = contract.gate_table.prerequisite_kind
    for turn_no in range(1, turn_count + 1):
        character_dialogue = (
            "저는 뮤지컬을 좋아해요."
            if topic_kind is TopicEventKind.PREFERENCE_DISCLOSED
            else "당신과 있으면 마음이 편해요."
            if topic_kind is TopicEventKind.AFFECTION_DISCLOSED
            else "요즘 무너지는 날이 많아요."
            if topic_kind is TopicEventKind.VULNERABILITY_DISCLOSED
            else f"캐릭터 응답 {turn_no}"
        )
        if turn_no != 1:
            character_dialogue = f"캐릭터 응답 {turn_no}"
        snapshot = runtime.commit_dialogue(
            snapshot,
            user_message=f"사용자 발화 {turn_no}",
            character_dialogue=character_dialogue,
        )
        reason_code, axis = _POSITIVE_IMPACTS[(turn_no - 1) % len(_POSITIVE_IMPACTS)]
        topic_candidates = (
            (
                TopicEventCandidate(
                    activity=TopicActivity.MUSICAL,
                    kind=topic_kind,
                    actor=TopicActor.CHARACTER,
                    evidence=character_dialogue,
                ),
            )
            # 선행 토픽을 요구하지 않는 챕터는 후보도 없다 — `kind` 가 None 이면 그 표를
            # 만들 수 없고, 게이트도 그것을 묻지 않는다.
            if turn_no == 1 and topic_kind is not None
            else ()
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
                        evidence=f"내부 assessment evidence {turn_no}",
                    ),
                ),
                topic_event_candidates=topic_candidates,
            ),
        )

    terminal_user_message = f"{contract.chapter_key} 마지막 사용자 제안"
    snapshot = runtime.begin_final_proposal(
        snapshot,
        user_message=terminal_user_message,
        evidence=terminal_user_message,
    )
    snapshot = runtime.settle(snapshot)
    assert snapshot.settlement is not None
    assert snapshot.settlement.outcome is ChapterOutcome.PASS
    return runtime.complete(
        snapshot,
        final_character_dialogue=f"{contract.chapter_key} 마지막 캐릭터 응답",
    )


__all__ = ["completed_pass_snapshot"]
