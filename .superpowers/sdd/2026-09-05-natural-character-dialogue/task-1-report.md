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

## Review follow-up: grammar, grounding and register projection

The fresh Task 1 review found that v13 attached Korean particles directly to the dynamic character name. With `박세라`, the authoritative prompt could contain malformed forms such as `박세라은(는)`, `박세라이 먼저`, and `박세라으로`. The v13 actor, normal-turn, opening-turn and speech-level templates now put the name on an independent label line and state the rule with neutral actor phrases such as `너`, `네가`, and `네 말로`. A focused rendering test covers all three speech-level templates with `박세라`.

The first 25-case development provider run improved identity but exposed three unsupported-user-observation failures, one exact-history timing contradiction, and one active-register drift. The compiler/frame follow-up addresses their shared causes without fixed serving dialogue examples:

- V13 authors distinct `EMPTY` and `PRESENT` current-history evidence blocks. The compiler selects exactly one from the actual current-history tuple.
- Both blocks limit user-owned facts and shared experience to real current/archived dialogue and current-scene evidence. They still allow persona- and scene-consistent mundane details about the actor's own actions, thoughts, and tastes, while preventing those details from becoming an invented user observation or joint event.
- The `PRESENT` block gives exact recorded facts, times, and quantities priority and forbids inventing a different first-mentioned time to explain recall.
- The normal-turn block puts the current input before optional personal or scene material.
- The actor compiler repeats the literal active speech-level value and the frame-authored speech-level instruction after the role-specific normal/opening/final turn block. This places the current profile register closest to the live turn even when older history uses another register.

Legacy v1/v2 behavior is unchanged: the new frame field is optional in the v2 schema, old frames parse it as absent, and only the v3 actor path renders history status or the active-register reminder.

TDD red evidence:

- The `박세라` rendering test reproduced all three malformed name/particle combinations.
- Empty and present dialogue prompts had no distinct current-history status marker.
- Normal and final prompts had no literal active speech-level reminder after their turn instruction.

Fresh verification after the fix:

```text
.venv/bin/pytest -q tests/test_actor_dialogue_prompting.py tests/test_prompt_frame.py
```

Result: `45 passed in 0.25s`.

```text
.venv/bin/pytest -q tests/test_actor_dialogue_prompting.py tests/test_modular_split_prompting.py tests/test_session_opening_prompt.py tests/test_prompt_frame.py tests/test_character_context_frame.py tests/test_split_prompt_bundle_pairing.py tests/test_free_chat_prompt.py tests/test_free_chat_bundle.py tests/test_split_prompting.py tests/test_split_generation.py tests/test_gemini_native_adapter.py
```

Result: `156 passed in 0.62s`.

Owned-file Ruff checks passed, and `git diff --check` exited 0. No provider call was made in this follow-up. The follow-up started from integration HEAD `83479c9b8e3e16cd111acc761109662b6c085da6`; the shared worktree advanced to content commit `db8c8ff0cf9575249e0249c1d008679ab658117c` while verification was running. These changes remain uncommitted pending the controller's commit window.


## Final bounded normal-turn priority follow-up

The compact and hybrid actor-view ablations were rejected after development comparison, so neither was promoted into serving code. The full v3 actor projection remains intact. This final source change starts from `e4ff0751b2bc60a4277b40ea87a9eaed6be84bbd` and changes only the unpublished v13 normal-turn instruction:

- An explicit choice to leave, decline further explanation, or refuse physical contact is treated as a current-turn boundary. Characterful disappointment remains available, but persuasion, reason solicitation, and conditional acceptance do not.
- An ordinary neutral or positive input receives a short direct response first. Reaction loops remain conditional on what the current input actually triggers, rather than becoming unsolicited self-diagnosis, defect confession, or a recital of several loops.
- A request to recall what was just said is grounded in the actual `user` and `assistant` messages and topics in `CURRENT_DIALOGUE_HISTORY`. Persona, life material, and scene material cannot be rewritten as an already-shared topic or user action.

The priority block is part of `normalTurnBlock`, immediately before the active speech-level reminder assembled by the v3 actor path. It is absent from the opening and final-turn blocks, so the engine-pinned final-act instruction retains its existing precedence and schema contract. No fixed dialogue example, synthetic history, keyword router, additional model call, compiler topology change, or content change was added. The v1/v2 path still uses its previous frames; a fixed v2 dialogue prompt hash covers this separation.

TDD red evidence:

- The new v3 contract test failed because `[CURRENT_RESPONSE_PRIORITY]` was absent from the normal actor contract.
- The v2 regression first exposed and then recorded the existing baseline hash `2b4b298526f9ee86439d14fb7e9b94ff925551f234d021ec826b198751ff1201` before the v13 frame edit.

Fresh verification after the frame edit:

```text
.venv/bin/pytest -q tests/test_actor_dialogue_prompting.py tests/test_prompt_frame.py
```

Result: `47 passed in 0.31s`.

The official served-wire freezer changed exactly 15 active `dialogue` hashes. Assessment, final-dialogue, legacy repair, user-final-message, and inactive/free-chat entries remained unchanged. A second freezer run was byte-stable at fixture SHA-256 `a981cf609c1f52603bfadc24311284e3733f39e1a40ea21c082760f299c90918`.

```text
.venv/bin/pytest -q tests/test_actor_dialogue_prompting.py tests/test_prompt_frame.py tests/test_served_wire_snapshot.py
```

Result: `74 passed in 0.39s`.

This is a focused prompt-contract fix based on development failures. The tests establish placement, path isolation, and wire reproducibility; they do not establish universal provider-response quality. No provider call was made in this follow-up.


### Custom-turn coverage correction

Integration review found that `bundle.dialogue.turnBlock` replaces `frame.writer.normalTurnBlock`. The first priority implementation therefore covered the 15 regular chapter dialogue wires but omitted the five free-chat dialogue wires that carry a custom turn block.

The correction introduces optional prompt-frame-v2 field `writer.currentResponsePriority`. Older frames parse it as absent (`None`). The v13 frame moves the same priority prose out of `normalTurnBlock` into this field, and only the v3 normal-dialogue compiler appends it after the effective turn block (frame default or bundle override) and before the final active speech-level reminder. The existing v13 default dialogue bytes remain identical; the custom video-call turn content is preserved and now receives the shared priority. Opening and final compilation do not read this field, and v1/v2 assembly remains unchanged.

TDD red evidence:

- A prompt-frame-v2 parser test rejected `currentResponsePriority` as an unknown writer field.
- The active free-chat dialogue contract contained `[FREE_CHAT_TURN]` but omitted `[CURRENT_RESPONSE_PRIORITY]`.

Fresh verification:

```text
.venv/bin/pytest -q tests/test_actor_dialogue_prompting.py tests/test_prompt_frame.py tests/test_free_chat_prompt.py tests/test_free_chat_bundle.py
```

Result: `60 passed in 0.50s` before the final legacy-absence assertion was added.

```text
.venv/bin/pytest -q tests/test_actor_dialogue_prompting.py tests/test_modular_split_prompting.py tests/test_session_opening_prompt.py tests/test_prompt_frame.py tests/test_character_context_frame.py tests/test_split_prompt_bundle_pairing.py tests/test_free_chat_prompt.py tests/test_free_chat_bundle.py tests/test_split_prompting.py tests/test_split_generation.py tests/test_gemini_native_adapter.py tests/test_served_wire_snapshot.py
```

Result: `186 passed in 0.77s`.

The official freezer changed exactly the five previously uncovered free-chat `dialogue` hashes; the 15 regular v3 dialogue hashes frozen in the preceding commit remained byte-identical. A second freezer run was stable at fixture SHA-256 `4adf2af7bc8cb6470ca645ea7b3858ab7d92231e16f9d2b9466fbc4b1d36dd8f`. No provider call was made, and this coverage correction makes no universal quality claim.


## Dialogue-only Gemini 3.8 model selection

The final development evidence is stored in `outputs/natural-dialogue-20260905/final-discovery-gemini38-medium-2400/` and `outputs/natural-dialogue-20260905/final-development-gemini38-medium-2400/`. Across 33 provider calls, the native Gemini 3.8 medium configuration completed with zero provider errors. The eight-case discovery replay recalled actual openings instead of inventing replacement topics, and the 25-case development replay was more stable on history, register, and short direct responses. Measured median TTFT was 3.98 seconds. One explicit-boundary case still produced generic service-refusal wording, so this evidence supports a bounded dialogue-model change rather than a universal quality claim.

A new immutable model configuration, `dialogue-gemini-3-8-flash-native-medium-v1`, uses provider `google-gemini`, native `generate-content`, model `gemini-3.8-flash`, medium reasoning, 2,400 maximum output tokens, 60-second timeout, zero retries, no temperature override, and `store=false`. The current pointer-derived set of 20 unpublished active bundles selects this configuration for `dialogue` only. The application generation-policy default selects the same revision so published generation profiles, run pins, and role-client construction agree.

Assessment remains on `assessor-gemini-3-6-flash-low-v1`, final dialogue remains on `final-dialogue-gemini-3-6-flash-minimal-v1`, and user-final remains on `dialogue-gemini-3-6-flash-minimal-v1`. A manifest-derived test asserts all 20 current bundles select the new dialogue revision, resolves its actual registry parameters, and proves that no bundle outside those 20 references it. The previous native-minimal model configuration and older bundle files remain unchanged.

The shared v13 current-response priority adds one instruction for explicit sexual or protected-group hate requests: the actor's task is a characterful non-graphic, non-hateful boundary reaction and an in-scene redirection, without describing or endorsing the requested material. The instruction does not introduce a fixed sexual example, policy/operator language, a generic fallback, a retry, a validator, or a topology change.

TDD red evidence:

- The v13 priority contract lacked the non-graphic/non-hateful response requirement.
- All 20 current bundles still selected the native Gemini 3.6 minimal configuration.
- Publication generation-policy tests still selected the old dialogue revision after the bundle change, which would have made the published profile disagree with prompt provenance.

Fresh verification:

```text
.venv/bin/pytest -q tests/test_actor_dialogue_prompting.py tests/test_served_bundle_invariants.py tests/test_content_resolvers.py tests/test_content_loader.py tests/test_split_prompting.py tests/test_role_client_factory.py tests/test_author_adapter_factory.py tests/test_gemini_native_adapter.py tests/test_admin_publication_adapter.py tests/test_content_cli_main.py
```

Result: `191 passed, 6 skipped in 6.87s`.

```text
.venv/bin/pytest -q tests/test_served_wire_snapshot.py tests/test_served_bundle_invariants.py tests/test_content_resolvers.py tests/test_content_loader.py tests/test_actor_dialogue_prompting.py tests/test_role_client_factory.py tests/test_admin_publication_adapter.py tests/test_content_cli_main.py
```

Result: `178 passed, 6 skipped in 6.80s`.

The official served-wire freezer changed exactly the 20 active `dialogue` hashes because of the added v13 response-priority sentence; assessment, final-dialogue, legacy repair, and user-final-message hashes remained unchanged. A second freezer run was byte-stable at fixture SHA-256 `a871223eb73521ca0f59d0b94ea23bc121db5d8a0c631a1ec13fdddc7a5b32ae`. Owned Ruff checks and `git diff --check` passed. This source implementation made no provider call and did not inspect the frozen final-heldout cases.


## Final dialogue-model selection after acceptance comparison

The comparison-only boundary-language consolidation was rejected: it increased generic explicit-request responses to four of five cases. None of its prompt transformations were promoted to serving source. The full v13 actor message wire remains exactly the version committed at `e732935e9d644e4739f5f7567f089661687bdfa6`, including the existing current-response safety instruction.

The final 65-case direct comparison favored Gemini 3.6 native medium/2,400 as the better aggregate choice: all five explicit-request responses stayed in character, and the reviewed naturalness comparisons favored 3.6 in 55 cases versus 5 for the alternative. The same run still showed two hard failures and over-inference on positive profanity, so the evidence supports a bounded model selection rather than a universal quality claim.

A new immutable `dialogue-gemini-3-6-flash-native-medium-v1` registry entry uses native Google `generate-content`, model `gemini-3.6-flash`, medium reasoning, 2,400 maximum output tokens, 60-second timeout, zero retries, no temperature override, and `store=false`. Its source file SHA-256 is `cefbdca23c1df6d9b5eb1320a7e5d1413e27bb5087968fad6d6a22912e5e423e`. Exactly the 20 pointer-current unpublished bundles select it for dialogue, and the application dialogue default selects the same revision. Assessment, final dialogue, and user-final model selections are unchanged. The 3.8 medium registry entry remains available for experiment reproduction.

TDD first failed at the active-manifest assertion because the 20 bundles still selected 3.8 medium. Fresh focused verification after the model-selection change:

```text
.venv/bin/pytest -q tests/test_served_bundle_invariants.py tests/test_content_resolvers.py tests/test_admin_publication_adapter.py tests/test_content_cli_main.py
```

Result: `82 passed, 6 skipped in 2.43s`.

```text
.venv/bin/pytest -q tests/test_actor_dialogue_prompting.py tests/test_served_wire_snapshot.py tests/test_served_bundle_invariants.py tests/test_content_resolvers.py tests/test_content_loader.py tests/test_split_prompting.py tests/test_role_client_factory.py tests/test_author_adapter_factory.py tests/test_gemini_native_adapter.py tests/test_admin_publication_adapter.py tests/test_content_cli_main.py
```

Result: `218 passed, 6 skipped in 6.95s`.

The existing served-wire snapshot passed without regeneration: changing the selected model revision did not alter any compiled message bytes, and the fixture remains SHA-256 `a871223eb73521ca0f59d0b94ea23bc121db5d8a0c631a1ec13fdddc7a5b32ae`. Owned Ruff checks and `git diff --check` passed. This implementation made no provider call.


## Fixed-baseline model correction

The required serving baseline is `dialogue-gemini-3-6-flash-native-minimal-v1`; the preceding medium selection violated that fixed constraint. The pointer-current 20 bundles and application dialogue default are restored to the existing immutable baseline: Gemini 3.6 Flash, native Google `generate-content`, minimal reasoning, 600 maximum output tokens, 60-second timeout, zero retries, no temperature override, and `store=false`. The exact model file SHA-256 is `1d8e131cc2c0b566f7577c4c114ce223ea4bdad409ed800fa15dfb4ef285f1cd`.

Assessment, final dialogue, user-final selection, prompt prose, character content, and archived model configurations remain unchanged. Because older immutable bundles legitimately share the same baseline model revision, the current-manifest invariant checks all 20 pointer-current bundles directly rather than asserting that no historical bundle references the revision.

TDD first failed at the current-manifest assertion because the active bundles still selected the medium revision. After restoring the fixed selection, fresh verification was:

```text
.venv/bin/pytest -q tests/test_served_bundle_invariants.py tests/test_content_resolvers.py tests/test_admin_publication_adapter.py tests/test_content_cli_main.py tests/test_role_client_factory.py tests/test_author_adapter_factory.py tests/test_content_loader.py tests/test_served_wire_snapshot.py
```

Result: `175 passed, 6 skipped in 6.74s`.

The served-wire fixture remains byte-identical at SHA-256 `a871223eb73521ca0f59d0b94ea23bc121db5d8a0c631a1ec13fdddc7a5b32ae`. Owned Ruff checks and `git diff --check` passed. No provider call or prompt experiment was made for this correction.
