"""run이 pin한 번들의 relationshipRuleSetVersion 하나로 validator와 엔진 규칙표를 고른다.

Task 3: 팩토리가 번들 규칙표로 validator를 만든다.
Task 4: 런타임 submit_assessment(relationship_rules=)가 그 규칙표로 project한다.
Task 5: 인라인 store와 assessment 워커가 파이프라인의 규칙표를 넘긴다.
"""

from __future__ import annotations

from dataclasses import replace

import pytest

from relationship_quest_chat.adapters.http.service import (
    default_content_repository,
)
from relationship_quest_chat.adapters.llm.stub import StubStructuredAuthorClient
from relationship_quest_chat.adapters.storage.in_memory import InMemoryChapterRunRepository
from relationship_quest_chat.application.chapter_runtime import ChapterRuntime
from relationship_quest_chat.application.pipeline import PipelineFactory
from relationship_quest_chat.assessment_worker.loop import AssessmentWorker, WorkerConfig
from relationship_quest_chat.domain.relationship.errors import RelationshipRuleViolation
from relationship_quest_chat.domain.relationship.models import RelationshipAxis
from relationship_quest_chat.domain.relationship.rules import RelationshipRuleSet
from relationship_quest_chat.ports.author import RoleClients
from tests.support.clock import FakeClock
from tests.support.content import (
    ACTIVE_CH1_UID,
    ACTIVE_CHARACTER_UID,
    start_kwargs,
)
from tests.support.scripted_pipeline import (
    ScriptedPipeline,
    ScriptedPipelineFactory,
    StubAssessment,
    StubDialogue,
    simple_assessment,
)
from tests.support.uid_run_store import UidRunStore as RunStore
from tests.support.worker_harness import TurnKeyedPipeline


class _StubRoleClients:
    def clients_for(self, *, prompt_bundle, generation_profile):
        del prompt_bundle, generation_profile
        client = StubStructuredAuthorClient([])
        return RoleClients(dialogue=client, assessor=client, final=client)


def _make_pipeline(*, rule_set_version: str, vocabulary: str):
    content = default_content_repository().run_content(
        character_uid=ACTIVE_CHARACTER_UID,
        chapter_uid=ACTIVE_CH1_UID,
        locale="ko",
    )
    bundle = replace(
        content.chapter.prompt_bundle,
        assessment=replace(
            content.chapter.prompt_bundle.assessment,
            relationship_rule_set_version=rule_set_version,
        ),
        assessor_vocabulary=vocabulary,
    )
    factory = PipelineFactory(_StubRoleClients())
    return factory.make(
        content=replace(content, chapter=replace(content.chapter, prompt_bundle=bundle)),
    )


def test_factory_pipeline_uses_v1_rules_for_a_rules_v1_bundle() -> None:
    pipeline = _make_pipeline(rule_set_version="relationship-rules-v1", vocabulary="v2")
    assert pipeline.relationship_rules == RelationshipRuleSet.bootstrap()
    assert pipeline.assessment_rule_set_version == "core-relationship-rules-v1"


def test_factory_pipeline_uses_v2_rules_for_a_rules_v2_bundle() -> None:
    pipeline = _make_pipeline(rule_set_version="relationship-rules-v2", vocabulary="v3")
    assert pipeline.relationship_rules == RelationshipRuleSet.v2()
    assert pipeline.assessment_rule_set_version == "core-relationship-rules-v2"
    codes = {rule.code for rule in pipeline.relationship_rules.reason_rules}
    assert "SINCERE_COMPLIMENT" in codes


def _one_turn_snapshot(runtime: ChapterRuntime):
    snap = runtime.start("run-rules", **start_kwargs())
    return runtime.commit_dialogue(
        snap, user_message="오늘 반짝이던 얘기 너무 좋았어요", character_dialogue="고마워요."
    )


def test_submit_assessment_projects_a_v2_code_with_v2_rules() -> None:
    runtime = ChapterRuntime()  # 기본 엔진은 v1 그대로
    snap = _one_turn_snapshot(runtime)
    after = runtime.submit_assessment(
        snap,
        turn_no=1,
        assessment=simple_assessment("SINCERE_COMPLIMENT", RelationshipAxis.ATTRACTION),
        relationship_rules=RelationshipRuleSet.v2(),
    )
    assert after.assessed_through_turn == 1
    # 축 누적은 사라졌다. v2 가중치가 실제로 굴렀다는 증거는 원장의 delta다.
    record = after.evidence_ledger.records[-1]
    assert record.applied_impacts[0].axis is RelationshipAxis.ATTRACTION
    assert record.applied_impacts[0].delta > 0
    assert after.evidence_ledger.rule_set_version == "core-relationship-rules-v2"


def test_submit_assessment_without_rules_keeps_the_v1_default() -> None:
    runtime = ChapterRuntime()
    snap = _one_turn_snapshot(runtime)
    with pytest.raises(RelationshipRuleViolation, match="unknown reason code"):
        runtime.submit_assessment(
            snap,
            turn_no=1,
            assessment=simple_assessment("SINCERE_COMPLIMENT", RelationshipAxis.ATTRACTION),
        )


def test_submit_assessment_refuses_to_mix_rule_sets_on_one_ledger() -> None:
    """v1 장부가 이미 있는 run에 v2 규칙표를 넘기면 EvidenceLedger가 거절한다 —
    per-run 규칙표를 pin에서 고르지 않으면 이 오류가 진행 중 run에서 터진다."""

    runtime = ChapterRuntime()
    snap = _one_turn_snapshot(runtime)
    snap = runtime.submit_assessment(snap, turn_no=1, assessment=simple_assessment())
    assert snap.evidence_ledger.rule_set_version == "core-relationship-rules-v1"
    snap = runtime.commit_dialogue(snap, user_message="두 번째", character_dialogue="네.")
    with pytest.raises(ValueError, match="cannot mix relationship rule set versions"):
        runtime.submit_assessment(
            snap,
            turn_no=2,
            assessment=simple_assessment(),
            relationship_rules=RelationshipRuleSet.v2(),
        )


_USER = "오늘 반짝이던 얘기 너무 좋았어요"
_LINE = "고마워요, 그렇게 말해주시니 기분 좋네요."


def test_inline_store_projects_a_v2_code_when_the_pipeline_pins_v2_rules() -> None:
    pipeline = ScriptedPipeline(
        dialogue_script=[StubDialogue(_LINE)],
        assess_script=[
            StubAssessment(simple_assessment("SINCERE_COMPLIMENT", RelationshipAxis.ATTRACTION))
        ],
        relationship_rules=RelationshipRuleSet.v2(),
    )
    store = RunStore(pipeline_factory=ScriptedPipelineFactory(pipeline))
    run = store.create(character_uid=ACTIVE_CHARACTER_UID, chapter_uid=ACTIVE_CH1_UID)

    before = store.send_message(run["runId"], _USER)["affinity"]["score"]
    store.drain_assessments()
    dto = store.get(run["runId"])

    assert dto["debug"]["assessedThroughTurn"] == 1
    assert dto["affinity"]["score"] > before


def test_worker_projects_with_the_run_pinned_rules_not_the_pipeline_double() -> None:
    repository = InMemoryChapterRunRepository(clock=FakeClock())
    pipeline = TurnKeyedPipeline(
        dialogue={_USER: _LINE},
        assessments={_USER: simple_assessment("SINCERE_COMPLIMENT", RelationshipAxis.ATTRACTION)},
        relationship_rules=RelationshipRuleSet.v2(),
    )
    store = RunStore(
        pipeline_factory=ScriptedPipelineFactory(pipeline),
        repository=repository,
        final_barrier_timeout_seconds=5.0,
    )
    run_id = store.create(
        character_uid=ACTIVE_CHARACTER_UID,
        chapter_uid=ACTIVE_CH1_UID,
    )["runId"]
    before = store.send_message(run_id, _USER)["affinity"]["score"]

    worker = AssessmentWorker(
        repository=repository,
        pipeline_factory=ScriptedPipelineFactory(pipeline),
        config=WorkerConfig(),
    )
    assert worker.run_once() == 1

    dto = store.get(run_id)
    assert dto["debug"]["assessedThroughTurn"] == 1
    assert dto["affinity"]["score"] > before
    # 워커는 파이프라인 더블이 아니라 run이 pin한 번들의 규칙표로 project한다
    # (`assessment_worker/projector.py`). 활성 ch1은 어휘 v4(= relationship-rules-v3)를
    # pin하므로 장부에도 그 버전이 남는다. SINCERE_COMPLIMENT는 v3에도 있으므로 투영은
    # 그대로 성립한다.
    assert repository.load_run(run_id).snapshot.evidence_ledger.rule_set_version == (
        RelationshipRuleSet.for_version("relationship-rules-v3").version
    )
