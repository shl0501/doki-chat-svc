# Chapter Scene Memory Implementation Plan

> **For agentic workers:** Use the scoped implementation briefs from this task. Steps use checkbox (`- [x]`) syntax for tracking.

**Goal:** Keep past chapter dialogue as lossless historical reference and prevent its temporary scene state from being automatically continued in a new chapter.

**Architecture:** Add optional, versioned `context.archivedDialogueReference` to a prompt frame. When present, each prior archive becomes one USER contextual document rendered from its existing `as_dict()` JSON; historical user/assistant roles remain inside quoted data, never actual conversation turns. Preserve old frame behavior when absent. New frame rules distinguish historical events, lasting memories, scene-entry facts and current-chapter developments.

**Tech Stack:** Python 3.12, immutable JSON content, pytest, Gemini native adapter.

**Spec:** User-approved recommendation and the observed cafe-to-lounge sandwich incident summarized in `outputs/chapter-scene-memory-20260907/README.md`.

## Global Constraints

- Raw archive storage, schema, digest, ordering and text remain unchanged.
- Older versioned assets remain byte-identical; activate new frame through new bundle/chapter/quest revisions and selection pointers.
- The optional template requires exactly the placeholder `{archive_json}`; unknown/missing placeholders are rejected.
- Free chat archives can contain repeated chapter UIDs; retain distinct run IDs and chronological archive order.
- Rules must not invent that food was finished or discarded, reset permanent possessions or relationships, or suppress explicit continuation and same-chapter actions.
- No production mutation or automatic alteration of existing run pins. Production server access is currently unavailable.
- Live model validation uses a frozen dry-run and explicit bounded call count; no application user sessions are changed.

## Task 1: Versioned archive reference rendering

**Files:** `domain/prompting/frame.py`, `modular_frames.py`, `actor_dialogue.py`, `split_writer.py`, `split_dialogue.py`, `split_opening.py`, `split_final.py` under `src/relationship_quest_chat/`; dedicated `tests/test_archived_dialogue_reference.py`.

**Interface:** `ContextFrame.archived_dialogue_reference: str | None = None`; JSON key `context.archivedDialogueReference`; `render_prior_chapter_messages(archives, *, reference_template: str | None = None)`; actor evidence receives optional `archive_reference_template`.

- [x] Test JSON round-trip identity, escaped control/marker text, no archived ASSISTANT turns, real current history preserved, distinct repeated-chapter archives, and empty archives.
- [x] Observe targeted failure before production changes.
- [x] Add parser/template support and share rendering for v2/v3 dialogue, opening, final and assessor paths.
- [x] Confirm missing template preserves existing legacy output.
- [x] Run focused parser/provider/prompt tests and obtain independent review.

## Task 2: Scene rules and activation

**Files:** New `data/prompt_frames/split-frame-r5-v28.json`; new versions for currently active split bundles, chapters and quests; active selections; `tests/test_chapter_scene_memory_content.py`.

- [x] Test all active bindings resolve the new reference policy and scene-state inheritance rules; capture failure.
- [x] Copy v27 to a new frame, add reference template and update past-to-current rules.
- [x] Rules retain historical event time/place, lasting relationship facts and explicit continuity; temporary actions and props do not carry automatically.
- [x] Activate via new versions without changing existing assets, persona, model, gates, authoring canon, or assessment scoring semantics.
- [x] Run content, immutable resolution and authoring checks; obtain independent review.

## Task 3: Semantic validation and integration

**Files:** `scripts/evaluate_chapter_scene_memory.py`, `data/evaluation/chapter-scene-memory-v1/cases.json`, evaluation/verification artifacts under `outputs/chapter-scene-memory-20260907/`.

- [x] Record synthetic regression cases derived from the observed sandwich incident, historical recall, explicitly carried object, and within-chapter action.
- [x] Dry-run baseline vs candidate through actual prompt compiler and save request digests and exact model settings.
- [x] Use a bounded live comparison if configured credentials are available; report agent-reviewed outputs and limitations.
- [x] Run serving unit suite and relevant content/eval checks, lint and diff checks.
- [x] Request final independent review, fix actionable findings, and deliver a reviewable branch with deployment limitation stated.


## Completion evidence

Implemented and verified locally on `codex/chapter-scene-memory`. Provider validation was explicitly approved for exactly 36 calls: six cases, baseline/rules-only/candidate, two samples. All 36 completed. The baseline did not reproduce the reported leak; candidate passed targeted checks but had two unsupported-detail responses. See `outputs/chapter-scene-memory-20260907/README.md` and `semantic-review.json` for results and limits. Serving tests: 2,966 passed / 254 skipped; eval package: 908 passed. The later frame-scope guard was verified separately with the dedicated tests. Deployment, DB publication, and old-run repinning are separate from the subsequently requested Git publication.
