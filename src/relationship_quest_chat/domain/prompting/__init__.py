"""Persona, prompt frame and r5 split-compiler domain.

This package no longer exports anything from its root — the combined-runtime
PromptIR pipeline (`PromptBundle`, `PromptBuildInput`, `PromptIR`, `CompiledPrompt`,
`PromptBuilder`, `OpenAICompatiblePromptCompiler`) moved to
`relationship_quest_eval.legacy`; nothing in serving ever imported these names from the
package root, only from their submodules directly (e.g.
`relationship_quest_chat.domain.prompting.split`).
"""
