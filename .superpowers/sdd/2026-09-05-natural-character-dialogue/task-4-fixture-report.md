# Task 4 fixture integration report

Date: 2026-09-05  
Branch: `codex/rp-natural-dialogue`  
Starting HEAD: `d78e75b`  
Worktree: `/Users/johnhuh619/projects/relationship-quest-chat/.worktrees/rp-natural-dialogue`

## Result

The serving gate is green after adapting test fixtures and current-release assertions to the
shipping five-character graph on `split-frame-r5-v13` / `writerRegister=v3`.

The historical repository contract fixture remains deliberately pinned to frame v12 and now
publishes only its two synthetic canonical-UID quests. Character-pack template fixtures continue
to include the five shipping active quests, so their three synthetic bundles are materialized as
test-only revisions that use the current active frame and writer register. This separates the two
fixture purposes without weakening the production one-frame-per-release invariant.

Current-content assertions, mutation tests, catalog checks, CLI tests, README/deployment examples,
and the immutable asset inventory now name the shipping revisions. Archived v1/v2 content and old
revision files remain unchanged. The official freeze script refreshed the 20 served-wire entries
after the serving candidate was frozen.

No production source or authored content was changed. No database, provider, or network call was
made. No commit was created; the controller retains the commit window.

## Root causes and fixes

### Historical repository contract fixture

`materialize_repository_contract_content()` copied the current manifest and appended two
synthetic v12-frame quests. After shipping moved to v13, the copied five active quests made the
fixture a mixed-frame release, correctly rejected by `AggregateCompiler`.

The helper now removes copied `ACTIVE` quest pointers before adding its two synthetic pointers.
Its concrete repository and snapshot consumers need the historical Han-derived v12 runtime; they
do not need current shipping packs. A regression test asserts that the active loaded pointer set
is exactly those two synthetic quests.

The offline provider canary had reused this historical fixture while opening a real active Lee
Seoyeon UID. `_new_run()` now accepts an explicit content repository, and the canary compiles the
real local `data/` tree and supplies that repository. The canary therefore tests current content,
while repository compatibility tests retain their v12 fixture.

### Character-pack template fixtures

The template helper intentionally keeps the copied shipping active pointers and adds a synthetic
pack. Its generic source bundles were pinned to v12, again creating a mixed-frame release.

For each synthetic chapter, the helper now copies the selected generic bundle into a unique,
test-only revision and assigns the current active frame and writer register derived from the
shipping manifest. Production files remain untouched. The resulting release contains six active
packs on one current writer contract and preserves the authoring template's prompt-role content.

### Current-release tests and docs

Tests that mutate active files now target the v13/v14/v17 quest graph, v10/v11/v13 chapter
definitions, current persona and bundle revisions, and the v2 free-chat graph. This restores the
tests' intended behavior: they mutate the actual active closure instead of silently editing an
inactive historical file.

The content-bump legacy reconstruction now treats the newly superseded quest revisions as
historical inputs and preserves its old v4/v5 wire-compatibility purpose. README rollout/canary
references and the current deployment catalog example name the active revisions.

The chapter asset inventory now checks all 69 immutable files. It models multiple revisions per
chapter ID explicitly and verifies that the legacy chapter-ID loader rejects those ambiguous IDs.
Definitions continue to select assets by exact revision.

### Served-wire fixture

`uv run python scripts/freeze_served_wire.py` rewrote exactly 20 existing entries; no roster keys
were added or removed. Review of the field-level diff showed:

- dialogue hash changed for all 20 chapters;
- assessment, final, and legacy repair hashes changed for the 15 gated chapters;
- the five free-chat entries retained null assessment/final/repair values;
- dialogue and repair request counts were unchanged for all 20;
- user-final-message hashes were unchanged for all 20.

This matches the frozen v3/frame-v13 active content change: authored writer inputs changed, while
roster shape, call topology, free-chat role absence, and the shared user-final contract did not.

## Changed files owned by this integration fix

- `tests/support/content_artifacts.py`
- `tests/support/character_pack_template.py`
- `tests/test_split_run_repository_contract.py`
- `tests/test_chat_canaries.py`
- `tests/test_character_pack_templates.py`
- `tests/test_content_bump.py`
- `tests/test_aggregate_compiler.py`
- `tests/test_aggregate_content_repository.py`
- `tests/test_chapter_template_assets.py`
- `tests/test_content_loader.py`
- `tests/test_content_cli_main.py`
- `tests/test_free_chat_catalog.py`
- `tests/test_poc_character_catalog.py`
- `tests/test_poc_live_play_acceptance.py`
- `tests/fixtures/prompt_hashes/served-wire.json`
- `README.md`
- `docs/deployment/chat-svc-internal-api.md`
- `.superpowers/sdd/2026-09-05-natural-character-dialogue/task-4-fixture-report.md`

## Verification evidence

All logs are under
`/Users/johnhuh619/projects/relationship-quest-chat/.worktrees/rp-natural-dialogue/outputs/natural-dialogue-20260905/`.

Initial expanded baseline, excluding the 20 intentionally deferred served-wire cases:

```text
uv run pytest --lf -k 'not served_wire_matches_fixture' -q
47 failed, 20 deselected
```

Log: `integration-47-baseline.log`.

Character-pack/admin fixture family after current-contract isolation:

```text
uv run pytest -q tests/test_character_pack_templates.py \
  tests/test_admin_draft_validation.py tests/test_content_control_api.py \
  tests/test_content_control_service.py -m 'not pg'
49 passed
```

Log: `integration-template-family.log`.

Cached non-wire failures after all fixture/current-reference fixes:

```text
uv run pytest --lf -k 'not served_wire_matches_fixture' -q
18 passed, 20 deselected
```

Log: `integration-non-wire-rerun.log`.

Focused integration suite across all affected families:

```text
uv run pytest -q <13 affected test modules> -m 'not pg'
324 passed, 72 deselected
```

Log: `integration-focused-suite.log`.

Broad offline suite before served-wire refresh:

```text
env -u RQC_DATABASE_URL -u RQC_TEST_DATABASE_URL \
  uv run pytest -q -m 'not pg' -k 'not served_wire_matches_fixture'
2868 passed, 316 deselected
```

Log: `integration-offline-suite.log`.

Official served-wire refresh and focused verification:

```text
uv run python scripts/freeze_served_wire.py
wrote tests/fixtures/prompt_hashes/served-wire.json

uv run pytest -q tests/test_served_wire_snapshot.py tests/test_served_bundle_invariants.py
47 passed
```

Logs: `integration-freeze-served-wire.log`, `integration-served-wire.log`.

Owned-file Ruff and whitespace checks:

```text
uv run ruff check <owned Python files>
All checks passed!

git diff --check
clean
```

Log: `integration-ruff.log`.

Final complete serving gate with database variables removed:

```text
env -u RQC_DATABASE_URL -u RQC_TEST_DATABASE_URL bash scripts/gate_serving.sh
All checks passed!
43 canaries passed
2848 passed, 293 skipped
```

Log: `integration-full-gate.log`. No PostgreSQL lane ran.

Archived v1/v2 parser and frozen legacy-wire compatibility were also checked during the initial
fix: 39 focused compatibility tests passed. The final full gate includes those tests as well.

## Risks and limitations

- PostgreSQL tests were not executed by instruction. Both fixture publication paths compile and
  resolve in the non-PostgreSQL suites, including 67 repository-contract tests from the initial
  fix and the final serving gate's offline coverage.
- The template helper derives the current frame/register from the first active shipping pack. The
  production compiler still enforces one active frame for the whole release, so any future
  shipping disagreement fails validation rather than being hidden by the fixture.
- The served-wire fixture records deterministic request hashes and call shape. It does not measure
  provider output quality; the controller owns independent model-quality evidence.

## Integration review follow-up

Review found that the POC real-pipeline test proved v3 bundle selection, prompt-version metadata,
partner name, and actor identity, but did not directly prove that the active relationship
profile's speech register reached the captured provider requests.

The test now resolves the current persona and relationship profile from the same quest/chapter
closure used by the runtime. It derives both the exact
`[ACTIVE_SPEECH_LEVEL: <resolved level>]` marker and the fully rendered authored
`speechLevelBlocks` instruction from frame v13, including the resolved display name and
`addresseeStance`. Both the normal dialogue request and final dialogue request must contain the
marker and authored instruction. The actor-identity and prompt-version assertions remain.

This avoids pinning the test to a hardcoded chapter speech policy while detecting regressions that
select `writerRegister=v3` but omit profile register propagation from either runtime request.

Focused verification, with no provider or database calls:

```text
uv run pytest -q tests/test_poc_live_play_acceptance.py
5 passed in 0.36s

uv run ruff check tests/test_poc_live_play_acceptance.py
All checks passed!
```

Logs: `integration-review-fix-test.log`, `integration-review-fix-ruff.log`.
