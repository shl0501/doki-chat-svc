import hashlib
import json
from pathlib import Path

from relationship_quest_chat.adapters.content.file_source import FileContentSource
from relationship_quest_chat.domain.chapter.definitions import parse_chapter_definition
from relationship_quest_chat.domain.chapter.template_assets import parse_chapter_assets
from relationship_quest_chat.domain.chapter.transcript import (
    NO_CARRYOVER_EVALUATION_POLICY,
)
from relationship_quest_chat.domain.content.resolvers import resolve_persona_v5
from relationship_quest_chat.domain.prompting.bundles import parse_split_prompt_bundle
from relationship_quest_chat.domain.prompting.frame import parse_prompt_frame
from relationship_quest_chat.domain.prompting.models import SpeechLevel
from relationship_quest_chat.domain.prompting.relationship_profiles import (
    parse_relationship_profile,
)
from relationship_quest_chat.domain.prompting.split import (
    DialoguePromptInput,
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


def test_r2_first_meeting_candidate_compiles_observable_flaw_without_r1_canon() -> None:
    source = FileContentSource(DATA)
    persona = resolve_persona_v5(source, "wang-dagyeong-r2")
    profile_payload, profile_digest = _candidate_payload(
        "relationship_profiles/wang-dagyeong-first-meeting-night-store-r2.json"
    )
    profile = parse_relationship_profile(
        "wang-dagyeong-first-meeting-night-store-r2",
        profile_payload,
        profile_digest,
    )
    definition_payload, definition_digest = _candidate_payload(
        "chapter_definitions/wang-first-meeting-night-store-v10.json"
    )
    definition = parse_chapter_definition(
        "wang-first-meeting-night-store-v10",
        definition_payload,
        definition_digest,
    )
    assets_payload, assets_digest = _candidate_payload(
        "chapters/wang-first-meeting-night-store-context-r2.json"
    )
    assets = parse_chapter_assets(
        "wang-first-meeting-night-store-context-r2",
        assets_payload,
        assets_digest,
    )
    bundle_payload, bundle_digest = _candidate_payload(
        "split_prompt_bundles/wang-first-meeting-night-store-r9.json"
    )
    bundle = parse_split_prompt_bundle(
        "wang-first-meeting-night-store-r9",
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
    assert profile.speech_level is SpeechLevel.CASUAL_KOREAN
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
                "홍대 클럽 갈 때 그냥 후드에 운동화 신고 가도 되죠?"
            ),
            prior_chapter_transcripts=(),
        ),
        contract=contract,
        assets=assets,
        carryover_policy=NO_CARRYOVER_EVALUATION_POLICY,
    )
    prompt_text = "\n".join(message.content for message in compiled.messages)
    current_turn_instruction = compiled.messages[-2].content

    assert compiled.persona_revision == "wang-dagyeong-r2"
    assert compiled.relationship_profile_revision == (
        "wang-dagyeong-first-meeting-night-store-r2"
    )
    assert compiled.prompt_frame_revision == "split-frame-r5-v7"
    assert "합정동 심야 편의점" in prompt_text
    assert "중소 회계법인 감사팀 야근" in prompt_text
    assert "BEHAVIOR_LOOP: dagyeong_loop_status_screening" in prompt_text
    assert "급을 재거나 비꼬는 결함" in prompt_text
    assert "speech_level=CASUAL_KOREAN" in prompt_text
    assert "허용되는 표면 대사의 강도 예시" not in prompt_text
    assert "[LOOP_DECISION_LADDER]" in current_turn_instruction
    assert r"\n" not in current_turn_instruction
    assert "1. TRANSITION_OVERRIDE" in current_turn_instruction
    assert "명시적 경계를 새 적대 trigger로 재해석하지 않는다" in (
        current_turn_instruction
    )
    assert "같은 턴에 관찰 가능한 전환을 쓴다" in current_turn_instruction
    assert "경계 표현 자체를 공격해 새 모욕을 만들지 않는다" in (
        current_turn_instruction
    )
    assert "상대의 이탈을 막거나 붙잡지 않는다" in current_turn_instruction
    assert "사용자가 떠나겠다는 선택을 캐릭터가 취소" in current_turn_instruction
    assert "관심이나 매력으로 읽는 전환이면 관심을 전부 부정하지 않는다" in (
        current_turn_instruction
    )
    assert "질문·대화 지속·시간·자리" in current_turn_instruction
    assert "2. DEFECT_EXECUTION" in current_turn_instruction
    assert "3. BASELINE" in current_turn_instruction
    assert "외부 제약·제삼자 규칙·중립 조언" in current_turn_instruction
    assert "CASUAL_KOREAN이면 사용자의 존댓말을 따라하지 않는다" in (
        current_turn_instruction
    )
    assert "씨·님 같은 존칭 접미사를 붙이지 않는다" in (
        current_turn_instruction
    )
    assert "객실 방역" not in prompt_text
    assert "충주 연수동" not in prompt_text

    generic_frame_text = json.dumps(frame_payload, ensure_ascii=False)
    assert "왕다경" not in generic_frame_text
    assert "클럽" not in generic_frame_text
    assert "후드" not in generic_frame_text
