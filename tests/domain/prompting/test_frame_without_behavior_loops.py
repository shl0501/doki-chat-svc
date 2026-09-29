"""writer.loopApplicationRules가 null인 frame은 actor wire에서 반응 고리를 뺀다."""

from __future__ import annotations

import json
from dataclasses import replace

from relationship_quest_chat.adapters.content.local_registries import (
    LocalPersonaRegistry,
    LocalRelationshipProfileRegistry,
)
from relationship_quest_chat.domain.prompting.frame import parse_prompt_frame
from relationship_quest_chat.domain.prompting.modular_models import PersonaSpecV5
from relationship_quest_chat.domain.prompting.split import (
    DialoguePromptInput,
    OpeningPromptInput,
    compiler_for_bundle,
)
from tests.support.content import (
    ACTIVE_CH1_UID,
    ACTIVE_CH2_UID,
    ACTIVE_CHARACTER_UID,
    chapter_content,
    quest_spec,
)
from tests.support.legacy_personas import last_v5_persona
from tests.support.legacy_profiles import last_v2_profile
from tests.support.paths import REPO_ROOT

_QUEST = quest_spec(ACTIVE_CHARACTER_UID)
_CONTENT = chapter_content(ACTIVE_CHARACTER_UID, ACTIVE_CH1_UID)
_LOOP_FRAME_REVISION = "split-frame-r5-v34"


def _loop_frame():
    """고리를 쓰던 frame 본문을, 활성 번들이 고정한 frame revision 이름으로 읽는다."""
    pinned = _CONTENT.prompt_frame.revision
    path = REPO_ROOT / "data" / "prompt_frames" / f"{_LOOP_FRAME_REVISION}.json"
    payload = dict(json.loads(path.read_text()), promptFrameRevision=pinned)
    return parse_prompt_frame(pinned, payload, "digest")


def _persona() -> PersonaSpecV5:
    persona = LocalPersonaRegistry(REPO_ROOT / "data" / "personas").resolve(_QUEST.persona_revision)
    # 옛 frame 경로를 재현하므로 활성 persona가 v6이면 마지막으로 pin됐던 v5와 짝짓는다.
    return last_v5_persona(persona)


def _active_profile(content):
    return LocalRelationshipProfileRegistry(REPO_ROOT / "data" / "relationship_profiles").resolve(
        content.binding.profile_revision
    )


def _profile(content):
    # 고리를 쓰던 옛 frame(v34)을 재현하므로 고정 한도를 가진 v2 관계 설정과 짝짓는다.
    return last_v2_profile(_active_profile(content))


def _loopless(frame):
    return replace(frame, writer=replace(frame.writer, loop_application_rules=None))


def _dialogue_wire(content, frame) -> str:
    contract = content.contract
    compiled = compiler_for_bundle(
        content.prompt_bundle, frame, chapter_definition=content.definition
    ).compile_dialogue(
        persona=_persona(),
        relationship_profile=_profile(content),
        prompt_input=DialoguePromptInput(
            chapter_key=contract.chapter_key,
            scene_key=contract.scene_key,
            meeting_context=None,
            history=(),
            current_user_message="안녕하세요.",
        ),
        contract=contract,
        assets=content.assets,
        required_predecessors=(),
    )
    return "\n".join(message.content for message in compiled.messages)


def test_parser_accepts_null_loop_application_rules() -> None:
    path = REPO_ROOT / "data" / "prompt_frames" / f"{_LOOP_FRAME_REVISION}.json"
    payload = json.loads(path.read_text())
    payload["writer"]["loopApplicationRules"] = None

    frame = parse_prompt_frame(payload["promptFrameRevision"], payload, "digest")

    assert frame.writer.loop_application_rules is None


def test_active_frame_does_not_use_behavior_loops() -> None:
    assert _CONTENT.prompt_frame.writer.loop_application_rules is None


def test_loopless_frame_drops_loop_block_ids_and_rules_from_dialogue_wire() -> None:
    frame = _loop_frame()
    profile = _profile(_CONTENT)
    with_loops = _dialogue_wire(_CONTENT, frame)
    without_loops = _dialogue_wire(_CONTENT, _loopless(frame))

    assert "[ENABLED_REACTION_LOOPS]" in with_loops
    assert "[ENABLED_REACTION_LOOPS]" not in without_loops
    assert frame.writer.loop_application_rules not in without_loops
    for loop_id in profile.enabled_loop_refs:
        assert loop_id in with_loops
        assert loop_id not in without_loops
    # 관계 프로파일 자체(말높임·공개 상한)는 그대로 남는다.
    assert profile.disclosure_ceiling in without_loops
    assert profile.addressee_stance in without_loops


def test_loopless_frame_drops_loops_from_opening_wire() -> None:
    content = chapter_content(ACTIVE_CHARACTER_UID, ACTIVE_CH2_UID)
    contract = content.contract
    frame = _loopless(content.prompt_frame)
    compiled = compiler_for_bundle(
        content.prompt_bundle, frame, chapter_definition=content.definition
    ).compile_opening(
        persona=_persona(),
        # 활성 frame을 쓰므로 활성(v3) 관계 설정과 짝짓는다.
        relationship_profile=_active_profile(content),
        prompt_input=OpeningPromptInput(
            chapter_key=contract.chapter_key,
            scene_key=contract.scene_key,
            meeting_context=None,
        ),
        contract=contract,
        assets=content.assets,
        required_predecessors=(),
    )
    wire = "\n".join(message.content for message in compiled.messages)

    assert "[ENABLED_REACTION_LOOPS]" not in wire
    for loop_id in _profile(content).enabled_loop_refs:
        assert loop_id not in wire
