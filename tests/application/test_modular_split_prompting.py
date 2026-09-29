from __future__ import annotations

import json
from dataclasses import replace
from uuid import UUID

import pytest

from relationship_quest_chat.adapters.content.local_registries import (
    LocalPersonaRegistry,
    LocalRelationshipProfileRegistry,
)
from relationship_quest_chat.application.chapter_generation import R5SplitGenerationContext
from relationship_quest_chat.domain.chapter.models import ChapterOutcome, MeetingContext
from relationship_quest_chat.domain.chapter.transcript import (
    NO_CARRYOVER_EVALUATION_POLICY,
    SUCCESSFUL_CHAPTER_TRANSCRIPT_SCHEMA_VERSION,
    ChapterDialogueArchive,
)
from relationship_quest_chat.domain.chapter_output_contracts import (
    CHARACTER_DIALOGUE_JSON_SCHEMA,
    CHARACTER_DIALOGUE_SCHEMA_VERSION,
    CHARACTER_DIALOGUE_TEXT_SCHEMA_VERSION,
)
from relationship_quest_chat.domain.objective.models import ObjectiveAct
from relationship_quest_chat.domain.prompting.bundles import SplitPromptBundle
from relationship_quest_chat.domain.prompting.frame import PromptFrame, parse_prompt_frame
from relationship_quest_chat.domain.prompting.models import ChatMessage, ChatRole
from relationship_quest_chat.domain.prompting.modular_models import (
    R5_PERSONA_TYPES,
    R5Persona,
)
from relationship_quest_chat.domain.prompting.relationship_profiles import (
    ChapterRelationshipProfileSpec,
)
from relationship_quest_chat.domain.prompting.split import (
    AssessmentPromptInput,
    DialoguePromptInput,
    FinalDialoguePromptInput,
    compiler_for_bundle,
)
from relationship_quest_chat.domain.relationship.models import Stage
from tests.support.content import (
    ACTIVE_CH1_UID,
    ACTIVE_CH2_UID,
    ACTIVE_CH3_UID,
    ACTIVE_CHARACTER_UID,
    chapter_content,
    quest_spec,
)
from tests.support.legacy_personas import last_v5_persona
from tests.support.legacy_profiles import last_v2_profile
from tests.support.paths import REPO_ROOT

PROJECT_ROOT = REPO_ROOT
_QUEST = quest_spec(ACTIVE_CHARACTER_UID)
_CH1_CONTENT = chapter_content(ACTIVE_CHARACTER_UID, ACTIVE_CH1_UID)
_CH2_CONTENT = chapter_content(ACTIVE_CHARACTER_UID, ACTIVE_CH2_UID)
_CH3_CONTENT = chapter_content(ACTIVE_CHARACTER_UID, ACTIVE_CH3_UID)


def _r5() -> R5Persona:
    persona = LocalPersonaRegistry(PROJECT_ROOT / "data" / "personas").resolve(
        _QUEST.persona_revision
    )
    assert isinstance(persona, R5_PERSONA_TYPES)
    return persona


def _profile(content) -> ChapterRelationshipProfileSpec:
    return LocalRelationshipProfileRegistry(
        PROJECT_ROOT / "data" / "relationship_profiles"
    ).resolve(content.binding.profile_revision)


# 활성 frame(v35~)은 대화 쪽 반응 고리를 쓰지 않는다. 고리 렌더링 자체는 고리를 쓰던 마지막
# frame으로 계속 검증한다.
_LOOP_FRAME_REVISION = "split-frame-r5-v34"


def _loop_frame(content=None) -> PromptFrame:
    """고리를 쓰던 frame 본문을, 활성 번들이 고정한 frame revision 이름으로 읽는다."""
    pinned = (content or _CH2_CONTENT).prompt_frame.revision
    path = PROJECT_ROOT / "data" / "prompt_frames" / f"{_LOOP_FRAME_REVISION}.json"
    payload = dict(json.loads(path.read_text()), promptFrameRevision=pinned)
    return parse_prompt_frame(pinned, payload, "digest")


def _compiler(
    content,
    *,
    bundle: SplitPromptBundle | None = None,
    frame: PromptFrame | None = None,
):
    return compiler_for_bundle(
        bundle or content.prompt_bundle,
        frame or content.prompt_frame,
        chapter_definition=content.definition,
    )


def _archive(
    chapter_uid: UUID,
    resulting_stage: Stage,
    marker: str,
) -> ChapterDialogueArchive:
    return ChapterDialogueArchive(
        schema_version=SUCCESSFUL_CHAPTER_TRANSCRIPT_SCHEMA_VERSION,
        run_id=f"run-{marker}",
        chapter_uid=chapter_uid,
        resulting_stage=resulting_stage,
        messages=(
            ChatMessage(ChatRole.USER, f"과거 사용자 {marker}"),
            ChatMessage(ChatRole.ASSISTANT, f"과거 서윤 {marker}"),
        ),
    )


def _ch1_archive() -> ChapterDialogueArchive:
    return _archive(ACTIVE_CH1_UID, Stage.ACQUAINTANCE, "ch1")


def _ch2_archive() -> ChapterDialogueArchive:
    return _archive(ACTIVE_CH2_UID, Stage.FLIRTING, "ch2")


def _archive_reference_payload(message: ChatMessage) -> dict[str, object]:
    assert message.role is ChatRole.USER
    assert message.content.startswith("[ARCHIVED_DIALOGUE_REFERENCE]\n")
    start = message.content.index("{")
    end = message.content.rindex("}") + 1
    return json.loads(message.content[start:end])


def _dialogue_input(
    *,
    chapter_key: str,
    scene_key: str,
    meeting_context: MeetingContext | None,
    prior: tuple[ChapterDialogueArchive, ...] = (),
    history: tuple[ChatMessage, ...] = (),
) -> DialoguePromptInput:
    return DialoguePromptInput(
        chapter_key=chapter_key,
        scene_key=scene_key,
        meeting_context=meeting_context,
        history=history,
        current_user_message="현재 사용자 발화",
        prior_chapter_transcripts=prior,
    )


def _compile_ch2_dialogue(
    *,
    profile: ChapterRelationshipProfileSpec | None = None,
    prior: tuple[ChapterDialogueArchive, ...] | None = None,
    history: tuple[ChatMessage, ...] = (),
    bundle: SplitPromptBundle | None = None,
    frame: PromptFrame | None = None,
    persona: R5Persona | None = None,
):
    contract = _CH2_CONTENT.contract
    return _compiler(_CH2_CONTENT, bundle=bundle, frame=frame).compile_dialogue(
        persona=persona or _r5(),
        relationship_profile=profile or _profile(_CH2_CONTENT),
        prompt_input=_dialogue_input(
            chapter_key=contract.chapter_key,
            scene_key=contract.scene_key,
            meeting_context=None,
            prior=(_ch1_archive(),) if prior is None else prior,
            history=history,
        ),
        contract=contract,
        assets=_CH2_CONTENT.assets,
        required_predecessors=(ACTIVE_CH1_UID,),
    )


def test_compile_dialogue_text_bundle_has_no_response_schema() -> None:
    content = _CH2_CONTENT
    text_bundle = replace(
        content.prompt_bundle,
        dialogue=replace(
            content.prompt_bundle.dialogue,
            response_schema_version=CHARACTER_DIALOGUE_TEXT_SCHEMA_VERSION,
        ),
    )

    compiled = _compile_ch2_dialogue(bundle=text_bundle)

    assert compiled.response_schema is None
    assert compiled.response_schema_version == CHARACTER_DIALOGUE_TEXT_SCHEMA_VERSION
    assert any(
        CHARACTER_DIALOGUE_TEXT_SCHEMA_VERSION in message.content for message in compiled.messages
    )


def test_compile_dialogue_json_bundle_unchanged() -> None:
    content = _CH2_CONTENT
    json_bundle = replace(
        content.prompt_bundle,
        dialogue=replace(
            content.prompt_bundle.dialogue,
            response_schema_version=CHARACTER_DIALOGUE_SCHEMA_VERSION,
        ),
    )

    compiled = _compile_ch2_dialogue(bundle=json_bundle)

    assert compiled.response_schema == CHARACTER_DIALOGUE_JSON_SCHEMA


def test_no_carryover_policy_compiles_ch2_and_ch3_without_any_past_block() -> None:
    """The controlled arm holds memory at zero so only the prompt structure varies."""

    for content in (_CH2_CONTENT, _CH3_CONTENT):
        contract = content.contract
        compiled = _compiler(content).compile_dialogue(
            persona=_r5(),
            relationship_profile=_profile(content),
            prompt_input=_dialogue_input(
                chapter_key=contract.chapter_key,
                scene_key=contract.scene_key,
                meeting_context=None,
                prior=(),
            ),
            contract=contract,
            assets=content.assets,
            carryover_policy=NO_CARRYOVER_EVALUATION_POLICY,
        )

        assert compiled.prior_chapter_uids == ()
        assert compiled.prior_archive_digests == ()
        assert compiled.prior_transcript_message_count == 0
        assert compiled.transcript_policy_version == NO_CARRYOVER_EVALUATION_POLICY
        assert not any(
            "PAST_CHAPTER_START" in message.content or "PAST_CHAPTER_END" in message.content
            for message in compiled.messages
        )


def test_no_carryover_policy_rejects_an_archive_instead_of_silently_using_it() -> None:
    """Pinned off means pinned off: passing memory under this policy is an error."""

    contract = _CH2_CONTENT.contract

    with pytest.raises(ValueError, match="no-carryover"):
        _compiler(_CH2_CONTENT).compile_dialogue(
            persona=_r5(),
            relationship_profile=_profile(_CH2_CONTENT),
            prompt_input=_dialogue_input(
                chapter_key=contract.chapter_key,
                scene_key=contract.scene_key,
                meeting_context=None,
                prior=(_ch1_archive(),),
            ),
            contract=contract,
            assets=_CH2_CONTENT.assets,
            carryover_policy=NO_CARRYOVER_EVALUATION_POLICY,
        )


def test_default_policy_still_requires_the_exact_predecessor_archives() -> None:
    """The product contract must not loosen just because evaluation gained a mode."""

    with pytest.raises(ValueError, match="required predecessors"):
        _compile_ch2_dialogue(prior=())


def test_r5_generation_context_pins_a_policy_or_defers_it_to_the_call() -> None:
    """컨텍스트는 계보를 들지 않는다 — 정책도 그래서 호출이 받은 기억에서 파생된다.

    명시로 pin하는 것은 평가 하네스뿐이고, pin된 채로 기억이 들어오면
    `resolve_character_context`가 컴파일 시점에 거절한다.
    """

    deferred = R5SplitGenerationContext(
        persona=_r5(),
        relationship_profile=_profile(_CH2_CONTENT),
    )
    pinned_off = R5SplitGenerationContext(
        persona=_r5(),
        relationship_profile=_profile(_CH2_CONTENT),
        carryover_policy=NO_CARRYOVER_EVALUATION_POLICY,
    )

    assert deferred.carryover_policy is None
    assert pinned_off.carryover_policy == NO_CARRYOVER_EVALUATION_POLICY

    with pytest.raises(ValueError, match="unsupported carryover policy"):
        R5SplitGenerationContext(
            persona=_r5(),
            relationship_profile=_profile(_CH2_CONTENT),
            carryover_policy="not-a-carryover-policy",
        )


@pytest.mark.parametrize(
    "changed_profile",
    (
        {"persona_id": "other-persona"},
        {"chapter_key": _CH3_CONTENT.definition.chapter_key},
        {"applies_to_stage": Stage.FLIRTING},
    ),
)
def test_r5_rejects_profile_persona_chapter_and_stage_mismatch(
    changed_profile: dict[str, object],
) -> None:
    profile = replace(_profile(_CH2_CONTENT), **changed_profile)

    with pytest.raises(ValueError):
        _compile_ch2_dialogue(profile=profile)


def test_r5_renders_only_enabled_loops_and_one_current_speech_level() -> None:
    # 고리를 쓰던 옛 frame은 고정 한도를 렌더하므로 v2 관계 설정과, 고리를 가진 v5 persona와
    # 짝짓는다.
    profile = last_v2_profile(_profile(_CH2_CONTENT))
    compiled = _compile_ch2_dialogue(
        frame=_loop_frame(), profile=profile, persona=last_v5_persona(_r5())
    )
    wire = "\n".join(message.content for message in compiled.messages)

    assert profile.enabled_loop_refs
    for loop_id in profile.enabled_loop_refs:
        assert loop_id in wire
    assert "considerate_invitation_invites_practical_reciprocity" not in wire
    assert "loopFunction" not in wire

    current_context = next(
        message.content for message in compiled.messages if message.role is ChatRole.SYSTEM
    )
    assert "[CURRENT_RELATIONSHIP:" in current_context
    # v13 actor frame still renders exactly the current speech-level block.
    assert "존댓말로 시작한다" in current_context
    assert "말 놓겠다는 뜻을 한 마디로 알리고" in current_context
    assert "편한 말투(반말)를 쓴다" not in current_context
    assert "상대에게 존댓말을 쓴다" not in current_context
    assert "STRANGER" not in current_context
    assert "FLIRTING" not in current_context


def test_r5_ch1_has_no_past_block_and_ch2_separates_archive_from_current_history() -> None:
    ch1_contract = _CH1_CONTENT.contract
    ch1 = _compiler(_CH1_CONTENT).compile_dialogue(
        persona=_r5(),
        relationship_profile=_profile(_CH1_CONTENT),
        prompt_input=_dialogue_input(
            chapter_key=ch1_contract.chapter_key,
            scene_key=ch1_contract.scene_key,
            meeting_context=MeetingContext.ARRANGED_INTRODUCTION,
        ),
        contract=ch1_contract,
        assets=_CH1_CONTENT.assets,
        required_predecessors=(),
    )
    assert "PAST_CHAPTER_" not in "\n".join(message.content for message in ch1.messages)
    # 활성 frame은 사용자 마지막 말 바로 앞에 지금 마음 SYSTEM 블록을 둔다.
    assert tuple(message.role for message in ch1.messages) == (
        ChatRole.SYSTEM,
        ChatRole.SYSTEM,
        ChatRole.USER,
    )
    assert "[CURRENT_RELATIONSHIP:" in ch1.messages[0].content
    assert "[CURRENT_TURN]" in ch1.messages[0].content
    assert ch1.messages[-1] == ChatMessage(ChatRole.USER, "현재 사용자 발화")

    history = (
        ChatMessage(ChatRole.USER, "현재 history 사용자"),
        ChatMessage(ChatRole.ASSISTANT, "현재 history 서윤"),
    )
    ch2 = _compile_ch2_dialogue(history=history)

    assert tuple(message.role for message in ch2.messages) == (
        ChatRole.SYSTEM,
        ChatRole.USER,
        ChatRole.USER,
        ChatRole.ASSISTANT,
        ChatRole.SYSTEM,
        ChatRole.USER,
    )
    assert _archive_reference_payload(ch2.messages[1]) == _ch1_archive().as_dict()
    assert ch2.messages[2].content.startswith("[CURRENT_DIALOGUE_HISTORY_START]\n")
    assert ch2.messages[3].content.endswith("\n[CURRENT_DIALOGUE_HISTORY_END]")


def test_assembled_prompt_omits_persona_and_profile_revisions() -> None:
    compiled = _compiler(_CH1_CONTENT).compile_dialogue(
        persona=_r5(),
        relationship_profile=_profile(_CH1_CONTENT),
        prompt_input=_dialogue_input(
            chapter_key=_CH1_CONTENT.contract.chapter_key,
            scene_key=_CH1_CONTENT.contract.scene_key,
            meeting_context=MeetingContext.ARRANGED_INTRODUCTION,
        ),
        contract=_CH1_CONTENT.contract,
        assets=_CH1_CONTENT.assets,
        required_predecessors=(),
    )
    persona = _r5()
    profile = _profile(_CH1_CONTENT)
    persona_block = next(
        message.content for message in compiled.messages if message.role is ChatRole.SYSTEM
    )
    profile_block = persona_block
    assert f"[ACTOR: {persona.display_name}]" in persona_block
    assert persona.display_name in persona_block
    assert persona.revision not in persona_block
    assert profile.revision not in profile_block.split("[ENTRY_POSTURE]", 1)[0]
    assert "[CURRENT_RELATIONSHIP:" in profile_block


def test_r5_ch3_orders_ch1_then_ch2_and_rejects_missing_or_reordered_archives() -> None:
    contract = _CH3_CONTENT.contract
    compiler = _compiler(_CH3_CONTENT)
    history = (
        ChatMessage(ChatRole.USER, "현재 history 사용자"),
        ChatMessage(ChatRole.ASSISTANT, "현재 history 서윤"),
    )
    kwargs = {
        "persona": _r5(),
        "relationship_profile": _profile(_CH3_CONTENT),
        "contract": contract,
        "assets": _CH3_CONTENT.assets,
        "required_predecessors": (ACTIVE_CH1_UID, ACTIVE_CH2_UID),
    }
    compiled = compiler.compile_dialogue(
        **kwargs,
        prompt_input=_dialogue_input(
            chapter_key=contract.chapter_key,
            scene_key=contract.scene_key,
            meeting_context=None,
            prior=(_ch1_archive(), _ch2_archive()),
            history=history,
        ),
    )
    assert tuple(message.role for message in compiled.messages) == (
        ChatRole.SYSTEM,
        ChatRole.USER,
        ChatRole.USER,
        ChatRole.USER,
        ChatRole.ASSISTANT,
        ChatRole.SYSTEM,
        ChatRole.USER,
    )
    assert tuple(_archive_reference_payload(message) for message in compiled.messages[1:3]) == (
        _ch1_archive().as_dict(),
        _ch2_archive().as_dict(),
    )
    assert compiled.messages[3].content.startswith("[CURRENT_DIALOGUE_HISTORY_START]\n")
    assert compiled.messages[4].content.endswith("[CURRENT_DIALOGUE_HISTORY_END]")
    assert "[지금 마음]" in compiled.messages[5].content
    assert compiled.messages[6] == ChatMessage(ChatRole.USER, "현재 사용자 발화")

    for invalid in ((), (_ch2_archive(), _ch1_archive()), (_ch1_archive(), _ch1_archive())):
        with pytest.raises(ValueError, match="archive"):
            compiler.compile_dialogue(
                **kwargs,
                prompt_input=_dialogue_input(
                    chapter_key=contract.chapter_key,
                    scene_key=contract.scene_key,
                    meeting_context=None,
                    prior=invalid,
                ),
            )


def test_r5_assessor_and_final_preserve_ch3_archive_document_order() -> None:
    contract = _CH3_CONTENT.contract
    history = (
        ChatMessage(ChatRole.USER, "현재 history 사용자"),
        ChatMessage(ChatRole.ASSISTANT, "현재 history 서윤"),
    )
    prior = (_ch1_archive(), _ch2_archive())
    # The archive-order contract below is a `character` context-mode property. The
    # served frame runs the assessor in `scene` mode (no persona, no prior-chapter
    # references), so pin the mode explicitly instead of the pointer-current default.
    character_frame = replace(
        _CH3_CONTENT.prompt_frame,
        assessment=replace(_CH3_CONTENT.prompt_frame.assessment, context_mode="character"),
    )
    compiler = compiler_for_bundle(
        _CH3_CONTENT.prompt_bundle,
        character_frame,
        chapter_definition=_CH3_CONTENT.definition,
    )
    common = {
        "persona": _r5(),
        "relationship_profile": _profile(_CH3_CONTENT),
        "contract": contract,
        "assets": _CH3_CONTENT.assets,
        "required_predecessors": (ACTIVE_CH1_UID, ACTIVE_CH2_UID),
    }
    assessment = compiler.compile_assessment(
        **common,
        prompt_input=AssessmentPromptInput(
            chapter_key=contract.chapter_key,
            scene_key=contract.scene_key,
            meeting_context=None,
            history=history,
            current_user_message="현재 evidence 사용자",
            character_dialogue="현재 evidence 서윤",
            prior_chapter_transcripts=prior,
        ),
    )
    final = compiler.compile_final_dialogue(
        **common,
        prompt_input=FinalDialoguePromptInput(
            chapter_key=contract.chapter_key,
            scene_key=contract.scene_key,
            meeting_context=None,
            history=history,
            user_proposal="서윤 씨를 좋아해요. 우리 사귈래요?",
            outcome=ChapterOutcome.PASS,
            required_character_act=ObjectiveAct.ACCEPT,
            response_context="고백을 받아들이고 연인 관계를 시작한다.",
            prior_chapter_transcripts=prior,
        ),
    )

    assert tuple(message.role for message in assessment.messages) == (
        ChatRole.SYSTEM,
        ChatRole.USER,
        ChatRole.USER,
        ChatRole.SYSTEM,
        ChatRole.SYSTEM,
        ChatRole.USER,
        ChatRole.ASSISTANT,
        ChatRole.USER,
    )
    assert tuple(_archive_reference_payload(message) for message in assessment.messages[1:3]) == (
        _ch1_archive().as_dict(),
        _ch2_archive().as_dict(),
    )
    assert assessment.messages[3].content.startswith("[CURRENT_RELATIONSHIP:")
    assert assessment.messages[5:7] == history
    assert assessment.messages[7].content.startswith("[CURRENT_COMMITTED_TURN]")

    assert tuple(message.role for message in final.messages) == (
        ChatRole.SYSTEM,
        ChatRole.USER,
        ChatRole.USER,
        ChatRole.USER,
        ChatRole.ASSISTANT,
        ChatRole.USER,
    )
    assert tuple(_archive_reference_payload(message) for message in final.messages[1:3]) == (
        _ch1_archive().as_dict(),
        _ch2_archive().as_dict(),
    )
    assert final.messages[3].content.startswith("[CURRENT_DIALOGUE_HISTORY_START]\n")
    assert final.messages[4].content.endswith("[CURRENT_DIALOGUE_HISTORY_END]")
    assert "[WRITE_FINAL_TURN]" in final.messages[0].content
    assert final.messages[5] == ChatMessage(
        ChatRole.USER,
        "서윤 씨를 좋아해요. 우리 사귈래요?",
    )


def test_served_scene_mode_assessor_omits_prior_chapter_references() -> None:
    """Pointer-current assessor wire: scene context → contract → history → turn.

    Prior-chapter archives still reach the final writer (document order above), but the
    assessor classifies the current turn from the scene and the current history alone.
    """
    contract = _CH3_CONTENT.contract
    assert _CH3_CONTENT.prompt_frame.assessment.context_mode == "scene"
    history = (
        ChatMessage(ChatRole.USER, "현재 history 사용자"),
        ChatMessage(ChatRole.ASSISTANT, "현재 history 서윤"),
    )
    assessment = _compiler(_CH3_CONTENT).compile_assessment(
        persona=_r5(),
        relationship_profile=_profile(_CH3_CONTENT),
        contract=contract,
        assets=_CH3_CONTENT.assets,
        required_predecessors=(ACTIVE_CH1_UID, ACTIVE_CH2_UID),
        prompt_input=AssessmentPromptInput(
            chapter_key=contract.chapter_key,
            scene_key=contract.scene_key,
            meeting_context=None,
            history=history,
            current_user_message="현재 evidence 사용자",
            character_dialogue="현재 evidence 서윤",
            prior_chapter_transcripts=(_ch1_archive(), _ch2_archive()),
        ),
    )
    assert tuple(message.role for message in assessment.messages) == (
        ChatRole.SYSTEM,
        ChatRole.SYSTEM,
        ChatRole.USER,
        ChatRole.ASSISTANT,
        ChatRole.USER,
    )
    assert assessment.messages[0].content.startswith("[ASSESSMENT_CONTEXT]")
    assert "[CANON / FACTS]" not in assessment.messages[0].content
    assert assessment.messages[2:4] == history
    assert assessment.messages[4].content.startswith("[CURRENT_COMMITTED_TURN]")
    # Provenance still records the archives the run carried, even though the assessor
    # wire does not render them.
    assert assessment.prior_chapter_uids == (str(ACTIVE_CH1_UID), str(ACTIVE_CH2_UID))


def test_r5_rejects_wrong_predecessor_stage() -> None:
    wrong = replace(_ch1_archive(), resulting_stage=Stage.FLIRTING)

    with pytest.raises(ValueError, match="stage"):
        _compile_ch2_dialogue(prior=(wrong,))


def test_r5_never_renders_legacy_relationship_canon_with_archive() -> None:
    assets = _CH2_CONTENT.assets
    compiled = _compile_ch2_dialogue()
    wire = "\n".join(message.content for message in compiled.messages)

    assert assets.relationship_canon
    for legacy_fact in assets.relationship_canon:
        assert legacy_fact not in wire
    for scene_fact in assets.scene_facts:
        assert scene_fact in wire
    # 행동 제약은 사실 불릿에 섞이지 않고 전용 블록으로 뭉쳐 나가야 한다.
    if assets.scene_boundaries:
        assert "[SCENE_BOUNDARIES]" in wire
        for boundary in assets.scene_boundaries:
            assert boundary in wire

    with pytest.raises(ValueError, match="archive"):
        _compile_ch2_dialogue(prior=())


def test_r5_context_contracts_keep_past_context_only_and_final_act_authoritative() -> None:
    contract = _CH2_CONTENT.contract
    profile = _profile(_CH2_CONTENT)
    archive = (_ch1_archive(),)
    compiler = _compiler(_CH2_CONTENT)
    common = {
        "persona": _r5(),
        "relationship_profile": profile,
        "contract": contract,
        "assets": _CH2_CONTENT.assets,
        "required_predecessors": (ACTIVE_CH1_UID,),
    }
    dialogue = compiler.compile_dialogue(
        **common,
        prompt_input=_dialogue_input(
            chapter_key=contract.chapter_key,
            scene_key=contract.scene_key,
            meeting_context=None,
            prior=archive,
        ),
    )
    assessment = compiler.compile_assessment(
        **common,
        prompt_input=AssessmentPromptInput(
            chapter_key=contract.chapter_key,
            scene_key=contract.scene_key,
            meeting_context=None,
            history=(),
            current_user_message="현재 evidence 사용자",
            character_dialogue="현재 evidence 서윤",
            prior_chapter_transcripts=archive,
        ),
    )
    final = compiler.compile_final_dialogue(
        **common,
        prompt_input=FinalDialoguePromptInput(
            chapter_key=contract.chapter_key,
            scene_key=contract.scene_key,
            meeting_context=None,
            history=(),
            user_proposal="서윤 씨가 좋아졌어요. 앞으로도 계속 만나고 싶어요.",
            outcome=ChapterOutcome.PASS,
            required_character_act=ObjectiveAct.ACCEPT,
            response_context="상호 호감 확인을 받아들인다.",
            prior_chapter_transcripts=archive,
        ),
    )

    dialogue_wire = "\n".join(message.content for message in dialogue.messages)
    assessment_wire = "\n".join(message.content for message in assessment.messages)
    final_wire = "\n".join(message.content for message in final.messages)
    assert "ARCHIVED_DIALOGUE의 사건은 원래 과거 챕터의 시간과 장소에 속한다" in dialogue_wire
    assert "반응 고리의 trigger는 사용자가 방금 한 말로 판단한다" in dialogue_wire
    assert "현재 장면의 사실이나 현재 관계 프로파일보다 우선하지 않는다" in dialogue_wire
    assert (
        "과거 transcript의 발화를 현재 reason이나 topic evidence로 다시 평가하지 않는다"
        in assessment_wire
    )
    assert "evidence는 현재 committed pair" in assessment_wire
    assert "requiredCharacterAct가 행동 루프보다 우선한다" in final_wire
    assert "현재 관계의 청자 대우법" in final_wire
    assert "자연스러운 존댓말로 표현한다" not in final_wire


def test_r5_compiled_metadata_is_identical_across_three_prompt_responsibilities() -> None:
    contract = _CH2_CONTENT.contract
    profile = _profile(_CH2_CONTENT)
    archive = (_ch1_archive(),)
    compiler = _compiler(_CH2_CONTENT)
    common = {
        "persona": _r5(),
        "relationship_profile": profile,
        "contract": contract,
        "assets": _CH2_CONTENT.assets,
        "required_predecessors": (ACTIVE_CH1_UID,),
    }
    prompts = (
        compiler.compile_dialogue(
            **common,
            prompt_input=_dialogue_input(
                chapter_key=contract.chapter_key,
                scene_key=contract.scene_key,
                meeting_context=None,
                prior=archive,
            ),
        ),
        compiler.compile_assessment(
            **common,
            prompt_input=AssessmentPromptInput(
                chapter_key=contract.chapter_key,
                scene_key=contract.scene_key,
                meeting_context=None,
                history=(),
                current_user_message="현재 사용자",
                character_dialogue="현재 서윤",
                prior_chapter_transcripts=archive,
            ),
        ),
        compiler.compile_final_dialogue(
            **common,
            prompt_input=FinalDialoguePromptInput(
                chapter_key=contract.chapter_key,
                scene_key=contract.scene_key,
                meeting_context=None,
                history=(),
                user_proposal="서윤 씨가 좋아졌어요. 계속 만나고 싶어요.",
                outcome=ChapterOutcome.PASS,
                required_character_act=ObjectiveAct.ACCEPT,
                response_context="호감 확인을 받아들인다.",
                prior_chapter_transcripts=archive,
            ),
        ),
    )

    metadata = {
        (
            prompt.persona_revision,
            prompt.persona_digest,
            prompt.relationship_profile_revision,
            prompt.relationship_profile_digest,
            prompt.transcript_policy_version,
            prompt.prior_chapter_uids,
            prompt.prior_archive_digests,
            prompt.prior_transcript_message_count,
            prompt.current_history_message_count,
        )
        for prompt in prompts
    }
    assert len(metadata) == 1
    assert prompts[0].prompt_version == _CH2_CONTENT.prompt_bundle.dialogue.prompt_version
