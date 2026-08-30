"""run이 pin한 번들의 relationshipRuleSetVersion 하나로 validator와 엔진 규칙표를 고른다.

Task 3: 팩토리가 번들 규칙표로 validator를 만든다.
Task 4: 런타임 submit_assessment(relationship_rules=)가 그 규칙표로 project한다.
Task 5: 인라인 store와 assessment 워커가 파이프라인의 규칙표를 넘긴다.
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from relationship_quest_chat.adapters.content.file_source import FileContentSource
from relationship_quest_chat.adapters.http.service import ASSESSMENT_MODE_ENQUEUE
from relationship_quest_chat.adapters.llm.stub import StubStructuredAuthorClient
from relationship_quest_chat.adapters.storage.in_memory import InMemoryChapterRunRepository
from relationship_quest_chat.application.chapter_runtime import ChapterRuntime
from relationship_quest_chat.application.pipeline import PipelineFactory
from relationship_quest_chat.assessment_worker.loop import AssessmentWorker, WorkerConfig
from relationship_quest_chat.domain.content.resolvers import (
    quest_for_character_uid,
    resolve_quest_chapter,
)
from relationship_quest_chat.domain.relationship.errors import RelationshipRuleViolation
from relationship_quest_chat.domain.relationship.models import RelationshipAxis
from relationship_quest_chat.domain.relationship.rules import RelationshipRuleSet
from relationship_quest_chat.ports.author import RoleClients
from tests.content_contracts import (
    ACTIVE_CH1,
    ACTIVE_CH1_UID,
    ACTIVE_CHARACTER_UID,
    start_kwargs,
)
from tests.support.uid_run_store import UidRunStore as RunStore
from tests.test_chat_worker import FakeClock, TurnKeyedPipeline
from tests.test_poc_live_generation import (
    ScriptedPipeline,
    ScriptedPipelineFactory,
    StubAssessment,
    StubDialogue,
    simple_assessment,
)

DATA = Path(__file__).resolve().parents[1] / "data"


class _StubRoleClients:
    def clients_for(self, _bundle):
        client = StubStructuredAuthorClient([])
        return RoleClients(dialogue=client, assessor=client, final=client)


def _make_pipeline(*, rule_set_version: str, vocabulary: str):
    source = FileContentSource(DATA)
    quest = quest_for_character_uid(source, ACTIVE_CHARACTER_UID)
    binding = quest.binding_for(ACTIVE_CH1_UID)
    content = resolve_quest_chapter(source, quest, ACTIVE_CH1_UID)
    bundle = replace(
        content.prompt_bundle,
        assessment=replace(
            content.prompt_bundle.assessment, relationship_rule_set_version=rule_set_version
        ),
        assessor_vocabulary=vocabulary,
    )
    factory = PipelineFactory(_StubRoleClients(), content_source=source)
    return factory.make(
        persona_revision=quest.persona_revision,
        profile_revision=binding.profile_revision,
        character_uid=ACTIVE_CHARACTER_UID,
        chapter_uid=ACTIVE_CH1_UID,
        chapter_key=ACTIVE_CH1,
        assets=content.assets,
        prior_archives=(),
        contract=content.contract,
        chapter_definition=content.definition,
        prompt_bundle=bundle,
        prompt_frame=content.prompt_frame,
        required_predecessors=quest.predecessors(ACTIVE_CH1_UID),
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
    assert after.state.attraction > snap.state.attraction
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

    dto = store.send_message(run["runId"], _USER)

    assert dto["debug"]["assessedThroughTurn"] == 1
    assert dto["relationship"]["deltas"]["attraction"] > 0


def test_worker_projects_a_v2_code_when_the_pipeline_pins_v2_rules() -> None:
    repository = InMemoryChapterRunRepository(clock=FakeClock())
    pipeline = TurnKeyedPipeline(
        dialogue={_USER: _LINE},
        assessments={_USER: simple_assessment("SINCERE_COMPLIMENT", RelationshipAxis.ATTRACTION)},
        relationship_rules=RelationshipRuleSet.v2(),
    )
    store = RunStore(
        pipeline_factory=ScriptedPipelineFactory(pipeline),
        content_source=None,
        repository=repository,
        assessment_mode=ASSESSMENT_MODE_ENQUEUE,
        final_barrier_timeout_seconds=5.0,
    )
    run_id = store.create(
        character_uid=ACTIVE_CHARACTER_UID,
        chapter_uid=ACTIVE_CH1_UID,
    )["runId"]
    before = store.send_message(run_id, _USER)["relationship"]["axes"]["attraction"]

    worker = AssessmentWorker(
        repository=repository,
        pipeline_factory=ScriptedPipelineFactory(pipeline),
        content_source=FileContentSource(DATA),
        config=WorkerConfig(),
    )
    assert worker.run_once() == 1

    dto = store.get(run_id)
    assert dto["debug"]["assessedThroughTurn"] == 1
    assert dto["relationship"]["axes"]["attraction"] > before
    assert repository.load_run(run_id).snapshot.evidence_ledger.rule_set_version == (
        "core-relationship-rules-v2"
    )
