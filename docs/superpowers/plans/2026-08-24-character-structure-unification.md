# Character Structure Unification Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Serve Han Seoyun and Wang Dagyeong through one validated PersonaSpecV5/Profile/prompt-frame structure and reject future active characters that diverge from it.

**Architecture:** Keep each character's existing PersonaSpecV5 and chapter Relationship Profiles as the content owners; do not manufacture duplicate revisions when their schema already matches. Promote the validated character-agnostic frame as an immutable content revision, use the existing content bump command to reissue all six served bundles/chapters/quests atomically, and enforce one active frame revision during content-tree validation.

**Tech Stack:** Python 3.12, pytest, JSON content registry, `relationship-quest-content bump`, served-wire snapshots

**Spec:** `docs/character-authoring/research-grounded-persona-writer-standard-v1.md`

## Global Constraints

- Preserve the existing normal-turn topology: one dialogue call and one assessment call; no new runtime model call.
- Keep PersonaSpecV5 as stable character core and chapter Relationship Profiles as stage-specific delta owners.
- Use one character-agnostic prompt frame for all six active chapters; no character names or scene nouns in the frame.
- Never mutate an already published content revision; create immutable revisions through the content bump command.
- Existing in-flight runs retain their pinned revisions; pointer changes affect only new runs.

---

### Task 1: Active-frame authoring gate

**Files:**
- Modify: `src/relationship_quest_chat/content_cli/loader.py`
- Modify: `tests/test_content_bump.py`

**Interfaces:**
- Consumes: `LoadedTree`, active quest pointers, `ResolvedChapterContent.prompt_frame.revision`
- Produces: `validate_tree(tree)` rejection when active quest chapters reference more than one frame revision

- [ ] Add a fixture mutation that gives one active quest chapter a distinct valid frame and assert `validate_tree` raises `ContentLoadError` naming the conflicting revisions.
- [ ] Run the focused test and verify RED.
- [ ] Extend `_validate_active_quest_packs` to collect every active chapter's effective frame revision and reject a cardinality greater than one.
- [ ] Run focused loader/bump tests and verify GREEN.

### Task 2: Promote the validated shared frame and atomically bump served content

**Files:**
- Create: `data/prompt_frames/split-frame-r5-v7.json`
- Create through bump: six `data/split_prompt_bundles/*.json` revisions
- Create through bump: six `data/chapter_definitions/*.json` revisions
- Create through bump: `data/quests/han-seoyun-quest-v7.json`
- Create through bump: `data/quests/wang-dagyeong-quest-v8.json`
- Modify through bump: `data/pointers/content-pointers-v1.json`

**Interfaces:**
- Consumes: validated candidate frame `split-frame-r5-v7`, existing active quest bindings
- Produces: both active characters and all six chapters pinned to `split-frame-r5-v7`

- [ ] Copy the byte-validated candidate frame into the immutable data registry and verify it contains no character-specific names or scene terms.
- [ ] Run `uv run relationship-quest-content bump --data-dir data --frame split-frame-r5-v7` and inspect that it plans six bundles, six chapter definitions, two quests, and two quest pointer updates.
- [ ] Re-run with `--write` and validate the complete data tree.
- [ ] Assert both active quests resolve three chapters and every chapter resolves frame `split-frame-r5-v7`.

### Task 3: Freeze and verify the served wire

**Files:**
- Modify: `tests/fixtures/prompt_hashes/served-wire.json`

**Interfaces:**
- Consumes: newly active quest revisions and compiled prompt wires
- Produces: reviewable byte-level prompt snapshot for all served roles

- [ ] Run `scripts/gate_serving.sh` and confirm only the intentional served-wire snapshot mismatch fails.
- [ ] Run `uv run python scripts/freeze_served_wire.py` to regenerate the fixture.
- [ ] Re-run `scripts/gate_serving.sh` and the full pytest suite.

### Task 4: Han Seoyun three-chapter live smoke and release handoff

**Files:**
- Create: `outputs/han-seoyun-shared-frame-v7-live-smoke-20260824.md`

**Interfaces:**
- Consumes: active Han Seoyun quest resolved from the new pointer
- Produces: one live dialogue/assessment smoke per relationship stage and a deployment decision record

- [ ] Run one representative normal turn through the full `PipelineFactory` for FIRST_MEETING_CAFE, FIRST_DATE_MUSICAL, and SOME_DATE_YAJANG.
- [ ] Record persona/profile/frame revisions, dialogue, repair count, validator codes, and whether stage voice/ceiling remained intact.
- [ ] Run `scripts/gate_all.sh` and confirm the content publish dry path and application suites pass.
- [ ] Commit only this worktree's migration, gate, snapshots, and report; do not include files from the dirty main checkout.
