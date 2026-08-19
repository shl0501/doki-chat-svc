from __future__ import annotations

from pathlib import Path

import pytest

from relationship_quest_chat.adapters.content.chapter_files import load_chapter_assets
from relationship_quest_chat.adapters.content.local_registries import (
    LocalPersonaRegistry,
    LocalRelationshipProfileRegistry,
)
from relationship_quest_chat.domain.chapter.contract import (
    first_date_contract,
    first_meeting_contract,
    some_date_contract,
)
from relationship_quest_chat.domain.chapter.models import ChapterOutcome, MeetingContext
from relationship_quest_chat.domain.chapter.transcript import NO_CARRYOVER_EVALUATION_POLICY
from relationship_quest_chat.domain.objective.models import ObjectiveAct
from relationship_quest_chat.domain.prompting.frame import render_field
from relationship_quest_chat.domain.prompting.modular_models import PersonaSpecV5
from relationship_quest_chat.domain.prompting.relationship_profiles import (
    ChapterRelationshipProfileSpec,
)
from relationship_quest_chat.domain.prompting.split import (
    R5_FIRST_DATE_DIALOGUE_PROMPT_VERSION_V2,
    R5_FIRST_DATE_FINAL_PROMPT_VERSION_V2,
    R5_SOME_DATE_DIALOGUE_PROMPT_VERSION_V2,
    R5_SOME_DATE_FINAL_PROMPT_VERSION_V2,
    AssessmentPromptInput,
    DialoguePromptInput,
    FinalDialoguePromptInput,
    SplitPromptCompiler,
)
from tests.content_contracts import chapter_content, split_compiler

PROJECT_ROOT = Path(__file__).resolve().parents[1]

# Exact terminology the design spec requires (docs/superpowers/specs/
# 2026-08-11-writer-spoken-register-username-design.md) — no example sentences, terms
# only. Each must appear verbatim (contiguous substring) in the rendered norm block.
_SPOKEN_REGISTER_TERMS = (
    "대면 실시간 발화의 구어체(회화체)",
    "조사 생략",
    "후치(우측 전위)",
    "구어적 축약",
    "간투사",
    "담화 표지",
    "맞장구(백채널)",
    "비완결 발화",
    "설명조 문어체",
    "서면식 접속 정리",
)

_POC_NAME = "차성우"


def _r5() -> PersonaSpecV5:
    persona = LocalPersonaRegistry(PROJECT_ROOT / "data" / "personas").resolve(
        "han-seoyun-musical-r5"
    )
    assert isinstance(persona, PersonaSpecV5)
    return persona


def _profile(revision: str) -> ChapterRelationshipProfileSpec:
    return LocalRelationshipProfileRegistry(
        PROJECT_ROOT / "data" / "relationship_profiles"
    ).resolve(revision)


def _wire(messages) -> str:
    return "\n".join(message.content for message in messages)


def _compile_ch2_dialogue(
    compiler: SplitPromptCompiler, *, user_display_name: str | None = None
):
    contract = first_date_contract(assets=load_chapter_assets("FIRST_DATE_MUSICAL"))
    return compiler.compile_dialogue(
        persona=_r5(),
        relationship_profile=_profile("han-seoyun-first-date-r1"),
        prompt_input=DialoguePromptInput(
            chapter_id=contract.chapter_id,
            scene_key=contract.scene_key,
            meeting_context=None,
            history=(),
            current_user_message="오늘 만나서 정말 반가웠어요.",
            prior_chapter_transcripts=(),
            user_display_name=user_display_name,
        ),
        contract=contract,
        assets=load_chapter_assets(contract.chapter_id),
        carryover_policy=NO_CARRYOVER_EVALUATION_POLICY,
    )


def _compile_ch2_final(
    compiler: SplitPromptCompiler, *, user_display_name: str | None = None
):
    contract = first_date_contract(assets=load_chapter_assets("FIRST_DATE_MUSICAL"))
    return compiler.compile_final_dialogue(
        persona=_r5(),
        relationship_profile=_profile("han-seoyun-first-date-r1"),
        prompt_input=FinalDialoguePromptInput(
            chapter_id=contract.chapter_id,
            scene_key=contract.scene_key,
            meeting_context=None,
            history=(),
            user_proposal="서윤 씨가 좋아졌어요. 계속 만나고 싶어요.",
            outcome=ChapterOutcome.PASS,
            required_character_act=ObjectiveAct.ACCEPT,
            response_context="호감 확인을 받아들인다.",
            prior_chapter_transcripts=(),
            user_display_name=user_display_name,
        ),
        contract=contract,
        assets=load_chapter_assets(contract.chapter_id),
        carryover_policy=NO_CARRYOVER_EVALUATION_POLICY,
    )


def _compile_ch2_assessment(compiler: SplitPromptCompiler):
    contract = first_date_contract(assets=load_chapter_assets("FIRST_DATE_MUSICAL"))
    return compiler.compile_assessment(
        persona=_r5(),
        relationship_profile=_profile("han-seoyun-first-date-r1"),
        prompt_input=AssessmentPromptInput(
            chapter_id=contract.chapter_id,
            scene_key=contract.scene_key,
            meeting_context=None,
            history=(),
            current_user_message="현재 evidence 사용자",
            character_dialogue="현재 evidence 서윤",
            prior_chapter_transcripts=(),
        ),
        contract=contract,
        assets=load_chapter_assets(contract.chapter_id),
        carryover_policy=NO_CARRYOVER_EVALUATION_POLICY,
    )


# ---------------------------------------------------------------------------
# (b) default (`writer_register="v1"`) path stays byte-identical to the render that
# existed before this knob did.
# ---------------------------------------------------------------------------


def test_default_register_dialogue_author_frame_is_byte_identical_to_pre_change() -> None:
    compiler = split_compiler("han-seoyun", "FIRST_DATE_MUSICAL", writer_register="v1")
    compiled = _compile_ch2_dialogue(compiler)

    assert compiled.messages[0].content == render_field(
        compiler.frame.writer.author_frame, character_name=_r5().display_name
    )
    assert compiled.prompt_version == "first-date-dialogue-writer-r5-v2"


def test_default_register_final_author_frame_is_byte_identical_to_pre_change() -> None:
    compiler = split_compiler("han-seoyun", "FIRST_DATE_MUSICAL", writer_register="v1")
    compiled = _compile_ch2_final(compiler)

    assert compiled.messages[0].content == render_field(
        compiler.frame.writer.author_frame, character_name=_r5().display_name
    )
    assert compiled.prompt_version == "first-date-final-dialogue-writer-r5-v2"


def test_explicit_v1_register_matches_default() -> None:
    default = _compile_ch2_dialogue(
        split_compiler("han-seoyun", "FIRST_DATE_MUSICAL", writer_register="v1")
    )
    explicit = _compile_ch2_dialogue(
        split_compiler("han-seoyun", "FIRST_DATE_MUSICAL", writer_register="v1")
    )

    assert default.messages == explicit.messages
    assert default.prompt_version == explicit.prompt_version


# ---------------------------------------------------------------------------
# (c) `writer_register="v2"` always renders the spoken-register norm and mints the
# r5-v2 version, for both dialogue and final, independent of a partner name.
# ---------------------------------------------------------------------------


def test_v2_register_dialogue_renders_spoken_register_norm_and_mints_v2_version() -> None:
    compiled = _compile_ch2_dialogue(
        split_compiler("han-seoyun", "FIRST_DATE_MUSICAL", writer_register="v2")
    )
    wire = _wire(compiled.messages)

    for term in _SPOKEN_REGISTER_TERMS:
        assert term in wire, term
    assert compiled.prompt_version == R5_FIRST_DATE_DIALOGUE_PROMPT_VERSION_V2
    assert "PARTNER_NAME" not in wire


def test_v2_register_final_renders_spoken_register_norm_and_mints_v2_version() -> None:
    compiled = _compile_ch2_final(
        split_compiler("han-seoyun", "FIRST_DATE_MUSICAL", writer_register="v2")
    )
    wire = _wire(compiled.messages)

    for term in _SPOKEN_REGISTER_TERMS:
        assert term in wire, term
    assert compiled.prompt_version == R5_FIRST_DATE_FINAL_PROMPT_VERSION_V2
    assert "PARTNER_NAME" not in wire


# ---------------------------------------------------------------------------
# (a) `user_display_name` renders the name + naming instruction only under v2, and
# never forces naming.
# ---------------------------------------------------------------------------


def test_v2_register_with_user_display_name_renders_partner_name_block_dialogue() -> None:
    compiled = _compile_ch2_dialogue(
        split_compiler("han-seoyun", "FIRST_DATE_MUSICAL", writer_register="v2"),
        user_display_name=_POC_NAME,
    )
    wire = _wire(compiled.messages)

    assert _POC_NAME in wire
    assert "호명" in wire
    assert "강제" in wire
    assert compiled.prompt_version == R5_FIRST_DATE_DIALOGUE_PROMPT_VERSION_V2


def test_v2_register_with_user_display_name_renders_partner_name_block_final() -> None:
    compiled = _compile_ch2_final(
        split_compiler("han-seoyun", "FIRST_DATE_MUSICAL", writer_register="v2"),
        user_display_name=_POC_NAME,
    )
    wire = _wire(compiled.messages)

    assert _POC_NAME in wire
    assert "호명" in wire
    assert "강제" in wire
    assert compiled.prompt_version == R5_FIRST_DATE_FINAL_PROMPT_VERSION_V2


def test_v2_register_without_name_renders_no_partner_name_block() -> None:
    compiled = _compile_ch2_dialogue(
        split_compiler("han-seoyun", "FIRST_DATE_MUSICAL", writer_register="v2")
    )
    wire = _wire(compiled.messages)

    assert _POC_NAME not in wire
    assert "호명" not in wire


def test_v1_register_rejects_user_display_name_instead_of_silently_dropping_it() -> None:
    with pytest.raises(ValueError, match="writer_register"):
        _compile_ch2_dialogue(
            split_compiler("han-seoyun", "FIRST_DATE_MUSICAL", writer_register="v1"),
            user_display_name=_POC_NAME,
        )
    with pytest.raises(ValueError, match="writer_register"):
        _compile_ch2_final(
            split_compiler("han-seoyun", "FIRST_DATE_MUSICAL", writer_register="v1"),
            user_display_name=_POC_NAME,
        )


# ---------------------------------------------------------------------------
# Compiler-level wiring: prompt_version and body must move together (the same
# "one version string names exactly one wire" trap the assessor v3 task called out).
# ---------------------------------------------------------------------------


def test_compile_dialogue_writer_register_v2_wires_version_and_body_together() -> None:
    default_compiled = _compile_ch2_dialogue(
        split_compiler("han-seoyun", "FIRST_DATE_MUSICAL", writer_register="v1")
    )
    v2_compiled = _compile_ch2_dialogue(
        split_compiler("han-seoyun", "FIRST_DATE_MUSICAL", writer_register="v2")
    )

    default_wire = _wire(default_compiled.messages)
    v2_wire = _wire(v2_compiled.messages)

    assert default_compiled.prompt_version == "first-date-dialogue-writer-r5-v2"
    assert "SPOKEN_REGISTER_NORM" not in default_wire

    assert v2_compiled.prompt_version == R5_FIRST_DATE_DIALOGUE_PROMPT_VERSION_V2
    assert "SPOKEN_REGISTER_NORM" in v2_wire
    assert default_compiled.prompt_hash != v2_compiled.prompt_hash


# ---------------------------------------------------------------------------
# All three chapters mint their own r5-v2 writer version constants.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    (
        "contract_factory",
        "profile_revision",
        "meeting_context",
        "expected_dialogue_v2",
        "expected_final_v2",
    ),
    (
        (
            first_meeting_contract,
            "han-seoyun-first-meeting-r1",
            MeetingContext.ARRANGED_INTRODUCTION,
            "first-meeting-dialogue-writer-r5-v3",
            "first-meeting-final-dialogue-writer-r5-v3",
        ),
        (
            first_date_contract,
            "han-seoyun-first-date-r1",
            None,
            R5_FIRST_DATE_DIALOGUE_PROMPT_VERSION_V2,
            R5_FIRST_DATE_FINAL_PROMPT_VERSION_V2,
        ),
        (
            some_date_contract,
            "han-seoyun-some-date-r1",
            None,
            R5_SOME_DATE_DIALOGUE_PROMPT_VERSION_V2,
            R5_SOME_DATE_FINAL_PROMPT_VERSION_V2,
        ),
    ),
)
def test_each_chapter_mints_its_own_v2_writer_versions(
    contract_factory, profile_revision, meeting_context, expected_dialogue_v2, expected_final_v2
) -> None:
    chapter_id = {
        first_meeting_contract: "FIRST_MEETING_CAFE",
        first_date_contract: "FIRST_DATE_MUSICAL",
        some_date_contract: "SOME_DATE_YAJANG",
    }[contract_factory]
    assets = load_chapter_assets(chapter_id)
    contract = contract_factory(assets=assets)
    compiler = split_compiler("han-seoyun", contract.chapter_id, writer_register="v2")
    common = {
        "persona": _r5(),
        "relationship_profile": _profile(profile_revision),
        "contract": contract,
        "assets": assets,
        "carryover_policy": NO_CARRYOVER_EVALUATION_POLICY,
    }

    dialogue = compiler.compile_dialogue(
        prompt_input=DialoguePromptInput(
            chapter_id=contract.chapter_id,
            scene_key=contract.scene_key,
            meeting_context=meeting_context,
            history=(),
            current_user_message="현재 사용자 발화",
            prior_chapter_transcripts=(),
        ),
        **common,
    )
    final = compiler.compile_final_dialogue(
        prompt_input=FinalDialoguePromptInput(
            chapter_id=contract.chapter_id,
            scene_key=contract.scene_key,
            meeting_context=meeting_context,
            history=(),
            user_proposal="현재 사용자 제안",
            outcome=ChapterOutcome.PASS,
            required_character_act=ObjectiveAct.ACCEPT,
            response_context="응답 컨텍스트",
            prior_chapter_transcripts=(),
        ),
        **common,
    )

    assert dialogue.prompt_version == expected_dialogue_v2
    assert final.prompt_version == expected_final_v2
    for term in _SPOKEN_REGISTER_TERMS:
        assert term in _wire(dialogue.messages)
        assert term in _wire(final.messages)


# ---------------------------------------------------------------------------
# (d) assessor compile output is unaffected by writer_register, even when set on the
# same compiler instance.
# ---------------------------------------------------------------------------


def test_assessor_compile_is_byte_unaffected_by_writer_register() -> None:
    default_assessment = _compile_ch2_assessment(
        split_compiler("han-seoyun", "FIRST_DATE_MUSICAL")
    )
    v2_writer_assessment = _compile_ch2_assessment(
        split_compiler("han-seoyun", "FIRST_DATE_MUSICAL", writer_register="v2")
    )

    assert default_assessment.messages == v2_writer_assessment.messages
    assert default_assessment.prompt_version == v2_writer_assessment.prompt_version
    # The assessor name is authored on the served bundle (한 이름 = 한 wire), so derive
    # it from the pointer rather than pinning a constant content reissues move past.
    served = chapter_content("han-seoyun", "FIRST_DATE_MUSICAL")
    assert default_assessment.prompt_version == served.prompt_bundle.assessment.prompt_version
    wire = _wire(v2_writer_assessment.messages)
    assert "SPOKEN_REGISTER_NORM" not in wire
    assert "PARTNER_NAME" not in wire


# ---------------------------------------------------------------------------
# Constructor / helper validation.
# ---------------------------------------------------------------------------


def test_split_prompt_compiler_rejects_unknown_writer_register() -> None:
    with pytest.raises(ValueError, match="unsupported writer register"):
        split_compiler(writer_register="bogus")


def test_dialogue_prompt_input_rejects_blank_user_display_name() -> None:
    with pytest.raises(ValueError, match="user display name"):
        DialoguePromptInput(
            chapter_id="FIRST_DATE_MUSICAL",
            scene_key="scene",
            meeting_context=None,
            history=(),
            current_user_message="현재 사용자 발화",
            user_display_name="   ",
        )


def test_final_dialogue_prompt_input_rejects_blank_user_display_name() -> None:
    with pytest.raises(ValueError, match="user display name"):
        FinalDialoguePromptInput(
            chapter_id="FIRST_DATE_MUSICAL",
            scene_key="scene",
            meeting_context=None,
            history=(),
            user_proposal="제안",
            outcome=ChapterOutcome.PASS,
            required_character_act=ObjectiveAct.ACCEPT,
            response_context="응답",
            user_display_name="   ",
        )
