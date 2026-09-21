"""발행(pointer-현행) 번들의 불변식 — revision 이름을 박지 않고 pointer에서 파생한다.

번들 `assessment.contract`가 서빙 SSOT다. 파이썬 렌더와의 byte-일치는 더 이상 요구하지 않는다.
"""

from __future__ import annotations

import re
from uuid import UUID

import pytest

from relationship_quest_chat.adapters.content.file_source import FileContentSource
from relationship_quest_chat.domain.chapter.definitions import ChapterMode
from relationship_quest_chat.domain.chapter.models import MeetingContext
from relationship_quest_chat.domain.chapter.transcript import NO_CARRYOVER_EVALUATION_POLICY
from relationship_quest_chat.domain.content.resolvers import (
    quest_for_character_uid,
    resolve_model_config,
    resolve_persona_v5,
    resolve_quest_chapter,
    resolve_relationship_profile,
)
from relationship_quest_chat.domain.prompting.bundles import (
    RULE_SET_VERSION_BY_ASSESSOR_VOCABULARY,
    SPLIT_PROMPT_BUNDLE_SCHEMA_VERSION_V3,
)
from relationship_quest_chat.domain.prompting.split import (
    AssessmentPromptInput,
    compiler_for_bundle,
)
from relationship_quest_chat.domain.relationship.models import RelationshipAxis
from relationship_quest_chat.domain.relationship.rules import RelationshipRuleSet
from tests.support.content import DATA, active_chapter_count
from tests.support.served_wire import served_chapters

_DIALOGUE_MODEL = "dialogue-gemini-3-6-flash-native-minimal-v1"
_ASSESSOR_MODEL = "assessor-gemini-3-6-flash-minimal-v1"
_FINAL_MODEL = "final-dialogue-gemini-3-6-flash-minimal-v1"


def _content(character_uid: UUID, chapter_uid: UUID):
    source = FileContentSource(DATA)
    quest = quest_for_character_uid(source, character_uid)
    return source, quest, resolve_quest_chapter(source, quest, chapter_uid)


def _compiled_assessment(character_uid: UUID, chapter_uid: UUID):
    """Compile the pointer-current assessor prompt the way serving does.

    Mirrors the live call shape in `tests/test_assessor_v3_prompt.py` /
    `tests/test_split_prompting.py` so the matrix under assertion is the one the
    model actually receives, not a second render by the same helper.
    """

    source, quest, content = _content(character_uid, chapter_uid)
    contract = content.contract
    meeting_context = (
        MeetingContext.ARRANGED_INTRODUCTION
        if contract.dialogue_policy_id == "first-meeting-v1"
        else None
    )
    return compiler_for_bundle(
        content.prompt_bundle,
        content.prompt_frame,
        chapter_definition=content.definition,
    ).compile_assessment(
        persona=resolve_persona_v5(source, quest.persona_revision),
        relationship_profile=resolve_relationship_profile(source, content.binding.profile_revision),
        prompt_input=AssessmentPromptInput(
            chapter_key=contract.chapter_key,
            scene_key=contract.scene_key,
            meeting_context=meeting_context,
            history=(),
            current_user_message="오늘 만나서 반가워요.",
            character_dialogue="저도 반가워요.",
        ),
        contract=contract,
        assets=content.assets,
        carryover_policy=NO_CARRYOVER_EVALUATION_POLICY,
    )


@pytest.mark.parametrize("character_uid,chapter_uid", served_chapters())
def test_served_bundle_invariants(character_uid: UUID, chapter_uid: UUID) -> None:
    _source, _quest, content = _content(character_uid, chapter_uid)
    bundle = content.prompt_bundle
    assert bundle.schema_version == SPLIT_PROMPT_BUNDLE_SCHEMA_VERSION_V3
    assert bundle.frame_revision == content.prompt_frame.revision
    assert bundle.reply_suggestions is not None
    assert content.prompt_frame.reply_suggestions is not None
    if content.definition.mode is ChapterMode.FREE_CHAT:
        # 평가가 없는 챕터의 불변식은 "assessor 역할이 아예 없다"와 통화 전용 턴 블록이다.
        # assessor 어휘 라벨은 읽는 역할이 없으므로 승격 대상이 아니다.
        assert bundle.assessor_vocabulary == "v3"
        assert bundle.assessment is None
        assert bundle.final_dialogue is None
        assert bundle.dialogue.turn_block is not None
        assert bundle.dialogue.opening_block is not None
        return
    # 어휘 v5 = 22코드 rule-set v3 + 축 없는 turn-assessment-v3. 코드는 v4와 같고
    # 평가기가 축·방향·크기를 제안하지 않는 것만 다르다.
    assert bundle.assessor_vocabulary == "v5"
    expected_rule_set_version = RULE_SET_VERSION_BY_ASSESSOR_VOCABULARY["v5"]
    assert bundle.assessment.relationship_rule_set_version == expected_rule_set_version
    # r5-v2 승격 이후로는 값이 고정이 아니다(박세라는 r6 계열로 올라갔다) —
    # `bump --frame`이 assessor promptVersion을 다음 revision으로 밀 수 있으므로
    # (한 이름 = 한 wire), "r5-v2 이상으로 승격됐다"는 의도만 고정한다.
    assert re.fullmatch(r".*-turn-assessor-r[56]-v\d+", bundle.assessment.prompt_version)
    assert bundle.assessment.response_schema_version == "turn-assessment-v3"
    # 이유 코드의 SSOT는 실제로 발행되는 wire다. 행렬을 렌더하는 헬퍼를 테스트가
    # 직접 불러 그 출력에서 코드를 찾으면 항진명제다 — 같은 함수가 방금 쓴 문자열을
    # 다시 읽는 것이라 컴파일 경로가 끊겨도 통과한다. 대신 컴파일된 프롬프트의
    # 마지막 USER 턴(REASON_AXIS_MATRIX가 실리는 near-output 메시지)을 직접 검사한다.
    rules = RelationshipRuleSet.for_version(bundle.assessment.relationship_rule_set_version)
    served_user_turn = _compiled_assessment(character_uid, chapter_uid).messages[-1].content
    assert "[REASON_CODE_LIST]" in served_user_turn
    # 축 이름이 평가기에게 닿지 않는 것이 이 세대의 목적이다.
    assert "[REASON_AXIS_MATRIX]" not in served_user_turn
    assert not {axis.value for axis in RelationshipAxis} & set(served_user_turn.split())
    missing = {rule.code for rule in rules.reason_rules if rule.code not in served_user_turn}
    assert missing == set()


def test_current_manifest_selects_the_fixed_native_minimal_dialogue_model_only() -> None:
    source = FileContentSource(DATA)
    active_bundle_revisions: set[str] = set()

    targets = served_chapters()
    assert len(targets) == active_chapter_count()
    for character_uid, chapter_uid in targets:
        quest = quest_for_character_uid(source, character_uid)
        content = resolve_quest_chapter(source, quest, chapter_uid)
        bundle = content.prompt_bundle
        active_bundle_revisions.add(bundle.revision)

        assert bundle.dialogue.model_config_revision == _DIALOGUE_MODEL
        if content.definition.mode is ChapterMode.FREE_CHAT:
            assert bundle.assessment is None
            assert bundle.final_dialogue is None
        else:
            assert bundle.assessment.model_config_revision == _ASSESSOR_MODEL
            assert bundle.final_dialogue.model_config_revision == _FINAL_MODEL

    selected = resolve_model_config(source, _DIALOGUE_MODEL)
    assert selected.provider == "google-gemini"
    assert selected.endpoint == "generate-content"
    assert selected.base_url is None
    assert selected.api_key_env == "GEMINI_API_KEY"
    assert selected.model == "gemini-3.6-flash"
    assert selected.reasoning_effort == "minimal"
    assert selected.temperature is None
    assert selected.max_output_tokens == 600
    assert selected.timeout_seconds == 60
    assert selected.max_retries == 0
    assert selected.store is False

    assert len(active_bundle_revisions) == len(targets)


def test_current_reply_suggestions_reserve_third_choice_for_safe_comedy() -> None:
    source = FileContentSource(DATA)
    instructions: set[str] = set()

    for character_uid, chapter_uid in served_chapters():
        quest = quest_for_character_uid(source, character_uid)
        content = resolve_quest_chapter(source, quest, chapter_uid)
        assert content.prompt_frame.reply_suggestions is not None
        instructions.add(content.prompt_frame.reply_suggestions.instruction)

    assert len(instructions) == 1
    instruction = instructions.pop()
    assert "답변 순서를 고정한다" in instruction
    assert "3번은 첫 두 답변과 한눈에 구분될 만큼 과감하게" in instruction
    assert "예상 밖의 비유, 말장난 또는 상황 반전으로 비틀되" in instruction
    assert "현재 대화의 핵심에는 답한다" in instruction
    assert "무작위 단어 나열" in instruction
    assert "조롱, 모욕, 성적 농담" in instruction
