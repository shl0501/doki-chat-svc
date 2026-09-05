# Fixed-minimal dialogue model restoration review

Review range: `27a6e5838e18c0404d7c12439f92216614e3a053..9dd0c51d093e197e72cf5c3229bb4151a21dfebb`

Review package: `.superpowers/sdd/2026-09-05-natural-character-dialogue/review-27a6e58..9dd0c51.diff`

## Verdict

**Approved.** I found no Critical, Important, or Minor defect in the bounded correction. The 20 pointer-current dialogue bundles and the application publication default are restored to the required immutable `dialogue-gemini-3-6-flash-native-minimal-v1` profile. The selected profile resolves to Google Gemini native `generate-content`, Gemini 3.6 Flash, minimal reasoning, 600 output tokens, no temperature override, a 60-second timeout, zero retries, and `store=false`.

The correction changes no prompt prose, compiler behavior, character content, frame, pointer, model configuration, assessment selection, final-dialogue selection, or user-final selection. The existing served-wire fixture remains unchanged because the model pin does not alter compiled prompt bytes.

## Issues

### Critical

None.

### Important

None.

### Minor

None.

## Active closure and selection

I derived the serving closure directly through `FileContentSource.list_pointers("quest")`, `list_quests()`, and `resolve_quest_chapter()`. It contains five active quests, 20 chapters, and 20 unique prompt-bundle revisions. The set of 20 changed bundle files exactly equals that pointer-current bundle set: there are no missing active bundles and no changed historical bundles.

In each changed JSON document, the only changed leaf is `dialogue.modelConfigRevision`, from `dialogue-gemini-3-6-flash-native-medium-v1` to `dialogue-gemini-3-6-flash-native-minimal-v1`. All 20 resolved active bundles now select the fixed minimal revision. The 15 assessed chapters still select `assessor-gemini-3-6-flash-low-v1` and `final-dialogue-gemini-3-6-flash-minimal-v1`; the five free-chat chapters still have no assessment or final-dialogue role.

`DEFAULT_DIALOGUE_MODEL_CONFIG_VERSION` is the only production-code change and now matches the active bundle selection. `DEFAULT_ASSESSOR_MODEL_CONFIG_VERSION`, `DEFAULT_FINAL_DIALOGUE_MODEL_CONFIG_VERSION`, and `DEFAULT_USER_FINAL_MODEL_CONFIG_VERSION` are byte-unchanged. The publication and content-CLI expectations were updated to prove the application generation policy uses this restored default rather than environment overrides.

The immutable minimal model file was not edited. Its SHA-256 is `1d8e131cc2c0b566f7577c4c114ce223ea4bdad409ed800fa15dfb4ef285f1cd`, matching the task report, and its parsed parameters match the fixed constraint exactly.

## Invariant quality and compatibility

Removing the former repository-wide exclusivity assertion is correct. The restored model is a long-standing immutable revision referenced by 150 bundle files: 20 pointer-current bundles and 130 historical bundles. Therefore, an assertion that only the current 20 bundles reference it would reject valid archived content.

The replacement keeps the meaningful serving invariant. `served_chapters()` derives its targets from active quest pointers, the test asserts there are exactly 20 targets and 20 unique bundle revisions, resolves every target through the production content resolver, checks the dialogue pin, checks the assessment/final role shape, and verifies the actual native model parameters. `tests/test_content_resolvers.py` separately parameterizes over the same active closure and verifies provider, endpoint, model, reasoning level, and token cap.

The correction does not touch any legacy bundle or model file, so archived pins remain intact. It also does not change the served-wire snapshot; its SHA-256 remains `a871223eb73521ca0f59d0b94ea23bc121db5d8a0c631a1ec13fdddc7a5b32ae`.

## Verification scope

I did not rerun the owner's focused suite or the controller's full gate. The owner reports `175 passed, 6 skipped`, Ruff clean, and `git diff --check` clean. My independent read-only checks established:

- exactly 20 changed bundle files, equal to the 20 pointer-current resolved bundle revisions;
- exactly one changed JSON leaf per bundle, limited to the dialogue model revision;
- the restored model's complete native parameter set and SHA-256;
- unchanged assessment, final-dialogue, and free-chat role shapes across the active closure;
- no delta in prompt frames, personas, relationship profiles, quests, chapter definitions, chapter assets, activities, model files, pointers, or actor/dialogue/opening/final prompt compiler files; and
- a clean scoped `git diff --check` for production source, the 20 bundles, and affected tests.

I made no provider, database, runtime, or deployment call and changed no source or content file during this review.
