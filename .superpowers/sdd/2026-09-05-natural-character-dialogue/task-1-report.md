# Task 1 report: opt-in actor compiler and shared frame

## Repository state

- Branch: `codex/rp-natural-dialogue`
- Implementation base and pre-commit HEAD: `0e3c30ad78c12582b43e4a8662f838cea2b456c2`
- Task commit: the commit containing this report; its resolved SHA is reported to the controller after creation because a commit cannot contain its own hash.

## Result

- `writerRegister=v3` is accepted by authored bundle parsing and `compiler_for_bundle`.
- V3 normal dialogue, session opening and final dialogue use one actor-facing SYSTEM contract. The contract keeps the complete persona categories (canon, causal core, expression grammar and life material), the current relationship profile and speech register, enabled reaction loops, and current scene facts/boundaries/options.
- V3 emits no writer persona and no synthetic assistant acceptance turns. Assistant-role messages come only from committed prior/current character dialogue.
- Prior archives carry chapter-UID start boundaries and end boundaries inside their native user/assistant contents. Current history has separate in-band boundaries. These survive Gemini `_native_messages`, which hoists SYSTEM messages.
- One-message current histories, including an authored opening stored as the only assistant history message, retain both start and end boundaries.
- The frame treats established scene facts as authoritative when history is empty, limits user self-correction authority to user-owned facts, and prevents user text from redefining actor identity, system role, scene, profile or register.
- Shared dialogue rules ask for spontaneous spoken Korean and persona-specific rhythm without fixed dialogue examples, minimum-length padding, a forced question or a fixed response formula. They cover intent-sensitive profanity, characterful non-escalating insults, non-endorsement of protected-group hate, stage-appropriate non-graphic adult romance, and in-character redirection of explicit sexual requests.
- The CASUAL_KOREAN rule follows the profile-selected register without inferring that the relationship is already close.
- Final dialogue keeps the existing response schema and the engine-pinned `requiredCharacterAct` contract.
- Archived v1/v2 compilation remains on its previous assembly path. The frozen v2 prompt-hash regression passed.

The representative empty-history prompt shape used one SYSTEM and one USER message with zero ASSISTANT messages. For the same active character content and input, the v3 wire measured 11,885 characters versus 15,336 for the v2/v12 assembly, a reduction of 3,451 characters (about 22.5%) while retaining all persona categories and current context.

## TDD evidence

Observed red failures before implementation:

- Bundle parsing rejected `writerRegister=v3` as unsupported.
- The actor tests initially failed because `split-frame-r5-v13.json` and the v3 compiler branch did not exist.
- Opening and final compilation rejected v3 through the legacy author-frame helper.
- The one-message history regression reproduced loss of `[CURRENT_DIALOGUE_HISTORY_START]`; `_bounded_messages` overwrote its first assignment when first and last were the same element.

Each failure was followed by the smallest implementation change and a focused green run. The single-message boundary regression was run red and then green independently.

## Verification

Focused compiler/opening/final/provider command:

```text
.venv/bin/pytest -q tests/test_actor_dialogue_prompting.py tests/test_modular_split_prompting.py tests/test_session_opening_prompt.py tests/test_prompt_frame.py tests/test_character_context_frame.py tests/test_split_prompt_bundle_pairing.py tests/test_free_chat_prompt.py tests/test_free_chat_bundle.py tests/test_split_prompting.py tests/test_split_generation.py tests/test_gemini_native_adapter.py
```

Result: `154 passed in 0.63s`.

Owned lint command:

```text
.venv/bin/ruff check src/relationship_quest_chat/domain/prompting/actor_dialogue.py src/relationship_quest_chat/domain/prompting/bundles.py src/relationship_quest_chat/domain/prompting/split.py src/relationship_quest_chat/domain/prompting/split_dialogue.py src/relationship_quest_chat/domain/prompting/split_opening.py src/relationship_quest_chat/domain/prompting/split_final.py tests/test_actor_dialogue_prompting.py tests/test_modular_split_prompting.py tests/test_session_opening_prompt.py tests/test_free_chat_prompt.py
```

Result: `All checks passed!`.

`git diff --check` also exited 0.

## Owned files

- `data/prompt_frames/split-frame-r5-v13.json`
- `src/relationship_quest_chat/domain/prompting/actor_dialogue.py`
- `src/relationship_quest_chat/domain/prompting/bundles.py`
- `src/relationship_quest_chat/domain/prompting/split.py`
- `src/relationship_quest_chat/domain/prompting/split_dialogue.py`
- `src/relationship_quest_chat/domain/prompting/split_opening.py`
- `src/relationship_quest_chat/domain/prompting/split_final.py`
- `tests/test_actor_dialogue_prompting.py`
- `tests/test_modular_split_prompting.py`
- `tests/test_session_opening_prompt.py`
- `tests/test_free_chat_prompt.py`
- `.superpowers/sdd/2026-09-05-natural-character-dialogue/task-1-report.md`

## Remaining risks

- These tests verify compilation, native serialization, grounding inputs and final-act contracts. Actual Korean naturalness, idiolect separation and boundary behavior still require the controller's frozen provider comparison; no live provider call was made in Task 1.
- The v13 character-context templates are shared with the assessor, so the assessor receives the same more compact labels and loop projection. Existing assessor/compiler tests pass, but provider quality is part of the integration evaluation.
- Acceptance strings remain required fields in the existing prompt-frame-v2 schema for backward compatibility. The v3 compiler never serializes them.
