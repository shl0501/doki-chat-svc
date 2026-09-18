"""박세라 통화 테스트가 공유하는 journey 헬퍼.

통화(`PARK_SERA_VIDEO_CALL`)는 **완주한 playthrough**에서만 열린다. 그래서 통화를
검증하는 모든 테스트는 먼저 ch1·ch2·ch3를 실제로 PASS시켜 COMPLETED playthrough를
하나 만들어야 한다 — 그 지루한 준비를 여기 한 번만 적는다.

세 챕터의 게이트는 전부 `minPositiveMeaningful=4, minDistinctReasons=2`이고
prerequisite이 없으므로(ch3도 null), 서로 다른 긍정 reason 두 종류로 4턴을 채우고
정산-only `finalize`를 부르면 PASS다.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

from relationship_quest_chat.adapters.storage.in_memory import (
    InMemoryChapterRunRepository,
)
from relationship_quest_chat.domain.relationship.rules import RelationshipRuleSet
from tests.support.affinity import PASSING_REASON_CYCLE, PASSING_TURNS
from tests.support.free_chat_ids import (
    PARK_SERA_CH1_UID,
    PARK_SERA_CH2_UID,
    PARK_SERA_CH3_UID,
    PARK_SERA_CHARACTER_UID,
)
from tests.support.scripted_pipeline import (
    ScriptedPipeline,
    ScriptedPipelineFactory,
    StubAssessment,
    StubDialogue,
    simple_assessment,
)
from tests.support.uid_run_store import UidRunStore as RunStore

# 활성 챕터가 `runtime.gate.affinity`를 들고부터 readiness는 긍정 턴 수가 아니라 공략도
# 점수로 판정된다(SDD 09 §5). 다섯 카테고리를 고루 쌓는 공용 주기를 그대로 돌려 1·2장
# 목표 50과 3장 목표 55를 한 대본으로 함께 넘긴다.
PASS_TURNS = PASSING_TURNS


def _pass_pipeline(turns: int = PASS_TURNS) -> ScriptedPipeline:
    return ScriptedPipeline(
        dialogue_script=[StubDialogue(f"대사 {index}") for index in range(turns)],
        assess_script=[
            StubAssessment(
                simple_assessment(*PASSING_REASON_CYCLE[index % PASSING_TURNS])
            )
            for index in range(turns)
        ],
        relationship_rules=RelationshipRuleSet.v2(),
    )


def free_chat_store(
    pipeline: ScriptedPipeline | None = None,
    *,
    content_repository: Any | None = None,
) -> RunStore:
    return RunStore(
        pipeline_factory=ScriptedPipelineFactory(pipeline or ScriptedPipeline()),
        repository=InMemoryChapterRunRepository(),
        content_repository=content_repository,
    )


def pass_chapter(
    store: RunStore, chapter_uid: UUID, *, user_id: str, idem: str
) -> dict[str, Any]:
    run = store.resume_or_create_session(
        PARK_SERA_CHARACTER_UID,
        chapter_uid,
        user_id=user_id,
        idempotency_key=idem,
    )
    for index in range(PASS_TURNS):
        store.send_message(run["runId"], f"말 {index}", user_id=user_id)
    store.drain_assessments()
    final = store.finalize(run["runId"], user_id=user_id, client_action_id=f"{idem}-fin")
    assert final["settlement"]["outcome"] == "PASS", final["settlement"]
    return final


def completed_park_sera_playthrough(store: RunStore, user_id: str = "oauth-user") -> str:
    """ch1·ch2·ch3를 PASS시켜 COMPLETED playthrough를 만들고 그 id를 돌려준다."""

    factory = store._pipeline_factory
    for number, chapter_uid in enumerate(
        (PARK_SERA_CH1_UID, PARK_SERA_CH2_UID, PARK_SERA_CH3_UID), start=1
    ):
        factory.pipeline = _pass_pipeline()
        pass_chapter(store, chapter_uid, user_id=user_id, idem=f"ch{number}")
    # 완주·해금은 이제 엔진이 말하지 않는다(api-svc ADR-0017) — 세 챕터가 PASSED 인 것으로
    # 확인한다. 반환값은 이 사슬의 마지막 run 이 속한 계보 id 다.
    journey = store.character_journey(PARK_SERA_CHARACTER_UID, user_id=user_id)
    gated = [c for c in journey["chapters"] if c["latestOutcome"] is not None]
    assert [c["status"] for c in gated] == ["PASSED"] * 3, gated
    runs = store._app.handle._repository.list_runs(
        user_id=user_id, character_uid=PARK_SERA_CHARACTER_UID
    )
    return runs[-1].run_id
