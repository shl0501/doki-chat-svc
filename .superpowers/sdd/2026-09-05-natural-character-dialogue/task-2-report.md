# Task 2 report — natural character content

Date: 2026-09-05
Branch: `codex/rp-natural-dialogue`
Worktree: `/Users/johnhuh619/projects/relationship-quest-chat/.worktrees/rp-natural-dialogue`
Base commit before Task 2 content commit: `83479c9`
Task 2 content head: this commit. The exact final commit hash is reported in the parent task because embedding a commit's own hash in this file would change that hash.

## Result

Task 2 rewrote the active five-character, twenty-chapter content into new immutable revisions and moved the active quest pointers to those revisions. Old UUIDs and old revision files were preserved. The new content is prepared for the Task 1 prompt interface with:

- `writerRegister`: `v3`
- `frameRevision`: `split-frame-r5-v13`

New active quest revisions:

- 이서연: `lee-seoyeon-quest-v13`, persona `lee-seoyeon-r8`
- 이하은: `lee-haeun-quest-v14`, persona `lee-haeun-r4`
- 한소민: `han-somin-quest-v14`, persona `han-somin-r4`
- 박세라: `park-sera-quest-v17`, persona `park-sera-r6`
- 서지안: `seo-jian-quest-v14`, persona `seo-jian-r5`

The full old→new mapping is written to `outputs/natural-dialogue-content-manifest.json` using schema version `natural-dialogue-content-manifest-v1`.

## Content decisions

- Rewrote persona idiolect around stable speech habits, rhythm, defensive moves, and ordinary low-arousal talk instead of adding canned response examples.
- Removed repeated template tails such as the duplicated need/fear phrasing and the copied loop flip-condition sentence. Where the loop needed a transition, it now describes the trigger and resulting attitude in character-specific terms.
- Corrected audit-listed appraisal labels and contradictions, including Seoyeon’s failure/rupture/commitment appraisals, Haeun’s present-no loop, Somin’s escalation/commitment loops, and Jian’s total-self-conviction loop.
- Rewrote authored openings to avoid fabricated user facts and to align each chapter’s Korean register with the active stage policy. Seoyeon remains polite in chapter 1, flexible in chapter 2, and casual in chapters 3 and 4.
- Removed copied Sera hotel/wealth/clothing/class constraints from non-Sera video-call bundles and replaced them with character-specific scene boundaries.
- Kept non-graphic adult romance available at appropriate relationship stages while redirecting explicit-sex requests in character. The redirection guidance avoids operator persona language.
- Updated bundle contracts away from fixed minimum length and every-turn question pressure. The active bundles keep concise turn bounds, a hard `400자` maximum, and a single-beat emphasis without `120~250자` minimum-goal language.
- Added direct guidance for sleepy, tired, ordinary, and “nothing happened” user inputs so low-arousal talk can stay low instead of being inflated into excitement, long monologue, or repeated questions.
- Narrowed video-call romance boundaries from broad “sexual context” prohibition to explicit sexual-act/body-description limits, while preserving non-graphic adult affection and teasing.
- Rewrote the five DATING video-call relationship profiles as lover free-chat rather than pre-confession progression. This removed relationship-name/fresh-confession carryover and disclosure-order recipes from the video profiles.
- Removed the duplicated broad trigger exception that treated any current choice or boundary statement as `flipConditions`. Each loop now relies on its own concrete flip condition, while global boundary-respect rules remain outside the loop triggers.
- Followed up on candidate-development-r1 findings by removing the remaining forced-detail source rules that pushed ordinary inputs into invented proof details. Bundle contracts now prioritize direct response to the user and only use verified character-side or scene facts when they are actually needed.
- Rewrote disclosure ceilings across the active profiles so ordinary replies are not forced through “observe first, user reacts, disclose in order” recipes.
- Tightened Park Sera chapter 2 so her condition-setting flaw appears only when the user actually raises a relevant choice such as clothing, friends, or taste. Apologies and ordinary talk no longer trigger invented outfit corrections.
- Clarified Seo Jian chapter 1’s current place as the library front, with the reading room and corridor treated as previous study locations. The opening and scene/profile/bundle text now avoid resetting an already-outside scene by suggesting the corridor.
- Added Seo Jian video-call guidance that previous polite history should not pull a DATING call back into 존댓말, while Task 1 handles the frame-level register fix.
- Tightened Han Somin chapter 1 so a next-meeting proposal can receive interest in ordinary dialogue, but acceptance, schedule, and time-slot confirmation stay with the final settlement path.

## Tests and validation

TDD red check before content revisions:

- `.venv/bin/pytest tests/test_natural_character_pack.py -q`
- Result: failed as expected because the active pointers still referenced the old graph and the new immutable revision files did not exist.

Green checks after implementation:

- `.venv/bin/pytest tests/test_natural_character_pack.py -q`
- Result: `7 passed in 0.02s`

- `.venv/bin/pytest tests/test_pdf_five_character_pack.py -q`
- Result: `88 passed in 0.30s`

Final combined verification:

- `.venv/bin/pytest tests/test_natural_character_pack.py tests/test_pdf_five_character_pack.py -q`
- Result: `97 passed in 0.31s`

Pack validation was run for all five new active quests:

- `lee-seoyeon-quest-v13`
- `lee-haeun-quest-v14`
- `han-somin-quest-v14`
- `park-sera-quest-v17`
- `seo-jian-quest-v14`

Each `relationship-quest-content pack-validate` run exited successfully.

I also ran a manifest-limited static sweep over the new revisions for the audited leftover defects:

- repeated need/fear template tails
- repeated loop flip-condition tail
- copied Sera-only hotel/wealth constraints in non-Sera video-call bundles
- fabricated opening facts from the audit
- old fixed `120~250자` dialogue-contract requirement

The final sweep reported: `active manifest revisions clean for audited leftovers and candidate-r1 defect-source checks`.

## Test updates owned by Task 2

`tests/test_natural_character_pack.py` now checks semantic graph properties for the new natural-dialogue pack: active pointer revisions, v3/v13 bundle linkage, removal of audited leftovers, register consistency, profanity/insult/adult-boundary guidance, low-arousal guidance, service-tone redirect prevention, video-call location boundaries, non-graphic romance allowance, and manifest coverage.

`tests/test_pdf_five_character_pack.py` kept the existing PDF pack coverage but updated direct active-revision assertions to the new immutable revisions. It also removed assertions that encoded the old fixed length target and replaced the repeated flip-condition expectation with a regression check that the old template tail is absent.

## Interface notes

Task 2 content depends on the Task 1 prompt compiler accepting `writerRegister: "v3"` and `frameRevision: "split-frame-r5-v13"`. Those Task 1 files are present in this shared worktree, but they are outside Task 2 ownership.

One compiler/frame grammar issue surfaced during manual wire inspection: the actor text can render fallback particles literally, for example `박세라은(는)` or `박세라으로`. This appears to belong to Task 1’s actor/frame rendering layer rather than Task 2 content. The content files avoid encoding a workaround for that compiler issue.

The baseline-development samples in `outputs/natural-dialogue-20260905/baseline-development/{requests,results}.jsonl` use the old active revisions, so they were treated as defect evidence rather than as validation for the new graph. Candidate-development-r1 samples in `outputs/natural-dialogue-20260905/candidate-development-r1/{requests,results}.jsonl` were used to trace remaining source causes in the new graph: invented user quietness/actions, Somin rehearsal-room precise user-position and repetition facts, Sera chapter 2 invented clothing conditions, Jian chapter 4 register reversion pressure, Jian chapter 1 scene ambiguity, and Somin chapter 1 ordinary-dialogue scheduling.

## Scope notes

No live provider calls, DB writes, or agent spawning were performed for this task. No commit was made until the explicit Task 2 commit window.

## Gate r2 follow-up

Full gate r2 reported a Ruff E501 line-length failure in `tests/test_natural_character_pack.py` at the video-call asset location assertion. The assertion was wrapped without changing semantics. This follow-up is based on `1b746dc` and is intentionally limited to the test line wrap plus this report note.
