# Character Pack v1 / Content Release P0 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add a complete reusable Character Pack v1 template, a storage-neutral deterministic closure validator, a read-only `pack-validate` CLI, and PostgreSQL proof that a post-deployment character publish preserves existing run pins.

**Architecture:** Treat one quest-v2 revision as the pack root and derive every definition/digest through `ContentDefinitionSource`; do not persist a second pack manifest. Extend the existing exact-wire templates, keep `publish`/`verify` as the only DB projection path, and prove the contract with a synthetic third character in a disposable PostgreSQL database.

**Tech Stack:** Python 3.12, dataclasses, SHA-256 canonical JSON, argparse, pytest, SQLAlchemy/PostgreSQL, immutable JSON content registry

**Spec:** `docs/superpowers/specs/2026-08-24-character-pack-release-contract-design.md`

## Global Constraints

- P0 keeps the fixed three-slot kernel and validates each ordered stage/action pair:
  `STRANGER` / `USER_PROPOSE_ACTIVITY`,
  `ACQUAINTANCE` / `USER_CONFIRM_MUTUAL_INTEREST`, and
  `FLIRTING` / `USER_CONFESS`.
- `PersonaSpecV5`, quest v2, profiles, chapter assets/definitions, bundles, frames, models, activities, and pointer manifest remain the only runtime sources of truth.
- Do not add a content kind, database migration, Admin endpoint, mutable Draft state, RBAC, audit log, safety behavior, or LLM call.
- Prompt frames and model configurations are shared references, never copied into a character pack.
- Reports contain identifiers and SHA-256 digests only; never content bodies, credentials, or user data.
- Published revisions and historical release rows are never updated in place.
- Existing `publish`/`verify` behavior and normal dialogue/assessment call topology must remain unchanged.
- Work in an isolated worktree created from commit `e6ffb1e`; do not include the dirty main checkout's unrelated files.

---

### Task 1: Storage-neutral Character Pack closure

**Files:**
- Create: `src/relationship_quest_chat/domain/content/character_pack.py`
- Create: `tests/test_character_pack.py`

**Interfaces:**
- Consumes: `ContentDefinitionSource`, `resolve_quest`, `resolve_persona_v5`, `resolve_relationship_profile`, and `resolve_quest_chapter`.
- Produces: `DefinitionPin`, `CharacterPackClosure`, `CharacterPackValidationError`, `active_shared_prompt_frame_revision(source)`, and `resolve_character_pack(source, quest_revision, approved_prompt_frame_revision)`.

- [ ] **Step 1: Write the failing happy-path and deterministic-digest tests**

Create `tests/test_character_pack.py` with assertions against active repository content:

```python
from pathlib import Path

from relationship_quest_chat.adapters.content.file_source import FileContentSource
from relationship_quest_chat.domain.content.character_pack import (
    active_shared_prompt_frame_revision,
    resolve_character_pack,
)

DATA = Path(__file__).parents[1] / "data"


def test_han_pack_closure_has_one_persona_and_three_ordered_chapters() -> None:
    source = FileContentSource(DATA)
    frame = active_shared_prompt_frame_revision(source)

    closure = resolve_character_pack(source, "han-seoyun-quest-v7", frame)

    assert closure.schema_version == "character-pack-closure-v1"
    assert closure.character_id == "han-seoyun"
    assert closure.persona_revision == "han-seoyun-musical-r5"
    assert closure.chapter_ids == (
        "FIRST_MEETING_CAFE",
        "FIRST_DATE_MUSICAL",
        "SOME_DATE_YAJANG",
    )
    assert closure.prompt_frame_revision == "split-frame-r5-v7"
    assert len(closure.relationship_profile_revisions) == 3
    assert len(closure.chapter_definition_revisions) == 3
    reordered_source = ReorderedSource(source)
    assert closure.closure_digest == resolve_character_pack(
        reordered_source, "han-seoyun-quest-v7", frame
    ).closure_digest
```

`ReorderedSource` must reverse active-pointer iteration and decoded mapping insertion order while
preserving authoritative digests. Add a second test resolving `wang-dagyeong-quest-v8` and
asserting its distinct chapter IDs but the same shared frame.

- [ ] **Step 2: Run the focused tests and verify RED**

Run:

```bash
uv run pytest -q tests/test_character_pack.py
```

Expected: collection fails because `domain.content.character_pack` does not exist.

- [ ] **Step 3: Implement immutable report types and canonical digesting**

Create `character_pack.py` with these public shapes:

```python
@dataclass(frozen=True, slots=True, order=True)
class DefinitionPin:
    kind: str
    revision: str
    digest: str


@dataclass(frozen=True, slots=True)
class CharacterPackClosure:
    schema_version: str
    character_id: str
    quest_revision: str
    persona_revision: str
    chapter_ids: tuple[str, ...]
    relationship_profile_revisions: tuple[str, ...]
    chapter_definition_revisions: tuple[str, ...]
    chapter_asset_revisions: tuple[str, ...]
    split_prompt_bundle_revisions: tuple[str, ...]
    prompt_frame_revision: str
    model_config_revisions: tuple[str, ...]
    activity_revisions: tuple[str, ...]
    definition_pins: tuple[DefinitionPin, ...]
    closure_digest: str

    def as_dict(self) -> dict[str, object]: ...


class CharacterPackValidationError(ValueError):
    pass
```

Compute `closure_digest` from this canonical payload only:

```python
encoded = json.dumps(
    [(pin.kind, pin.revision, pin.digest) for pin in sorted(pins)],
    ensure_ascii=False,
    separators=(",", ":"),
).encode("utf-8")
digest = hashlib.sha256(encoded).hexdigest()
```

`as_dict()` must use camelCase keys and emit `definitionDigests` as objects containing only `kind`, `revision`, and `digest`.

- [ ] **Step 4: Implement quest closure resolution**

Implement:

```python
def resolve_character_pack(
    source: ContentDefinitionSource,
    quest_revision: str,
    approved_prompt_frame_revision: str,
) -> CharacterPackClosure:
```

Required algorithm:

1. `resolve_quest(source, quest_revision)` and require schema `character-quest-v2` and exactly three chapters.
2. Using only `source.list_pointers("quest")` plus `resolve_quest`, compare the candidate chapter
   IDs with every other ACTIVE quest. Exclude the candidate character's own active quest revision
   so a replacement revision can retain its IDs, and reject every cross-character collision.
   This storage-neutral candidate-versus-active comparison is the authoritative pack-validation
   step; do not add a second manifest or a storage-specific query.
3. `resolve_persona_v5(source, quest.persona_revision)`.
4. For each ordered binding, require `chapter_revision`, resolve profile and `ResolvedChapterContent`, and call `profile.validate_for(persona=persona, contract=content.contract)`.
5. Require the three ordered `(entry stage, terminal action)` pairs to be exactly
   `(STRANGER, USER_PROPOSE_ACTIVITY)`,
   `(ACQUAINTANCE, USER_CONFIRM_MUTUAL_INTEREST)`, and
   `(FLIRTING, USER_CONFESS)`; valid enum values in the wrong slot are failures.
6. Require every resolved frame to equal `approved_prompt_frame_revision`.
7. Collect all three role model revisions, all scene/terminal/prerequisite activity revisions, and every directly reached definition.
8. Call `source.raw(kind, revision)` for every reached definition to obtain its authoritative digest.
9. Recursively inspect string dictionary keys and string values in those payloads and reject
   `[교체 필수]`, `replace_`, or `authoring-template`.
10. Sort and deduplicate pins before digesting.
11. Convert parser/source `ValueError` or `ContentSourceError` into `CharacterPackValidationError` containing only revision/field identities.

Implement:

```python
def active_shared_prompt_frame_revision(source: ContentDefinitionSource) -> str:
```

Resolve every active quest pointer, collect all served chapter frames, require exactly one revision, and return it. Reject zero or multiple revisions.

- [ ] **Step 5: Add focused negative tests**

Use a small `OverlaySource` test double that delegates to `FileContentSource` and overrides selected `raw()` payloads. Add tests for:

```python
def test_pack_rejects_a_different_prompt_frame(): ...
def test_pack_rejects_non_v5_persona(): ...
def test_pack_rejects_wrong_chapter_count(): ...
def test_pack_rejects_a_valid_terminal_block_in_the_wrong_fixed_slot(): ...
def test_pack_rejects_a_chapter_id_owned_by_another_active_quest(): ...
def test_pack_excludes_the_candidates_own_active_quest_from_chapter_id_comparison(): ...
def test_pack_rejects_profile_stage_or_persona_drift(): ...
def test_pack_rejects_authoring_placeholder_markers(): ...
def test_pack_rejects_authoring_placeholder_markers_in_dictionary_keys(): ...
def test_pack_report_contains_no_definition_bodies(): ...
```

The frame test must call `resolve_character_pack(source, quest_revision, "split-frame-other-v1")` and match `CharacterPackValidationError` containing `prompt frame`.

- [ ] **Step 6: Run focused and related tests**

Run:

```bash
uv run pytest -q tests/test_character_pack.py tests/test_content_loader.py tests/test_content_registry_contract.py -m "not pg"
uv run ruff check src/relationship_quest_chat/domain/content/character_pack.py tests/test_character_pack.py
```

Expected: all selected tests pass and Ruff reports no errors.

- [ ] **Step 7: Commit Task 1**

```bash
git add src/relationship_quest_chat/domain/content/character_pack.py tests/test_character_pack.py
git commit -m "feat: resolve deterministic character pack closures"
```

---

### Task 2: Complete exact-wire Character Pack templates

**Files:**
- Create: `docs/character-authoring/r5-templates/chapters/authoring-template-chapter-1-r1.json`
- Create: `docs/character-authoring/r5-templates/chapters/authoring-template-chapter-2-r1.json`
- Create: `docs/character-authoring/r5-templates/chapters/authoring-template-chapter-3-r1.json`
- Create: `docs/character-authoring/r5-templates/chapter-definitions/authoring-template-chapter-1-r1.json`
- Create: `docs/character-authoring/r5-templates/chapter-definitions/authoring-template-chapter-2-r1.json`
- Create: `docs/character-authoring/r5-templates/chapter-definitions/authoring-template-chapter-3-r1.json`
- Create: `docs/character-authoring/r5-templates/quests/authoring-template-r1.json`
- Create: `tests/support/character_pack_template.py`
- Create: `tests/test_character_pack_templates.py`
- Modify: `docs/character-authoring/r5-templates/README.md`

**Interfaces:**
- Consumes: existing persona/profile templates, current `split-frame-r5-v7`, current role model revisions, and runtime parsers.
- Produces: `materialize_character_pack_template(target: Path, *, ids: TemplateCharacterIds) -> Path` for tests and a complete human-copyable pack template.

- [ ] **Step 1: Write failing template inventory and marker tests**

Create `tests/test_character_pack_templates.py`:

```python
TEMPLATE_ROOT = Path(__file__).parents[1] / "docs" / "character-authoring" / "r5-templates"


def test_complete_pack_template_inventory_is_fixed() -> None:
    expected = {
        "personas/authoring-template-r1.json",
        "relationship-profiles/authoring-template-chapter-1-r1.json",
        "relationship-profiles/authoring-template-chapter-2-r1.json",
        "relationship-profiles/authoring-template-chapter-3-r1.json",
        "chapters/authoring-template-chapter-1-r1.json",
        "chapters/authoring-template-chapter-2-r1.json",
        "chapters/authoring-template-chapter-3-r1.json",
        "chapter-definitions/authoring-template-chapter-1-r1.json",
        "chapter-definitions/authoring-template-chapter-2-r1.json",
        "chapter-definitions/authoring-template-chapter-3-r1.json",
        "quests/authoring-template-r1.json",
    }
    assert expected == {
        str(path.relative_to(TEMPLATE_ROOT)) for path in TEMPLATE_ROOT.rglob("*.json")
    }
```

Add an explicit test that `split_prompt_bundles/`, `prompt_frames/`, and `models/` contain no JSON
definitions. Add a test that materializes the template with no markers, runs `load_data_tree`,
`validate_tree`, and `resolve_character_pack`, and asserts the closure uses `split-frame-r5-v7`.

- [ ] **Step 2: Run the focused test and verify RED**

```bash
uv run pytest -q tests/test_character_pack_templates.py
```

Expected: missing seven JSON files and support module.

- [ ] **Step 3: Add the seven exact-wire templates**

Use `apply_patch` to add exact JSON payloads derived from these current schema-valid sources:

| Template | Structural source |
|---|---|
| chapter 1 asset | `data/chapters/first-meeting-cafe-v2.json` |
| chapter 2 asset | `data/chapters/first-date-musical-v1.json` |
| chapter 3 asset | `data/chapters/some-date-yajang-v1.json` |
| chapter 1 definition | `data/chapter_definitions/first-meeting-cafe-han-musical-v6.json` |
| chapter 2 definition | `data/chapter_definitions/first-date-musical-v6.json` |
| chapter 3 definition | `data/chapter_definitions/some-date-yajang-v6.json` |
| quest | `data/quests/han-seoyun-quest-v7.json` |

Replace character-owned IDs/text with `[교체 필수]` and `replace_` markers while retaining exact field sets. Keep these shared pins unchanged in the template definitions:

```text
split-frame-r5-v7 (reached through the selected split prompt bundles)
dialogue-gemini-3-6-flash-minimal-v1
assessor-gemini-3-6-flash-low-v1
final-dialogue-gemini-3-6-flash-minimal-v1
```

Do not copy prompt-frame or model JSON into the template directory.

- [ ] **Step 4: Add deterministic template materialization support**

Create `tests/support/character_pack_template.py` with:

```python
@dataclass(frozen=True, slots=True)
class TemplateCharacterIds:
    character_id: str
    persona_revision: str
    quest_revision: str
    chapter_ids: tuple[str, str, str]
    profile_revisions: tuple[str, str, str]
    chapter_definition_revisions: tuple[str, str, str]
    chapter_asset_revisions: tuple[str, str, str]


def materialize_character_pack_template(
    target: Path,
    *,
    ids: TemplateCharacterIds,
) -> Path:
    ...
```

The helper copies the production `data/` tree excluding evaluation folders, renders only the 11 template files by recursively replacing known markers, writes them to the correct content directories, appends an ACTIVE quest pointer, and returns the copied data root. It must fail if any `[교체 필수]`, `replace_`, or `authoring-template` marker remains in a rendered definition.

Use globally unique chapter IDs and revisions in the test fixture; do not reuse the active Han/Wang chapter IDs.

- [ ] **Step 5: Extend template documentation**

Update the template README with:

- the complete 11-file inventory;
- exact ownership of persona/profile/asset/definition/quest fields;
- the rule that bundles/frames/models are shared references;
- the authoring sequence `persona -> profiles -> assets -> definitions -> quest -> pointer`;
- `pack-validate` as the first deterministic gate;
- the post-approval `publish -> verify` sequence;
- a pointer-manifest JSON entry example for a new quest without presenting it as a second manifest.

- [ ] **Step 6: Run template tests and full content validation**

```bash
uv run pytest -q tests/test_character_pack_templates.py tests/test_character_pack.py tests/test_content_loader.py
uv run ruff check tests/support/character_pack_template.py tests/test_character_pack_templates.py
```

Expected: all pass.

- [ ] **Step 7: Commit Task 2**

```bash
git add docs/character-authoring/r5-templates tests/support/character_pack_template.py tests/test_character_pack_templates.py
git commit -m "feat: complete the character pack authoring template"
```

---

### Task 3: Read-only `pack-validate` CLI

**Files:**
- Modify: `src/relationship_quest_chat/content_cli/__main__.py`
- Modify: `tests/test_content_cli_main.py`

**Interfaces:**
- Consumes: `load_data_tree`, `validate_tree`, `FileContentSource`, `active_shared_prompt_frame_revision`, and `resolve_character_pack`.
- Produces: `relationship-quest-content pack-validate --data-dir PATH --quest REVISION`, returning the closure JSON without requiring a database URL.

- [ ] **Step 1: Write failing CLI tests**

Add:

```python
def test_pack_validate_needs_no_database_and_prints_bounded_closure(
    monkeypatch, capsys
) -> None:
    monkeypatch.delenv("RQC_DATABASE_URL", raising=False)

    assert main([
        "pack-validate",
        "--data-dir", str(DATA),
        "--quest", "han-seoyun-quest-v7",
    ]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["schemaVersion"] == "character-pack-closure-v1"
    assert payload["characterId"] == "han-seoyun"
    assert payload["promptFrameRevision"] == "split-frame-r5-v7"
    assert "personaId" not in json.dumps(payload, ensure_ascii=False)


def test_pack_validate_rejects_unknown_quest_without_traceback(capsys) -> None:
    assert main([
        "pack-validate", "--data-dir", str(DATA), "--quest", "missing-v1"
    ]) == 1
    assert "Traceback" not in capsys.readouterr().err
```

- [ ] **Step 2: Run tests and verify RED**

```bash
uv run pytest -q tests/test_content_cli_main.py -k pack_validate
```

Expected: argparse rejects unknown command.

- [ ] **Step 3: Add the parser and no-DB execution branch**

Add a parser before the DB-backed `publish`/`verify` path:

```python
pack_validate = subparsers.add_parser(
    "pack-validate",
    help="validate one quest-v2 character pack closure (writes nothing)",
)
pack_validate.add_argument("--data-dir", default="data")
pack_validate.add_argument("--quest", required=True)
```

Implement `_pack_validate(args) -> int`:

```python
data_dir = Path(args.data_dir)
tree = load_data_tree(data_dir)
validate_tree(tree)
source = FileContentSource(data_dir)
frame = active_shared_prompt_frame_revision(source)
closure = resolve_character_pack(source, args.quest, frame)
print(json.dumps(closure.as_dict(), ensure_ascii=False))
return 0
```

Catch `ContentLoadError`, `ContentSourceError`, and `CharacterPackValidationError`; preserve their
safe identity-only messages. Normalize every other parser/validation `ValueError` to one fixed,
content-free stderr message and return 1. Add malformed chapter/persona/bundle cases proving no
traceback or candidate body output. Execute this branch before reading database configuration.

Place a fail-on-access sentinel at the real author-client construction seam and make configured
provider-key lookup satisfiable. A successful `pack-validate` proves that no provider/LLM client
was constructed; do not use source grep or a call-count-only mock.

- [ ] **Step 4: Run CLI and regression tests**

```bash
uv run pytest -q tests/test_content_cli_main.py tests/test_character_pack.py tests/test_character_pack_templates.py
uv run relationship-quest-content pack-validate --data-dir data --quest han-seoyun-quest-v7
uv run ruff check src/relationship_quest_chat/content_cli/__main__.py tests/test_content_cli_main.py
```

Expected: zero exit; JSON contains only bounded closure metadata.

- [ ] **Step 5: Commit Task 3**

```bash
git add src/relationship_quest_chat/content_cli/__main__.py tests/test_content_cli_main.py
git commit -m "feat: add read-only character pack validation"
```

---

### Task 4: PostgreSQL post-deployment publish contract

**Files:**
- Create: `tests/test_character_pack_publish.py`
- Modify only if required by the test: `tests/support/character_pack_template.py`

**Interfaces:**
- Consumes: `materialize_character_pack_template`, `pack-validate` domain operations, existing `publish`, `verify`, `PostgresContentSource`, and runtime release pins.
- Produces: one end-to-end PostgreSQL proof for new-character visibility, idempotency, immutable rollback, and old-run release preservation.

- [ ] **Step 1: Write the PostgreSQL contract test**

Create a `@pytest.mark.pg` test that performs this exact sequence:

```python
first = publish(data_dir=DATA, engine=pg_content_clean)
old_source = PostgresContentSource(pg_content_clean)
old_quest_revision, old_pointer_release = old_source.pointer_with_release(
    "quest", "han-seoyun"
)

# Create one persisted Han run through RunStore/PostgresChapterRunRepository here.
# Assert its content_release_id equals old_pointer_release.

expanded = materialize_character_pack_template(tmp_path, ids=THIRD_CHARACTER_IDS)
closure = resolve_character_pack(
    FileContentSource(expanded),
    THIRD_CHARACTER_IDS.quest_revision,
    "split-frame-r5-v7",
)
second = publish(data_dir=expanded, engine=pg_content_clean)

assert second.release_id != first.release_id
assert verify(data_dir=expanded, engine=pg_content_clean) == ()
new_source = PostgresContentSource(pg_content_clean)
assert new_source.pointer("quest", THIRD_CHARACTER_IDS.character_id) == (
    THIRD_CHARACTER_IDS.quest_revision
)
assert new_source.pointer_with_release("quest", THIRD_CHARACTER_IDS.character_id)[1] == (
    second.release_id
)

# Build the real PostgreSQL-backed catalog and RunStore from new_source. Resolve the new
# character plus all three chapter IDs, then persist a new first-chapter run and assert its
# release, quest, persona, profile, definition, bundle, frame, model, asset, and activity pins
# are exactly the new character's pins from second.release_id.

# Reload the original run and assert old content_release_id, quest revision,
# persona/profile/chapter/bundle/frame pins are unchanged.

repeat = publish(data_dir=expanded, engine=pg_content_clean)
assert repeat.release_id == second.release_id
assert repeat.pointers_updated == 0
```

Then mutate one already published synthetic persona byte, add one new definition that sorts before the failing kind, assert `ImmutableContentChanged`, and verify both the release head and definition count remain unchanged.

- [ ] **Step 2: Run the test and fix only fixture defects**

```bash
RQC_PG_TEST_ADMIN_URL='postgresql+psycopg://rqc:rqc-local-only@localhost:54329/postgres' \
  uv run pytest -q tests/test_character_pack_publish.py -m pg
```

The existing publisher should need no production-code change. If the test exposes a real publisher defect, stop and return to design review rather than expanding P0 silently.

- [ ] **Step 3: Run all content/PostgreSQL contract tests**

```bash
RQC_PG_TEST_ADMIN_URL='postgresql+psycopg://rqc:rqc-local-only@localhost:54329/postgres' \
  uv run pytest -q \
    tests/test_character_pack_publish.py \
    tests/test_content_publish.py \
    tests/test_content_registry_contract.py \
    tests/test_run_content_pins_v2.py \
    -m pg
```

Expected: all selected PostgreSQL tests pass with no skips.

- [ ] **Step 4: Commit Task 4**

```bash
git add tests/test_character_pack_publish.py tests/support/character_pack_template.py
git commit -m "test: prove post-deployment character pack publishing"
```

---

### Task 5: Documentation, full verification, and P0 handoff

**Files:**
- Modify: `README.md`
- Modify: `docs/character-authoring/r5-templates/README.md` only if verification reveals a missing command/example
- Create: `outputs/character-pack-release-p0-verification-20260824.md`

**Interfaces:**
- Consumes: completed closure API, templates, CLI, and PostgreSQL evidence.
- Produces: operator-facing command sequence and a handoff commit from which Track A and Track B can fork.

- [ ] **Step 1: Document the post-deployment flow**

Add this operator sequence near the character-authoring section:

```bash
uv run relationship-quest-content pack-validate \
  --data-dir data \
  --quest <new-character-quest-revision>

RQC_CONTENT_DATABASE_URL='<environment publisher DSN>' \
  uv run relationship-quest-content publish --data-dir data

RQC_CONTENT_DATABASE_URL='<environment publisher DSN>' \
  uv run relationship-quest-content verify --data-dir data
```

State explicitly that the new quest pointer affects new sessions, existing runs keep exact pins, and schema/stage/action expansion still requires code deployment.

- [ ] **Step 2: Run the complete repository gates**

```bash
scripts/gate_all.sh
RQC_PG_TEST_ADMIN_URL='postgresql+psycopg://rqc:rqc-local-only@localhost:54329/postgres' \
  scripts/gate_postgres.sh
git diff --check
```

Expected:

- serving and evaluation lanes pass;
- PostgreSQL publish/verify and all pg tests pass;
- no whitespace errors.

- [ ] **Step 3: Record bounded verification evidence**

Create `outputs/character-pack-release-p0-verification-20260824.md` containing:

- branch and commit under test;
- Character Pack v1 closure fields;
- exact `pack-validate` command and exit status;
- serving/evaluation/PostgreSQL pass counts;
- release IDs from the synthetic publish test only if emitted by the test report;
- confirmation of zero migrations, zero Admin routes, and zero new LLM calls;
- remaining Track A and Track B ownership.

Do not include content bodies, API keys, DSNs, or raw user transcripts.

- [ ] **Step 4: Commit Task 5**

```bash
git add README.md docs/character-authoring/r5-templates/README.md \
  outputs/character-pack-release-p0-verification-20260824.md
git commit -m "docs: hand off the character pack release foundation"
```

- [ ] **Step 5: Request final review and prepare integration**

Review the complete diff against the spec, fix every Critical/Important finding, rerun both gates after fixes, and use `superpowers:finishing-a-development-branch`. Do not create Track A or Track B worktrees until the P0 branch is merged to `main` and the merged tree is green.
