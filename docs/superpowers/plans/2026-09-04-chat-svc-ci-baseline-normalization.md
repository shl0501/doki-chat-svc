# Chat-svc CI Baseline Normalization Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Restore every revisioned asset overwritten by `e2c6d78` to its original payload while preserving the newer behavior under the already-created newer revisions.

**Architecture:** Treat `e2c6d78^` as the last-good identity source for files that the commit modified in place. Restore only modified revision files, retain newly added revisions and the current pointer manifest, and prove that active quests use newer assets before making the repaired tree the future CI baseline.

**Tech Stack:** Git, JSON content assets, Python 3.12, pytest, relationship-quest content/evaluation CLIs, PostgreSQL 17.6.

**Spec:** `docs/superpowers/specs/2026-09-04-chat-svc-ci-sustainability-design.md`

## Global Constraints

- Do not modify branch protection, merge queues, or repository settings.
- Do not call provider APIs or connect to RDS.
- Do not repin an old evaluation dataset to accept changed bytes under an old revision.
- Preserve all files added by `e2c6d78`; only restore files reported as `M` under revisioned content directories.
- Preserve `data/pointers/content-pointers-v1.json` and all later intentional pointer changes.
- Use `apply_patch` for repository edits and stage only files named by this plan.
- Keep every existing unrelated working-tree change untouched.

---

### Task 1: Capture the immutable-mutation inventory and failing evidence

**Files:**
- Create: `docs/evaluations/content-revision-baseline-normalization-20260904.md`
- Reference: `data/evaluation/core-split-chapter-golden-v5.7.0/manifest.json`
- Reference: `data/evaluation/character-chat-causal-challenge-v1.0.0/manifest.json`

**Interfaces:**
- Consumes: Git objects `e2c6d78^` and `e2c6d78`.
- Produces: A reviewed inventory of exactly 36 relationship profiles and 18 chapter definitions that were modified in place.

- [ ] **Step 1: Reproduce the current contract failure before editing data**

```bash
uv run relationship-quest-eval validate-split-chapter-dataset \
  --dataset data/evaluation/core-split-chapter-golden-v5.7.0
uv run relationship-quest-eval validate-causal-challenge \
  --dataset data/evaluation/character-chat-causal-challenge-v1.0.0
```

Expected: both commands exit non-zero. The first names `relationshipProfileDigest`; the second names at least one relationship-profile `assetSource` digest.

- [ ] **Step 2: Generate the exact modified-file inventory**

```bash
git diff-tree --no-commit-id --name-status -r e2c6d78^ e2c6d78 -- data \
  | awk '$1 == "M" && ($2 ~ /^data\/relationship_profiles\// || $2 ~ /^data\/chapter_definitions\//) {print $2}' \
  | sort
```

Expected: 54 paths are printed: 36 below `data/relationship_profiles` and 18 below `data/chapter_definitions`.

- [ ] **Step 3: Prove that only newly added revisions serve the current active quests**

```bash
uv run relationship-quest-content pack-validate --quest lee-seoyeon-quest-v10 >/dev/null
uv run relationship-quest-content pack-validate --quest lee-haeun-quest-v11 >/dev/null
uv run relationship-quest-content pack-validate --quest han-somin-quest-v11 >/dev/null
uv run relationship-quest-content pack-validate --quest park-sera-quest-v15 >/dev/null
uv run relationship-quest-content pack-validate --quest seo-jian-quest-v11 >/dev/null
```

Expected: all five active quest closures validate. Inspection of those quest files shows that none references one of the 54 files as its currently served revision.

- [ ] **Step 4: Write the audit record**

Create `docs/evaluations/content-revision-baseline-normalization-20260904.md` with these sections and facts:

```markdown
# Content Revision Baseline Normalization — 2026-09-04

## Trigger

Commit `e2c6d78` changed 54 existing revision files in place: 36 relationship profiles and 18 chapter definitions. Evaluation manifests retained the historical digests and correctly rejected the changed bytes.

## Repair rule

Every `M` path in the two revision directories is restored from `e2c6d78^`. Files added by `e2c6d78`, later revisions, and the pointer manifest are retained. Existing evaluation manifests are not repinned.

## Active release evidence

The five active quest pointers resolve to `lee-seoyeon-quest-v10`, `lee-haeun-quest-v11`, `han-somin-quest-v11`, `park-sera-quest-v15`, and `seo-jian-quest-v11`. Their active closures use revisions added after the overwritten historical files.

## Verification

Record the exact commands and final pass/fail results from Task 4 of this plan.
```

Append the 54 sorted paths from Step 2 under an `## Restored paths` heading.

- [ ] **Step 5: Commit the reviewed inventory**

```bash
git add docs/evaluations/content-revision-baseline-normalization-20260904.md
git commit -m "docs(content): inventory overwritten revisions"
```

### Task 2: Restore the 36 historical relationship-profile revisions

**Files:**
- Modify: the 36 `data/relationship_profiles/*.json` paths listed as `M` by Task 1.
- Test: `packages/relationship-quest-eval/tests/test_r5_evaluation_candidate.py`
- Test: `packages/relationship-quest-eval/tests/test_causal_challenge_loader.py`

**Interfaces:**
- Consumes: exact blobs from `e2c6d78^` for the 36 modified paths.
- Produces: original schema-v1 bytes and original SHA-256 identities for all 36 revisions.

- [ ] **Step 1: Save and inspect the reverse patch without applying it**

```bash
PROFILE_PATHS="$(git diff-tree --no-commit-id --name-only --diff-filter=M -r \
  e2c6d78^ e2c6d78 -- data/relationship_profiles)"
git diff e2c6d78 e2c6d78^ -- $PROFILE_PATHS > /tmp/rqc-profile-restore.patch
git diff --stat e2c6d78 e2c6d78^ -- $PROFILE_PATHS
```

Expected: the patch changes exactly the 36 existing files, restores `chapter-relationship-profile-v1`, and removes only `addresseeStance` from those historical revisions. Newly added profile files do not appear.

- [ ] **Step 2: Apply the reviewed reverse hunks with `apply_patch`**

For every file in `/tmp/rqc-profile-restore.patch`, apply the hunk that restores
`schemaVersion` from `chapter-relationship-profile-v2` to
`chapter-relationship-profile-v1` and removes the complete `addresseeStance`
member introduced by `e2c6d78`.

```diff
-  "schemaVersion": "chapter-relationship-profile-v2",
+  "schemaVersion": "chapter-relationship-profile-v1",
```

Do not alter any other key or any file reported as `A` in `e2c6d78`.

- [ ] **Step 3: Prove all 36 files match their pre-change blobs exactly**

```bash
for path in $(git diff-tree --no-commit-id --name-only --diff-filter=M -r e2c6d78^ e2c6d78 -- data/relationship_profiles); do
  test "$(git hash-object "$path")" = "$(git rev-parse "e2c6d78^:$path")" || exit 1
done
```

Expected: exit code 0 with no output.

- [ ] **Step 4: Run the focused pin regressions**

```bash
uv run pytest -q \
  packages/relationship-quest-eval/tests/test_r5_evaluation_candidate.py \
  packages/relationship-quest-eval/tests/test_causal_challenge_loader.py
```

Expected: all tests pass; no relationship-profile digest mismatch remains.

- [ ] **Step 5: Commit the profile restoration**

```bash
git add -- $(git diff-tree --no-commit-id --name-only --diff-filter=M -r \
  e2c6d78^ e2c6d78 -- data/relationship_profiles)
git commit -m "fix(content): restore immutable relationship profiles"
```

### Task 3: Restore the 18 historical Park Sera chapter revisions

**Files:**
- Modify: `data/chapter_definitions/park-sera-date-hotel-cafe-v1.json` through `v6.json`.
- Modify: `data/chapter_definitions/park-sera-date-hotel-lounge-v1.json` through `v6.json`.
- Modify: `data/chapter_definitions/park-sera-first-meeting-club-v1.json` through `v6.json`.
- Test: `tests/test_content_loader.py`
- Test: `tests/test_served_bundle_invariants.py`

**Interfaces:**
- Consumes: exact blobs from `e2c6d78^` for the 18 modified chapter definitions.
- Produces: historical chapter revisions pointing to their original `context-r2` assets while later chapter revisions retain `context-r4`.

- [ ] **Step 1: Inspect the reverse chapter patch**

```bash
CHAPTER_PATHS="$(git diff-tree --no-commit-id --name-only --diff-filter=M -r \
  e2c6d78^ e2c6d78 -- data/chapter_definitions)"
git diff e2c6d78 e2c6d78^ -- $CHAPTER_PATHS > /tmp/rqc-chapter-restore.patch
git diff --stat e2c6d78 e2c6d78^ -- $CHAPTER_PATHS
```

Expected: exactly 18 one-line changes restore each historical `chapterAssetRevision` from the replacement `context-r4` revision to its original `context-r2` revision.

- [ ] **Step 2: Apply the 18 reviewed one-line hunks with `apply_patch`**

Use `/tmp/rqc-chapter-restore.patch` as the source of truth. Each applied hunk
changes only `chapterAssetRevision`, preserving its scene prefix and restoring
the suffix from `context-r4` to `context-r2`.

Do not change `park-sera-*-v7.json` or any later revision.

- [ ] **Step 3: Prove all 18 files match their original blobs**

```bash
for path in $(git diff-tree --no-commit-id --name-only --diff-filter=M -r e2c6d78^ e2c6d78 -- data/chapter_definitions); do
  test "$(git hash-object "$path")" = "$(git rev-parse "e2c6d78^:$path")" || exit 1
done
```

Expected: exit code 0 with no output.

- [ ] **Step 4: Validate both historical and active content closures**

```bash
uv run pytest -q tests/test_content_loader.py tests/test_served_bundle_invariants.py
uv run relationship-quest-content pack-validate --quest park-sera-quest-v8 >/dev/null
uv run relationship-quest-content pack-validate --quest park-sera-quest-v15 >/dev/null
```

Expected: tests pass and both quest revisions resolve without mutating any pointer.

- [ ] **Step 5: Commit the chapter restoration**

```bash
git add -- $(git diff-tree --no-commit-id --name-only --diff-filter=M -r \
  e2c6d78^ e2c6d78 -- data/chapter_definitions)
git commit -m "fix(content): restore immutable chapter definitions"
```

### Task 4: Verify the normalized baseline and complete the evidence record

**Files:**
- Modify: `docs/evaluations/content-revision-baseline-normalization-20260904.md`
- Test: `scripts/gate_all.sh`
- Test: `scripts/gate_postgres.sh`

**Interfaces:**
- Consumes: restored historical blobs from Tasks 2 and 3.
- Produces: a green baseline commit suitable for enabling base-aware revision enforcement in the next implementation plan.

- [ ] **Step 1: Verify that the known digest failures are gone**

```bash
uv run relationship-quest-eval validate-split-chapter-dataset \
  --dataset data/evaluation/core-split-chapter-golden-v5.7.0
uv run relationship-quest-eval validate-causal-challenge \
  --dataset data/evaluation/character-chat-causal-challenge-v1.0.0
```

Expected: both commands exit 0 and emit their validation summaries.

- [ ] **Step 2: Run all network-free serving and evaluation gates**

```bash
scripts/gate_all.sh
```

Expected: Ruff, serving pytest, evaluation pytest, and dataset validation all pass.

- [ ] **Step 3: Run the isolated PostgreSQL gate**

```bash
RQC_PG_TEST_ADMIN_URL=postgresql+psycopg://postgres:postgres-ci-only@127.0.0.1:5432/postgres \
  scripts/gate_postgres.sh
```

Expected: the disposable database is created, migrated, published, verified, tested with zero skips, and removed. If local PostgreSQL is unavailable, run this exact step in the existing GitHub Actions service job before merging; do not substitute a shared DB.

- [ ] **Step 4: Record exact results and confirm no old manifest was repinned**

```bash
test -z "$(git status --short -- data/evaluation)"
git status --short
```

Expected: no evaluation manifest change exists for this repair. Update the audit document's `Verification` section with command, exit status, test count, and PostgreSQL database-removal result.

- [ ] **Step 5: Commit the completed normalization evidence**

```bash
git add docs/evaluations/content-revision-baseline-normalization-20260904.md
git commit -m "docs(content): record normalized revision baseline"
```
