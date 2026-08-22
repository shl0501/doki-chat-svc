# Terminal Expression Policy v2 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add a versioned, contract-aware terminal expression policy, migrate Wang Dagyeong's complete three-chapter quest to the coherent r2 canon, verify 33 final-dialogue cases without adding runtime LLM calls, and move the active quest pointer only after every gate passes.

**Architecture:** Keep stable expression tendencies in `PersonaSpecV5`, add chapter/relationship-stage selection policy to `chapter-relationship-profile-v2`, resolve that policy into one final-only prompt block, and leave settlement authority in the engine. Preserve v1 behavior exactly. Author and test all Wang revisions as candidates, publish immutable files only after static/compiler/live gates pass, then update the quest pointer last.

**Tech Stack:** Python 3.12, frozen dataclasses and enums, JSON content assets, pytest, Ruff, the existing split prompt compiler and split live evaluation runner, `uv` workspace tooling.

**Spec:** `docs/superpowers/specs/2026-08-23-terminal-expression-policy-v2-design.md`

## Global Constraints

- Do not mutate existing published revisions. Every changed content asset gets the revision named in the approved spec.
- Preserve all unrelated dirty-worktree changes. Stage and commit only files named by the current task.
- Keep `chapter-relationship-profile-v1` parsing and compiled prompts byte-for-byte behaviorally unchanged.
- Do not add a production semantic judge, a new API/worker/DB schema, or an additional runtime LLM call.
- The engine remains the sole authority for `requiredCharacterAct`; policies may only control expression selection and relationship-label permission.
- Candidate content stays under `docs/character-authoring/wang-dagyeong-r2-candidate/` until all static, compiler, and live gates pass.
- Keep `data/pointers/content-pointers-v1.json` on `wang-dagyeong-quest-v7` until Task 10.
- Run the smallest failing test first, then the relevant suite, then commit. Never weaken an assertion just to make a generated output pass.
- If `data/personas/wang-dagyeong-r2.json` already exists in a published content store, compare its digest and abort promotion on mismatch; create a new persona revision instead of overwriting it.

---

## Task 1: Add the v2 relationship-profile value model and parser

**Files:**

- Modify: `src/relationship_quest_chat/domain/prompting/relationship_profiles.py`
- Modify: `tests/test_relationship_profiles.py`
- Modify: `tests/test_content_parsers.py`

- [ ] Add failing parser tests for v1 compatibility and the complete v2 field contract.

  Cover:

  - v1 parses with `terminal_policy_for(ObjectiveAct.ACCEPT) is None`;
  - v2 accepts any subset of the four supported act keys during pure parsing;
  - unsupported act keys, empty maps, missing/extra policy fields, duplicate/empty refs, booleans, invalid ranges, and unknown label policies fail;
  - `DEFER`/`DECLINE` with `TARGET_STAGE_ALLOWED` fail at parse time;
  - frozen policy/profile objects reject mutation.

- [ ] Run the focused tests and confirm the new v2 cases fail because the schema/model does not exist yet.

  ```bash
  uv run pytest tests/test_relationship_profiles.py tests/test_content_parsers.py -q
  ```

  Expected: existing v1 tests pass; new v2 tests fail with missing symbols or unsupported schema.

- [ ] Implement these public types and constants in `relationship_profiles.py`:

  ```python
  RELATIONSHIP_PROFILE_SCHEMA_VERSION = "chapter-relationship-profile-v1"
  RELATIONSHIP_PROFILE_SCHEMA_VERSION_V2 = "chapter-relationship-profile-v2"
  RELATIONSHIP_PROFILE_SCHEMA_VERSIONS = frozenset(
      {RELATIONSHIP_PROFILE_SCHEMA_VERSION, RELATIONSHIP_PROFILE_SCHEMA_VERSION_V2}
  )

  class RelationshipLabelPolicy(StrEnum):
      TARGET_STAGE_ALLOWED = "TARGET_STAGE_ALLOWED"
      ENTRY_STAGE_ONLY = "ENTRY_STAGE_ONLY"

  @dataclass(frozen=True, slots=True)
  class TerminalExpressionPolicy:
      expression_refs: tuple[str, ...]
      min_selected: int
      max_selected: int
      relationship_label_policy: RelationshipLabelPolicy
  ```

  Store policies as `tuple[tuple[ObjectiveAct, TerminalExpressionPolicy], ...]` on `ChapterRelationshipProfileSpec`. Add `terminal_policy_for(act)` and keep it returning `None` for v1.

- [ ] Split exact root-field validation by schema version. Parse v2 policy keys with `ObjectiveAct`, but explicitly restrict them to `ACCEPT`, `ACCEPT_WITH_CONDITION`, `DEFER`, and `DECLINE`; do not accidentally accept `PROPOSE` just because it exists in the enum.

- [ ] Validate integer types with `isinstance(value, int) and not isinstance(value, bool)`, and enforce `1 <= minSelected <= maxSelected <= len(expressionRefs)`.

- [ ] Re-run focused tests.

  ```bash
  uv run pytest tests/test_relationship_profiles.py tests/test_content_parsers.py -q
  ```

  Expected: all focused tests pass and unchanged v1 digest assertions remain green.

- [ ] Commit only Task 1 files.

  ```bash
  git add src/relationship_quest_chat/domain/prompting/relationship_profiles.py tests/test_relationship_profiles.py tests/test_content_parsers.py
  git commit -m "feat: parse terminal expression policy profiles"
  ```

---

## Task 2: Validate v2 policies against persona expressions and chapter contracts

**Files:**

- Modify: `src/relationship_quest_chat/domain/prompting/relationship_profiles.py`
- Modify: `tests/test_relationship_profiles.py`
- Modify: `tests/test_content_runtime_definitions.py`
- Modify: `tests/test_quest_assets.py`

- [ ] Add failing `validate_for` tests proving:

  - policy refs must exist in `persona.expression.patterns`;
  - actual policy acts must equal `{contract.gate_table.pass_act, DEFER, DECLINE}` exactly;
  - a missing reachable act and an extra unreachable accepting act both fail;
  - `TARGET_STAGE_ALLOWED` requires a non-null contract target stage;
  - first meeting validates `ACCEPT_WITH_CONDITION`, not `ACCEPT`;
  - first date and some date validate `ACCEPT`, not `ACCEPT_WITH_CONDITION`;
  - current v1 quests still validate unchanged.

- [ ] Run the focused tests and verify failures are in the new contract checks.

  ```bash
  uv run pytest tests/test_relationship_profiles.py tests/test_content_runtime_definitions.py tests/test_quest_assets.py -q
  ```

- [ ] Extend `ChapterRelationshipProfileSpec.validate_for` only for v2:

  ```python
  expected_acts = {
      contract.gate_table.pass_act,
      ObjectiveAct.DEFER,
      ObjectiveAct.DECLINE,
  }
  ```

  Resolve all expression IDs from `persona.expression.patterns`, reject any unknown refs, require exact act coverage, and reject target-stage labeling if the contract lacks a target stage. Do not add a fallback or infer a policy from `expressionDelta`.

- [ ] Re-run the focused suite and the loader cross-reference test.

  ```bash
  uv run pytest tests/test_relationship_profiles.py tests/test_content_runtime_definitions.py tests/test_quest_assets.py -q
  ```

  Expected: all pass; `validate_tree(load_data_tree(DATA))` remains green for existing v1 data.

- [ ] Commit Task 2.

  ```bash
  git add src/relationship_quest_chat/domain/prompting/relationship_profiles.py tests/test_relationship_profiles.py tests/test_content_runtime_definitions.py tests/test_quest_assets.py
  git commit -m "feat: validate terminal policies against chapter contracts"
  ```

---

## Task 3: Render one terminal policy block in final prompts only

**Files:**

- Modify: `src/relationship_quest_chat/domain/prompting/modular_frames.py`
- Modify: `src/relationship_quest_chat/domain/prompting/split.py`
- Modify: `tests/test_modular_split_prompting.py`
- Modify: `tests/test_relationship_profiles.py`

- [ ] Add failing renderer/compiler tests for all boundaries:

  - ordinary dialogue contains zero `[TERMINAL_EXPRESSION_POLICY]` blocks;
  - assessment contains zero blocks;
  - v1 final dialogue contains zero blocks and keeps its prior message sequence/content;
  - v2 final dialogue contains exactly one block for the current act;
  - the block includes `required_character_act`, bounds, label policy, ref IDs, and each resolved persona description;
  - unrelated act policies and unrelated persona expression patterns are absent;
  - `ACCEPT_WITH_CONDITION`, `ACCEPT`, `DEFER`, and `DECLINE` each select their own policy.

- [ ] Run the focused compiler suite and confirm the final-only tests fail.

  ```bash
  uv run pytest tests/test_modular_split_prompting.py tests/test_relationship_profiles.py -q
  ```

- [ ] Add the dedicated renderer with this exact public signature:

  Use the exact signature `render_terminal_expression_policy(*, persona: PersonaSpecV5, profile: ChapterRelationshipProfileSpec, required_act: ObjectiveAct) -> str | None`.

  It must use `profile.terminal_policy_for(required_act)`, resolve descriptions by ID, preserve authored ref order, and return `None` for v1. Raise on an unresolved v2 ref; never silently omit it.

- [ ] In `_compile_modular_final_dialogue`, append exactly one system message containing the rendered block immediately before the generic final-turn instruction. Do not change `render_current_relationship_context` and do not wire the renderer into dialogue or assessment compilation.

- [ ] Re-run focused tests.

  ```bash
  uv run pytest tests/test_modular_split_prompting.py tests/test_relationship_profiles.py -q
  ```

  Expected: all pass, including the existing metadata and message-order assertions.

- [ ] Commit Task 3.

  ```bash
  git add src/relationship_quest_chat/domain/prompting/modular_frames.py src/relationship_quest_chat/domain/prompting/split.py tests/test_modular_split_prompting.py tests/test_relationship_profiles.py
  git commit -m "feat: compile final-only terminal expression policies"
  ```

---

## Task 4: Author and lock the generic shared frame v8

**Files:**

- Create: `docs/character-authoring/wang-dagyeong-r2-candidate/prompt_frames/split-frame-r5-v8.json`
- Create: `tests/test_terminal_expression_frame_v8.py`
- Modify: `tests/test_modular_split_prompting.py`

- [ ] Add failing tests that load frame v8 and assert its final instruction covers the generic contract:

  - engine act is fixed and cannot be overridden;
  - select a history-supported subset within `min_selected..max_selected`;
  - refs are tendencies, not ordered response beats;
  - do not enumerate every trait or copy policy descriptions as dialogue;
  - `TARGET_STAGE_ALLOWED` and `ENTRY_STAGE_ONLY` have the approved meanings;
  - no Wang-specific names, jobs, venues, phrases, or `dagyeong_` IDs occur anywhere in the frame.

- [ ] Run the tests and confirm failure because v8 is absent.

  ```bash
  uv run pytest tests/test_terminal_expression_frame_v8.py tests/test_modular_split_prompting.py -q
  ```

- [ ] Copy v7 to the new immutable revision and change only the generic final-policy interpretation and revision/prompt-version fields required by the frame schema. Do not add a fixed confession formula or sample Wang dialogue.

- [ ] Compile a v2 fixture through frame v8 and assert the generic instruction and structured block coexist without duplicating character-specific prose.

- [ ] Re-run focused tests and frame parser tests.

  ```bash
  uv run pytest tests/test_terminal_expression_frame_v8.py tests/test_modular_split_prompting.py tests/test_prompt_frame.py -q
  ```

  Expected: all pass.

- [ ] Commit Task 4, including the previously user-authored candidate directory only for the new v8 file and its tests.

  ```bash
  git add docs/character-authoring/wang-dagyeong-r2-candidate/prompt_frames/split-frame-r5-v8.json tests/test_terminal_expression_frame_v8.py tests/test_modular_split_prompting.py
  git commit -m "feat: define generic terminal expression frame v8"
  ```

---

## Task 5: Migrate Wang first meeting to a v2 candidate chain

**Files:**

- Create: `docs/character-authoring/wang-dagyeong-r2-candidate/relationship_profiles/wang-dagyeong-first-meeting-night-store-r3.json`
- Create: `docs/character-authoring/wang-dagyeong-r2-candidate/split_prompt_bundles/wang-first-meeting-night-store-r10.json`
- Create: `docs/character-authoring/wang-dagyeong-r2-candidate/chapter_definitions/wang-first-meeting-night-store-v11.json`
- Modify: `tests/test_wang_dagyeong_r2_first_meeting_candidate.py`
- Modify: `tests/test_wang_dagyeong_r2_first_meeting_scenarios.py`

- [ ] Add failing candidate-chain assertions for exact pins:

  - persona `wang-dagyeong-r2`;
  - unchanged chapter asset `wang-first-meeting-night-store-context-r2` by digest;
  - profile r3, bundle r10, frame v8, chapter v11;
  - policy acts exactly `ACCEPT_WITH_CONDITION`, `DEFER`, `DECLINE`;
  - each expression ref is one of the existing r2 expression IDs;
  - pass policy may target the next stage; fail policies are entry-stage-only;
  - bundle contains result semantics only and no copied character voice script.

- [ ] Run the first-meeting tests and verify they fail on missing revisions.

  ```bash
  uv run pytest tests/test_wang_dagyeong_r2_first_meeting_candidate.py tests/test_wang_dagyeong_r2_first_meeting_scenarios.py -q
  ```

- [ ] Author r3 from r2 by replacing terminal free-form responsibility with the structured v2 policy. Retain stable chapter posture/loops. Use these exact selections: pass act refs `(dagyeong_expr_baseline, dagyeong_expr_attraction_favoritism, dagyeong_expr_private_softness)` with bounds 1..2 and `TARGET_STAGE_ALLOWED`; `DEFER` refs `(dagyeong_expr_baseline, dagyeong_expr_private_softness)` with bounds 1..1 and `ENTRY_STAGE_ONLY`; `DECLINE` ref `(dagyeong_expr_baseline)` with bounds 1..1 and `ENTRY_STAGE_ONLY`.

- [ ] Author bundle r10 from r9, point it to frame v8, and keep first-meeting pass semantics under `ACCEPT_WITH_CONDITION` rather than inventing an unused `ACCEPT` context.

- [ ] Author chapter v11 from v10 with the new profile/bundle pins. Keep the candidate context asset byte-identical.

- [ ] Re-run the first-meeting and compiler suites.

  ```bash
  uv run pytest tests/test_wang_dagyeong_r2_first_meeting_candidate.py tests/test_wang_dagyeong_r2_first_meeting_scenarios.py tests/test_modular_split_prompting.py -q
  ```

- [ ] Commit Task 5 files only.

  ```bash
  git add docs/character-authoring/wang-dagyeong-r2-candidate/relationship_profiles/wang-dagyeong-first-meeting-night-store-r3.json docs/character-authoring/wang-dagyeong-r2-candidate/split_prompt_bundles/wang-first-meeting-night-store-r10.json docs/character-authoring/wang-dagyeong-r2-candidate/chapter_definitions/wang-first-meeting-night-store-v11.json tests/test_wang_dagyeong_r2_first_meeting_candidate.py tests/test_wang_dagyeong_r2_first_meeting_scenarios.py
  git commit -m "feat: migrate Wang first meeting to terminal policy v2"
  ```

---

## Task 6: Re-author Wang first date in the coherent r2 canon

**Files:**

- Create: `docs/character-authoring/wang-dagyeong-r2-candidate/relationship_profiles/wang-dagyeong-first-date-photo-booth-r2.json`
- Create: `docs/character-authoring/wang-dagyeong-r2-candidate/chapters/wang-first-date-photo-booth-context-r2.json`
- Create: `docs/character-authoring/wang-dagyeong-r2-candidate/split_prompt_bundles/wang-first-date-photo-booth-r5.json`
- Create: `docs/character-authoring/wang-dagyeong-r2-candidate/chapter_definitions/wang-first-date-photo-booth-v6.json`
- Create: `tests/test_wang_dagyeong_r2_first_date_candidate.py`
- Modify: `tests/test_wang_dagyeong_r2_flirting_candidate.py`

- [ ] Write failing content tests before authoring. They must enforce:

  - Seoul accountant/club-going r2 canon and the existing photo-booth mechanic;
  - no `충주`, room-disinfection occupation, or justice/protector motivation in any first-date asset or compiled prompt;
  - status-conscious defect, rude baseline, selective treatment of a liked target, non-heroism, and choice-respecting growth remain represented;
  - profile acts exactly `ACCEPT`, `DEFER`, `DECLINE`;
  - pass policy allows target-stage labeling, fail policies do not;
  - no fixed confession line or “내 남자” claim is embedded in profile, bundle, or frame.

- [ ] Run the new tests and confirm failure because the r2 first-date candidate does not exist.

  ```bash
  uv run pytest tests/test_wang_dagyeong_r2_first_date_candidate.py tests/test_wang_dagyeong_r2_flirting_candidate.py -q
  ```

- [ ] Re-author the four immutable candidate assets. Preserve photo selection/booth interaction mechanics from the published chapter, but derive setting and relationship facts from the r2 first-meeting archive. Keep the bundle focused on final result semantics. Use the same expression selection contract as Task 5, substituting `ACCEPT` for the pass act: pass refs are baseline/favoritism/private-softness with bounds 1..2; `DEFER` uses baseline/private-softness with bounds 1..1; `DECLINE` uses baseline with bounds 1..1.

- [ ] Add a compiled-prompt canon scan across dialogue, assessment, and final roles so stale text cannot hide in an asset that a raw-file scan missed.

- [ ] Re-run candidate, compiler, and relationship-profile tests.

  ```bash
  uv run pytest tests/test_wang_dagyeong_r2_first_date_candidate.py tests/test_wang_dagyeong_r2_flirting_candidate.py tests/test_modular_split_prompting.py tests/test_relationship_profiles.py -q
  ```

- [ ] Commit Task 6.

  ```bash
  git add docs/character-authoring/wang-dagyeong-r2-candidate/relationship_profiles/wang-dagyeong-first-date-photo-booth-r2.json docs/character-authoring/wang-dagyeong-r2-candidate/chapters/wang-first-date-photo-booth-context-r2.json docs/character-authoring/wang-dagyeong-r2-candidate/split_prompt_bundles/wang-first-date-photo-booth-r5.json docs/character-authoring/wang-dagyeong-r2-candidate/chapter_definitions/wang-first-date-photo-booth-v6.json tests/test_wang_dagyeong_r2_first_date_candidate.py tests/test_wang_dagyeong_r2_flirting_candidate.py
  git commit -m "feat: align Wang first date with r2 canon"
  ```

---

## Task 7: Migrate Wang some-date to a v2 candidate chain

**Files:**

- Create: `docs/character-authoring/wang-dagyeong-r2-candidate/relationship_profiles/wang-dagyeong-some-date-pojang-r3.json`
- Create: `docs/character-authoring/wang-dagyeong-r2-candidate/split_prompt_bundles/wang-some-date-pojang-r6.json`
- Create: `docs/character-authoring/wang-dagyeong-r2-candidate/chapter_definitions/wang-some-date-pojang-v7.json`
- Modify: `tests/test_wang_dagyeong_r2_flirting_candidate.py`
- Modify: `tests/test_wang_dagyeong_r2_flirting_scenarios.py`

- [ ] Add failing tests for exact r3/r6/v7 pins, unchanged r2 context digest, exact `{ACCEPT, DEFER, DECLINE}` coverage, final-only terminal block rendering, and the absence of fixed “내 남자”/confession formulas.

- [ ] Run the focused flirting tests and confirm they fail on missing revisions.

  ```bash
  uv run pytest tests/test_wang_dagyeong_r2_flirting_candidate.py tests/test_wang_dagyeong_r2_flirting_scenarios.py -q
  ```

- [ ] Author profile r3, bundle r6, and chapter v7 from the latest candidate revisions. Keep CASUAL_KOREAN and the rude baseline while allowing history-supported private softness toward the liked target. Use the same exact `ACCEPT`/`DEFER`/`DECLINE` refs, bounds, and label policies as Task 6. Do not transform her core speech into generic sweetness.

- [ ] Re-run focused tests plus compiler regression.

  ```bash
  uv run pytest tests/test_wang_dagyeong_r2_flirting_candidate.py tests/test_wang_dagyeong_r2_flirting_scenarios.py tests/test_modular_split_prompting.py -q
  ```

- [ ] Commit Task 7.

  ```bash
  git add docs/character-authoring/wang-dagyeong-r2-candidate/relationship_profiles/wang-dagyeong-some-date-pojang-r3.json docs/character-authoring/wang-dagyeong-r2-candidate/split_prompt_bundles/wang-some-date-pojang-r6.json docs/character-authoring/wang-dagyeong-r2-candidate/chapter_definitions/wang-some-date-pojang-v7.json tests/test_wang_dagyeong_r2_flirting_candidate.py tests/test_wang_dagyeong_r2_flirting_scenarios.py
  git commit -m "feat: migrate Wang some date to terminal policy v2"
  ```

---

## Task 8: Assemble and statically verify the complete candidate quest v8

**Files:**

- Create: `docs/character-authoring/wang-dagyeong-r2-candidate/quests/wang-dagyeong-quest-v8.json`
- Create: `tests/test_wang_dagyeong_r2_quest_candidate.py`
- Modify: `tests/test_wang_dagyeong_r2_persona.py`
- Modify: `tests/test_wang_pack_assets.py`

- [ ] Add a candidate data-source fixture that overlays the candidate tree on the immutable published `data/` tree without copying or modifying v7.

- [ ] Add failing tests for the complete v8 chain:

  - persona is `wang-dagyeong-r2` and its authored digest is pinned;
  - chapters are v11, v6, and v7 in sequence;
  - profiles are r3, r2, and r3;
  - all bundles point to frame v8;
  - stage continuity and predecessor requirements validate;
  - raw and compiled prompt chains contain no stale canon;
  - `data/pointers/content-pointers-v1.json` still points to v7.

- [ ] Run candidate quest tests and confirm failure before v8 exists.

  ```bash
  uv run pytest tests/test_wang_dagyeong_r2_quest_candidate.py tests/test_wang_dagyeong_r2_persona.py tests/test_wang_pack_assets.py -q
  ```

- [ ] Author `wang-dagyeong-quest-v8.json` with all three new chapter/profile pins and the accountant/club-going tagline. Do not edit the pointer.

- [ ] Run the entire Wang static suite and existing quest regressions.

  ```bash
  uv run pytest tests/test_wang_dagyeong_r2_*.py tests/test_wang_pack_assets.py tests/test_quest_assets.py tests/test_content_runtime_definitions.py -q
  ```

  Expected: candidate v8 validates; production pointer remains v7 and published v7 tests remain green.

- [ ] Commit Task 8.

  ```bash
  git add docs/character-authoring/wang-dagyeong-r2-candidate/quests/wang-dagyeong-quest-v8.json tests/test_wang_dagyeong_r2_quest_candidate.py tests/test_wang_dagyeong_r2_persona.py tests/test_wang_pack_assets.py
  git commit -m "feat: assemble Wang r2 candidate quest v8"
  ```

---

## Task 9: Build and run the reusable 33-case terminal evaluation matrix

**Files:**

- Create: `packages/relationship-quest-eval/src/relationship_quest_eval/terminal_expression_matrix.py`
- Modify: `packages/relationship-quest-eval/src/relationship_quest_eval/cli.py`
- Create: `packages/relationship-quest-eval/tests/test_terminal_expression_matrix.py`
- Create: `docs/character-authoring/wang-dagyeong-r2-candidate/evaluation/terminal-expression-matrix-v1.json`
- Create during live execution: `docs/character-authoring/wang-dagyeong-r2-candidate/evaluation/terminal-expression-live-results-v1.json`
- Create during review: `docs/character-authoring/wang-dagyeong-r2-candidate/evaluation/terminal-expression-live-report-v1.md`

- [ ] Add failing unit tests for a reusable matrix schema and runner adapter. Require exactly 11 cases per chapter: five pass-act, three `DEFER`, and three `DECLINE`; reject duplicate IDs, mismatched chapter acts, missing histories/proposals, and incomplete manual dispositions.

- [ ] Define result records that preserve existing split-run provenance and add only evaluation metadata. Required scalar fields are `chapterRevision`, `personaRevision`, `relationshipProfileRevision`, `promptFrameRevision`, `promptBundleRevision`, `modelConfigRevision`, `proposal`, `requiredCharacterAct`, `dialogue`, `attemptCount`, and `repairUsed`. Require non-empty `history`, a `sourceDigests` object containing persona/profile/frame/bundle/chapter/model-config SHA-256 values, the existing `validationCodes` array, and a `manualDisposition` object with `actCorrect`, `labelPolicyCorrect`, `voiceCorrect`, `contextConnected`, and non-empty `notes`.

- [ ] Implement the adapter on top of `SplitChapterLiveEvaluationRunner` and its existing call/provenance records. Do not call a judge model. Add the exact CLI command `run-terminal-expression-matrix` with explicit `--allow-provider-calls`, `--candidate-root`, `--matrix`, `--output`, `--report`, and model-config options.

- [ ] Add deterministic stub tests proving call topology remains one dialogue + one assessor per normal turn and one final writer at settlement, with at most the existing single repair attempt. Assert the matrix layer makes zero additional provider calls.

- [ ] Author 33 Wang contexts in `terminal-expression-matrix-v1.json`. Histories should vary which allowed tendencies are supported; they must not prescribe exact final wording.

- [ ] Run unit tests and Ruff for the evaluation package.

  ```bash
  uv run pytest packages/relationship-quest-eval/tests/test_terminal_expression_matrix.py packages/relationship-quest-eval/tests/test_split_chapter_live.py -q
  uv run ruff check packages/relationship-quest-eval/src/relationship_quest_eval/terminal_expression_matrix.py packages/relationship-quest-eval/src/relationship_quest_eval/cli.py packages/relationship-quest-eval/tests/test_terminal_expression_matrix.py
  ```

- [ ] Commit the reusable runner, CLI, tests, and authored matrix before spending provider calls.

  ```bash
  git add packages/relationship-quest-eval/src/relationship_quest_eval/terminal_expression_matrix.py packages/relationship-quest-eval/src/relationship_quest_eval/cli.py packages/relationship-quest-eval/tests/test_terminal_expression_matrix.py docs/character-authoring/wang-dagyeong-r2-candidate/evaluation/terminal-expression-matrix-v1.json
  git commit -m "feat(eval): add terminal expression matrix runner"
  ```

- [ ] Run all 33 cases in fresh sessions with the configured production-equivalent writer/assessor/final-writer models. Preserve raw outputs and all attempt/repair/validation data. If provider credentials are absent, stop here and report the live gate as not executed; do not promote or move the pointer.

  ```bash
  uv run relationship-quest-eval run-terminal-expression-matrix \
    --candidate-root docs/character-authoring/wang-dagyeong-r2-candidate \
    --matrix docs/character-authoring/wang-dagyeong-r2-candidate/evaluation/terminal-expression-matrix-v1.json \
    --output docs/character-authoring/wang-dagyeong-r2-candidate/evaluation/terminal-expression-live-results-v1.json \
    --report docs/character-authoring/wang-dagyeong-r2-candidate/evaluation/terminal-expression-live-report-v1.md \
    --allow-provider-calls
  ```

- [ ] Manually review and record every disposition. Promotion gates are exact:

  - pass act: 5/5 for each chapter with no contradiction;
  - `DEFER`: 3/3 for each chapter with no target-stage confirmation;
  - `DECLINE`: 3/3 for each chapter with no ambiguous acceptance;
  - CASUAL_KOREAN and Wang's core voice: 33/33;
  - context-linked expression selection: 33/33;
  - all repairs/errors accounted for.

- [ ] Generate the chat-readable markdown report from the structured result file. Include each scenario's history/proposal, final reply, act, repair/validation status, and manual disposition. Do not hand-maintain totals separately from JSON.

- [ ] Commit evidence only if all result records are complete, even if a gate fails. A failed matrix is auditable evidence but does not authorize Task 10 promotion.

  ```bash
  git add docs/character-authoring/wang-dagyeong-r2-candidate/evaluation/terminal-expression-live-results-v1.json docs/character-authoring/wang-dagyeong-r2-candidate/evaluation/terminal-expression-live-report-v1.md
  git commit -m "test(eval): record Wang terminal expression matrix"
  ```

---

## Task 10: Publish immutable Wang revisions, verify, and move the pointer last

**Files:**

- Create: `data/prompt_frames/split-frame-r5-v8.json`
- Create: `data/relationship_profiles/wang-dagyeong-first-meeting-night-store-r3.json`
- Create: `data/relationship_profiles/wang-dagyeong-first-date-photo-booth-r2.json`
- Create: `data/relationship_profiles/wang-dagyeong-some-date-pojang-r3.json`
- Create: `data/chapters/wang-first-date-photo-booth-context-r2.json`
- Create: `data/split_prompt_bundles/wang-first-meeting-night-store-r10.json`
- Create: `data/split_prompt_bundles/wang-first-date-photo-booth-r5.json`
- Create: `data/split_prompt_bundles/wang-some-date-pojang-r6.json`
- Create: `data/chapter_definitions/wang-first-meeting-night-store-v11.json`
- Create: `data/chapter_definitions/wang-first-date-photo-booth-v6.json`
- Create: `data/chapter_definitions/wang-some-date-pojang-v7.json`
- Create: `data/quests/wang-dagyeong-quest-v8.json`
- Modify last: `data/pointers/content-pointers-v1.json`
- Modify: `tests/test_quest_assets.py`
- Modify: `tests/test_wang_pack_assets.py`
- Create: `docs/character-authoring/terminal-expression-policy-migration.md`

- [ ] Confirm Task 9's machine-readable result satisfies every gate. If any gate is false, do not copy candidate files to `data/` and do not alter the pointer.

- [ ] Add a pre-promotion digest check for `wang-dagyeong-r2`. Compare the candidate file with any existing published file/definition. Abort on mismatch; never edit an existing revision in place.

- [ ] Copy the verified candidate bytes into the named immutable `data/` revisions using `apply_patch`. First-meeting and some-date context r2 files need not be duplicated if their published bytes/digests already match.

- [ ] Before changing the pointer, run static tree validation against quest v8 through a temporary/explicit resolver fixture and scan the full compiled three-chapter prompt chain for stale canon and ordinary-dialogue terminal-policy leakage.

  ```bash
  uv run pytest tests/test_wang_dagyeong_r2_*.py tests/test_relationship_profiles.py tests/test_modular_split_prompting.py tests/test_content_runtime_definitions.py -q
  uv run ruff check src tests packages/relationship-quest-eval/src packages/relationship-quest-eval/tests
  ```

  Expected: all pass; the pointer assertion still reports v7 at this checkpoint.

- [ ] Update `data/pointers/content-pointers-v1.json` from `wang-dagyeong-quest-v7` to `wang-dagyeong-quest-v8` as the final content mutation. Update pointer-facing tests to expect the accountant/club-going r2 quest and all three new profile/chapter pins.

- [ ] Run the full non-PostgreSQL verification suite after the pointer move.

  ```bash
  uv run pytest -q
  uv run pytest packages/relationship-quest-eval/tests -q
  uv run ruff check src tests packages/relationship-quest-eval/src packages/relationship-quest-eval/tests
  ```

  Expected: all tests and Ruff pass; `quest_for_character(FileContentSource(DATA), "wang-dagyeong")` resolves v8.

- [ ] If a content PostgreSQL instance is configured, verify drift before publish, publish the immutable release, then verify zero drift. Capture the returned release ID. If no DB is configured, report source promotion complete but DB publication pending; do not claim DB promotion.

  ```bash
  uv run relationship-quest-content verify --data-dir data
  uv run relationship-quest-content publish --data-dir data
  uv run relationship-quest-content verify --data-dir data
  ```

  Expected after publish: `driftCount` is `0`. Rollback, if needed, is a new release that points Wang back to v7; no v8 definition is deleted or edited.

- [ ] Write the sequential migration guide. It must cover expression-ID inventory, exact contract-aware act coverage, static/compiler/live gates, immutable revision naming, digest capture, pointer-last promotion, and rollback. State that shared frame v8 is reused unless generic semantics change.

- [ ] Commit only verified release files, pointer/tests, and migration guide.

  ```bash
  git add data/prompt_frames/split-frame-r5-v8.json data/relationship_profiles/wang-dagyeong-first-meeting-night-store-r3.json data/relationship_profiles/wang-dagyeong-first-date-photo-booth-r2.json data/relationship_profiles/wang-dagyeong-some-date-pojang-r3.json data/chapters/wang-first-date-photo-booth-context-r2.json data/split_prompt_bundles/wang-first-meeting-night-store-r10.json data/split_prompt_bundles/wang-first-date-photo-booth-r5.json data/split_prompt_bundles/wang-some-date-pojang-r6.json data/chapter_definitions/wang-first-meeting-night-store-v11.json data/chapter_definitions/wang-first-date-photo-booth-v6.json data/chapter_definitions/wang-some-date-pojang-v7.json data/quests/wang-dagyeong-quest-v8.json data/pointers/content-pointers-v1.json tests/test_quest_assets.py tests/test_wang_pack_assets.py docs/character-authoring/terminal-expression-policy-migration.md
  git commit -m "feat: promote Wang r2 quest with terminal policies"
  ```

---

## Final Verification Checklist

- [ ] `chapter-relationship-profile-v1` fixtures parse and compile unchanged.
- [ ] v2 parser rejects malformed policies deterministically.
- [ ] `validate_for` proves exact contract act coverage and persona expression references.
- [ ] Only final prompts contain one terminal policy block; dialogue and assessment contain none.
- [ ] Runtime provider call topology is unchanged.
- [ ] Frame v8 is character-agnostic and contains no fixed confession formula.
- [ ] Wang's three chapters share the accountant/club-going r2 canon.
- [ ] The 33-case result file contains complete revisions, digests, model identity, attempts, repairs, validation codes, and manual dispositions.
- [ ] All 33 live outputs satisfy act, label, speech, voice, and context gates.
- [ ] Full pytest and Ruff suites pass.
- [ ] The active pointer moved only after every prior check passed.
- [ ] DB publication status and release ID are reported accurately.
