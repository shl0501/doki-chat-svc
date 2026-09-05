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
from relationship_quest_chat.domain.relationship.models import RelationshipAxis
from relationship_quest_chat.domain.relationship.rules import RelationshipRuleSet
from tests.free_chat_contracts import (
    PARK_SERA_CH1_UID,
    PARK_SERA_CH2_UID,
    PARK_SERA_CH3_UID,
    PARK_SERA_CHARACTER_UID,
)
from tests.support.uid_run_store import UidRunStore as RunStore
from tests.test_poc_live_generation import (
    ScriptedPipeline,
    ScriptedPipelineFactory,
    StubAssessment,
    StubDialogue,
    simple_assessment,
)

# relationship-rules-v2(13코드)의 긍정 reason 두 종류. 두 종류여야
# `minDistinctReasons=2`를 넘긴다.
_REASONS = ("RESPECTFUL_CURIOSITY", "SHARED_INTEREST")

PASS_TURNS = 4


def _pass_pipeline(turns: int = PASS_TURNS) -> ScriptedPipeline:
    return ScriptedPipeline(
        dialogue_script=[StubDialogue(f"대사 {index}") for index in range(turns)],
        assess_script=[
            StubAssessment(
                simple_assessment(_REASONS[index % 2], RelationshipAxis.FAMILIARITY)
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
    return runs[-1].quest_session_id
