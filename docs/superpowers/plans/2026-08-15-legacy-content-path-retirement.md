# Legacy Content Path Retirement Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Living serving, workers, chapter progression, and the default pytest suite read only quest-v2 + `ChapterDefinition.to_contract()` + `split_prompt_bundle` + run pins; legacy Python builders and pointer fallbacks stop being a success path.

**Architecture:** Fail closed in three sequential cuts. Phase 1 makes create/rehydrate/catalog refuse quest-v1 and pin-less rows. Phase 2 moves default tests and progression onto definition/quest arrays and retires combined CLI. Phase 3 makes the compiler require a bundle, forbids product imports of the old symbols, then deletes the unused Python functions. Historical JSON and evaluation documents stay on disk.

**Tech Stack:** Existing Python domain (`ChapterDefinition`, `QuestSpec`, `FileContentSource`), `PocRunStore` / `application/{journey,run_handle,catalog,pipeline,chapter_progression}`, pytest, ruff. No new tables.

## Global Constraints

- Spec: `docs/superpowers/specs/2026-08-15-legacy-content-path-retirement-design.md`
- Do not delete `data/evaluation/core-chapter-golden-v1`–`v4`, `data/prompts/core-dating-*`, quest-v1 JSON, or `docs/evaluations/`
- Do not backfill pin-less runs from the current pointer
- Do not keep combined `run-live` / `run-chapter-live` executable
- `ChapterContract` / `GateTable` types and settlement order stay in code
- Public HTTP success DTOs stay the same; only the quiet legacy success path becomes 4xx / hard fail
- Commit messages use the repository template (`[왜]` / `[무엇을]` / `[영향]`)
- After each task: `uv run ruff check .` and the task’s pytest targets must pass before the next task
- Hexagonal rename is out of scope. Edit `application/` (and any remaining `poc_api/service.py` duplicate) — grep `chapter_module` / `chapter_assets_for_chapter` after every task

## File Structure

| File | Responsibility after this plan |
|---|---|
| `application/journey.py` | `create` requires `ResolvedChapterContent`; no module fallback |
| `application/run_handle.py` | rehydrate requires chapter-definition pin; no pointer fill |
| `application/catalog.py` | catalog rows come only from chapter definitions |
| `application/pipeline.py` | `make()` requires `contract` + `prompt_bundle` |
| `application/chapter_progression.py` | predecessors from `QuestSpec`, not `chapter_module` |
| `application/run_support.py` | owns `CHAPTER_OPENING_LINE` after registry deletion |
| `application/errors.py` | existing `BadRequest` / `RuntimeUseCaseError` only |
| `chat_worker/loop.py`, `chat_generation_worker/dialogue.py` | `_pins()` fails if `content_revisions` lack chapter definition |
| `domain/prompting/split.py` | compiler requires `SplitPromptBundle` |
| `domain/prompting/modular_frames.py` | carryover predecessors supplied by caller (quest), not the Han table |
| `domain/content/resolvers.py` | `chapter_assets_for_chapter` unused by product; deleted in Task 10 |
| `evaluation/cli.py` | combined live commands print retired and exit 2 |
| `tests/content_contracts.py` | test helper: contract from `data/` via `FileContentSource` |
| `tests/test_legacy_path_retired.py` | Phase 1 fail-closed + Phase 3 forbidden-import tests |
| `data/**` historical files | unchanged bytes |

Do not add new chapter builders in `contract.py`. Do not add Wang IDs to `module_registry`.

---

### Task 1: Create refuses quest chapters without a definition

**Files:**
- Modify: `src/relationship_quest_chat/application/journey.py` (`create`, the `chapter_content is None` branch)
- Modify: `src/relationship_quest_chat/application/run_handle.py` (`binding`)
- Test: `tests/test_legacy_path_retired.py`
- Test (keep passing): `tests/test_wang_pack_runtime.py`, `tests/test_content_runtime_definitions.py`

**Interfaces:**
- Consumes: `QuestChapterBinding.chapter_revision`, `resolve_quest_chapter`, `BadRequest`
- Produces: `create(...)` raises `BadRequest` when `binding.chapter_revision is None`. Message contains `chapter definition`

- [ ] **Step 1: Write the failing test**

Create `tests/test_legacy_path_retired.py`:

```python
from pathlib import Path

import pytest

from relationship_quest_chat.adapters.content.file_source import FileContentSource
from relationship_quest_chat.application.errors import BadRequest
from relationship_quest_chat.domain.quest.models import parse_quest
from relationship_quest_chat.poc_api.service import PocRunStore
from tests.test_poc_live_generation import ScriptedPipeline, ScriptedPipelineFactory


DATA = Path(__file__).resolve().parents[1] / "data"


def test_create_rejects_quest_v1_chapter_without_definition(tmp_path, monkeypatch):
    source = FileContentSource(DATA)
    payload, digest = source.raw("quest", "han-seoyun-quest-v1")
    quest = parse_quest("han-seoyun-quest-v1", payload, digest)
    assert quest.binding_for("FIRST_MEETING_CAFE").chapter_revision is None

    store = PocRunStore(pipeline_factory=ScriptedPipelineFactory(ScriptedPipeline()))

    def fake_quest(_character_id: str):
        return quest, None

    monkeypatch.setattr(store._handle, "quest_with_release", fake_quest)
    with pytest.raises(BadRequest, match="chapter definition"):
        store.create(
            character_id="han-seoyun",
            chapter_id="FIRST_MEETING_CAFE",
            run_id="run_legacy_create",
            user_id="user_legacy",
        )
```

If `PocRunStore` wiring uses a different handle attribute, open `poc_api/service.py` and patch the same `quest_with_release` the `create` path calls.

- [ ] **Step 2: Run the test to see it fail**

Run: `uv run pytest tests/test_legacy_path_retired.py::test_create_rejects_quest_v1_chapter_without_definition -v`

Expected: FAIL because `create` falls through to `chapter_module` and succeeds.

- [ ] **Step 3: Implement the cut**

In `run_handle.py` `binding()` replace the v1 module check:

```python
if binding.chapter_revision is None:
    raise BadRequest(
        f"quest chapter is not bound to a chapter definition: {chapter_id}"
    )
```

In `journey.py` `create()`, delete the `else` branch that calls `chapter_module` / `chapter_assets_for_chapter`. After `resolve_quest_chapter`, `chapter_content` is required:

```python
if chapter_content is None:
    raise BadRequest(
        f"quest chapter is not bound to a chapter definition: {chapter_id}"
    )
assets = chapter_content.assets
asset_revision = chapter_content.definition.scene.chapter_asset_revision
contract = chapter_content.contract
initial_state = chapter_content.definition.initial_state
```

If `poc_api/service.py` still contains a copy of this `create` branch, apply the same deletion there.

- [ ] **Step 4: Re-run the new test and the living create tests**

Run:

```bash
uv run pytest tests/test_legacy_path_retired.py::test_create_rejects_quest_v1_chapter_without_definition tests/test_wang_pack_runtime.py tests/test_content_runtime_definitions.py -q
```

Expected: PASS. Wang and Han quest-v2 creates still work.

- [ ] **Step 5: Commit**

```bash
git add src/relationship_quest_chat/application/journey.py \
  src/relationship_quest_chat/application/run_handle.py \
  tests/test_legacy_path_retired.py
git commit -m "$(cat <<'EOF'
fix(content): refuse create without a chapter definition

[왜]
quest-v1 bindings were quietly built from module_registry, so serving
had two sources for the same chapter contract.

[무엇을]
- binding()/create() require chapterRevision
- add a regression test on han-seoyun-quest-v1

[영향]
quest-v1 can no longer open a run. Historical JSON is unchanged.
EOF
)"
```

---

### Task 2: Rehydrate and workers refuse pin-less rows

**Files:**
- Modify: `src/relationship_quest_chat/application/run_handle.py` (the block that fills pins from `quest()` / `chapter_assets_for_chapter`)
- Modify: `src/relationship_quest_chat/chat_worker/loop.py` (`_pins`)
- Modify: `src/relationship_quest_chat/chat_generation_worker/dialogue.py` (`_pins`)
- Test: `tests/test_legacy_path_retired.py`

**Interfaces:**
- Consumes: `PersistedRun.content_revisions`, `resolve_quest_chapter`
- Produces: `_rehydrate` / worker `_pins` raise `RuntimeUseCaseError` when `content_revisions` lacks `quest` or `chapter_definition`. They must not call `chapter_assets_for_chapter` or `quest_for_character`

- [ ] **Step 1: Write the failing tests**

Add to `tests/test_legacy_path_retired.py`:

```python
from relationship_quest_chat.application.errors import RuntimeUseCaseError
from relationship_quest_chat.chat_generation_worker.dialogue import DialogueGenerationWorker
from relationship_quest_chat.chat_worker.loop import AssessmentWorker


def test_rehydrate_does_not_fill_empty_pins_from_current_pointer(monkeypatch):
    store = PocRunStore(pipeline_factory=ScriptedPipelineFactory(ScriptedPipeline()))
    created = store.create(
        character_id="han-seoyun",
        chapter_id="FIRST_MEETING_CAFE",
        run_id="run_pinless",
        user_id="user_pinless",
    )
    rec = store._handle.record(created["runId"], user_id="user_pinless")
    persisted = rec.to_persisted() if hasattr(rec, "to_persisted") else None
    # If RunRecord has no to_persisted, build the repository DTO the rehydrate
    # path already uses in tests/test_poc_store_persistence.py and set
    # content_revisions={}.
    assert persisted is not None
    persisted = persisted.__class__(**{**persisted.__dict__, "content_revisions": {}})
    with pytest.raises(RuntimeUseCaseError, match="content pin"):
        store._handle._rehydrate(persisted)


def test_worker_pins_reject_empty_content_revisions():
    class _Empty:
        content_revisions = {}
        character_id = "han-seoyun"
        chapter_id = "FIRST_MEETING_CAFE"

    worker = AssessmentWorker.__new__(AssessmentWorker)
    worker._content_source = FileContentSource(DATA)
    with pytest.raises((RuntimeUseCaseError, ValueError), match="content pin"):
        worker._pins(_Empty())
```

If `RunRecord` / `PersistedRun` field names differ, copy the construction from `tests/test_poc_store_persistence.py` (search `content_revisions`). The assertion that must not change: empty pins do not become `han-seoyun-quest-v2`.

- [ ] **Step 2: Run the tests to see them fail**

Run: `uv run pytest tests/test_legacy_path_retired.py -k "pin or worker_pins" -v`

Expected: FAIL — current code fills pins from the pointer.

- [ ] **Step 3: Implement fail-closed pins**

In `run_handle.py` `_rehydrate`, replace the “empty pins fall back to current pointer” block with:

```python
pins = dict(persisted.content_revisions)
if not pins.get("quest") or not pins.get("chapter_definition"):
    raise RuntimeUseCaseError("run is missing required content pins")
quest = resolve_quest(self._content_source, pins["quest"])
chapter_content = resolve_quest_chapter(self._content_source, quest, persisted.chapter_id)
if chapter_content.definition.chapter_revision != pins["chapter_definition"]:
    raise RuntimeUseCaseError("run chapter_definition pin differs from its quest binding")
```

Delete the `chapter_assets_for_chapter` else branch.

In both workers’ `_pins`:

```python
def _pins(self, persisted: PersistedRun) -> dict[str, str]:
    if not persisted.content_revisions:
        raise RuntimeUseCaseError("run is missing required content pins")
    pins = dict(persisted.content_revisions)
    if not pins.get("quest") or not pins.get("chapter_definition"):
        raise RuntimeUseCaseError("run is missing required content pins")
    return pins
```

Delete `chapter_assets_for_chapter` imports from those worker modules if unused.

- [ ] **Step 4: Run pin tests plus an existing persistence test**

Run:

```bash
uv run pytest tests/test_legacy_path_retired.py tests/test_poc_store_persistence.py -q
```

Expected: new tests PASS; existing pin-populated runs still rehydrate.

- [ ] **Step 5: Commit**

```bash
git add src/relationship_quest_chat/application/run_handle.py \
  src/relationship_quest_chat/chat_worker/loop.py \
  src/relationship_quest_chat/chat_generation_worker/dialogue.py \
  tests/test_legacy_path_retired.py
git commit -m "$(cat <<'EOF'
fix(content): refuse pin-less run rehydration

[왜]
Empty content_revisions were filled from the live quest pointer, so a
restart could change an old run's chapter rules.

[무엇을]
- rehydrate and both workers require quest + chapter_definition pins
- regression tests assert the current pointer is not substituted

[영향]
Pre-0002 rows become unreadable. No backfill.
EOF
)"
```

---

### Task 3: Catalog does not use `module_registry`

**Files:**
- Modify: `src/relationship_quest_chat/application/catalog.py` (`_catalog_entry`)
- Modify: `src/relationship_quest_chat/application/run_query.py` if it still calls `chapter_module` for titles
- Test: `tests/test_legacy_path_retired.py`
- Test (keep passing): `tests/test_poc_character_catalog.py`, `tests/test_wang_pack_runtime.py`

**Interfaces:**
- Consumes: `resolve_quest_chapter`, `ChapterDefinition.display`
- Produces: catalog chapter dicts only from `ResolvedChapterContent`. A binding without `chapterRevision` is omitted (do not 500 the whole catalog)

- [ ] **Step 1: Write the failing test**

```python
def test_catalog_omits_quest_v1_bindings_without_definitions(monkeypatch):
    store = PocRunStore(pipeline_factory=ScriptedPipelineFactory(ScriptedPipeline()))
    source = FileContentSource(DATA)
    payload, digest = source.raw("quest", "han-seoyun-quest-v1")
    quest = parse_quest("han-seoyun-quest-v1", payload, digest)

    monkeypatch.setattr(store._handle, "quest_with_release", lambda _cid: (quest, None))
    body = store.character_catalog("han-seoyun")
    assert body["chapters"] == []
```

- [ ] **Step 2: Run it**

Run: `uv run pytest tests/test_legacy_path_retired.py::test_catalog_omits_quest_v1_bindings_without_definitions -v`

Expected: FAIL — titles come from `chapter_module`.

- [ ] **Step 3: Implement**

In `_catalog_entry`, delete `module = chapter_module(...)`. If `resolved is None`, `continue` (skip that chapter). Read title/goal/turnLimit/entryStage/kernelReady only from `resolved.definition`.

Apply the same skip in `run_query.py` if it still uses `chapter_module` for display.

- [ ] **Step 4: Run catalog tests**

Run:

```bash
uv run pytest tests/test_legacy_path_retired.py::test_catalog_omits_quest_v1_bindings_without_definitions tests/test_poc_character_catalog.py tests/test_wang_pack_runtime.py::test_wang_catalog_is_the_photo_pack -q
```

Expected: PASS. Live Han/Wang catalogs still have three chapters from quest-v2.

- [ ] **Step 5: Commit**

```bash
git add src/relationship_quest_chat/application/catalog.py \
  src/relationship_quest_chat/application/run_query.py \
  tests/test_legacy_path_retired.py
git commit -m "$(cat <<'EOF'
fix(catalog): list chapters only from chapter definitions

[왜]
Catalog fallback to module_registry showed Han titles for quest-v1
bindings and hid that those chapters are not serveable.

[무엇을]
- skip bindings without chapterRevision
- keep quest-v2 catalogs unchanged

[영향]
A character whose quest is only v1 appears with zero chapters.
EOF
)"
```

---

### Task 4: Publish treats definition-less quests as archive

**Files:**
- Modify: `src/relationship_quest_chat/content_cli/loader.py` (the `chapter_module(...).contract_factory` call around the quest-v1 branch)
- Test: existing publish/verify tests under `tests/test_content_*.py`

**Interfaces:**
- Consumes: `QuestChapterBinding.chapter_revision`
- Produces: loader still parses quest-v1 files; it does not call `chapter_module`. Runtime contract cross-checks run only when `chapter_revision` is set

- [ ] **Step 1: Write the failing test if none exists**

Grep `tests/` for `chapter_module` inside content loader tests. If publish of the real `data/` tree already passes, add:

```python
def test_loader_accepts_historical_quest_v1_without_module_registry():
    from relationship_quest_chat.content_cli.loader import load_content_tree

    tree = load_content_tree(DATA)
    assert "han-seoyun-quest-v1" in {q.quest_revision for q in tree.quests}
```

Use the real function name exported by `loader.py` (`load_tree` / `LoadedTree` — open the file; do not invent a new loader API).

- [ ] **Step 2: Run it**

Expected: FAIL or publish already works via `chapter_module`. After Task 10 deletes the registry this would break — cut the dependency now.

- [ ] **Step 3: Implement**

Replace the quest-v1 `chapter_module(binding.chapter_id).contract_factory(assets=legacy_assets)` branch with: if `binding.chapter_revision is None`, record the quest as archive-only and skip runtime contract cross-checks for that binding. If `chapter_revision` is set, keep the existing definition/bundle/asset FK checks.

- [ ] **Step 4: Run content tests**

Run: `uv run pytest tests/test_content_registry_contract.py tests/test_content_runtime_definitions.py tests/test_content_fixture_character.py -q`

Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/relationship_quest_chat/content_cli/loader.py tests
git commit -m "$(cat <<'EOF'
fix(content): publish quest-v1 as archive without module_registry

[왜]
The loader still built runtime contracts from chapter_module, which
would make deleting the registry break publish of historical files.

[무엇을]
- skip contract factory for bindings without chapterRevision
- keep definition cross-checks for quest-v2

[영향]
quest-v1 remains in the tree and can be published; it cannot be served.
EOF
)"
```

---

### Task 5: Test helper loads contracts from `data/`

**Files:**
- Create: `tests/content_contracts.py`
- Modify: `tests/test_poc_journey.py`, `tests/test_poc_store_persistence.py`, `tests/test_poc_live_generation.py` (the `first_meeting_contract().turn_limit` reads)

**Interfaces:**
- Consumes: `FileContentSource`, `quest_for_character`, `resolve_quest_chapter`
- Produces: `chapter_contract(character_id: str, chapter_id: str) -> ChapterContract`

- [ ] **Step 1: Write the helper and a pin test**

`tests/content_contracts.py`:

```python
from pathlib import Path

from relationship_quest_chat.adapters.content.file_source import FileContentSource
from relationship_quest_chat.domain.chapter.contract import ChapterContract
from relationship_quest_chat.domain.content.resolvers import (
    quest_for_character,
    resolve_quest_chapter,
)

DATA = Path(__file__).resolve().parents[1] / "data"
_SOURCE = FileContentSource(DATA)


def chapter_contract(character_id: str, chapter_id: str) -> ChapterContract:
    return resolve_quest_chapter(
        _SOURCE, quest_for_character(_SOURCE, character_id), chapter_id
    ).contract
```

Add to `tests/test_legacy_path_retired.py`:

```python
from tests.content_contracts import chapter_contract


def test_han_first_meeting_contract_matches_chapter_definition():
    contract = chapter_contract("han-seoyun", "FIRST_MEETING_CAFE")
    assert contract.turn_limit == 15
    assert contract.gate_table.min_positive_meaningful == 4
    assert contract.gate_table.min_distinct_reasons == 2
```

- [ ] **Step 2: Run the helper test**

Run: `uv run pytest tests/test_legacy_path_retired.py::test_han_first_meeting_contract_matches_chapter_definition -v`

Expected: PASS (helper does not depend on Task 6 yet).

- [ ] **Step 3: Replace turn_limit reads in POC tests**

In `tests/test_poc_journey.py`, `tests/test_poc_store_persistence.py`, `tests/test_poc_live_generation.py` replace

```python
from relationship_quest_chat.domain.chapter.contract import first_meeting_contract
turn_limit = first_meeting_contract().turn_limit
```

with

```python
from tests.content_contracts import chapter_contract
turn_limit = chapter_contract("han-seoyun", "FIRST_MEETING_CAFE").turn_limit
```

- [ ] **Step 4: Run those files**

Run:

```bash
uv run pytest tests/test_poc_journey.py tests/test_poc_store_persistence.py tests/test_poc_live_generation.py tests/test_legacy_path_retired.py::test_han_first_meeting_contract_matches_chapter_definition -q
```

Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add tests/content_contracts.py tests/test_legacy_path_retired.py \
  tests/test_poc_journey.py tests/test_poc_store_persistence.py \
  tests/test_poc_live_generation.py
git commit -m "$(cat <<'EOF'
test(content): load chapter contracts from definitions

[왜]
POC tests treated first_meeting_contract() as the turn-limit SSOT.

[무엇을]
- add tests/content_contracts.chapter_contract
- switch POC turn_limit reads to the Han chapter definition

[영향]
Test-only helper. No runtime change.
EOF
)"
```

---

### Task 6: Default domain tests stop treating Python builders as SSOT

**Files:**
- Modify: `tests/test_split_generation.py`, `tests/test_modular_split_prompting.py`, `tests/test_split_chapter_runtime.py`, `tests/test_chapter_module_registry.py`
- Modify: `src/relationship_quest_chat/evaluation/split_golden_loader.py` (it calls `first_meeting_contract()` for live Golden)

**Interfaces:**
- Consumes: `tests.content_contracts.chapter_contract`, `resolve_quest_chapter`
- Produces: those tests/loaders build `ChapterContract` from JSON. `first_meeting_contract()` may still exist until Task 10

- [ ] **Step 1: Switch one runtime test file first**

In `tests/test_split_chapter_runtime.py` replace `first_meeting_contract()` with `chapter_contract("han-seoyun", "FIRST_MEETING_CAFE")` everywhere the Han ch1 contract is the subject. Keep `replace(contract, turn_limit=3)` as-is.

- [ ] **Step 2: Run that file**

Run: `uv run pytest tests/test_split_chapter_runtime.py -q`

Expected: PASS.

- [ ] **Step 3: Switch the remaining default-suite files and the split Golden loader**

Same replacement in:

- `tests/test_split_generation.py`
- `tests/test_modular_split_prompting.py`
- `src/relationship_quest_chat/evaluation/split_golden_loader.py` — pass `chapter_contract("han-seoyun", chapter_id)` or resolve from the scenario’s `chapterId` via the matching character quest

In `tests/test_chapter_module_registry.py`, do **not** delete the file yet. Leave it until Task 10. Do not add Wang IDs.

For ch2/ch3 tests that call `first_date_contract()` / `some_date_contract()`, use:

```python
chapter_contract("han-seoyun", "FIRST_DATE_MUSICAL")
chapter_contract("han-seoyun", "SOME_DATE_YAJANG")
```

- [ ] **Step 4: Run the switched files**

Run:

```bash
uv run pytest tests/test_split_chapter_runtime.py tests/test_split_generation.py tests/test_modular_split_prompting.py tests/test_split_golden_loader.py -q
```

If `test_split_golden_loader.py` does not exist, run the test file that imports `split_golden_loader` (grep it).

Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add tests/test_split_chapter_runtime.py tests/test_split_generation.py \
  tests/test_modular_split_prompting.py \
  src/relationship_quest_chat/evaluation/split_golden_loader.py
git commit -m "$(cat <<'EOF'
test(split): pin default suite contracts to chapter definitions

[왜]
Runtime tests still constructed ChapterContract from Python builders,
so definition edits would not fail the suite that claims to test serving.

[무엇을]
- Han ch1/ch2/ch3 contracts come from tests.content_contracts
- split Golden loader follows the same source

[영향]
Default suite no longer uses builder return values as expected numbers.
EOF
)"
```

---

### Task 7: Progression and modular carryover use the quest array

**Files:**
- Modify: `src/relationship_quest_chat/application/chapter_progression.py`
- Modify: `src/relationship_quest_chat/domain/prompting/modular_frames.py` (`resolve_character_context`)
- Modify: `src/relationship_quest_chat/domain/prompting/split.py` (`_resolve_modular_context` callers)
- Modify: `tests/test_cross_chapter_carryover.py`
- Test: `tests/test_wang_pack_runtime.py` or `tests/test_legacy_path_retired.py`

**Interfaces:**
- Consumes: `QuestSpec.predecessors(chapter_id) -> tuple[str, ...]`, `QuestSpec.binding_for`
- Produces:
  - `ChapterProgressionStore.record(snapshot, quest_session_id, *, quest: QuestSpec)`
  - `resolve_character_context(..., required_predecessors: tuple[str, ...] | None = None)` — when carryover policy is the real transcript policy, `required_predecessors` is mandatory (no Han table fallback)

- [ ] **Step 1: Write the Wang progression test**

```python
from relationship_quest_chat.application.chapter_progression import ChapterProgressionStore
from relationship_quest_chat.domain.content.resolvers import quest_for_character
from relationship_quest_chat.adapters.content.file_source import FileContentSource


def test_progression_accepts_wang_night_store_from_quest_array():
    quest = quest_for_character(FileContentSource(DATA), "wang-dagyeong")
    store = ChapterProgressionStore()
    # Use the same PASS snapshot fixture style as tests/test_cross_chapter_carryover.py
    # but chapter_id=WANG_FIRST_MEETING_NIGHT_STORE and quest=quest.
    # archive_for_next_chapter(..., "WANG_FIRST_DATE_PHOTO_BOOTH") must not
    # raise UnknownChapterModule.
```

Copy a minimal PASS snapshot builder from `tests/test_cross_chapter_carryover.py` rather than inventing a new snapshot type.

- [ ] **Step 2: Run it**

Run: `uv run pytest tests/test_legacy_path_retired.py::test_progression_accepts_wang_night_store_from_quest_array -v`

Expected: FAIL — `chapter_module("WANG_FIRST_MEETING_NIGHT_STORE")` raises.

- [ ] **Step 3: Implement**

`ChapterProgressionStore` methods take `quest: QuestSpec`. Replace `chapter_module(id).contract_factory().entry_stage` with the chapter definition contract already on `snapshot.contract` (the snapshot is built from definition at create time). Replace `required_predecessor_chapter_ids(next_chapter_id)` with `quest.predecessors(next_chapter_id)`. Delete `_require_supported_chapter`’s `chapter_module` call; reject unknown IDs via `quest.binding_for`.

In `resolve_character_context`, for the real carryover policy:

```python
if required_predecessors is None:
    raise ValueError("carryover compile requires required_predecessors from the quest")
if actual_chapters != required_predecessors:
    raise ValueError(...)
```

Thread `required_predecessors=quest.predecessors(chapter_id)` from serving compile sites that have a quest. Evaluation no-carryover policy is unchanged.

Update `tests/test_cross_chapter_carryover.py` to pass `quest_for_character(..., "han-seoyun")`.

- [ ] **Step 4: Run progression tests**

Run:

```bash
uv run pytest tests/test_cross_chapter_carryover.py tests/test_legacy_path_retired.py -k progression -q
```

Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/relationship_quest_chat/application/chapter_progression.py \
  src/relationship_quest_chat/domain/prompting/modular_frames.py \
  src/relationship_quest_chat/domain/prompting/split.py \
  tests/test_cross_chapter_carryover.py tests/test_legacy_path_retired.py
git commit -m "$(cat <<'EOF'
fix(progression): read predecessors from the pinned quest

[왜]
ChapterProgressionStore and modular carryover used the Han-only
predecessor table, so Wang chapters could not progress.

[무엇을]
- progression takes QuestSpec.predecessors
- modular compile requires required_predecessors under carryover policy

[영향]
Call sites that compile with carryover must pass the quest sequence.
EOF
)"
```

---

### Task 8: Combined live CLI is retired

**Files:**
- Modify: `src/relationship_quest_chat/evaluation/cli.py` (`run-live`, `run-chapter-live` dispatch around the `args.command == "run-live"` branch)
- Test: `tests/test_legacy_path_retired.py`
- Do not delete: `evaluation/live.py`, `evaluation/chapter_live.py`, `data/prompts/core-dating-*.json`

**Interfaces:**
- Consumes: `argparse` command name
- Produces: those two commands print a retired message to stderr and return `2` without importing provider clients or calling `_run_live`

- [ ] **Step 1: Write the failing test**

```python
import sys
from relationship_quest_chat.evaluation import cli as evaluation_cli


def test_run_live_command_is_retired(capsys):
    rc = evaluation_cli.main(["run-live", "--dataset", "unused", "--execute"])
    assert rc == 2
    assert "retired" in capsys.readouterr().err.lower()
```

If `main` is not the exported entry, use the function `cli.py` registers in `__main__` / `argparse` (`parse_args` + dispatch). Do not execute `_run_live`.

- [ ] **Step 2: Run it**

Run: `uv run pytest tests/test_legacy_path_retired.py::test_run_live_command_is_retired -v`

Expected: FAIL — command tries to load a dataset.

- [ ] **Step 3: Implement**

At the top of dispatch, before dataset load:

```python
if args.command in {"run-live", "run-chapter-live"}:
    print(
        "retired: combined core-dating live runners are archive-only. "
        "Use the split live commands.",
        file=sys.stderr,
    )
    return 2
```

Leave `evaluation/live.py` on disk. Leave `tests/test_prompt_compiler.py` and `tests/test_langfuse_prompt_gateway.py` as they are if they compile historical bundles in-process without the CLI; those files are archive tests, not serving. Do not rewrite Golden v1–v4 bytes.

- [ ] **Step 4: Run the retired test and split CLI smoke if present**

Run:

```bash
uv run pytest tests/test_legacy_path_retired.py::test_run_live_command_is_retired tests/test_chapter_live_evaluation_runner.py -q
```

If `test_chapter_live_evaluation_runner.py` constructs `AuthorTurnGenerator` directly (not CLI), it may still pass. Leave it; it is archive-path unit coverage, not a serving entry.

- [ ] **Step 5: Commit**

```bash
git add src/relationship_quest_chat/evaluation/cli.py tests/test_legacy_path_retired.py
git commit -m "$(cat <<'EOF'
chore(eval): retire combined live CLI commands

[왜]
Default CLI still launched the pre-split dialogue+offer runner.

[무엇을]
- run-live and run-chapter-live exit 2 with a retired message
- live.py files stay on disk

[영향]
Operators cannot start combined provider runs from CLI.
EOF
)"
```

---

### Task 9: Compiler and pipeline require a prompt bundle

**Files:**
- Modify: `src/relationship_quest_chat/domain/prompting/split.py` (`SplitPromptCompiler.__init__` and the `self._bundle is not None` branches)
- Modify: `src/relationship_quest_chat/application/pipeline.py` (`make`)
- Modify: `src/relationship_quest_chat/application/split_generation.py` (remove `_DEFAULT_CONTRACT = first_meeting_contract()`)
- Modify: `src/relationship_quest_chat/application/split_runtime.py` (`contract or first_meeting_contract()`)
- Test: `tests/test_legacy_path_retired.py`, `tests/test_content_runtime_definitions.py`

**Interfaces:**
- Consumes: `SplitPromptBundle`
- Produces: `SplitPromptCompiler(bundle: SplitPromptBundle, ...)` — `bundle` is required. `compile_*` never reads `_LEGACY_SERVICE_CONTRACTS` or `_r5_assessor_contract` generated bodies when a bundle is present (the only legal case)

- [ ] **Step 1: Write the failing test**

```python
from relationship_quest_chat.domain.prompting.split import SplitPromptCompiler


def test_compiler_requires_a_prompt_bundle():
    with pytest.raises(ValueError, match="prompt bundle"):
        SplitPromptCompiler()
```

- [ ] **Step 2: Run it**

Run: `uv run pytest tests/test_legacy_path_retired.py::test_compiler_requires_a_prompt_bundle -v`

Expected: FAIL — default constructor still works.

- [ ] **Step 3: Implement**

`SplitPromptCompiler.__init__`: `bundle: SplitPromptBundle` is required (no `None` default). Remove the `if self._bundle is not None else <legacy>` expressions; always use `self._bundle`.

`pipeline.make`: if `prompt_bundle is None` or `contract is None`, raise `ValueError`. Delete `chapter_module(chapter_id).contract_factory`.

`SplitChapterRuntime.start` / `SplitModelPipeline`: require `contract=` and `assets=`; delete `first_meeting_contract()` defaults.

Do not delete `_LEGACY_SERVICE_CONTRACTS` text in this task if tests still import it. Make it unreferenced from compile methods. Deletion is Task 10.

Fix any evaluation constructor that did `SplitPromptCompiler()` without a bundle by passing the chapter’s bundle from `resolve_quest_chapter`.

- [ ] **Step 4: Run compiler and runtime tests**

Run:

```bash
uv run pytest tests/test_legacy_path_retired.py::test_compiler_requires_a_prompt_bundle tests/test_content_runtime_definitions.py tests/test_modular_split_prompting.py tests/test_split_generation.py tests/test_split_chapter_runtime.py -q
```

Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/relationship_quest_chat/domain/prompting/split.py \
  src/relationship_quest_chat/application/pipeline.py \
  src/relationship_quest_chat/application/split_generation.py \
  src/relationship_quest_chat/application/split_runtime.py \
  tests
git commit -m "$(cat <<'EOF'
fix(prompt): require a split prompt bundle to compile

[왜]
The compiler still assembled Han service contracts from Python
strings when no bundle was passed.

[무엇을]
- SplitPromptCompiler.bundle is required
- pipeline/runtime no longer default to first_meeting_contract()

[영향]
Evaluation constructors must pass the chapter bundle.
EOF
)"
```

---

### Task 10: Forbid product imports and delete unused Python fallbacks

**Files:**
- Create/modify: `tests/test_legacy_path_retired.py` (architecture test)
- Modify: `src/relationship_quest_chat/application/run_support.py` (move `CHAPTER_OPENING_LINE`)
- Delete unused after grep is clean: `first_meeting_contract` / `first_date_contract` / `some_date_contract` from `domain/chapter/contract.py`; `module_registry.py`; `chapter_assets_for_chapter` from `resolvers.py`; `_LEGACY_SERVICE_CONTRACTS` and dead assessor body helpers from `split.py` if unreferenced
- Modify: `tests/test_chapter_module_registry.py` — delete or shrink to opening-line constant tests
- Modify: `src/relationship_quest_chat/poc_api/chapters.py` — stop wrapping `chapter_module`
- Modify: `src/relationship_quest_chat/domain/chapter/settlement.py` — `FinalSettlementJudge` takes a `ChapterContract` argument (Han definition in its remaining tests)
- Modify: `src/relationship_quest_chat/adapters/storage/split_serde.py` — `snapshot_from_rows` requires `contract` and `initial_state` (no `chapter_module` fallback)
- Do not delete any `data/evaluation/**` or `data/prompts/core-dating-*` or quest-v1 JSON

**Interfaces:**
- Consumes: Task 9 compiler/pipeline
- Produces: `tests/test_legacy_path_retired.py::test_product_modules_do_not_import_legacy_content_fallbacks`

- [ ] **Step 1: Write the architecture test first (it should fail)**

```python
import ast
from pathlib import Path

PRODUCT = (
    "application",
    "poc_api",
    "chat_worker",
    "chat_generation_worker",
)
FORBIDDEN = {
    "first_meeting_contract",
    "first_date_contract",
    "some_date_contract",
    "chapter_module",
    "chapter_assets_for_chapter",
    "_LEGACY_SERVICE_CONTRACTS",
}


def test_product_modules_do_not_import_legacy_content_fallbacks():
    root = Path(__file__).resolve().parents[1] / "src" / "relationship_quest_chat"
    hits: list[str] = []
    for package in PRODUCT:
        for path in (root / package).rglob("*.py"):
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            for node in ast.walk(tree):
                if isinstance(node, ast.ImportFrom):
                    for alias in node.names:
                        if alias.name in FORBIDDEN:
                            hits.append(f"{path}:{alias.name}")
    assert hits == []
```

- [ ] **Step 2: Run it**

Run: `uv run pytest tests/test_legacy_path_retired.py::test_product_modules_do_not_import_legacy_content_fallbacks -v`

Expected: FAIL with a list of remaining imports. Use that list as the edit checklist. Do not weaken the test.

- [ ] **Step 3: Clear the checklist, then delete dead definitions**

Order:

1. Move `CHAPTER_OPENING_LINE = "안녕하세요, 반가워요."` to `application/run_support.py`. Point `opening_line_for` at it. Update Wang tests to import the constant from `run_support`.
2. `poc_api/chapters.py`: if it only re-exports `chapter_module`, delete those re-exports or make callers use catalog/definitions.
3. `split_serde.snapshot_from_rows`: require `contract` and `initial_state`; raise `SplitSerdeError` if omitted.
4. `FinalSettlementJudge`: `__init__(self, contract: ChapterContract)` — tests pass `chapter_contract("han-seoyun", "FIRST_MEETING_CAFE")`.
5. Grep `src/relationship_quest_chat/{application,poc_api,chat_worker,chat_generation_worker}` until FORBIDDEN names are gone.
6. Delete `module_registry.py` and the three builder functions once no `src/` product module imports them. `evaluation/` may still import builders until a later cleanup; if evaluation still imports them, **do not delete the functions yet** — stop after product packages are clean. Only delete when `rg 'first_meeting_contract|chapter_module|chapter_assets_for_chapter' src` is empty or hits only `evaluation/` archive files. If evaluation still needs them, leave the functions and end the task at the architecture test passing.

- [ ] **Step 4: Run architecture test and the full default suite**

Run:

```bash
uv run ruff check .
uv run pytest tests/test_legacy_path_retired.py tests/test_wang_pack_runtime.py tests/test_content_runtime_definitions.py tests/test_split_chapter_runtime.py -q
uv run pytest -q
```

Expected: ruff clean; architecture test PASS; full default suite PASS.

- [ ] **Step 5: Commit**

```bash
git add src tests
git commit -m "$(cat <<'EOF'
refactor(content): drop product imports of legacy chapter fallbacks

[왜]
As long as application code can import first_meeting_contract, new
chapters keep getting added to the Python map.

[무엇을]
- architecture test forbids the fallback symbols in product packages
- move CHAPTER_OPENING_LINE; require serde contract injection
- delete unused builders only if evaluation no longer imports them

[영향]
evaluation/ archive modules may still import builders. data/ files stay.
EOF
)"
```

---

### Task 11: Handoff docs match the retired path

**Files:**
- Modify: `docs/superpowers/specs/2026-08-15-legacy-content-path-retirement-design.md` (상태 → Accepted, 구현 완료)
- Modify: `Claude.md` sections that still list `first_meeting_contract()` / `module_registry` as the serving SSOT (implementation list and catalog pipeline). Do not rewrite evaluation history sections.

**Interfaces:**
- Consumes: completed Tasks 1–10
- Produces: docs that tell the next worker to add chapters via `data/chapter_definitions/` + quest-v2, not a Python builder

- [ ] **Step 1: Read the current Claude.md serving bullets and the spec header**

Confirm they still claim `module_registry` / `first_meeting_contract` are current.

- [ ] **Step 2: Edit them to the post-retirement flow**

Serving bullet becomes: quest pointer → quest-v2 → `ChapterDefinition.to_contract()` + bundle → run pin. New chapters are not registered in Python.

Spec status line: `상태: Accepted — implemented 2026-08-15`.

- [ ] **Step 3: Grep docs/code for leftover “add a chapter by editing module_registry” instructions**

```bash
rg -n "module_registry|first_meeting_contract\(\)" Claude.md docs/superpowers/specs/2026-08-15-legacy-content-path-retirement-design.md
```

Historical evaluation docs may still mention the builders. Leave those.

- [ ] **Step 4: Final verification**

```bash
uv run ruff check .
uv run pytest -q
```

Expected: all checks passed, same as Task 10 plus docs-only diff.

- [ ] **Step 5: Commit**

```bash
git add Claude.md docs/superpowers/specs/2026-08-15-legacy-content-path-retirement-design.md
git commit -m "$(cat <<'EOF'
docs(content): record legacy path retirement as serving SSOT

[왜]
Handoff still told the next worker that chapter contracts live in
module_registry.

[무엇을]
- Claude.md serving path is definition + pin
- mark the retirement spec implemented

[영향]
Docs only.
EOF
)"
```

---

## Spec coverage (self-review)

| Spec section | Task |
|---|---|
| 2.1 create/rehydrate/catalog/progression/pytest leave the old path | 1, 2, 3, 6, 7 |
| 2.1 pin-less / quest-v1 / asset pointer refused | 1, 2 |
| 2.1 Wang without Han registry | 7, 10 |
| 2.1 historical files not deleted | Global + Task 8/10 |
| 3.1 table rows | 1–10 |
| 3.2 archive files | Task 8 (CLI only), Task 10 (do not delete) |
| 5 failure table | 1, 2, 7, 8, 9 |
| 6.1 runtime | 1–4 |
| 6.2 tests/progression/CLI | 5–8 |
| 6.3 imports + compiler | 9–10 |
| 7 tests | each task |
| 8 completion | Task 10 suite + Task 11 docs |
| 9 out of scope | Global constraints |

No placeholders. `BadRequest` / `RuntimeUseCaseError` names match `application/errors.py`. `chapter_contract()` is the only new test helper name and is used consistently from Task 5 onward.
