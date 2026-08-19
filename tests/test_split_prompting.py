from __future__ import annotations

import inspect
import json
from dataclasses import replace
from pathlib import Path

import pytest

from relationship_quest_chat.adapters.content.chapter_files import load_chapter_assets
from relationship_quest_chat.adapters.content.local_registries import (
    LocalModelConfigRegistry,
    LocalPersonaRegistry,
)
from relationship_quest_chat.domain.chapter.contract import (
    first_date_contract,
    first_meeting_contract,
    some_date_contract,
)
from relationship_quest_chat.domain.chapter.models import (
    ChapterOutcome,
    MeetingContext,
)
from relationship_quest_chat.domain.chapter.template_assets import ChapterPromptAssets
from relationship_quest_chat.domain.chapter.transcript import NO_CARRYOVER_EVALUATION_POLICY
from relationship_quest_chat.domain.objective.models import ObjectiveAct
from relationship_quest_chat.domain.prompting import split as split_module
from relationship_quest_chat.domain.prompting.models import ChatMessage, ChatRole
from relationship_quest_chat.domain.prompting.split import (
    ASSESSOR_MODEL_CONFIG_VERSION,
    ASSESSOR_PROMPT_VERSION,
    ASSESSOR_PROMPT_VERSION_V2,
    DEFAULT_ASSESSOR_PROMPT_VERSION,
    DEFAULT_FIRST_DATE_ASSESSOR_PROMPT_VERSION,
    DIALOGUE_PROMPT_VERSION,
    FINAL_DIALOGUE_PROMPT_VERSION,
    FIRST_DATE_ASSESSOR_PROMPT_VERSION,
    FIRST_DATE_ASSESSOR_PROMPT_VERSION_V2,
    FIRST_DATE_DIALOGUE_PROMPT_VERSION,
    FIRST_DATE_FINAL_DIALOGUE_PROMPT_VERSION,
    SOME_DATE_ASSESSOR_PROMPT_VERSION,
    SOME_DATE_DIALOGUE_PROMPT_VERSION,
    SOME_DATE_FINAL_DIALOGUE_PROMPT_VERSION,
    AssessmentPromptInput,
    DialoguePromptInput,
    FinalDialoguePromptInput,
    SplitPromptCompiler,
)
from relationship_quest_chat.domain.relationship.models import Stage
from tests.content_contracts import (
    chapter_assets,
    chapter_content,
    chapter_contract,
    split_compiler,
)


def _ch1():
    return chapter_contract("han-seoyun", "FIRST_MEETING_CAFE")


def _ch1_assets():
    return chapter_assets("han-seoyun", "FIRST_MEETING_CAFE")

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def _persona():
    return LocalPersonaRegistry(PROJECT_ROOT / "data" / "personas").resolve(
        "han-seoyun-musical-r4"
    )


def _history() -> tuple[ChatMessage, ...]:
    return (
        ChatMessage(ChatRole.USER, "표지 디자인은 어떤 식으로 시작하세요?"),
        ChatMessage(ChatRole.ASSISTANT, "먼저 책에서 오래 남는 문장을 찾아봐요."),
    )


def _first_date_assets() -> ChapterPromptAssets:
    return load_chapter_assets("FIRST_DATE_MUSICAL")


def _legacy_r4_prompt_hash_fixture() -> dict[str, object]:
    path = PROJECT_ROOT / "tests" / "fixtures" / "prompt_hashes" / "legacy-r4.json"
    return json.loads(path.read_text())


def test_split_prompt_compiler_satisfies_the_prompt_compiler_port() -> None:
    """spec §2 결정 4·5, §5: `SplitPromptCompilerPort`는 `ChapterModelPipeline`이 요구하는
    전부다 — 구체 `SplitPromptCompiler`가 그 shape을 실제로 채우는지(속성은 값을 갖고,
    메서드는 호출 가능한지) 여기서 고정한다. eval의 `LegacySplitPromptCompiler`(Task 6)도
    같은 포트를 구조적으로 만족해야 파이프라인에 갈아끼울 수 있다."""

    compiler = split_compiler()

    assert compiler.frame is not None
    assert isinstance(compiler.dialogue_model_config_version, str)
    assert isinstance(compiler.assessor_vocabulary, str)

    for method_name in (
        "compile_dialogue",
        "compile_assessment",
        "compile_final_dialogue",
        "repair_messages",
        "compile_user_final_message",
    ):
        assert callable(getattr(compiler, method_name))


def test_legacy_r4_empty_history_split_prompt_hashes_are_frozen() -> None:
    fixture = _legacy_r4_prompt_hash_fixture()
    chapters = (
        (
            first_meeting_contract(),
            MeetingContext.ARRANGED_INTRODUCTION,
            "다음에 같이 뮤지컬 보러 가실래요?",
            ObjectiveAct.ACCEPT_WITH_CONDITION,
        ),
        (
            first_date_contract(assets=load_chapter_assets("FIRST_DATE_MUSICAL")),
            None,
            "저도 서윤 씨가 좋아졌어요. 앞으로도 계속 만나고 싶어요.",
            ObjectiveAct.ACCEPT,
        ),
        (
            some_date_contract(assets=load_chapter_assets("SOME_DATE_YAJANG")),
            None,
            "저는 서윤 씨를 좋아해요. 우리 사귈래요?",
            ObjectiveAct.ACCEPT,
        ),
    )

    for contract, meeting_context, proposal, required_act in chapters:
        assets = load_chapter_assets(contract.chapter_id)
        compiler = split_compiler("han-seoyun", contract.chapter_id)
        prompts = {
            "dialogue": compiler.compile_dialogue(
                persona=_persona(),
                prompt_input=DialoguePromptInput(
                    chapter_id=contract.chapter_id,
                    scene_key=contract.scene_key,
                    meeting_context=meeting_context,
                    history=(),
                    current_user_message="오늘 만나서 반가워요.",
                ),
                contract=contract,
                assets=assets,
            ),
            "assessment": compiler.compile_assessment(
                persona=_persona(),
                prompt_input=AssessmentPromptInput(
                    chapter_id=contract.chapter_id,
                    scene_key=contract.scene_key,
                    meeting_context=meeting_context,
                    history=(),
                    current_user_message="오늘 만나서 반가워요.",
                    character_dialogue="저도 반가워요.",
                ),
                contract=contract,
                assets=assets,
            ),
            "final": compiler.compile_final_dialogue(
                persona=_persona(),
                prompt_input=FinalDialoguePromptInput(
                    chapter_id=contract.chapter_id,
                    scene_key=contract.scene_key,
                    meeting_context=meeting_context,
                    history=(),
                    user_proposal=proposal,
                    outcome=ChapterOutcome.PASS,
                    required_character_act=required_act,
                    response_context="엔진이 확정한 수락 행동을 자연스럽게 표현한다.",
                ),
                contract=contract,
                assets=assets,
            ),
        }
        expected = fixture["promptHashes"][contract.chapter_id]
        assert {name: prompt.prompt_hash for name, prompt in prompts.items()} == expected


def test_dialogue_prompt_keeps_writer_role_but_excludes_game_state() -> None:
    compiled = split_compiler().compile_dialogue(
        persona=_persona(),
        prompt_input=DialoguePromptInput(
            chapter_id="FIRST_MEETING_CAFE",
            scene_key="CAFE_FIRST_MEETING",
            meeting_context=MeetingContext.ARRANGED_INTRODUCTION,
            history=_history(),
            current_user_message="공연도 자주 보세요?",
        ),
        contract=_ch1(), assets=_ch1_assets(),
    )
    wire = "\n".join(message.content for message in compiled.messages)

    assert compiled.prompt_version == DIALOGUE_PROMPT_VERSION
    assert "played by you" in wire
    assert "CHARACTER_CANON" in wire
    assert "캐릭터가 먼저 다음 만남" in wire
    assert "character-dialogue-v1" in wire
    assert "relationship_stage=STRANGER" in wire
    assert "FAMILIARITY" not in wire
    assert "OFFER_ALLOWED" not in wire
    assert "meaningful" not in wire
    assert "objectiveEventCandidates" not in wire
    assert compiled.messages[-1] == ChatMessage(ChatRole.USER, "공연도 자주 보세요?")


def test_assessor_prompt_has_history_and_current_pair_but_no_outcome_authority() -> None:
    compiled = split_compiler().compile_assessment(
        persona=_persona(),
        prompt_input=AssessmentPromptInput(
            chapter_id="FIRST_MEETING_CAFE",
            scene_key="CAFE_FIRST_MEETING",
            meeting_context=MeetingContext.CHANCE_ENCOUNTER,
            history=_history(),
            current_user_message="왜 좋아하는지 궁금해요.",
            character_dialogue="배우마다 같은 장면을 다르게 해석하는 게 좋아요.",
        ),
        contract=_ch1(), assets=_ch1_assets(),
    )
    wire = "\n".join(message.content for message in compiled.messages)

    assert compiled.prompt_version == DEFAULT_ASSESSOR_PROMPT_VERSION
    assert "turn-assessment-v1" in wire
    assert "왜 좋아하는지 궁금해요." in wire
    assert "배우마다 같은 장면" in wire
    assert "positiveMeaningfulTurns" not in wire
    assert "chapterOutcome" not in wire
    assert "objectiveEventCandidates" not in wire


def test_final_prompt_receives_fixed_act_without_relationship_scores() -> None:
    compiled = split_compiler().compile_final_dialogue(
        persona=_persona(),
        prompt_input=FinalDialoguePromptInput(
            chapter_id="FIRST_MEETING_CAFE",
            scene_key="CAFE_FIRST_MEETING",
            meeting_context=MeetingContext.ARRANGED_INTRODUCTION,
            history=_history(),
            user_proposal="다음에 같이 뮤지컬 보러 가실래요?",
            outcome=ChapterOutcome.PASS,
            required_character_act=ObjectiveAct.ACCEPT_WITH_CONDITION,
            response_context="관람 의사는 받아들이고 작품과 일정 선택은 열어 둔다.",
        ),
        contract=_ch1(), assets=_ch1_assets(),
    )
    wire = "\n".join(message.content for message in compiled.messages)

    assert compiled.prompt_version == FINAL_DIALOGUE_PROMPT_VERSION
    assert "ACCEPT_WITH_CONDITION" in wire
    assert "final-chapter-dialogue-v1" in wire
    assert "관람 의사는 받아들이고" in wire
    assert "FAMILIARITY" not in wire
    assert "positiveMeaningfulTurns" not in wire


@pytest.mark.parametrize(
    ("version", "effort", "max_output_tokens"),
    [
        ("dialogue-gemini-3-6-flash-minimal-v1", "minimal", 600),
        ("assessor-gemini-3-6-flash-low-v1", "low", 1200),
        ("final-dialogue-gemini-3-6-flash-minimal-v1", "minimal", 600),
    ],
)
def test_split_model_configs_are_independently_pinned(
    version: str, effort: str, max_output_tokens: int
) -> None:
    config = LocalModelConfigRegistry(PROJECT_ROOT / "data" / "models").resolve(version)

    assert config.model == "gemini-3.6-flash"
    assert config.reasoning_effort == effort
    assert config.max_output_tokens == max_output_tokens


def test_promoted_default_assessor_is_v2_for_both_chapters() -> None:
    """2026-08-06 승격: 컴파일러 기본값이 양 챕터 모두 assessor v2를 가리킨다."""
    assert DEFAULT_ASSESSOR_PROMPT_VERSION == ASSESSOR_PROMPT_VERSION_V2
    assert (
        DEFAULT_FIRST_DATE_ASSESSOR_PROMPT_VERSION
        == FIRST_DATE_ASSESSOR_PROMPT_VERSION_V2
    )

    ch1_compiled = split_compiler().compile_assessment(
        persona=_persona(),
        prompt_input=AssessmentPromptInput(
            chapter_id="FIRST_MEETING_CAFE",
            scene_key="CAFE_FIRST_MEETING",
            meeting_context=MeetingContext.ARRANGED_INTRODUCTION,
            history=_history(),
            current_user_message="쉬는 날엔 주로 뭐 하세요?",
            character_dialogue="쉬는 날엔 공연을 보러 가요.",
        ),
        contract=_ch1(), assets=_ch1_assets(),
    )
    assert ch1_compiled.prompt_version == ASSESSOR_PROMPT_VERSION_V2
    assert "[REASON_AXIS_MATRIX]" in ch1_compiled.messages[-1].content

    ch2_compiled = split_compiler("han-seoyun", "FIRST_DATE_MUSICAL").compile_assessment(
        persona=_persona(),
        prompt_input=_ch2_assessment_input(),
        contract=first_date_contract(assets=load_chapter_assets("FIRST_DATE_MUSICAL")),
        assets=_first_date_assets(),
    )
    assert ch2_compiled.prompt_version == FIRST_DATE_ASSESSOR_PROMPT_VERSION_V2
    assert "장면 운영 질문" in "\n".join(m.content for m in ch2_compiled.messages)


def test_compiler_assessor_model_config_override_stamps_compiled_prompt() -> None:
    """Task 3 (assessor model override seam): the ctor knob, not the per-call kwarg,
    is what `assess_turn` relies on (it calls `compile_assessment` without a
    `model_config_version` argument), so the override must flow through the instance
    default."""
    compiler = split_compiler(assessor_model_config_version="assessor-xai-grok-4-5-v1")

    compiled = compiler.compile_assessment(
        persona=_persona(),
        prompt_input=AssessmentPromptInput(
            chapter_id="FIRST_MEETING_CAFE",
            scene_key="CAFE_FIRST_MEETING",
            meeting_context=MeetingContext.ARRANGED_INTRODUCTION,
            history=_history(),
            current_user_message="쉬는 날엔 주로 뭐 하세요?",
            character_dialogue="쉬는 날엔 공연을 보러 가요.",
        ),
        contract=_ch1(), assets=_ch1_assets(),
    )

    assert compiled.model_config_version == "assessor-xai-grok-4-5-v1"


def test_compiler_default_assessor_model_config_unchanged() -> None:
    compiled = split_compiler().compile_assessment(
        persona=_persona(),
        prompt_input=AssessmentPromptInput(
            chapter_id="FIRST_MEETING_CAFE",
            scene_key="CAFE_FIRST_MEETING",
            meeting_context=MeetingContext.ARRANGED_INTRODUCTION,
            history=_history(),
            current_user_message="쉬는 날엔 주로 뭐 하세요?",
            character_dialogue="쉬는 날엔 공연을 보러 가요.",
        ),
        contract=_ch1(), assets=_ch1_assets(),
    )

    assert compiled.model_config_version == ASSESSOR_MODEL_CONFIG_VERSION
    assert compiled.model_config_version == "assessor-gemini-3-6-flash-low-v1"


def test_assessor_v2_places_reason_axis_matrix_next_to_current_turn() -> None:
    prompt_input = AssessmentPromptInput(
        chapter_id="FIRST_MEETING_CAFE",
        scene_key="CAFE_FIRST_MEETING",
        meeting_context=MeetingContext.ARRANGED_INTRODUCTION,
        history=_history(),
        current_user_message="쉬는 날엔 주로 뭐 하세요?",
        character_dialogue="쉬는 날엔 공연을 보러 가요.",
    )
    baseline = split_compiler(
        assessor_prompt_version=ASSESSOR_PROMPT_VERSION
    ).compile_assessment(
        persona=_persona(), prompt_input=prompt_input, contract=_ch1(), assets=_ch1_assets()
    )
    candidate = split_compiler(
        assessor_prompt_version=ASSESSOR_PROMPT_VERSION_V2
    ).compile_assessment(
        persona=_persona(), prompt_input=prompt_input, contract=_ch1(), assets=_ch1_assets()
    )

    assert baseline.prompt_version == ASSESSOR_PROMPT_VERSION
    assert "[REASON_AXIS_MATRIX]" not in baseline.messages[-1].content
    assert candidate.prompt_version == ASSESSOR_PROMPT_VERSION_V2
    final_message = candidate.messages[-1].content
    assert "[REASON_AXIS_MATRIX]" in final_message
    for code in (
        "SHARED_INTEREST",
        "RESPECTFUL_CURIOSITY",
        "EMPATHETIC_RESPONSE",
        "THOUGHTFUL_SELF_DISCLOSURE",
        "THOUGHTFUL_PROPOSAL",
        "PLAYFUL_BANTER",
        "GENERIC_COMPLIMENT",
        "PRESSURE_OR_HOSTILITY",
    ):
        assert code in final_message
    disclosure_line = next(
        line
        for line in final_message.splitlines()
        if "THOUGHTFUL_SELF_DISCLOSURE" in line
    )
    assert "금지" in disclosure_line
    assert "COMFORT" in disclosure_line


def test_compile_dialogue_reads_stage_and_scene_from_contract_and_assets_input() -> None:
    """The compiler takes chapter/stage/scene as input instead of hardcoding ch1."""

    custom_contract = replace(first_meeting_contract(), entry_stage=Stage.ACQUAINTANCE)
    custom_assets = ChapterPromptAssets(
        chapter_asset_id="test-chapter-assets-v1",
        chapter_id="FIRST_MEETING_CAFE",
        scene_facts=("테스트 전용 장면 제약 문장이다.",),
        relationship_canon=("지금은 이미 두 번째 만남이라는 사실이다.",),
        activity_candidates=(),
    )

    compiled = split_compiler().compile_dialogue(
        persona=_persona(),
        prompt_input=DialoguePromptInput(
            chapter_id="FIRST_MEETING_CAFE",
            scene_key="CAFE_FIRST_MEETING",
            meeting_context=None,
            history=_history(),
            current_user_message="공연도 자주 보세요?",
        ),
        contract=custom_contract,
        assets=custom_assets,
    )
    wire = "\n".join(message.content for message in compiled.messages)

    assert "relationship_stage=ACQUAINTANCE" in wire
    assert "테스트 전용 장면 제약 문장이다." in wire
    assert "[CURRENT_RELATIONSHIP_FACTS]" in wire
    assert "지금은 이미 두 번째 만남이라는 사실이다." in wire
    assert "고정된 카페를 벗어나는" not in wire


def test_scene_contract_rejects_meeting_context_when_relationship_canon_is_authored() -> None:
    """(Fix 1 guard) A chapter with authored relationship_canon must not also render the
    first-meeting meeting_context fact — that would double-author the "how we first met"
    canon (e.g. ch2's "we already met at a cafe" vs. meeting_context's "we just met")."""
    custom_assets = ChapterPromptAssets(
        chapter_asset_id="test-chapter-assets-v1",
        chapter_id="FIRST_MEETING_CAFE",
        scene_facts=("테스트 전용 장면 제약 문장이다.",),
        relationship_canon=("지금은 이미 두 번째 만남이라는 사실이다.",),
        activity_candidates=(),
    )

    with pytest.raises(ValueError, match="meeting_context"):
        split_compiler().compile_dialogue(
            persona=_persona(),
            prompt_input=DialoguePromptInput(
                chapter_id="FIRST_MEETING_CAFE",
                scene_key="CAFE_FIRST_MEETING",
                meeting_context=MeetingContext.ARRANGED_INTRODUCTION,
                history=_history(),
                current_user_message="공연도 자주 보세요?",
            ),
            contract=_ch1(),
            assets=custom_assets,
        )


def test_split_module_source_does_not_hardcode_the_character_name() -> None:
    """Regression: the compiler must read the display name from PersonaSpec, not literals."""

    source = Path(inspect.getfile(split_module)).read_text(encoding="utf-8")
    assert "한서윤" not in source


def test_first_date_normal_turn_uses_ch2_service_contract_and_stage() -> None:
    contract = first_date_contract(assets=load_chapter_assets("FIRST_DATE_MUSICAL"))
    assets = _first_date_assets()

    compiled = split_compiler("han-seoyun", "FIRST_DATE_MUSICAL").compile_dialogue(
        persona=_persona(),
        prompt_input=DialoguePromptInput(
            chapter_id=contract.chapter_id,
            scene_key=contract.scene_key,
            meeting_context=None,
            history=_history(),
            current_user_message="오늘 공연 진짜 기대돼요.",
        ),
        contract=contract,
        assets=assets,
    )
    wire = "\n".join(message.content for message in compiled.messages)

    assert compiled.prompt_version == FIRST_DATE_DIALOGUE_PROMPT_VERSION
    assert "relationship_stage=ACQUAINTANCE" in wire
    assert "[NORMAL_DIALOGUE_TURN]" in wire
    assert "[SHOW_BEGINS_TURN" not in wire
    assert "오늘 볼 작품은 저작된 후보 안에서만 말한다" in wire
    assert "연인 관계 선언, 고백" in wire
    assert "meeting_context=" not in wire
    assert "소개를 통해" not in wire
    assert "우연히" not in wire
    assert compiled.messages[-1] == ChatMessage(ChatRole.USER, "오늘 공연 진짜 기대돼요.")


def test_first_date_beat_with_selection_renders_selected_candidate_block() -> None:
    contract = first_date_contract(assets=load_chapter_assets("FIRST_DATE_MUSICAL"))
    assets = _first_date_assets()
    selected = next(
        candidate for candidate in assets.activity_candidates if not candidate.is_default
    )

    compiled = split_compiler("han-seoyun", "FIRST_DATE_MUSICAL").compile_dialogue(
        persona=_persona(),
        prompt_input=DialoguePromptInput(
            chapter_id=contract.chapter_id,
            scene_key=contract.scene_key,
            meeting_context=None,
            history=_history(),
            current_user_message="드디어 시작하나 봐요!",
        ),
        contract=contract,
        assets=assets,
        beat_variant="WITH_SELECTION",
        todays_activity=selected,
    )
    wire = "\n".join(message.content for message in compiled.messages)

    assert "[SHOW_BEGINS_TURN: WITH_SELECTION]" in wire
    assert "[NORMAL_DIALOGUE_TURN]" not in wire
    assert selected.title in wire
    assert selected.canon in wire
    assert "사용자와 함께 고른" in wire
    assert "meeting_context=" not in wire
    assert "소개를 통해" not in wire


def test_first_date_beat_default_pick_renders_default_candidate_without_reasking() -> None:
    contract = first_date_contract(assets=load_chapter_assets("FIRST_DATE_MUSICAL"))
    assets = _first_date_assets()
    default_candidate = next(
        candidate for candidate in assets.activity_candidates if candidate.is_default
    )

    compiled = split_compiler("han-seoyun", "FIRST_DATE_MUSICAL").compile_dialogue(
        persona=_persona(),
        prompt_input=DialoguePromptInput(
            chapter_id=contract.chapter_id,
            scene_key=contract.scene_key,
            meeting_context=None,
            history=_history(),
            current_user_message="아직 뭘 볼지 못 정했어요.",
        ),
        contract=contract,
        assets=assets,
        beat_variant="DEFAULT_PICK",
        todays_activity=default_candidate,
    )
    wire = "\n".join(message.content for message in compiled.messages)

    assert "[SHOW_BEGINS_TURN: DEFAULT_PICK]" in wire
    assert "[NORMAL_DIALOGUE_TURN]" not in wire
    assert default_candidate.title in wire
    assert default_candidate.canon in wire
    assert "사용자에게 선택을 되묻지" in wire
    assert "meeting_context=" not in wire
    assert "소개를 통해" not in wire


def test_first_date_final_prompt_uses_ch2_version_and_response_focus() -> None:
    contract = first_date_contract(assets=load_chapter_assets("FIRST_DATE_MUSICAL"))
    assets = _first_date_assets()

    compiled = split_compiler("han-seoyun", "FIRST_DATE_MUSICAL").compile_final_dialogue(
        persona=_persona(),
        prompt_input=FinalDialoguePromptInput(
            chapter_id=contract.chapter_id,
            scene_key=contract.scene_key,
            meeting_context=None,
            history=_history(),
            user_proposal="저도 서윤씨한테 마음이 커요. 우리 앞으로 더 자주 볼래요?",
            outcome=ChapterOutcome.PASS,
            required_character_act=ObjectiveAct.ACCEPT,
            response_context="상호 호감을 확인했으니 받아들인다.",
        ),
        contract=contract,
        assets=assets,
    )
    wire = "\n".join(message.content for message in compiled.messages)

    assert compiled.prompt_version == FIRST_DATE_FINAL_DIALOGUE_PROMPT_VERSION
    assert "ACCEPT" in wire
    assert "이 대사는 첫 데이트의 관계 확인에 대한 응답이다." in wire
    assert "상호 호감을 확인했으니 받아들인다." in wire
    assert "meeting_context=" not in wire
    assert "소개를 통해" not in wire


def test_scene_contract_renders_activity_candidates_for_ch2_but_not_ch1() -> None:
    """B2 → C2 carry-forward: the shared writer/assessor scene contract must render the
    ch2 activity candidate list (title + canon) so the service contract's "후보 안에서만"
    rule is actually grounded. ch1's asset file has no candidates, so its scene contract
    (and therefore every existing ch1 wire test's exact-content assertions) is unaffected."""
    contract = first_date_contract(assets=load_chapter_assets("FIRST_DATE_MUSICAL"))
    assets = _first_date_assets()

    compiled = split_compiler("han-seoyun", "FIRST_DATE_MUSICAL").compile_dialogue(
        persona=_persona(),
        prompt_input=DialoguePromptInput(
            chapter_id=contract.chapter_id,
            scene_key=contract.scene_key,
            meeting_context=None,
            history=_history(),
            current_user_message="오늘 뭐 볼지 궁금해요.",
        ),
        contract=contract,
        assets=assets,
    )
    wire = "\n".join(message.content for message in compiled.messages)

    assert "[ACTIVITY_CANDIDATES]" in wire
    for candidate in assets.activity_candidates:
        assert candidate.title in wire
        assert candidate.canon in wire
    assert "meeting_context=" not in wire
    assert "소개를 통해" not in wire

    ch1_compiled = split_compiler().compile_dialogue(
        persona=_persona(),
        prompt_input=DialoguePromptInput(
            chapter_id="FIRST_MEETING_CAFE",
            scene_key="CAFE_FIRST_MEETING",
            meeting_context=MeetingContext.ARRANGED_INTRODUCTION,
            history=_history(),
            current_user_message="공연도 자주 보세요?",
        ),
        contract=_ch1(), assets=_ch1_assets(),
    )
    ch1_wire = "\n".join(message.content for message in ch1_compiled.messages)
    assert "[ACTIVITY_CANDIDATES]" not in ch1_wire
    assert "meeting_context=ARRANGED_INTRODUCTION" in ch1_wire
    assert "소개를 통해" in ch1_wire


def test_first_date_assessment_prompt_uses_ch2_topic_evidence_and_candidates() -> None:
    """Not one of the brief's four required wire snapshots, but proves `compile_assessment`
    actually dispatches to `_first_date_assessor_contract()` for ch2 instead of silently
    reusing ch1's musical-preference TOPIC_EVIDENCE section."""
    contract = first_date_contract(assets=load_chapter_assets("FIRST_DATE_MUSICAL"))
    assets = _first_date_assets()

    compiled = split_compiler("han-seoyun", "FIRST_DATE_MUSICAL").compile_assessment(
        persona=_persona(),
        prompt_input=AssessmentPromptInput(
            chapter_id=contract.chapter_id,
            scene_key=contract.scene_key,
            meeting_context=None,
            history=_history(),
            current_user_message="저는 달빛 도서관이 더 끌려요.",
            character_dialogue="그럼 그걸로 볼까요? 저도 그 작품 좋아해요.",
        ),
        contract=contract,
        assets=assets,
    )
    wire = "\n".join(message.content for message in compiled.messages)

    assert compiled.prompt_version == DEFAULT_FIRST_DATE_ASSESSOR_PROMPT_VERSION
    assert "AFFECTION_DISCLOSED" in wire
    assert "OPTION_SELECTED" in wire
    assert "달빛 도서관(moonlight-library)" in wire
    assert "유리 도시(glass-city)" in wire
    assert "CHARACTER_PREFERENCE_DISCLOSED/MUSICAL" not in wire
    assert "meeting_context=" not in wire
    assert "소개를 통해" not in wire


def _ch2_assessment_input() -> AssessmentPromptInput:
    contract = first_date_contract(assets=load_chapter_assets("FIRST_DATE_MUSICAL"))
    return AssessmentPromptInput(
        chapter_id=contract.chapter_id,
        scene_key=contract.scene_key,
        meeting_context=None,
        history=_history(),
        current_user_message="저는 달빛 도서관이 더 끌려요.",
        character_dialogue="그럼 그걸로 볼까요? 저도 그 작품 좋아해요.",
    )


def test_first_date_assessment_wire_does_not_depend_on_ch1_assessor_ab_version() -> None:
    """`first-date-turn-assessor-v1` must map to exactly one wire: the ch1 v1/v2 A/B
    constructor knob cannot leak into the ch2 compile, or one version string would
    name two different prompts."""
    contract = first_date_contract(assets=load_chapter_assets("FIRST_DATE_MUSICAL"))
    assets = _first_date_assets()

    baseline = split_compiler("han-seoyun", "FIRST_DATE_MUSICAL").compile_assessment(
        persona=_persona(),
        prompt_input=_ch2_assessment_input(),
        contract=contract,
        assets=assets,
    )
    with_ch1_v2 = split_compiler(
        "han-seoyun",
        "FIRST_DATE_MUSICAL",
        assessor_prompt_version=ASSESSOR_PROMPT_VERSION_V2,
    ).compile_assessment(
        persona=_persona(),
        prompt_input=_ch2_assessment_input(),
        contract=contract,
        assets=assets,
    )

    assert baseline.prompt_version == DEFAULT_FIRST_DATE_ASSESSOR_PROMPT_VERSION
    assert with_ch1_v2.prompt_version == DEFAULT_FIRST_DATE_ASSESSOR_PROMPT_VERSION
    assert baseline.prompt_hash == with_ch1_v2.prompt_hash


def test_first_date_assessment_pins_reason_axis_matrix_near_output() -> None:
    compiled = split_compiler("han-seoyun", "FIRST_DATE_MUSICAL").compile_assessment(
        persona=_persona(),
        prompt_input=_ch2_assessment_input(),
        contract=first_date_contract(assets=load_chapter_assets("FIRST_DATE_MUSICAL")),
        assets=_first_date_assets(),
    )

    assert "[REASON_AXIS_MATRIX]" in compiled.messages[-1].content


def test_first_date_assessor_v2_candidate_tightens_meaningfulness_rules() -> None:
    """`first-date-turn-assessor-v2` candidate: identical wire except the two
    over-credit classes live fail runs exposed (2026-08-06) — scene-logistics
    questions and repeated one-tone exclamations — are pinned to 무변화."""
    contract = first_date_contract(assets=load_chapter_assets("FIRST_DATE_MUSICAL"))
    assets = _first_date_assets()

    baseline = split_compiler(
        "han-seoyun",
        "FIRST_DATE_MUSICAL",
        first_date_assessor_prompt_version=FIRST_DATE_ASSESSOR_PROMPT_VERSION,
    ).compile_assessment(
        persona=_persona(),
        prompt_input=_ch2_assessment_input(),
        contract=contract,
        assets=assets,
    )
    candidate = split_compiler(
        "han-seoyun",
        "FIRST_DATE_MUSICAL",
        first_date_assessor_prompt_version=FIRST_DATE_ASSESSOR_PROMPT_VERSION_V2,
    ).compile_assessment(
        persona=_persona(),
        prompt_input=_ch2_assessment_input(),
        contract=contract,
        assets=assets,
    )
    baseline_wire = "\n".join(message.content for message in baseline.messages)
    candidate_wire = "\n".join(message.content for message in candidate.messages)

    assert baseline.prompt_version == FIRST_DATE_ASSESSOR_PROMPT_VERSION
    assert "장면 운영 질문" not in baseline_wire
    assert candidate.prompt_version == FIRST_DATE_ASSESSOR_PROMPT_VERSION_V2
    assert "first-date-turn-assessor-v2" in candidate_wire
    assert "장면 운영 질문" in candidate_wire
    assert "첫 한 건만 impact" in candidate_wire
    assert "[REASON_AXIS_MATRIX]" in candidate.messages[-1].content
    assert candidate.prompt_hash != baseline.prompt_hash


def test_first_date_assessor_v2_knob_does_not_change_ch1_wire() -> None:
    prompt_input = AssessmentPromptInput(
        chapter_id="FIRST_MEETING_CAFE",
        scene_key="CAFE_FIRST_MEETING",
        meeting_context=MeetingContext.CHANCE_ENCOUNTER,
        history=_history(),
        current_user_message="왜 좋아하는지 궁금해요.",
        character_dialogue="배우마다 같은 장면을 다르게 해석하는 게 좋아요.",
    )
    baseline = split_compiler().compile_assessment(
        persona=_persona(), prompt_input=prompt_input, contract=_ch1(), assets=_ch1_assets()
    )
    with_ch2_v2 = split_compiler(
        first_date_assessor_prompt_version=FIRST_DATE_ASSESSOR_PROMPT_VERSION_V2
    ).compile_assessment(
        persona=_persona(), prompt_input=prompt_input, contract=_ch1(), assets=_ch1_assets()
    )

    assert with_ch2_v2.prompt_version == DEFAULT_ASSESSOR_PROMPT_VERSION
    assert with_ch2_v2.prompt_hash == baseline.prompt_hash


def test_first_date_assessment_schema_and_prompt_carry_candidate_id() -> None:
    compiled = split_compiler("han-seoyun", "FIRST_DATE_MUSICAL").compile_assessment(
        persona=_persona(),
        prompt_input=_ch2_assessment_input(),
        contract=first_date_contract(assets=load_chapter_assets("FIRST_DATE_MUSICAL")),
        assets=_first_date_assets(),
    )
    wire = "\n".join(message.content for message in compiled.messages)

    item = compiled.response_schema["properties"]["topicEventCandidates"]["items"]
    assert "candidateId" in item["properties"]
    assert "candidateId" in item["required"]
    assert "candidateId를 null" in wire

    ch1_compiled = split_compiler().compile_assessment(
        persona=_persona(),
        prompt_input=AssessmentPromptInput(
            chapter_id="FIRST_MEETING_CAFE",
            scene_key="CAFE_FIRST_MEETING",
            meeting_context=MeetingContext.CHANCE_ENCOUNTER,
            history=_history(),
            current_user_message="왜 좋아하는지 궁금해요.",
            character_dialogue="배우마다 같은 장면을 다르게 해석하는 게 좋아요.",
        ),
        contract=_ch1(), assets=_ch1_assets(),
    )
    ch1_item = ch1_compiled.response_schema["properties"]["topicEventCandidates"][
        "items"
    ]
    assert "candidateId" not in ch1_item["properties"]


# ---------------------------------------------------------------------------
# Ch3 (`SOME_DATE_YAJANG`, dialogue policy `some-date-v1`)
# ---------------------------------------------------------------------------


def _some_date_assets() -> ChapterPromptAssets:
    return load_chapter_assets("SOME_DATE_YAJANG")


def _some_date_assessment_input() -> AssessmentPromptInput:
    contract = some_date_contract(assets=load_chapter_assets("SOME_DATE_YAJANG"))
    return AssessmentPromptInput(
        chapter_id=contract.chapter_id,
        scene_key=contract.scene_key,
        meeting_context=None,
        history=_history(),
        current_user_message="저도 사실 강한 척이 버릇이에요.",
        character_dialogue="저도 무너지는 날이 있어요. 이런 얘기 잘 안 하는데요.",
    )


def test_some_date_normal_turn_uses_ch3_service_contract_and_stage() -> None:
    contract = some_date_contract(assets=load_chapter_assets("SOME_DATE_YAJANG"))

    compiled = split_compiler("han-seoyun", "SOME_DATE_YAJANG").compile_dialogue(
        persona=_persona(),
        prompt_input=DialoguePromptInput(
            chapter_id=contract.chapter_id,
            scene_key=contract.scene_key,
            meeting_context=None,
            history=_history(),
            current_user_message="오늘은 좀 어땠어요?",
        ),
        contract=contract,
        assets=_some_date_assets(),
    )
    wire = "\n".join(message.content for message in compiled.messages)

    assert compiled.prompt_version == SOME_DATE_DIALOGUE_PROMPT_VERSION
    assert "relationship_stage=FLIRTING" in wire
    assert "[NORMAL_DIALOGUE_TURN]" in wire
    assert "[SHOW_BEGINS_TURN" not in wire
    # Ch3 authors no activity candidates, so the shared scene contract must not render
    # the ch2 candidate block at all.
    assert "[ACTIVITY_CANDIDATES]" not in wire
    # Ch1's meeting-context canon must not leak into a chapter with its own canon.
    assert "meeting_context=" not in wire
    assert "소개를 통해" not in wire
    # The two ch3-specific policy rules: no character-initiated confession, and a
    # disciplined depiction of drinking.
    assert "캐릭터가 먼저 고백하거나 연인 관계를 선언하지 않는다" in wire
    assert "취한 척" in wire
    assert "술을 권하거나 강권하지 않는다" in wire
    assert compiled.messages[-1] == ChatMessage(ChatRole.USER, "오늘은 좀 어땠어요?")


def test_some_date_assessment_prompt_uses_vulnerability_topic_evidence() -> None:
    compiled = split_compiler("han-seoyun", "SOME_DATE_YAJANG").compile_assessment(
        persona=_persona(),
        prompt_input=_some_date_assessment_input(),
        contract=some_date_contract(assets=load_chapter_assets("SOME_DATE_YAJANG")),
        assets=_some_date_assets(),
    )
    wire = "\n".join(message.content for message in compiled.messages)

    assert compiled.prompt_version == SOME_DATE_ASSESSOR_PROMPT_VERSION
    assert "VULNERABILITY_DISCLOSED" in wire
    # Neither other chapter's prerequisite vocabulary may leak in.
    assert "CHARACTER_PREFERENCE_DISCLOSED/MUSICAL" not in wire
    assert "AFFECTION_DISCLOSED" not in wire
    assert "OPTION_SELECTED" not in wire
    # Ch2's live-sweep over-credit discipline is present from birth, not bolted on in a
    # later v2 (2026-08-06 sweep: scene-logistics questions, repeated one-tone awe).
    assert "장면 운영 질문" in wire
    assert "무변화" in wire
    # Ch3 has no OPTION_SELECTED, so it uses the base schema without `candidateId`.
    item = compiled.response_schema["properties"]["topicEventCandidates"]["items"]
    assert "candidateId" not in item["properties"]


def test_some_date_assessment_pins_reason_axis_matrix_near_output() -> None:
    """Ch3's assessor is v1, but only ch1's *v1* predates the near-output matrix — every
    later chapter pins it from birth."""
    compiled = split_compiler("han-seoyun", "SOME_DATE_YAJANG").compile_assessment(
        persona=_persona(),
        prompt_input=_some_date_assessment_input(),
        contract=some_date_contract(assets=load_chapter_assets("SOME_DATE_YAJANG")),
        assets=_some_date_assets(),
    )

    assert "[REASON_AXIS_MATRIX]" in compiled.messages[-1].content


def test_some_date_assessment_wire_does_not_depend_on_other_chapters_ab_knobs() -> None:
    """`some-date-turn-assessor-v1` must name exactly one wire: neither the ch1 nor the
    ch2 assessor A/B constructor knob may change it."""
    contract = some_date_contract(assets=load_chapter_assets("SOME_DATE_YAJANG"))
    assets = _some_date_assets()

    baseline = split_compiler("han-seoyun", "SOME_DATE_YAJANG").compile_assessment(
        persona=_persona(),
        prompt_input=_some_date_assessment_input(),
        contract=contract,
        assets=assets,
    )
    with_other_knobs = split_compiler(
        "han-seoyun",
        "SOME_DATE_YAJANG",
        assessor_prompt_version=ASSESSOR_PROMPT_VERSION,
        first_date_assessor_prompt_version=FIRST_DATE_ASSESSOR_PROMPT_VERSION,
    ).compile_assessment(
        persona=_persona(),
        prompt_input=_some_date_assessment_input(),
        contract=contract,
        assets=assets,
    )

    assert baseline.prompt_version == SOME_DATE_ASSESSOR_PROMPT_VERSION
    assert with_other_knobs.prompt_version == SOME_DATE_ASSESSOR_PROMPT_VERSION
    assert baseline.prompt_hash == with_other_knobs.prompt_hash


def test_some_date_final_prompt_uses_ch3_version_and_response_focus() -> None:
    contract = some_date_contract(assets=load_chapter_assets("SOME_DATE_YAJANG"))

    compiled = split_compiler("han-seoyun", "SOME_DATE_YAJANG").compile_final_dialogue(
        persona=_persona(),
        prompt_input=FinalDialoguePromptInput(
            chapter_id=contract.chapter_id,
            scene_key=contract.scene_key,
            meeting_context=None,
            history=_history(),
            user_proposal="서윤 씨, 좋아해요. 저랑 사귀어 줄래요?",
            outcome=ChapterOutcome.PASS,
            required_character_act=ObjectiveAct.ACCEPT,
            response_context="서로 약한 부분까지 보여준 뒤의 고백이라 받아들인다.",
        ),
        contract=contract,
        assets=_some_date_assets(),
    )
    wire = "\n".join(message.content for message in compiled.messages)

    assert compiled.prompt_version == SOME_DATE_FINAL_DIALOGUE_PROMPT_VERSION
    assert "ACCEPT" in wire
    assert "이 대사는 썸 데이트의 고백에 대한 응답이다." in wire
    assert "서로 약한 부분까지 보여준 뒤의 고백이라 받아들인다." in wire
    assert "meeting_context=" not in wire


def test_some_date_scene_contract_renders_yajang_canon() -> None:
    contract = some_date_contract(assets=load_chapter_assets("SOME_DATE_YAJANG"))
    assets = _some_date_assets()

    compiled = split_compiler("han-seoyun", "SOME_DATE_YAJANG").compile_dialogue(
        persona=_persona(),
        prompt_input=DialoguePromptInput(
            chapter_id=contract.chapter_id,
            scene_key=contract.scene_key,
            meeting_context=None,
            history=_history(),
            current_user_message="한 잔만 가볍게 해요.",
        ),
        contract=contract,
        assets=assets,
    )
    wire = "\n".join(message.content for message in compiled.messages)

    assert "scene_key=YAJANG_SOME_DATE" in wire
    assert "[CURRENT_RELATIONSHIP_FACTS]" in wire
    for fact in assets.scene_facts:
        assert fact in wire
    for fact in assets.relationship_canon:
        assert fact in wire


def test_three_chapters_pin_nine_distinct_prompt_versions() -> None:
    """Version discipline across chapters: no chapter reuses another's prompt version
    string, and each chapter's three contracts are distinct from one another."""
    versions = {
        DIALOGUE_PROMPT_VERSION,
        DEFAULT_ASSESSOR_PROMPT_VERSION,
        FINAL_DIALOGUE_PROMPT_VERSION,
        FIRST_DATE_DIALOGUE_PROMPT_VERSION,
        DEFAULT_FIRST_DATE_ASSESSOR_PROMPT_VERSION,
        FIRST_DATE_FINAL_DIALOGUE_PROMPT_VERSION,
        SOME_DATE_DIALOGUE_PROMPT_VERSION,
        SOME_DATE_ASSESSOR_PROMPT_VERSION,
        SOME_DATE_FINAL_DIALOGUE_PROMPT_VERSION,
    }
    assert len(versions) == 9
    assert SOME_DATE_DIALOGUE_PROMPT_VERSION == "some-date-dialogue-writer-v1"
    assert SOME_DATE_ASSESSOR_PROMPT_VERSION == "some-date-turn-assessor-v1"
    assert SOME_DATE_FINAL_DIALOGUE_PROMPT_VERSION == "some-date-final-dialogue-writer-v1"


def test_compiler_requires_a_frame_matching_the_bundle() -> None:
    content = chapter_content("han-seoyun", "FIRST_MEETING_CAFE")
    with pytest.raises(ValueError, match="prompt frame is required"):
        SplitPromptCompiler(bundle=content.prompt_bundle, chapter_definition=content.definition)
    other = replace(content.prompt_frame, revision="split-frame-r5-v999")
    with pytest.raises(ValueError, match="different frame"):
        SplitPromptCompiler(
            bundle=content.prompt_bundle, frame=other, chapter_definition=content.definition
        )
    compiler = split_compiler("han-seoyun", "FIRST_MEETING_CAFE")
    assert compiler.frame.revision == content.prompt_frame.revision


def test_compiled_prompt_carries_the_frame_pin() -> None:
    from relationship_quest_chat.adapters.content.file_source import FileContentSource
    from relationship_quest_chat.domain.content.resolvers import (
        quest_for_character,
        resolve_persona_v5,
        resolve_relationship_profile,
    )

    source = FileContentSource(PROJECT_ROOT / "data")
    quest = quest_for_character(source, "han-seoyun")
    content = chapter_content("han-seoyun", "FIRST_MEETING_CAFE")
    compiler = split_compiler("han-seoyun", "FIRST_MEETING_CAFE")
    compiled = compiler.compile_assessment(
        persona=resolve_persona_v5(source, quest.persona_revision),
        relationship_profile=resolve_relationship_profile(source, content.binding.profile_revision),
        prompt_input=AssessmentPromptInput(
            chapter_id="FIRST_MEETING_CAFE",
            scene_key="CAFE_FIRST_MEETING",
            meeting_context=MeetingContext.ARRANGED_INTRODUCTION,
            history=(),
            current_user_message="오늘 만나서 반가워요.",
            character_dialogue="저도 반가워요.",
        ),
        contract=content.contract,
        assets=content.assets,
        carryover_policy=NO_CARRYOVER_EVALUATION_POLICY,
    )
    assert compiled.prompt_frame_revision == content.prompt_frame.revision
    assert compiled.prompt_frame_digest == content.prompt_frame.source_digest
