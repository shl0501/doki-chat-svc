# Active Character R5 Reauthoring Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Reauthor the four non-Sera active characters to the Park Sera r5 contract, add one DATING/FREE_CHAT video-call chapter to each, and align onboarding and platform sync contracts with trailing FREE_CHAT chapters.

**Architecture:** Preserve immutable content revisions, publish only new ACTIVE quest heads, and keep the first three gated relationship chapters as the platform ledger slots. Validate any trailing FREE_CHAT entries in api-svc without persisting them as platform slots. Character-specific persona, profile, scene, and bundle prose remains in content assets while the shared frame and settlement engine remain unchanged.

**Tech Stack:** Python 3.13, pytest, Pydantic/dataclass content parsers, JSON content assets, Markdown runbooks, uv, Git.

**Spec:** `docs/superpowers/specs/2026-09-04-active-character-r5-reauthoring-design.md`

## Global Constraints

- Use `character-quest-v4`, `chapter-relationship-profile-v2`, and `split-frame-r5-v12` only.
- Keep exactly three gated CHAPTER entries first: STRANGER, ACQUAINTANCE, and FLIRTING.
- Allow zero or more trailing FREE_CHAT entries with DATING stage, null turn limit, null gate, and dialogue-only bundles.
- Create new persona, profile, bundle, definition, quest, and FREE_CHAT asset revisions; never modify an already-published revision in place.
- Point ACTIVE entries only to the new quest revisions; do not add a legacy fallback.
- Preserve all user-owned uncommitted files and stage only task-specific paths.
- Do not change shared frame prose, model configuration, reason codes, or settlement math.
- Write Korean prose as complete sentences with explicit subjects where ambiguity is possible.

---

### Task 1: Teach api-svc chapter sync about trailing FREE_CHAT

**Files:**
- Create: `/Users/johnhuh619/projects/api-svc/tests/services/character/test_chapter_sync.py`
- Modify: `/Users/johnhuh619/projects/api-svc/app/services/character/chapter_sync.py`

**Interfaces:**
- Consumes: chat-svc catalog items containing `number`, `chapterUid`, `mode`, `entryStage`, and nullable `turnLimit`.
- Produces: `ParsedCatalog.main_chapters` for the three platform slots and validated `ParsedCatalog.free_chat_chapters` for trailing chat-only content.

- [ ] **Step 1: Write failing parser tests.**

```python
def test_parse_chapters_accepts_three_main_and_trailing_free_chat():
    parsed = parse_chapters(catalog(main_count=3, free_chat_count=1))
    assert [chapter.number for chapter in parsed.main_chapters] == [1, 2, 3]
    assert [chapter.number for chapter in parsed.free_chat_chapters] == [4]

@pytest.mark.parametrize("field,value", [
    ("mode", "CHAPTER"),
    ("entryStage", "FLIRTING"),
    ("turnLimit", 12),
])
def test_parse_chapters_rejects_invalid_trailing_free_chat(field, value):
    payload = catalog(main_count=3, free_chat_count=1)
    payload["chapters"][3][field] = value
    with pytest.raises(ChapterSyncError):
        parse_chapters(payload)

def test_parse_chapters_rejects_duplicate_uid_across_main_and_free_chat():
    payload = catalog(main_count=3, free_chat_count=1)
    payload["chapters"][3]["chapterUid"] = payload["chapters"][0]["chapterUid"]
    with pytest.raises(ChapterSyncError) as error:
        parse_chapters(payload)
    assert error.value.code == "uid_mismatch"
```

- [ ] **Step 2: Run the parser tests and verify RED.**

Run: `cd /Users/johnhuh619/projects/api-svc && uv run pytest -q tests/services/character/test_chapter_sync.py`

Expected: tests fail because `ParsedCatalog` has only `chapters` and `parse_chapters` requires exactly three items.

- [ ] **Step 3: Split main and FREE_CHAT parsing.**

Implement immutable dataclasses with this shape:

```python
@dataclass(frozen=True)
class ParsedFreeChatChapter:
    number: int
    chapter_uid: UUID

@dataclass(frozen=True)
class ParsedCatalog:
    character_uid: UUID
    main_chapters: list[ParsedChapter]
    free_chat_chapters: list[ParsedFreeChatChapter]
```

Require the first three entries to have `mode == "CHAPTER"`, existing stage order, and positive integer `turnLimit`. Require every trailing entry to have sequential number 4 or greater, `mode == "FREE_CHAT"`, `entryStage == "DATING"`, and `turnLimit is None`. Apply only `main_chapters` in `apply_chapters`.

- [ ] **Step 4: Add an async persistence test.**

```python
async def test_apply_chapters_persists_only_three_platform_slots(db_session, character):
    parsed = parse_chapters(catalog(main_count=3, free_chat_count=2))
    result = await apply_chapters(db_session, character.id, character.character_uid, parsed)
    assert result.synced == 3
    assert [row.number for row in result.chapters] == [1, 2, 3]
```

- [ ] **Step 5: Run focused and repository tests.**

Run: `cd /Users/johnhuh619/projects/api-svc && uv run pytest -q tests/services/character/test_chapter_sync.py tests/test_character_chapter_model.py`

Expected: all focused tests pass.

- [ ] **Step 6: Commit api-svc behavior.**

```bash
cd /Users/johnhuh619/projects/api-svc
git add app/services/character/chapter_sync.py tests/services/character/test_chapter_sync.py
git commit -m "feat(character): validate trailing free chat chapters"
```

### Task 2: Add latest-authoring contract tests before content changes

**Files:**
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/tests/test_pdf_five_character_pack.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/tests/test_free_chat_content.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/tests/test_free_chat_prompt.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/tests/free_chat_contracts.py`

**Interfaces:**
- Consumes: ACTIVE quest pointers and compiled content closure.
- Produces: regression gates for §16.7 persona/profile/bundle structure and five-character FREE_CHAT coverage.

- [ ] **Step 1: Add the expected revision matrix.**

```python
LATEST_REVISIONS = {
    "lee-seoyeon": ("lee-seoyeon-r7", "lee-seoyeon-quest-v11"),
    "lee-haeun": ("lee-haeun-r3", "lee-haeun-quest-v12"),
    "han-somin": ("han-somin-r3", "han-somin-quest-v12"),
    "park-sera": ("park-sera-r5", "park-sera-quest-v15"),
    "seo-jian": ("seo-jian-r4", "seo-jian-quest-v12"),
}
```

- [ ] **Step 2: Add failing §16.7 assertions for non-Sera personas and main chapters.**

Assert that every new non-Sera persona starts with a complete core-tension paragraph, declares idiolect ownership in `voice[0]`, and uses explicit emotion-rule language in every loop. Assert that every new main profile starts `entryPosture[0]` with `이 장면의 상태값은 다음과 같다`. Assert that every main dialogue bundle contains `120~250자`, `400자`, `공개 상한`, and every assessor contains `REASON_CODE_SPLIT` plus `공통 정의보다 우선한다`.

- [ ] **Step 3: Add failing FREE_CHAT matrix assertions.**

```python
FREE_CHAT_EXPECTED = {
    "lee-seoyeon": {"CAFE", "EXHIBITION", "YAJANG"},
    "lee-haeun": {"CAFE", "BOOKSTORE", "HOME"},
    "han-somin": {"CAFE", "PARK", "REHEARSAL_ROOM"},
    "park-sera": {"CLUB", "HOTEL_CAFE", "HOTEL_LOUNGE"},
    "seo-jian": {"LIBRARY", "CAMPUS_STREET", "WALK_HOME"},
}
```

For each ACTIVE quest, assert that the fourth binding is FREE_CHAT, has DATING entry stage, null turn limit, three backgrounds, a profile with DATING stage, and a bundle without assessor or final writer.

- [ ] **Step 4: Run tests and verify RED.**

Run: `cd /Users/johnhuh619/projects/relationship-quest-chat && uv run pytest -q tests/test_pdf_five_character_pack.py tests/test_free_chat_content.py tests/test_free_chat_prompt.py`

Expected: failures name the four missing persona revisions, twelve missing main profile/bundle revisions, and four missing FREE_CHAT bindings.

- [ ] **Step 5: Commit only the failing tests.**

```bash
cd /Users/johnhuh619/projects/relationship-quest-chat
git add tests/test_pdf_five_character_pack.py tests/test_free_chat_content.py tests/test_free_chat_prompt.py tests/free_chat_contracts.py
git commit -m "test(content): require r5 authoring for active characters"
```

### Task 3: Reauthor Lee Seoyeon and her three main chapters

**Files:**
- Create: `data/personas/lee-seoyeon-r7.json`
- Create: `data/relationship_profiles/lee-seoyeon-first-meeting-cafe-r3.json`
- Create: `data/relationship_profiles/lee-seoyeon-first-date-exhibition-r3.json`
- Create: `data/relationship_profiles/lee-seoyeon-some-date-yajang-r3.json`
- Create: `data/split_prompt_bundles/lee-seoyeon-first-meeting-cafe-r6.json`
- Create: `data/split_prompt_bundles/lee-seoyeon-first-date-exhibition-r6.json`
- Create: `data/split_prompt_bundles/lee-seoyeon-some-date-yajang-r6.json`
- Create: `data/chapter_definitions/lee-seoyeon-first-meeting-cafe-v8.json`
- Create: `data/chapter_definitions/lee-seoyeon-first-date-exhibition-v8.json`
- Create: `data/chapter_definitions/lee-seoyeon-some-date-yajang-v8.json`

**Interfaces:**
- Consumes: the Lee Seoyeon r6 identity/canon and current scene assets.
- Produces: r7 persona and three §16.7-compliant main chapter closures.

- [ ] **Step 1: Copy current immutable assets to the declared new revisions and update internal revision fields.**
- [ ] **Step 2: Rewrite the persona around Seoyeon's core tension: she gives careful, nonjudgmental attention; rejection makes that attention feel like a failed reading of the person; she responds by withholding conclusions and over-verifying; firm specificity brings relief and attraction together.**
- [ ] **Step 3: Preserve six functional loops but rewrite every trigger, appraisal, approach, defense, and flip in the emotion-rule form with a non-trigger sentence.**
- [ ] **Step 4: Give the three profiles scene variables based on observation confidence, public exposure, and accumulated fatigue, while preserving POLITE/FLEXIBLE/CASUAL speech levels.**
- [ ] **Step 5: Add 400-character dialogue budgets, disclosure ordering, stop rules, and scene-local assessor classifications to all three bundles.**
- [ ] **Step 6: Point each v8 definition at the matching r6 bundle and leave existing scene assets unchanged.**
- [ ] **Step 7: Run the Lee Seoyeon subset of the authoring tests and `pack-validate` through a temporary quest fixture.**

### Task 4: Reauthor Lee Haeun and her three main chapters

**Files:**
- Create: `data/personas/lee-haeun-r3.json`
- Create: `data/relationship_profiles/lee-haeun-reunion-cafe-r3.json`
- Create: `data/relationship_profiles/lee-haeun-date-bookstore-r3.json`
- Create: `data/relationship_profiles/lee-haeun-date-home-r3.json`
- Create: `data/split_prompt_bundles/lee-haeun-reunion-cafe-r7.json`
- Create: `data/split_prompt_bundles/lee-haeun-date-bookstore-r6.json`
- Create: `data/split_prompt_bundles/lee-haeun-date-home-r6.json`
- Create: `data/chapter_definitions/lee-haeun-reunion-cafe-v9.json`
- Create: `data/chapter_definitions/lee-haeun-date-bookstore-v8.json`
- Create: `data/chapter_definitions/lee-haeun-date-home-v8.json`

**Interfaces:**
- Consumes: Lee Haeun r2 identity/canon and current scene assets.
- Produces: r3 persona and three §16.7-compliant main chapter closures.

- [ ] **Step 1: Copy current assets to new revisions and update internal IDs.**
- [ ] **Step 2: Rewrite the persona around Haeun's core tension: she gives continuity through remembered details; rejection makes the past feel erased; she responds by treating memory as present consent; a clear separation of past value and current choice brings grief and trust together.**
- [ ] **Step 3: Keep all seven existing causal functions while converting loop language and adding non-trigger boundaries.**
- [ ] **Step 4: Use memory recency, artifact presence, and explicit present consent as the three profiles' scene variables.**
- [ ] **Step 5: Add response budgets, disclosure sequencing, artifact-control withdrawal conditions, and reason-code split tables to all three bundles.**
- [ ] **Step 6: Point the new definitions at the new bundles and verify the Haeun content closure.**

### Task 5: Reauthor Han Somin and her three main chapters

**Files:**
- Create: `data/personas/han-somin-r3.json`
- Create: `data/relationship_profiles/han-somin-first-meeting-cafe-r3.json`
- Create: `data/relationship_profiles/han-somin-date-park-r3.json`
- Create: `data/relationship_profiles/han-somin-date-rehearsal-room-r3.json`
- Create: `data/split_prompt_bundles/han-somin-first-meeting-cafe-r7.json`
- Create: `data/split_prompt_bundles/han-somin-date-park-r6.json`
- Create: `data/split_prompt_bundles/han-somin-date-rehearsal-room-r6.json`
- Create: `data/chapter_definitions/han-somin-first-meeting-cafe-v9.json`
- Create: `data/chapter_definitions/han-somin-date-park-v8.json`
- Create: `data/chapter_definitions/han-somin-date-rehearsal-room-v8.json`

**Interfaces:**
- Consumes: Han Somin r2 identity/canon and current scene assets.
- Produces: r3 persona and three §16.7-compliant main chapter closures.

- [ ] **Step 1: Copy current assets to new revisions and update internal IDs.**
- [ ] **Step 2: Rewrite the persona around Somin's core tension: she gives unmistakable emotional energy; a quiet response feels like unequal importance; she asks for visible matching; steady low-volume action brings embarrassment and security together.**
- [ ] **Step 3: Preserve the five existing loops and add a distinct screening loop only if the first-meeting behavior cannot be represented without overloading attraction.**
- [ ] **Step 4: Use performance arousal, visible response strength, and recent withdrawal as profile scene variables.**
- [ ] **Step 5: Add response budgets, one-request withdrawal conditions, disclosure ordering, and reason-code split tables to all three bundles.**
- [ ] **Step 6: Point the new definitions at the new bundles and verify the Somin content closure.**

### Task 6: Reauthor Seo Jian and her three main chapters

**Files:**
- Create: `data/personas/seo-jian-r4.json`
- Create: `data/relationship_profiles/seo-jian-study-library-r3.json`
- Create: `data/relationship_profiles/seo-jian-walk-campus-street-r3.json`
- Create: `data/relationship_profiles/seo-jian-date-walk-home-r3.json`
- Create: `data/split_prompt_bundles/seo-jian-study-library-r7.json`
- Create: `data/split_prompt_bundles/seo-jian-walk-campus-street-r7.json`
- Create: `data/split_prompt_bundles/seo-jian-date-walk-home-r7.json`
- Create: `data/chapter_definitions/seo-jian-study-library-v9.json`
- Create: `data/chapter_definitions/seo-jian-walk-campus-street-v9.json`
- Create: `data/chapter_definitions/seo-jian-date-walk-home-v9.json`

**Interfaces:**
- Consumes: Seo Jian r3 identity/canon and current scene assets.
- Produces: r4 persona and three §16.7-compliant main chapter closures.

- [ ] **Step 1: Copy current assets to new revisions and update internal IDs.**
- [ ] **Step 2: Rewrite the persona around Jian's core tension: she offers precise accountability before others can judge her; rejection makes a mistake feel like a final verdict; she expands the charge against herself; proportionate responsibility brings shame and playful relief together.**
- [ ] **Step 3: Preserve the five loops, convert them to emotion rules, and distinguish accountability from rescue refusal in every trigger.**
- [ ] **Step 4: Use task pressure, audience exposure, and unresolved-error state as profile scene variables.**
- [ ] **Step 5: Replace the old 500-character local guard with the common 400-character budget, disclosure sequencing, and chapter-local classification tables.**
- [ ] **Step 6: Point the new definitions at the new bundles and verify the Jian content closure.**

### Task 7: Add four character-specific FREE_CHAT chapters and promote quests

**Files:**
- Create: `data/chapter_definitions/{lee-seoyeon,lee-haeun,han-somin,seo-jian}-video-call-v1.json`
- Create: `data/relationship_profiles/{lee-seoyeon,lee-haeun,han-somin,seo-jian}-video-call-r1.json`
- Create: `data/split_prompt_bundles/{lee-seoyeon,lee-haeun,han-somin,seo-jian}-video-call-r1.json`
- Create: twelve files under `data/chapters/` for the background matrices below.
- Create: `data/quests/lee-seoyeon-quest-v11.json`
- Create: `data/quests/lee-haeun-quest-v12.json`
- Create: `data/quests/han-somin-quest-v12.json`
- Create: `data/quests/seo-jian-quest-v12.json`
- Modify: `data/pointers/content-pointers-v1.json`
- Modify: `scripts/free_chat_dry_run.py`

**Interfaces:**
- Consumes: the four new personas and main chapter definitions.
- Produces: four ACTIVE quest closures with a trailing DATING/FREE_CHAT binding.

- [ ] **Step 1: Assign fixed FREE_CHAT UUIDs.**

```text
Lee Seoyeon: 0a7c5ad6-a7a4-42aa-b1a7-f582ee0d6afa
Lee Haeun:   ca9ccf9d-bdf1-428c-b010-9bf2728c06ba
Han Somin:   754c4f04-d557-4b10-a025-9550766b57e7
Seo Jian:    9780c8c6-9beb-4ed8-af13-1bc067105012
```

- [ ] **Step 2: Author three place-only background assets per character.**

```text
Lee Seoyeon: CAFE, EXHIBITION, YAJANG
Lee Haeun: CAFE, BOOKSTORE, HOME
Han Somin: CAFE, PARK, REHEARSAL_ROOM
Seo Jian: LIBRARY, CAMPUS_STREET, WALK_HOME
```

Each asset states that the character is at that location on a video call, the user is elsewhere, and no unspoken user location or action is invented. Keep `relationshipCanon` and `activityCandidates` empty.

- [ ] **Step 3: Author four DATING profiles.**

Keep each character's personal language, allow direct affection and proactive plans, preserve the primary flaw in a bounded form, and require immediate release when the user ends the call. Enable every persona loop and provide DATING-specific modifiers.

- [ ] **Step 4: Author four dialogue-only bundles.**

Use `split-frame-r5-v12`, character-specific background boundaries, 1–4 sentences, 120–250 target characters, 400 maximum characters, and no assessor or final writer. Include `freeChatTurnBlock` and `freeChatOpeningBlock` matching Park Sera's wire structure.

- [ ] **Step 5: Author the four definitions and quest revisions.**

Use `runtime.mode=FREE_CHAT`, DATING entry/target, null settlement fields, and the third background as default. Bind new main definitions/profiles first and the FREE_CHAT binding fourth. Update only the four corresponding ACTIVE pointer revisions.

- [ ] **Step 6: Generalize the dry-run harness.**

Add `--character {lee-seoyeon,lee-haeun,han-somin,park-sera,seo-jian}` and derive character UID, video-call UID, backgrounds, and default user scripts from a static mapping. Keep Park Sera as the default to preserve existing command behavior.

- [ ] **Step 7: Run FREE_CHAT content and prompt tests until GREEN.**

Run: `uv run pytest -q tests/test_free_chat_content.py tests/test_free_chat_prompt.py tests/test_free_chat_bundle.py tests/test_free_chat_catalog.py`

- [ ] **Step 8: Commit the four complete character closures.**

Stage only the new data files, four pointer line changes, harness, and related tests.

### Task 8: Align onboarding documentation in all three repositories

**Files:**
- Modify: `/Users/johnhuh619/projects/backoffice/docs/runbooks/character-onboarding.md`
- Modify: `/Users/johnhuh619/projects/backoffice/docs/contracts/character-apis.md`
- Modify: `/Users/johnhuh619/projects/api-svc/docs/character-onboarding.md`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/docs/runbooks/agent-character-onboarding.md`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/docs/character-authoring/r5-templates/README.md`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/docs/content/prompt-authoring-guide.md`

**Interfaces:**
- Consumes: implemented loader and api-svc sync behavior.
- Produces: one consistent operator contract for v4, three platform slots, and trailing FREE_CHAT content.

- [ ] **Step 1: Replace backoffice v3 examples with v4 and document trailing FREE_CHAT.**
- [ ] **Step 2: State that `synced: 3` counts platform progression slots while trailing FREE_CHAT is validated but not persisted in `character_chapter`.**
- [ ] **Step 3: Change the chat-svc runbook's “11 files” wording to “11-file minimum main pack” and add the FREE_CHAT asset formula.**
- [ ] **Step 4: Reconcile prompt ownership so persona, profile, asset, bundle, and frame have one owner each.**
- [ ] **Step 5: Add the §16.7 checklist and provider validation matrix to the R5 template guide.**
- [ ] **Step 6: Run Markdown link and repository documentation checks.**

Run in api-svc:

```bash
python scripts/llmwiki validate
python scripts/sync-agent-skills --check
```

- [ ] **Step 7: Commit documentation separately in each repository.**

### Task 9: Freeze served wire and run deterministic verification

**Files:**
- Modify: `tests/fixtures/prompt_hashes/served-wire.json`
- Modify only if required by intentional test coverage: `tests/content_contracts.py`, `tests/free_chat_contracts.py`

**Interfaces:**
- Consumes: all five ACTIVE quest closures.
- Produces: deterministic evidence that the release compiles and serves the intended new prompt wire.

- [ ] **Step 1: Run all five pack validations.**

```bash
for q in lee-seoyeon-quest-v11 lee-haeun-quest-v12 han-somin-quest-v12 park-sera-quest-v15 seo-jian-quest-v12; do
  uv run relationship-quest-content pack-validate --data-dir data --quest "$q"
done
```

- [ ] **Step 2: Run prompt and FREE_CHAT tests.**

Run: `uv run pytest -q tests/test_pdf_five_character_pack.py tests/test_pdf_five_character_live.py tests/test_free_chat_content.py tests/test_free_chat_prompt.py tests/test_free_chat_bundle.py tests/test_free_chat_catalog.py`

- [ ] **Step 3: Freeze intentional served-wire changes.**

Run: `uv run python scripts/freeze_served_wire.py`

- [ ] **Step 4: Run the serving gate.**

Run: `scripts/gate_serving.sh`

- [ ] **Step 5: Run api-svc tests and checks.**

Run: `cd /Users/johnhuh619/projects/api-svc && uv run pytest -q && python scripts/llmwiki validate && python scripts/sync-agent-skills --check`

- [ ] **Step 6: Verify worktree scope.**

Run `git status --short` and `git diff --check` in all three repositories. Confirm that the pre-existing modified generation-pipeline spec and unrelated untracked files remain unstaged.

### Task 10: Run provider gates and record evidence

**Files:**
- Create: `docs/evaluations/active-character-r5-live-20260904.md`
- Create: `docs/evaluations/active-character-free-chat-live-20260904.md`
- Runtime artifacts only: `_workspace/active-character-r5-live-*`, `_workspace/active-character-free-chat-*`

**Interfaces:**
- Consumes: deterministic-green ACTIVE content.
- Produces: two consecutive main-journey passes per reauthored character and three-background FREE_CHAT evidence per character.

- [ ] **Step 1: Run each reauthored main journey once.**

```bash
uv run python scripts/pdf_five_character_live.py \
  --confirm-live-provider \
  --output-dir _workspace/active-character-r5-live-rep1 \
  --characters lee-seoyeon lee-haeun han-somin seo-jian
```

- [ ] **Step 2: Classify failures by first owner and revise only that owner.**

Use `generation contract violation`, `settlement evidence shortage`, or `predecessor failure`. Inspect `_workspace/.../assessments/*.json` before changing dialogue prose for settlement failures.

- [ ] **Step 3: Repeat until two consecutive complete passes are recorded.**

Use new output directories `rep2`, `rep3`, and later as needed. A failed run resets the consecutive-pass count for that character.

- [ ] **Step 4: Run every FREE_CHAT background with default and no-proposal scripts.**

```bash
for character in lee-seoyeon lee-haeun han-somin seo-jian; do
  for background in $(uv run python scripts/free_chat_dry_run.py --character "$character" --list-backgrounds); do
    uv run python scripts/free_chat_dry_run.py --live --character "$character" --background "$background" --user-script default
    uv run python scripts/free_chat_dry_run.py --live --character "$character" --background "$background" --user-script no-proposal
  done
done
```

- [ ] **Step 5: Write evaluation reports with exact pass/failure counts, known limitations, prompt revisions, and artifact paths.**

- [ ] **Step 6: Re-run deterministic gates after any provider-driven revision.**

- [ ] **Step 7: Commit evaluation reports and final intentional revisions.**

### Task 11: Final verification and handoff

**Files:**
- Review only: every task-specific changed path in all three repositories.

**Interfaces:**
- Consumes: committed implementation and live evidence.
- Produces: a concise handoff with repository commits, test counts, provider results, and any remaining external deployment step.

- [ ] **Step 1: Run final complete verification in relationship-quest-chat.**

Run: `scripts/gate_serving.sh && uv run pytest -q`

- [ ] **Step 2: Run final complete verification in api-svc.**

Run: `uv run pytest -q && python scripts/llmwiki validate && python scripts/sync-agent-skills --check`

- [ ] **Step 3: Run backoffice documentation checks available in its package configuration.**

- [ ] **Step 4: Confirm no user-owned changes were staged or committed.**

- [ ] **Step 5: Report that deployment requires rebuilding the content DB and publishing only the new ACTIVE release; do not add a legacy migration or fallback.**
