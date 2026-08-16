"""run이 pin한 번들의 relationshipRuleSetVersion 하나로 validator와 엔진 규칙표를 고른다.

Task 3: 팩토리가 번들 규칙표로 validator를 만든다.
Task 4: 런타임 submit_assessment(relationship_rules=)가 그 규칙표로 project한다.
Task 5: 인라인 store와 assessment 워커가 파이프라인의 규칙표를 넘긴다.
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

from relationship_quest_chat.adapters.content.file_source import FileContentSource
from relationship_quest_chat.adapters.llm.stub import StubStructuredAuthorClient
from relationship_quest_chat.application.pipeline import PipelineFactory
from relationship_quest_chat.domain.content.resolvers import (
    quest_for_character,
    resolve_quest_chapter,
)
from relationship_quest_chat.domain.relationship.rules import RelationshipRuleSet
from relationship_quest_chat.ports.author import RoleClients

DATA = Path(__file__).resolve().parents[1] / "data"


class _StubRoleClients:
    def clients_for(self, _bundle):
        client = StubStructuredAuthorClient([])
        return RoleClients(dialogue=client, assessor=client, final=client)


def _make_pipeline(*, rule_set_version: str, vocabulary: str):
    source = FileContentSource(DATA)
    quest = quest_for_character(source, "han-seoyun")
    binding = quest.binding_for("FIRST_MEETING_CAFE")
    content = resolve_quest_chapter(source, quest, "FIRST_MEETING_CAFE")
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
        chapter_id="FIRST_MEETING_CAFE",
        assets=content.assets,
        prior_archives=(),
        contract=content.contract,
        chapter_definition=content.definition,
        prompt_bundle=bundle,
        required_predecessors=quest.predecessors("FIRST_MEETING_CAFE"),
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
