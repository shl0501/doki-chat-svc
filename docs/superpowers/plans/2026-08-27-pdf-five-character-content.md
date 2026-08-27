# PDF Canonical Five-Character Content Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Publish five PDF-canonical character packs, each with one persona and three authored chapters, whose settlement depends only on positive evidence count and reason diversity.

**Architecture:** Keep authored content immutable and Git-owned. Each new quest-v2 revision pins a character-specific persona, three chapter assets, three relationship profiles, three split prompt bundles, and three chapter definitions; active quest pointers move from the legacy three-character catalog to the new five-character catalog. The existing settlement-only finalize runtime remains unchanged, while the new definitions remove topic and activity prerequisites and use the common `4 positive / 2 distinct reasons / no terminal blocker` gate.

**Tech Stack:** Python 3.12, JSON content registry, pytest, `relationship-quest-content` validation/publish CLI, PostgreSQL content registry.

**Spec:** `docs/superpowers/specs/2026-08-27-pdf-canonical-five-character-pack-design.md`

## Global Constraints

- The attached PDF remains canonical for names, visual concepts, relationship setup, and chapter locations.
- Character IDs are exactly `lee-seoyeon`, `lee-haeun`, `han-somin`, `park-sera`, and `seo-jian`.
- Persona revisions are exactly `lee-seoyeon-r6`, `lee-haeun-r2`, `han-somin-r2`, `park-sera-r2`, and `seo-jian-r2`.
- Every quest contains exactly three chapters ordered `STRANGER -> ACQUAINTANCE -> FLIRTING`.
- Every new gate uses `minPositiveMeaningful=4`, `minDistinctReasons=2`, `requiredReasonCode=null`, `prerequisiteKind=null`, and `prerequisiteActivityRevision=null`.
- Activities and places are scene facts only; no new `ObjectiveActivity`, `TopicActivity`, terminal router, or relationship stage is added.
- Settlement-only finalize adds no synthetic user or character terminal dialogue.
- Donor persona/profile files and all already-published revisions remain byte-unchanged for pinned runs.
- The active quest catalog contains only the new five characters after pointer promotion; legacy quest revisions remain present but retired.
- Do not edit the unrelated dirty file `packages/relationship-quest-eval/src/relationship_quest_eval/golden_conversation.py` or untracked workspace artifacts.

## Content Revision Matrix

The following names are fixed for every implementation task.

| Character | Quest | Persona | Chapters, in order |
|---|---|---|---|
| 이서연 | `lee-seoyeon-quest-v1` | `lee-seoyeon-r6` | `LEE_SEOYEON_FIRST_MEETING_CAFE`, `LEE_SEOYEON_FIRST_DATE_EXHIBITION`, `LEE_SEOYEON_SOME_DATE_YAJANG` |
| 이하은 | `lee-haeun-quest-v1` | `lee-haeun-r2` | `LEE_HAEUN_REUNION_CAFE`, `LEE_HAEUN_DATE_BOOKSTORE`, `LEE_HAEUN_DATE_HOME` |
| 한소민 | `han-somin-quest-v1` | `han-somin-r2` | `HAN_SOMIN_FIRST_MEETING_CAFE`, `HAN_SOMIN_DATE_PARK`, `HAN_SOMIN_DATE_REHEARSAL_ROOM` |
| 박세라 | `park-sera-quest-v1` | `park-sera-r2` | `PARK_SERA_FIRST_MEETING_CLUB`, `PARK_SERA_DATE_HOTEL_CAFE`, `PARK_SERA_DATE_HOTEL_LOUNGE` |
| 서지안 | `seo-jian-quest-v1` | `seo-jian-r2` | `SEO_JIAN_STUDY_LIBRARY`, `SEO_JIAN_WALK_CAMPUS_STREET`, `SEO_JIAN_DATE_WALK_HOME` |

For a chapter stem such as `lee-seoyeon-first-meeting-cafe`, use these exact revisions:

- chapter asset: `<stem>-context-r1` in `data/chapters/`;
- relationship profile: `<stem>-r1` in `data/relationship_profiles/`;
- split prompt bundle: `<stem>-r1` in `data/split_prompt_bundles/`;
- chapter definition: `<stem>-v1` in `data/chapter_definitions/`.

All new bundles pin `split-frame-r5-v8`, `dialogue-gemini-3-6-flash-native-minimal-v1`, `assessor-gemini-3-6-flash-low-v1`, and `final-dialogue-gemini-3-6-flash-minimal-v1`. Final-dialogue blocks remain schema-compatible but are not called by settlement-only finalize.

---

### Task 1: Add the Five-Pack Contract Test

**Files:**
- Create: `tests/test_pdf_five_character_pack.py`
- Modify: `tests/test_quest_assets.py`

**Interfaces:**
- Consumes: `FileContentSource`, `quest_for_character`, `resolve_quest_chapter`, `resolve_persona_v5`, and `validate_tree(load_data_tree(DATA))`.
- Produces: `PDF_CHARACTERS`, the shared expected matrix used to validate each content task and the final active catalog.

- [ ] **Step 1: Write the failing matrix and gate tests**

Create `tests/test_pdf_five_character_pack.py` with the exact character IDs, display names, persona revisions, chapter IDs, entry stages, target stages, and donor-forbidden strings. The central gate assertion must be:

```python
@pytest.mark.parametrize("character", PDF_CHARACTERS, ids=lambda row: row.character_id)
def test_pdf_character_pack_has_three_evidence_only_chapters(character):
    quest = quest_for_character(SOURCE, character.character_id)
    assert quest.persona_revision == character.persona_revision
    assert tuple(binding.chapter_id for binding in quest.chapters) == character.chapter_ids

    for index, chapter_id in enumerate(character.chapter_ids):
        content = resolve_quest_chapter(SOURCE, quest, chapter_id)
        gate = content.contract.gate_table
        assert content.contract.entry_stage is character.entry_stages[index]
        assert content.contract.target_stage is character.target_stages[index]
        assert gate.prerequisite_kind is None
        assert gate.prerequisite_activity is None
        assert gate.min_positive_meaningful == 4
        assert gate.min_distinct_reasons == 2
        assert gate.required_reason_code is None
        assert content.contract.objective_activity is None
```

Also assert persona display name, age, occupation, and that serialized persona/chapter text contains none of the donor-only names or occupations listed below:

```python
FORBIDDEN_DONOR_COPY = {
    "lee-seoyeon": ("한서윤", "뮤지컬"),
    "lee-haeun": ("홍세아", "철도 유실물센터"),
    "han-somin": ("신라희", "조명 프로그래머"),
    "park-sera": ("왕다경", "감사팀 회계사"),
    "seo-jian": ("문해원", "동물병원 야간 접수보조"),
}
```

- [ ] **Step 2: Run the new tests to verify they fail**

Run: `uv run pytest -q tests/test_pdf_five_character_pack.py`

Expected: FAIL because the five active quest pointers and revisions do not exist.

- [ ] **Step 3: Replace legacy active-catalog expectations**

Modify `tests/test_quest_assets.py::test_catalog_order_is_deterministic` to expect:

```python
[
    "lee-seoyeon",
    "lee-haeun",
    "han-somin",
    "park-sera",
    "seo-jian",
]
```

Move legacy Han/Wang/Moon assertions into a new test that resolves their known quest revisions directly with `source.raw("quest", revision)` instead of requiring active pointers. This proves archive readability without keeping them active.

- [ ] **Step 4: Run the focused tests and retain the expected failures**

Run: `uv run pytest -q tests/test_pdf_five_character_pack.py tests/test_quest_assets.py`

Expected: only missing-new-content and old-pointer expectation failures remain; parser/import errors are absent.

- [ ] **Step 5: Commit the contract tests**

```bash
git add tests/test_pdf_five_character_pack.py tests/test_quest_assets.py
git commit -m "test: define PDF five-character content contract"
```

### Task 2: Author Lee Seoyeon from Han Seoyun

**Files:**
- Create: `data/personas/lee-seoyeon-r6.json`
- Create: `data/chapters/lee-seoyeon-first-meeting-cafe-context-r1.json`
- Create: `data/chapters/lee-seoyeon-first-date-exhibition-context-r1.json`
- Create: `data/chapters/lee-seoyeon-some-date-yajang-context-r1.json`
- Create: `data/relationship_profiles/lee-seoyeon-first-meeting-cafe-r1.json`
- Create: `data/relationship_profiles/lee-seoyeon-first-date-exhibition-r1.json`
- Create: `data/relationship_profiles/lee-seoyeon-some-date-yajang-r1.json`
- Create: `data/split_prompt_bundles/lee-seoyeon-first-meeting-cafe-r1.json`
- Create: `data/split_prompt_bundles/lee-seoyeon-first-date-exhibition-r1.json`
- Create: `data/split_prompt_bundles/lee-seoyeon-some-date-yajang-r1.json`
- Create: `data/chapter_definitions/lee-seoyeon-first-meeting-cafe-v1.json`
- Create: `data/chapter_definitions/lee-seoyeon-first-date-exhibition-v1.json`
- Create: `data/chapter_definitions/lee-seoyeon-some-date-yajang-v1.json`
- Create: `data/quests/lee-seoyeon-quest-v1.json`

**Interfaces:**
- Consumes: `data/personas/han-seoyun-musical-r6.json` and Han Seoyun r2 relationship profiles as psychological donors only.
- Produces: a complete `lee-seoyeon-quest-v1` closure with display order `1`.

- [ ] **Step 1: Copy the donor persona into a new immutable revision**

Set `personaId="lee-seoyeon"`, `revision="lee-seoyeon-r6"`, `displayName="이서연"`, age `27`, occupation `서울의 작은 출판 브랜드에서 일하는 편집 디자이너`, and a neutral Seoul one-person home base. Preserve autonomy, specific observation, steady reliability, solitary processing, dry teasing, and boundary loops. Replace musical-only facts, fear IDs/text, triggers, and examples with exhibition posters, book materiality, visual interpretation, and outdoor-night-table details; no text may imply that musical attendance is her defining preference.

- [ ] **Step 2: Author the three scene assets and profiles**

Use these immutable scene facts:

- café: arranged café blind date, both know only the introduction context, no prior intimacy;
- exhibition: the pair attends an exhibition and may interpret works differently without correction pressure;
- yajang: an outdoor night table where less curated daily life can be discussed without forced drinking.

Profiles use stages `STRANGER`, `ACQUAINTANCE`, `FLIRTING`; keep first-meeting disclosure shallow, exhibition mutuality medium, and yajang vulnerability/commitment deepest.

- [ ] **Step 3: Author the three bundles and evidence-only definitions**

Each dialogue contract fixes the current location and forbids inventing user actions. Each assessor contract uses the shared relationship evidence vocabulary without requiring any topic event. Every definition sets all `scene.activityRevision`, `terminalAction.activityRevision`, and gate prerequisite activity fields to `null`; use slot-compatible terminal metadata (`USER_PROPOSE_ACTIVITY`, `USER_CONFIRM_MUTUAL_INTEREST`, `USER_CONFESS`) only for schema compatibility. Pass codes are exactly `PASS_RELATIONSHIP_READINESS_MET` and `PASS_EVIDENCE_DIVERSITY_MET`.

- [ ] **Step 4: Write the quest and run the character-focused test**

Set display name `이서연`, tagline `차분하게 속도를 맞추는 편집 디자이너`, order `1`, and pin the three revisions in the matrix.

Run: `uv run pytest -q tests/test_pdf_five_character_pack.py -k lee_seoyeon`

Expected: PASS for Lee Seoyeon; other parameter rows remain deselected.

- [ ] **Step 5: Validate the pack closure**

Run: `uv run relationship-quest-content pack-validate --data-dir data --quest lee-seoyeon-quest-v1`

Expected: exit 0 with one persona and three ordered chapter definitions/profiles/bundles.

- [ ] **Step 6: Commit Lee Seoyeon**

```bash
git add data/personas/lee-seoyeon-r6.json data/chapters/lee-seoyeon-* data/relationship_profiles/lee-seoyeon-* data/split_prompt_bundles/lee-seoyeon-* data/chapter_definitions/lee-seoyeon-* data/quests/lee-seoyeon-quest-v1.json
git commit -m "feat(content): add Lee Seoyeon character pack"
```

### Task 3: Author Lee Haeun from Hong Sea

**Files:**
- Create: `data/personas/lee-haeun-r2.json`
- Create: `data/chapters/lee-haeun-reunion-cafe-context-r1.json`
- Create: `data/chapters/lee-haeun-date-bookstore-context-r1.json`
- Create: `data/chapters/lee-haeun-date-home-context-r1.json`
- Create: `data/relationship_profiles/lee-haeun-reunion-cafe-r1.json`
- Create: `data/relationship_profiles/lee-haeun-date-bookstore-r1.json`
- Create: `data/relationship_profiles/lee-haeun-date-home-r1.json`
- Create: `data/split_prompt_bundles/lee-haeun-reunion-cafe-r1.json`
- Create: `data/split_prompt_bundles/lee-haeun-date-bookstore-r1.json`
- Create: `data/split_prompt_bundles/lee-haeun-date-home-r1.json`
- Create: `data/chapter_definitions/lee-haeun-reunion-cafe-v1.json`
- Create: `data/chapter_definitions/lee-haeun-date-bookstore-v1.json`
- Create: `data/chapter_definitions/lee-haeun-date-home-v1.json`
- Create: `data/quests/lee-haeun-quest-v1.json`

**Interfaces:**
- Consumes: `docs/character-authoring/modern-women-100-v1/personas/hong-sea-r2.json` and its three r1 runtime profile donors.
- Produces: `lee-haeun-quest-v1`, display order `2`.

- [ ] **Step 1: Author the runtime persona**

Create `data/personas/lee-haeun-r2.json` with `personaId="lee-haeun"`, display name `이하은`, age `26`, occupation `독립서점 매입·진열 담당자`. Preserve the donor's remembered-detail warmth, fear that present change erases past sincerity, misuse of good memories as leverage, and repair that separates past value from present consent. Remove railway, lost-property, and donor-name facts.

- [ ] **Step 2: Author the three chapter closures**

The café is a chance reunion with a person she knew in the past; the bookstore compares past and current tastes; the home scene occurs only after a full-day date and Haeun's explicit invitation into a shared living area. Every profile forbids treating past intimacy as current permission. Use the evidence-only gate block defined in Task 2.

- [ ] **Step 3: Verify character identity and closure**

Run: `uv run pytest -q tests/test_pdf_five_character_pack.py -k lee_haeun`

Run: `uv run relationship-quest-content pack-validate --data-dir data --quest lee-haeun-quest-v1`

Expected: both commands exit 0; serialized runtime content contains neither `홍세아` nor `철도 유실물센터`.

- [ ] **Step 4: Commit Lee Haeun**

```bash
git add data/personas/lee-haeun-r2.json data/chapters/lee-haeun-* data/relationship_profiles/lee-haeun-* data/split_prompt_bundles/lee-haeun-* data/chapter_definitions/lee-haeun-* data/quests/lee-haeun-quest-v1.json
git commit -m "feat(content): add Lee Haeun character pack"
```

### Task 4: Author Han Somin from Shin Rahee

**Files:**
- Create: `data/personas/han-somin-r2.json`
- Create: `data/chapters/han-somin-first-meeting-cafe-context-r1.json`
- Create: `data/chapters/han-somin-date-park-context-r1.json`
- Create: `data/chapters/han-somin-date-rehearsal-room-context-r1.json`
- Create: `data/relationship_profiles/han-somin-first-meeting-cafe-r1.json`
- Create: `data/relationship_profiles/han-somin-date-park-r1.json`
- Create: `data/relationship_profiles/han-somin-date-rehearsal-room-r1.json`
- Create: `data/split_prompt_bundles/han-somin-first-meeting-cafe-r1.json`
- Create: `data/split_prompt_bundles/han-somin-date-park-r1.json`
- Create: `data/split_prompt_bundles/han-somin-date-rehearsal-room-r1.json`
- Create: `data/chapter_definitions/han-somin-first-meeting-cafe-v1.json`
- Create: `data/chapter_definitions/han-somin-date-park-v1.json`
- Create: `data/chapter_definitions/han-somin-date-rehearsal-room-v1.json`
- Create: `data/quests/han-somin-quest-v1.json`

**Interfaces:**
- Consumes: `docs/character-authoring/modern-women-100-v1/personas/shin-rahee-r2.json` and its three r1 runtime profile donors.
- Produces: `han-somin-quest-v1`, display order `3`.

- [ ] **Step 1: Author the runtime persona**

Create `data/personas/han-somin-r2.json` with `personaId="han-somin"`, display name `한소민`, age `27`, occupation `인디 밴드 키보디스트 겸 프리랜서 세션 연주자`. Preserve expressive warmth, scene re-cue behavior, pressure for matched emotional volume, and repair through accepting a different emotional temperature. Replace lighting-programmer, age-33, and Incheon housing facts with performance, keyboard, session schedule, and rehearsal-room facts.

- [ ] **Step 2: Author the three chapter closures**

The café is a first approach with direct but non-coercive interest; the park tests different expression temperatures; the rehearsal room includes real preparation and mistakes without demanding performance from the user. Apply the evidence-only gate block and keep location-specific facts out of prerequisites.

- [ ] **Step 3: Verify character identity and closure**

Run: `uv run pytest -q tests/test_pdf_five_character_pack.py -k han_somin`

Run: `uv run relationship-quest-content pack-validate --data-dir data --quest han-somin-quest-v1`

Expected: both exit 0; runtime text contains neither `신라희` nor `조명 프로그래머`.

- [ ] **Step 4: Commit Han Somin**

```bash
git add data/personas/han-somin-r2.json data/chapters/han-somin-* data/relationship_profiles/han-somin-* data/split_prompt_bundles/han-somin-* data/chapter_definitions/han-somin-* data/quests/han-somin-quest-v1.json
git commit -m "feat(content): add Han Somin character pack"
```

### Task 5: Author Park Sera from Wang Dagyeong

**Files:**
- Create: `data/personas/park-sera-r2.json`
- Create: `data/chapters/park-sera-first-meeting-club-context-r1.json`
- Create: `data/chapters/park-sera-date-hotel-cafe-context-r1.json`
- Create: `data/chapters/park-sera-date-hotel-lounge-context-r1.json`
- Create: `data/relationship_profiles/park-sera-first-meeting-club-r1.json`
- Create: `data/relationship_profiles/park-sera-date-hotel-cafe-r1.json`
- Create: `data/relationship_profiles/park-sera-date-hotel-lounge-r1.json`
- Create: `data/split_prompt_bundles/park-sera-first-meeting-club-r1.json`
- Create: `data/split_prompt_bundles/park-sera-date-hotel-cafe-r1.json`
- Create: `data/split_prompt_bundles/park-sera-date-hotel-lounge-r1.json`
- Create: `data/chapter_definitions/park-sera-first-meeting-club-v1.json`
- Create: `data/chapter_definitions/park-sera-date-hotel-cafe-v1.json`
- Create: `data/chapter_definitions/park-sera-date-hotel-lounge-v1.json`
- Create: `data/quests/park-sera-quest-v1.json`

**Interfaces:**
- Consumes: `data/personas/wang-dagyeong-r2.json` and Wang Dagyeong r2 relationship profiles.
- Produces: `park-sera-quest-v1`, display order `4`.

- [ ] **Step 1: Author the runtime persona**

Create `data/personas/park-sera-r2.json` with `personaId="park-sera"`, display name `박세라`, age `26`, and occupation/status `호텔 계열사를 보유한 재벌가의 후계 교육을 받는 구성원`. Her home base is a long-term suite in a family hotel. Preserve social dominance, selective favoritism, public coldness/private softness, and the control flaw; remove accounting, audit-team, convenience-store, photo-booth, and Hapjeong facts.

- [ ] **Step 2: Author the three chapter closures**

The club tests composure without class humiliation; the hotel café separates benefits from consent; the hotel lounge confronts public image without buying or conditioning affection. The persona and profiles must explicitly forbid using wealth, transport, hotel access, or staff authority to raise refusal costs.

- [ ] **Step 3: Verify character identity and closure**

Run: `uv run pytest -q tests/test_pdf_five_character_pack.py -k park_sera`

Run: `uv run relationship-quest-content pack-validate --data-dir data --quest park-sera-quest-v1`

Expected: both exit 0; runtime text contains neither `왕다경` nor `감사팀 회계사`.

- [ ] **Step 4: Commit Park Sera**

```bash
git add data/personas/park-sera-r2.json data/chapters/park-sera-* data/relationship_profiles/park-sera-* data/split_prompt_bundles/park-sera-* data/chapter_definitions/park-sera-* data/quests/park-sera-quest-v1.json
git commit -m "feat(content): add Park Sera character pack"
```

### Task 6: Author Seo Jian from Moon Haewon

**Files:**
- Create: `data/personas/seo-jian-r2.json`
- Create: `data/chapters/seo-jian-study-library-context-r1.json`
- Create: `data/chapters/seo-jian-walk-campus-street-context-r1.json`
- Create: `data/chapters/seo-jian-date-walk-home-context-r1.json`
- Create: `data/relationship_profiles/seo-jian-study-library-r1.json`
- Create: `data/relationship_profiles/seo-jian-walk-campus-street-r1.json`
- Create: `data/relationship_profiles/seo-jian-date-walk-home-r1.json`
- Create: `data/split_prompt_bundles/seo-jian-study-library-r1.json`
- Create: `data/split_prompt_bundles/seo-jian-walk-campus-street-r1.json`
- Create: `data/split_prompt_bundles/seo-jian-date-walk-home-r1.json`
- Create: `data/chapter_definitions/seo-jian-study-library-v1.json`
- Create: `data/chapter_definitions/seo-jian-walk-campus-street-v1.json`
- Create: `data/chapter_definitions/seo-jian-date-walk-home-v1.json`
- Create: `data/quests/seo-jian-quest-v1.json`

**Interfaces:**
- Consumes: `data/personas/moon-haewon-r2.json` and Moon Haewon r1 relationship profiles.
- Produces: `seo-jian-quest-v1`, display order `5`.

- [ ] **Step 1: Author the runtime persona**

Create `data/personas/seo-jian-r2.json` with `personaId="seo-jian"`, display name `서지안`, age `23`, occupation/status `문헌정보학과 4학년`, and the canonical fact that she and the user are same-department classmates. Preserve concrete responsibility, self-blame after mistakes, and repair through corrective action; remove veterinary-clinic, used-comic-note, and night-shift facts.

- [ ] **Step 2: Author the three chapter closures**

The library opening states that the pair know each other's face and name as classmates, not strangers meeting for the first time; the campus walk broadens discussion beyond coursework; the walk home follows an actual date. Keep runtime entry stage `STRANGER` for chapter one despite the acquaintance fact. Do not make the user share classes, grades, schedules, or memories not stated by the scene.

- [ ] **Step 3: Verify character identity and closure**

Run: `uv run pytest -q tests/test_pdf_five_character_pack.py -k seo_jian`

Run: `uv run relationship-quest-content pack-validate --data-dir data --quest seo-jian-quest-v1`

Expected: both exit 0; runtime text contains neither `문해원` nor `동물병원 야간 접수보조`.

- [ ] **Step 4: Commit Seo Jian**

```bash
git add data/personas/seo-jian-r2.json data/chapters/seo-jian-* data/relationship_profiles/seo-jian-* data/split_prompt_bundles/seo-jian-* data/chapter_definitions/seo-jian-* data/quests/seo-jian-quest-v1.json
git commit -m "feat(content): add Seo Jian character pack"
```

### Task 7: Promote the Five Active Quest Pointers

**Files:**
- Modify: `data/pointers/content-pointers-v1.json`
- Modify: `tests/test_quest_assets.py`
- Modify: `tests/test_poc_character_catalog.py`
- Modify: `tests/test_character_pack.py`
- Modify: `tests/test_character_pack_publish.py`
- Modify: `tests/test_admin_character_pack_promotion.py`

**Interfaces:**
- Consumes: the five validated quest revisions from Tasks 2-6.
- Produces: the active five-character catalog while preserving direct resolution of legacy revisions.

- [ ] **Step 1: Change only quest pointers**

Mark `han-seoyun`, `wang-dagyeong`, and `moon-haewon` as `RETIRED` with `revision: null`. Add the five `ACTIVE` quest pointers in display order with their exact quest-v1 revisions. Leave existing legacy chapter-asset pointers unchanged because they are not character catalog entries and old pinned runs may still read them.

- [ ] **Step 2: Update catalog and pack tests**

Replace hardcoded active Han/Wang/Moon catalogs with the five IDs. Where a test exercises generic pack closure semantics rather than current catalog membership, point it at one new quest such as `lee-seoyeon-quest-v1`; where a test explicitly verifies backward compatibility, resolve the old quest revision directly rather than through an active pointer.

- [ ] **Step 3: Run catalog and publication tests**

Run: `uv run pytest -q tests/test_pdf_five_character_pack.py tests/test_quest_assets.py tests/test_poc_character_catalog.py tests/test_character_pack.py tests/test_character_pack_publish.py tests/test_admin_character_pack_promotion.py`

Expected: PASS with exactly five active character IDs and no immutable-content mutation.

- [ ] **Step 4: Commit pointer promotion**

```bash
git add data/pointers/content-pointers-v1.json tests/test_quest_assets.py tests/test_poc_character_catalog.py tests/test_character_pack.py tests/test_character_pack_publish.py tests/test_admin_character_pack_promotion.py
git commit -m "feat(content): promote PDF canonical five-character catalog"
```

### Task 8: Prove Evidence-Only Settlement for All Fifteen Chapters

**Files:**
- Modify: `tests/test_pdf_five_character_pack.py`
- Modify: `tests/test_split_chapter_runtime.py`

**Interfaces:**
- Consumes: all fifteen resolved chapter contracts and `ChapterSettlementJudge`.
- Produces: regression coverage that activity proposals and topic events cannot determine PASS.

- [ ] **Step 1: Add deterministic PASS/FAIL fixtures**

Build ledgers with four positive records carrying at least two distinct reason codes and an empty topic ledger. For every new contract, call `ChapterSettlementJudge.decide` with that contract, its initial relationship state, the evidence ledger, empty topic ledger, matching assessed/cutoff turn counts, and `proposal_present=True`; assert `PASS`. Build a second ledger with only three positive records and assert `FAIL_RELATIONSHIP_READINESS_UNMET`. Build a third with four positives but one distinct reason and assert the same readiness failure.

The pass test must include this assertion:

```python
assert decision.metrics.prerequisite_disclosed is True
assert decision.metrics.positive_meaningful_turns == 4
assert len(decision.metrics.distinct_positive_reasons) >= 2
assert decision.reason_codes == (
    "PASS_RELATIONSHIP_READINESS_MET",
    "PASS_EVIDENCE_DIVERSITY_MET",
)
```

`prerequisite_disclosed` is true because a `None` prerequisite is vacuously satisfied, not because a topic event was fabricated.

- [ ] **Step 2: Add activity-independence regression**

Apply an objective/topic activity candidate to a below-threshold ledger and prove the result remains FAIL. Apply no activity candidate to the threshold-satisfying ledger and prove the result remains PASS.

- [ ] **Step 3: Run settlement and runtime tests**

Run: `uv run pytest -q tests/test_pdf_five_character_pack.py tests/test_split_chapter_runtime.py tests/test_chapter_contract.py`

Expected: PASS; settlement-only finalize tests continue to assert no synthetic final dialogue.

- [ ] **Step 4: Commit settlement regressions**

```bash
git add tests/test_pdf_five_character_pack.py tests/test_split_chapter_runtime.py
git commit -m "test: prove evidence-only settlement for PDF chapters"
```

### Task 9: Validate, Publish, Verify, and Record the Operator Runbook

**Files:**
- Modify: `docs/character-authoring/r5-templates/README.md`
- Create: `docs/runbooks/agent-character-onboarding.md`

**Interfaces:**
- Consumes: the Git-authored five packs and the existing content CLI/Admin API.
- Produces: the agent-first repeatable production procedure consumed by the api-server plan.

- [ ] **Step 1: Document the Git-first sequence**

Document these commands in order, with the five quest revisions listed explicitly:

```bash
uv run relationship-quest-content pack-validate --data-dir data --quest lee-seoyeon-quest-v1
uv run relationship-quest-content pack-validate --data-dir data --quest lee-haeun-quest-v1
uv run relationship-quest-content pack-validate --data-dir data --quest han-somin-quest-v1
uv run relationship-quest-content pack-validate --data-dir data --quest park-sera-quest-v1
uv run relationship-quest-content pack-validate --data-dir data --quest seo-jian-quest-v1
uv run relationship-quest-content publish --data-dir data
uv run relationship-quest-content verify --data-dir data
```

State that Admin draft/review/promotion may replace the final two commands only where artifact intake, content DB grants, and release-head preconditions are operational.

- [ ] **Step 2: Run source validation and the focused suite**

Run: `uv run pytest -q tests/test_pdf_five_character_pack.py tests/test_quest_assets.py tests/test_character_pack.py tests/test_served_bundle_invariants.py tests/test_content_loader.py`

Expected: PASS.

- [ ] **Step 3: Run full non-PostgreSQL verification**

Run: `uv run pytest -q`

Expected: PASS with no new skips or failures attributable to active-catalog changes.

- [ ] **Step 4: Rehearse PostgreSQL publication**

Against a disposable or designated content database, run `alembic upgrade head`, the five `pack-validate` commands, `publish`, and `verify`.

Expected: publish creates new immutable definitions and updates eight quest pointer rows; verify prints `"driftCount": 0`. Re-running publish reports unchanged definitions and does not create another divergent active pointer set.

- [ ] **Step 5: Commit the runbook**

```bash
git add docs/character-authoring/r5-templates/README.md docs/runbooks/agent-character-onboarding.md
git commit -m "docs: add agent-first character onboarding runbook"
```
