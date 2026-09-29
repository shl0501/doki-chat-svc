"""Thin assessor-compile wrapper shared by prompting tests.

Extracted so that tests which only care about the compiled assessor wire can ask
for it from one prompt input, without repeating the bundle/frame/persona assembly
that `tests/application/test_modular_split_prompting.py` does inline.
"""

from __future__ import annotations

from dataclasses import replace

from relationship_quest_chat.adapters.content.local_registries import (
    LocalPersonaRegistry,
    LocalRelationshipProfileRegistry,
)
from relationship_quest_chat.domain.prompting.modular_models import R5_PERSONA_TYPES
from relationship_quest_chat.domain.prompting.split import (
    AssessmentPromptInput,
    SplitCompiledPrompt,
    compiler_for_bundle,
)
from tests.support.content import (
    ACTIVE_CH1_UID,
    ACTIVE_CHARACTER_UID,
    chapter_content,
    quest_spec,
)
from tests.support.paths import DATA_DIR


def compile_active_assessment(prompt_input: AssessmentPromptInput) -> SplitCompiledPrompt:
    """Compile `prompt_input` against the active CH1 bundle, frame, and persona.

    `resolve_modular_context` cross-checks the input's chapter and scene keys against
    the contract, so the caller's keys are rebound to the active CH1 contract here. A
    caller of this helper is asking about the compiled assessor wire, not about which
    chapter the keys name.
    """

    quest = quest_spec(ACTIVE_CHARACTER_UID)
    content = chapter_content(ACTIVE_CHARACTER_UID, ACTIVE_CH1_UID)
    persona = LocalPersonaRegistry(DATA_DIR / "personas").resolve(quest.persona_revision)
    assert isinstance(persona, R5_PERSONA_TYPES)
    profile = LocalRelationshipProfileRegistry(DATA_DIR / "relationship_profiles").resolve(
        content.binding.profile_revision
    )
    compiler = compiler_for_bundle(
        content.prompt_bundle,
        content.prompt_frame,
        chapter_definition=content.definition,
    )
    return compiler.compile_assessment(
        persona=persona,
        relationship_profile=profile,
        prompt_input=replace(
            prompt_input,
            chapter_key=content.contract.chapter_key,
            scene_key=content.contract.scene_key,
        ),
        contract=content.contract,
        assets=content.assets,
        # CH1 has no predecessors, but the carryover arm still wants the quest's
        # answer rather than `None`.
        required_predecessors=(),
    )


__all__ = ["compile_active_assessment"]
