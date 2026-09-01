import hashlib
import json
from pathlib import Path

from relationship_quest_chat.adapters.content.file_source import FileContentSource
from relationship_quest_chat.domain.chapter.definitions import parse_chapter_definition
from relationship_quest_chat.domain.chapter.models import ChapterOutcome
from relationship_quest_chat.domain.chapter.template_assets import parse_chapter_assets
from relationship_quest_chat.domain.chapter.transcript import (
    NO_CARRYOVER_EVALUATION_POLICY,
)
from relationship_quest_chat.domain.content.resolvers import resolve_persona_v5
from relationship_quest_chat.domain.objective.models import ObjectiveAct
from relationship_quest_chat.domain.prompting.bundles import parse_split_prompt_bundle
from relationship_quest_chat.domain.prompting.frame import parse_prompt_frame
from relationship_quest_chat.domain.prompting.models import SpeechLevel
from relationship_quest_chat.domain.prompting.relationship_profiles import (
    parse_relationship_profile,
)
from relationship_quest_chat.domain.prompting.split import (
    DialoguePromptInput,
    FinalDialoguePromptInput,
    compiler_for_bundle,
)

DATA = Path(__file__).resolve().parents[1] / "data"
CANDIDATE = (
    Path(__file__).resolve().parents[1]
    / "docs"
    / "character-authoring"
    / "wang-dagyeong-r2-candidate"
)


def _candidate_payload(relative_path: str) -> tuple[dict, str]:
    raw = (CANDIDATE / relative_path).read_bytes()
    return json.loads(raw), hashlib.sha256(raw).hexdigest()


def test_flirting_candidate_compiles_selective_treatment_without_r1_canon() -> None:
    """Catch a FLIRTING wire that regresses to r1 canon or relationship labels."""
    source = FileContentSource(DATA)
    persona = resolve_persona_v5(source, "wang-dagyeong-r2")
    profile_payload, profile_digest = _candidate_payload(
        "relationship_profiles/wang-dagyeong-some-date-pojang-r2.json"
    )
    profile = parse_relationship_profile(
        "wang-dagyeong-some-date-pojang-r2",
        profile_payload,
        profile_digest,
    )
    definition_payload, definition_digest = _candidate_payload(
        "chapter_definitions/wang-some-date-pojang-v6.json"
    )
    definition = parse_chapter_definition(
        "wang-some-date-pojang-v6",
        definition_payload,
        definition_digest,
    )
    assets_payload, assets_digest = _candidate_payload(
        "chapters/wang-some-date-pojang-context-r2.json"
    )
    assets = parse_chapter_assets(
        "wang-some-date-pojang-context-r2",
        assets_payload,
        assets_digest,
    )
    bundle_payload, bundle_digest = _candidate_payload(
        "split_prompt_bundles/wang-some-date-pojang-r5.json"
    )
    bundle = parse_split_prompt_bundle(
        "wang-some-date-pojang-r5",
        bundle_payload,
        bundle_digest,
    )
    frame_payload, frame_digest = _candidate_payload(
        "prompt_frames/split-frame-r5-v7.json"
    )
    frame = parse_prompt_frame(
        "split-frame-r5-v7",
        frame_payload,
        frame_digest,
    )
    contract = definition.to_contract(
        starting_relationship_canon=assets.relationship_canon,
        next_chapter_id=None,
    )

    profile.validate_for(persona=persona, contract=contract)
    compiled = compiler_for_bundle(
        bundle,
        frame,
        chapter_definition=definition,
    ).compile_dialogue(
        persona=persona,
        relationship_profile=profile,
        prompt_input=DialoguePromptInput(
            chapter_key=contract.chapter_key,
            scene_key=contract.scene_key,
            meeting_context=None,
            history=(),
            current_user_message=(
                "내가 네 취향이랑 전혀 다른 옷을 입어도 다른 사람처럼 무시할 거야?"
            ),
            prior_chapter_transcripts=(),
        ),
        contract=contract,
        assets=assets,
        carryover_policy=NO_CARRYOVER_EVALUATION_POLICY,
    )
    prompt_text = "\n".join(message.content for message in compiled.messages)

    assert profile.speech_level is SpeechLevel.CASUAL_KOREAN
    assert compiled.persona_revision == "wang-dagyeong-r2"
    assert compiled.relationship_profile_revision == (
        "wang-dagyeong-some-date-pojang-r2"
    )
    assert compiled.prompt_frame_revision == "split-frame-r5-v7"
    assert contract.entry_stage.value == "FLIRTING"
    assert "을지로 골목 포장마차" in prompt_text
    assert "BEHAVIOR_LOOP: dagyeong_loop_attraction" in prompt_text
    assert "BEHAVIOR_LOOP: dagyeong_loop_commitment" in prompt_text
    assert "speech_level=CASUAL_KOREAN" in prompt_text
    assert "관계 명칭을 확정하지 않는다" in prompt_text
    assert "직접적인 서열 모욕을 사용하지 않는다" in prompt_text
    assert "객실 방역" not in prompt_text
    assert "충주 연수동" not in prompt_text
    assert "내 남자" not in prompt_text
    assert "남자친구" not in prompt_text


def test_flirting_candidate_reuses_character_agnostic_frame() -> None:
    """Catch character-specific wording leaking into the reusable frame."""
    frame_payload, _ = _candidate_payload("prompt_frames/split-frame-r5-v7.json")
    frame_text = json.dumps(frame_payload, ensure_ascii=False)

    assert "왕다경" not in frame_text
    assert "준연인" not in frame_text
    assert "포장마차" not in frame_text
    assert "entryPosture, initiativePolicy와 expressionDelta" in frame_text


def test_flirting_profile_operationalizes_voice_and_private_help() -> None:
    """Catch abstract guidance that lets warmth erase voice or help stay vague."""
    profile_payload, _ = _candidate_payload(
        "relationship_profiles/wang-dagyeong-some-date-pojang-r2.json"
    )
    profile_text = json.dumps(profile_payload, ensure_ascii=False)

    assert "관계를 직접 묻는 턴에도 첫 반응" in profile_text
    assert "같은 턴에 사적으로 할 구체적인 도움 하나" in profile_text
    assert "검토 가능한 자료와 작업을 함께 말한다" in profile_text


def test_final_accept_prompt_selects_character_expression_without_fixed_formula() -> None:
    """Catch final ACCEPT regressing to a repeated, ordered confession template."""
    source = FileContentSource(DATA)
    persona = resolve_persona_v5(source, "wang-dagyeong-r2")
    profile_payload, profile_digest = _candidate_payload(
        "relationship_profiles/wang-dagyeong-some-date-pojang-r2.json"
    )
    profile = parse_relationship_profile(
        "wang-dagyeong-some-date-pojang-r2", profile_payload, profile_digest
    )
    definition_payload, definition_digest = _candidate_payload(
        "chapter_definitions/wang-some-date-pojang-v6.json"
    )
    definition = parse_chapter_definition(
        "wang-some-date-pojang-v6", definition_payload, definition_digest
    )
    assets_payload, assets_digest = _candidate_payload(
        "chapters/wang-some-date-pojang-context-r2.json"
    )
    assets = parse_chapter_assets(
        "wang-some-date-pojang-context-r2", assets_payload, assets_digest
    )
    bundle_payload, bundle_digest = _candidate_payload(
        "split_prompt_bundles/wang-some-date-pojang-r5.json"
    )
    bundle = parse_split_prompt_bundle(
        "wang-some-date-pojang-r5", bundle_payload, bundle_digest
    )
    frame_payload, frame_digest = _candidate_payload(
        "prompt_frames/split-frame-r5-v7.json"
    )
    frame = parse_prompt_frame("split-frame-r5-v7", frame_payload, frame_digest)
    contract = definition.to_contract(
        starting_relationship_canon=assets.relationship_canon,
        next_chapter_id=None,
    )

    compiled = compiler_for_bundle(
        bundle, frame, chapter_definition=definition
    ).compile_final_dialogue(
        persona=persona,
        relationship_profile=profile,
        prompt_input=FinalDialoguePromptInput(
            chapter_key=contract.chapter_key,
            scene_key=contract.scene_key,
            meeting_context=None,
            history=(),
            user_proposal="나 너 좋아해. 오늘부터 우리 사귀자.",
            outcome=ChapterOutcome.PASS,
            required_character_act=ObjectiveAct.ACCEPT,
            response_context=dict(bundle.final_dialogue.response_contexts)[
                ObjectiveAct.ACCEPT.value
            ],
            prior_chapter_transcripts=(),
            user_display_name="차성우",
        ),
        contract=contract,
        assets=assets,
        carryover_policy=NO_CARRYOVER_EVALUATION_POLICY,
        required_predecessors=(),
    )
    prompt_text = "\n".join(message.content for message in compiled.messages)

    assert "현재 문맥에 맞는 표현 성향 하나 또는 둘만 선택" in prompt_text
    assert "정해진 순서로 조립하지 않는다" in prompt_text
    assert "최종 ACCEPT에서만 관계 명칭" in prompt_text
    assert "requiredCharacterAct=ACCEPT" in prompt_text
    assert "술기운이나 분위기 탓" not in prompt_text
