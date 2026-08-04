from __future__ import annotations

from typing import Protocol

from relationship_quest_chat.domain.prompting.split import (
    AssessmentPromptInput,
    DialoguePromptInput,
    FinalDialoguePromptInput,
    SplitCompiledPrompt,
)


class DialogueManagedPromptVerifier(Protocol):
    def verify_dialogue(
        self,
        *,
        prompt_input: DialoguePromptInput,
        compiled_prompt: SplitCompiledPrompt,
    ) -> None: ...


class AssessmentManagedPromptVerifier(Protocol):
    def verify_assessment(
        self,
        *,
        prompt_input: AssessmentPromptInput,
        compiled_prompt: SplitCompiledPrompt,
    ) -> None: ...


class FinalDialogueManagedPromptVerifier(Protocol):
    def verify_final_dialogue(
        self,
        *,
        prompt_input: FinalDialoguePromptInput,
        compiled_prompt: SplitCompiledPrompt,
    ) -> None: ...


__all__ = [
    "AssessmentManagedPromptVerifier",
    "DialogueManagedPromptVerifier",
    "FinalDialogueManagedPromptVerifier",
]
