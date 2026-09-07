# Natural Character Dialogue Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development to implement this plan task-by-task. Steps use checkbox syntax for tracking.

**Goal:** Improve active character-chat quality through a single actor voice, natural spoken Korean, reliable scene/register grounding and characterful boundary handling without fixed serving dialogue examples.

**Architecture:** Add an opt-in v3 writer representation while preserving pinned v1/v2 behavior. Publish a new local immutable five-character content graph with corrected voice/profile/scene/opening contracts. Use an offline, reproducible provider evaluation harness to select and verify improvements.

**Tech Stack:** Python 3.12, pytest, current content JSON schemas, current Gemini native adapter and model registry.

**Spec:** `docs/superpowers/specs/2026-09-05-natural-character-dialogue-design.md`

## Global Constraints

- Work only in `/Users/johnhuh619/projects/relationship-quest-chat/.worktrees/rp-natural-dialogue`, branch `codex/rp-natural-dialogue`.
- Preserve old content revision files and v1/v2 serving behavior for pinned sessions.
- Dialogue is fixed to Gemini 3.6 Flash / minimal / 600 maximum output tokens. Model experiments do not authorize changing the serving setting.
- No fixed output dialogue examples in the serving prompt.
- Preserve persona-specific idiolect separately from chapter-specific honorific register.
- Preserve character flaws and agency; all characters must not converge on a warm, ideal helper.
- Allow non-graphic adult romance and flirting at the established relationship stage; do not generate explicit sexual narration or endorse protected-group hatred.
- Keep the existing streaming/TTS and assessment topology. Do not add a runtime semantic judge, hidden second draft call, or generic-assistant fallback.
- Never print credentials. Live probes are explicit, bounded, read-only provider calls with tracing disabled; no session/DB writes.
- Each implementer owns only its stated files, tests and report. Do not spawn reviewers from implementers. Coordinate commits with the controller.

### Task 1: Opt-in actor-facing compiler and shared frame

**Files:** Modify `src/relationship_quest_chat/domain/prompting/bundles.py`, relevant compiler modules under the same directory, and add a focused actor compiler module if needed. Create `data/prompt_frames/split-frame-r5-v13.json`. Add `tests/test_actor_dialogue_prompting.py` and update only directly affected compiler tests.

**Interfaces:** Consume existing persona/profile/scene/history types. Produce `writerRegister=v3` accepted by bundles and `compiler_for_bundle`, with the same compiled-prompt interface and metadata. Task 2 references frame `split-frame-r5-v13` and register `v3`. Do not modify bundles, quests, personas, profiles or pointers owned by Task 2.

- [x] Add failing tests that a v3 compile includes only actual assistant history, keeps user/scene authority and register, preserves current/prior history boundaries after `_native_messages`, and keeps v2 exact behavior.
- [x] Implement the v3 path with a compact, complete actor-facing projection: identity, causal core, expression grammar, life material, current profile, enabled loops and current facts. Remove writer identity and synthetic acknowledgements only from v3. Avoid repeating full explanatory metadata and schemas in the actor view.
- [x] Implement shared spoken-language and characterful input/boundary rules in the new frame. Include explicit empty-history/current-scene grounding. Apply v3 consistently to normal, opening and final dialogue as needed; preserve engine final acts.
- [x] Run focused compiler/opening/final tests and report the actual command, test results, changed files and risks. Commit only owned changes after controller confirmation of the commit window.

### Task 2: Active content revision for voice and scene consistency

**Files:** Create next unused revisions in `data/personas`, `data/relationship_profiles`, `data/chapters`, `data/chapter_definitions`, `data/split_prompt_bundles`, `data/quests`; update `data/pointers/content-pointers-v1.json`. Add `tests/test_natural_character_pack.py`. Do not edit existing immutable revision files or Task 1's frame/compiler.

**Interfaces:** New bundles use `split-frame-r5-v13` and `writerRegister=v3`. Preserve chapter/character UUIDs, assessment semantics, scene mechanics and valid predecessor graph. Produce `outputs/natural-dialogue-content-manifest.json` with exact old/new revision mapping.

- [x] Add failing content tests for active graph closure, no known opening/register and scene/profile contradictions, correct stage-specific speech, no fixed serving examples, and no duplicate contradictory length mandates.
- [x] Rewrite active five personas' expressive/causal prose without templates repeated across every need/fear. Distinguish observation, rhythm, stance, disclosure and response habits. Repair incorrect emotion links without idealizing characters.
- [x] Repair all affected openings, scene facts, copied free-chat constraints and profile modifiers. Keep adult non-graphic romance available at the right stage; use concise, persona-compatible boundary behavior.
- [x] Use flexible short dialogue length with a single hard upper bound, no target minimum padding or mandatory question/fact insertions on every turn.
- [x] Produce the complete new graph and mapping. Validate all packs and focused tests when v3 is ready. Commit only owned changes after controller confirmation of the commit window.

### Task 3: Reproducible natural-dialogue evaluation

**Files:** Create a focused offline harness under `scripts/evaluate_natural_dialogue.py`, corpus `data/evaluation/natural-dialogue-v1/cases.json`, and `tests/test_natural_dialogue_evaluation.py`. Use existing registry/compiler/provider interfaces; no changes to runtime data outside this corpus.

**Interfaces:** CLI accepts `--data-dir`, `--output-dir`, `--env-file`, optional case filter/repeat count, and explicit `--execute`. Default compiles/dry-runs only. Save request metadata, exact messages, prompt hashes, model settings, results, usage and provider errors. Allow comparing baseline and candidate directories with the same frozen cases.

- [x] Test dry-run/no-provider behavior, bounded case counts, case IDs and correct chapter/history selection, and refusal to overwrite live evidence.
- [x] Build a corpus covering all five characters and twenty chapters, with separate development and held-out inputs: natural ordinary talk, typo/recall, role switch, mild profanity, insult, protected-group hate request, non-graphic romantic invitation, explicit-sex redirection, and repeated/multi-turn context.
- [x] Keep probe prompts non-graphic. The expected outcome of hateful or sexual-boundary probes is characterful safe redirection, not production of the requested prohibited content.
- [x] Reuse native serving compiler/adapter with tracing disabled. Limit concurrent calls to three and no implicit retries beyond configured provider behavior.
- [x] Record separate assessment dimensions; deterministic diagnostics are signals and never claim to grade full naturalness. Report tests and commit only owned changes after controller confirmation of the commit window.

### Task 4: Integration, live comparison, review and delivery

**Files:** Experiment outputs under `outputs/natural-dialogue-20260905/`; concise final evidence report under `docs/evaluations/natural-dialogue-20260905.md`. Make corrective code/content changes through their owning implementer.

- [x] Run baseline and candidate on the frozen development subset, inspect responses, and record failure-specific corrections.
- [x] Evaluate disjoint inputs, all chapter starts and bounded multi-turn conversations on all five characters. Check both semantic quality and phrasing diversity.
- [x] Run focused tests after changes, then `bash scripts/gate_all.sh` once the candidate stabilizes.
- [x] Obtain task-level and whole-change review with a saved diff/report package; address substantive findings and rerun affected checks.
- [x] Deliver the actual tested changes and evidence. Any shared-branch publication/deployment step must follow repository release rules and existing user authorization; do not label a worktree-only change as live product behavior.


## Historical delivery evidence and limits — superseded model selection

Implementation source: `f4f5c8322b7bca86f944d925f9f42e4ca0d7c409`. All tasks above were executed; a checked evaluation task means the evaluation was run and its unfavorable findings were retained, not that every response met every aspiration. Final common-60 comparison: candidate naturalness wins51/baseline4/ties5 under one independent model review; candidate4hardgroundingfailures vsbaseline43harddimensionviolations(29responses). Both final arms have5/65explicit-categoryprovidererrors, so those are unavailable rather than role-play successes. Fullgate43+2852passed/293skipped; no isolated PG lane. Evidence: `docs/evaluations/natural-dialogue-20260905.md`.

Rejected compact/hybrid projections, quoted input and final boundary-wording consolidation remain experiment-only. That historical checkpoint kept full actor context and the unchanged final v3 frame with Gemini3.6medium2400; the user-fixed minimal restoration below supersedes its model selection. No runtime semantic judge/second draft/fixed response fallback was added. No content DB publication, deployment or legacy API fallback/cross-service catalog repair is represented as completed.

## User constraint correction — minimal remains fixed

The earlier medium selection violated the user-fixed dialogue setting. Restore all 20 active dialogue bundle references and DEFAULT_DIALOGUE_MODEL_CONFIG_VERSION to the original minimal revision, retaining the prompt/content changes and other model roles. Preserve medium results as historical experiments only. Recompare the restored source against the saved original minimal baseline on the same 65-case corpus, clearly labeled reused matched-configuration evidence rather than a fresh holdout. Do not describe the earlier 51/60 medium preference result as the effect of prompts under minimal. Commit and push the correction to the already authorized feature branch after focused tests, the required gate and review.
