# Chat-svc CI Content Contracts Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add base-aware revision immutability, deterministic evaluation-pin tooling, fail-fast repository validation, and independently actionable CI jobs.

**Architecture:** Put immutable content comparison in the serving package, pin calculation and evaluation registry loading in the evaluation package, and keep shell scripts as the shared local/CI entry points. GitHub Actions runs one cheap contract job before parallel serving, evaluation, and PostgreSQL jobs, then exposes one stable aggregate result to image publication.

**Tech Stack:** Python 3.12, argparse, dataclasses, subprocess Git plumbing, JSON, pytest, Ruff, uv 0.11.28, GitHub Actions YAML.

**Spec:** `docs/superpowers/specs/2026-09-04-chat-svc-ci-sustainability-design.md`

## Global Constraints

- Begin only after the baseline-normalization plan is merged.
- CI may read Git history but must not edit content, manifests, or commits.
- Semantic evaluation selections and Golden expectations remain author-owned.
- Derived digest writes require an explicit local `--write`; CI uses `--check` only.
- Contract validation must perform no provider call and require no provider credential.
- Missing base Git objects fail closed.
- Preserve action, uv, Python, and PostgreSQL version pinning already present in the workflow.
- Do not change branch protection or connect to RDS.

---

### Task 1: Implement base-aware immutable revision comparison

**Files:**
- Create: `src/relationship_quest_chat/content_cli/revision_contract.py`
- Modify: `src/relationship_quest_chat/content_cli/__main__.py`
- Create: `tests/test_content_revision_contract.py`
- Modify: `tests/test_content_cli_main.py`

**Interfaces:**
- Consumes: `KIND_DIRECTORIES`, `KIND_REVISION_FIELDS`, a candidate `data_dir`, and an explicit base Git object.
- Produces: `compare_revision_trees(base_ref: str, data_dir: Path, repo_root: Path) -> RevisionComparison` and CLI `relationship-quest-content validate-revisions --base-ref REF [--data-dir data]`.

- [ ] **Step 1: Write semantic comparison tests**

Add tests with a temporary Git repository and two commits:

```python
def test_existing_revision_semantic_change_is_rejected(git_content_repo):
    base = git_content_repo.commit_profile(revision="profile-r1", stance="old")
    git_content_repo.write_profile(revision="profile-r1", stance="changed")

    result = compare_revision_trees(base, git_content_repo.data, git_content_repo.root)

    assert [(item.kind, item.revision) for item in result.changed] == [
        ("relationship_profile", "profile-r1")
    ]


def test_format_only_change_and_new_revision_are_allowed(git_content_repo):
    base = git_content_repo.commit_profile(revision="profile-r1", stance="old")
    git_content_repo.reformat_profile("profile-r1")
    git_content_repo.write_profile(revision="profile-r2", stance="new")

    assert compare_revision_trees(base, git_content_repo.data, git_content_repo.root).ok


def test_existing_revision_deletion_is_rejected(git_content_repo):
    base = git_content_repo.commit_profile(revision="profile-r1", stance="old")
    git_content_repo.remove_profile("profile-r1")

    result = compare_revision_trees(base, git_content_repo.data, git_content_repo.root)
    assert [item.revision for item in result.deleted] == ["profile-r1"]
```

- [ ] **Step 2: Run the tests and confirm the module is missing**

```bash
uv run pytest -q tests/test_content_revision_contract.py
```

Expected: collection fails because `revision_contract` does not exist.

- [ ] **Step 3: Implement canonical identities and Git-tree loading**

Implement these exact public types and functions:

```python
@dataclass(frozen=True, slots=True)
class RevisionIdentity:
    kind: str
    revision: str
    path: str
    digest: str


@dataclass(frozen=True, slots=True)
class RevisionChange:
    kind: str
    revision: str
    path: str
    base_digest: str
    candidate_digest: str | None


@dataclass(frozen=True, slots=True)
class RevisionComparison:
    changed: tuple[RevisionChange, ...]
    deleted: tuple[RevisionChange, ...]

    @property
    def ok(self) -> bool:
        return not self.changed and not self.deleted


def canonical_digest(payload: object) -> str:
    encoded = json.dumps(
        payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def compare_revision_trees(
    base_ref: str,
    data_dir: Path,
    repo_root: Path,
) -> RevisionComparison:
    _require_commit(repo_root, base_ref)
    base = _load_git_identities(repo_root, base_ref, data_dir)
    candidate = _load_worktree_identities(repo_root, data_dir)
    changed: list[RevisionChange] = []
    deleted: list[RevisionChange] = []
    for key, base_identity in base.items():
        current = candidate.get(key)
        if current is None:
            deleted.append(_revision_change(base_identity, None))
        elif current.digest != base_identity.digest:
            changed.append(_revision_change(base_identity, current))
    order = lambda item: (item.kind, item.revision, item.path)
    return RevisionComparison(
        changed=tuple(sorted(changed, key=order)),
        deleted=tuple(sorted(deleted, key=order)),
    )
```

Implement `_load_git_identities` with argument arrays equivalent to
`("git", "ls-tree", "-r", "--name-only", base_ref, "--", directory)` and
`("git", "show", f"{base_ref}:{path}")`. Do not invoke a shell. Parse the
revision field from `KIND_REVISION_FIELDS`. Reject malformed JSON, duplicate
`(kind, revision)` identities, and an unavailable base ref with
`RevisionContractError`. Compare canonical digests and sort results by
`(kind, revision, path)`.

- [ ] **Step 4: Add the read-only CLI and bounded output test**

Add parser arguments:

```python
revision_validate = subparsers.add_parser(
    "validate-revisions",
    help="reject changed or deleted revisions relative to a Git base",
)
revision_validate.add_argument("--base-ref", required=True)
revision_validate.add_argument("--data-dir", default="data")
```

Dispatch before database settings are loaded. On failure, print one line per changed/deleted identity containing kind, revision, path, and digests; never print payload text. Return 1 for contract drift and 2 for an invalid invocation or unavailable base.

Run:

```bash
uv run pytest -q tests/test_content_revision_contract.py tests/test_content_cli_main.py
```

Expected: all new and existing CLI tests pass.

- [ ] **Step 5: Commit the revision contract**

```bash
git add \
  src/relationship_quest_chat/content_cli/revision_contract.py \
  src/relationship_quest_chat/content_cli/__main__.py \
  tests/test_content_revision_contract.py \
  tests/test_content_cli_main.py
git commit -m "feat(ci): validate immutable content revisions"
```

### Task 2: Implement deterministic evaluation pin inspection and writing

**Files:**
- Create: `packages/relationship-quest-eval/src/relationship_quest_eval/pin_sync.py`
- Modify: `packages/relationship-quest-eval/src/relationship_quest_eval/cli.py`
- Create: `packages/relationship-quest-eval/tests/test_pin_sync.py`
- Modify: `packages/relationship-quest-eval/tests/test_evaluation_cli.py`

**Interfaces:**
- Consumes: one evaluation dataset directory and repository-owned source assets.
- Produces: `build_pin_plan(dataset: Path, project_root: Path) -> PinPlan`, `write_pin_plan(plan: PinPlan) -> None`, and CLI `sync-pins --dataset PATH (--check | --write)`.

- [ ] **Step 1: Write red tests for check, write, idempotence, and semantic preservation**

Use copied manifests for the modular split, causal challenge, and R5 experiment-arm schemas:

```python
def test_check_reports_one_source_once_for_multiple_references(copied_project):
    copied_project.change_relationship_profile("han-seoyun-first-meeting-r1")
    plan = build_pin_plan(copied_project.causal_dataset, copied_project.root)

    assert len(plan.mismatches) == 1
    assert plan.mismatches[0].source_revision == "han-seoyun-first-meeting-r1"


def test_write_changes_only_derived_fields_and_is_idempotent(copied_project):
    before = copied_project.semantic_fields()
    first = build_pin_plan(copied_project.r5_arms, copied_project.root)
    write_pin_plan(first)
    second = build_pin_plan(copied_project.r5_arms, copied_project.root)

    assert second.mismatches == ()
    assert copied_project.semantic_fields() == before
```

- [ ] **Step 2: Run the tests and confirm the new API is absent**

```bash
uv run pytest -q packages/relationship-quest-eval/tests/test_pin_sync.py
```

Expected: collection fails because `relationship_quest_eval.pin_sync` does not exist.

- [ ] **Step 3: Implement a schema-adapter-based pin plan**

Implement these public data types:

```python
@dataclass(frozen=True, slots=True)
class PinOccurrence:
    manifest_path: Path
    json_path: tuple[str | int, ...]
    expected_digest: str


@dataclass(frozen=True, slots=True)
class PinMismatch:
    source_path: Path
    source_revision: str
    actual_digest: str
    occurrences: tuple[PinOccurrence, ...]


@dataclass(frozen=True, slots=True)
class PinPlan:
    manifest_path: Path
    payload: dict[str, object]
    mismatches: tuple[PinMismatch, ...]


def build_pin_plan(dataset: Path, project_root: Path) -> PinPlan:
    manifest_path = _resolve_manifest_path(dataset)
    payload = json.loads(manifest_path.read_text(encoding="utf-8"))
    adapter = _adapter_for_schema(payload.get("schemaVersion"))
    mismatches = adapter.collect_mismatches(
        manifest_path=manifest_path,
        payload=payload,
        project_root=project_root,
    )
    order = lambda item: (
        str(item.source_path), item.source_revision, item.actual_digest
    )
    return PinPlan(
        manifest_path,
        payload,
        tuple(sorted(_coalesce_by_source(mismatches), key=order)),
    )


def write_pin_plan(plan: PinPlan) -> None:
    updated = copy.deepcopy(plan.payload)
    for mismatch in plan.mismatches:
        for occurrence in mismatch.occurrences:
            if occurrence.manifest_path != plan.manifest_path:
                raise PinSyncError("pin plan contains a foreign manifest")
            _set_json_path(updated, occurrence.json_path, mismatch.actual_digest)
    _atomic_write_json(plan.manifest_path, updated)
```

Dispatch by manifest schema, not directory name. Support these initial schemas because they contain the currently gated derived pins:

- modular split manifests with `personaDigest`, `relationshipProfileDigest`, and prior archive digests;
- causal challenge manifests with `contextSources[].manifestHash` and `assetSources[].digest`;
- R5 experiment-arm manifests with journey, persona, relationship-profile, chapter-asset, prompt-template, and model-config digests.

Reuse existing repository loaders and digest functions where they already define
canonical identity. `_coalesce_by_source` groups every occurrence with the same
`(source_path, source_revision, actual_digest)` so one diagnostic still updates
every repeated pin. Preserve every non-derived JSON value. Write UTF-8 JSON
with two-space indentation and one final newline using an atomic temporary file
plus `os.replace`.

- [ ] **Step 4: Add mutually exclusive CLI modes and verify no-write behavior**

Add parser configuration:

```python
sync_pins = subparsers.add_parser("sync-pins")
sync_pins.add_argument("--dataset", type=Path, required=True)
mode = sync_pins.add_mutually_exclusive_group(required=True)
mode.add_argument("--check", action="store_true")
mode.add_argument("--write", action="store_true")
```

`--check` returns 1 for mismatches and performs no write. `--write` writes only derived fields and returns 0 after rebuilding the plan and proving it is clean. Both modes print one deduplicated source diagnostic; they do not print asset bodies.

Run:

```bash
uv run pytest -q \
  packages/relationship-quest-eval/tests/test_pin_sync.py \
  packages/relationship-quest-eval/tests/test_evaluation_cli.py
```

Expected: all tests pass.

- [ ] **Step 5: Commit the pin tool**

```bash
git add \
  packages/relationship-quest-eval/src/relationship_quest_eval/pin_sync.py \
  packages/relationship-quest-eval/src/relationship_quest_eval/cli.py \
  packages/relationship-quest-eval/tests/test_pin_sync.py \
  packages/relationship-quest-eval/tests/test_evaluation_cli.py
git commit -m "feat(eval): manage derived dataset pins"
```

### Task 3: Add the evaluation gate registry and fail-fast contract script

**Files:**
- Create: `data/evaluation/gate-registry-v1.json`
- Create: `packages/relationship-quest-eval/src/relationship_quest_eval/repository_gate.py`
- Modify: `packages/relationship-quest-eval/src/relationship_quest_eval/cli.py`
- Create: `packages/relationship-quest-eval/tests/test_repository_gate.py`
- Create: `tests/test_gate_fail_fast.py`
- Create: `scripts/gate_contracts.sh`
- Modify: `scripts/gate_evaluation.sh`
- Modify: `scripts/gate_all.sh`

**Interfaces:**
- Consumes: normalized content tree, explicit `RQC_CONTENT_BASE_REF`, and the gate registry.
- Produces: CLI `validate-repository`, shell entry point `scripts/gate_contracts.sh`, and evaluation pytest that runs only after repository validation.

- [ ] **Step 1: Write registry parser and dispatch tests**

The registry has this exact shape:

```json
{
  "schemaVersion": "evaluation-gate-registry-v1",
  "datasets": [
    {"path": "core-split-chapter-golden-v5.3.1", "loader": "split-chapter"},
    {"path": "core-split-chapter-golden-v5.7.0", "loader": "split-chapter"},
    {"path": "character-chat-causal-challenge-v1.0.0", "loader": "causal-challenge"},
    {"path": "persona-r5-cross-chapter-candidate-v1", "loader": "r5-experiment-arms"}
  ]
}
```

Test missing paths, duplicate paths, unsupported loaders, malformed registry
fields, successful dispatch, and aggregation of pin mismatches by source
identity. In `tests/test_gate_fail_fast.py`, copy the three shell gate entry
points to a temporary repository, put a recording `uv` executable first on
`PATH`, and make it exit 41 for `validate-revisions`. Assert that
`gate_all.sh` returns 41 and that neither the serving nor evaluation marker is
created. The workflow graph test in Task 5 separately proves that PostgreSQL
also depends on the contract job.

- [ ] **Step 2: Implement repository validation**

Implement:

```python
@dataclass(frozen=True, slots=True)
class GateDataset:
    path: Path
    loader: str


def load_gate_registry(evaluation_root: Path) -> tuple[GateDataset, ...]:
    path = evaluation_root / "gate-registry-v1.json"
    payload = json.loads(path.read_text(encoding="utf-8"))
    _validate_registry_payload(payload)
    return tuple(
        GateDataset(evaluation_root / item["path"], item["loader"])
        for item in payload["datasets"]
    )


def validate_repository(project_root: Path) -> tuple[PinMismatch, ...]:
    evaluation_root = project_root / "data" / "evaluation"
    journey_snapshot = load_cross_chapter_journey(
        evaluation_root / "core-cross-chapter-journey-v1"
    )
    mismatches: list[PinMismatch] = []
    for dataset in load_gate_registry(evaluation_root):
        _run_strict_loader(dataset, journey_snapshot=journey_snapshot)
        mismatches.extend(build_pin_plan(dataset.path, project_root).mismatches)
    return _coalesce_pin_mismatches(mismatches)
```

For `r5-experiment-arms`, load
`data/evaluation/core-cross-chapter-journey-v1` first and pass its snapshot to
`load_r5_experiment_arms`. Run each schema's existing strict loader and then
`build_pin_plan`. `_coalesce_pin_mismatches` merges occurrences by
`(source_path, source_revision, actual_digest)`, so every affected manifest path
and JSON location remains in the bounded diagnostic.

- [ ] **Step 3: Add `validate-repository` to the evaluation CLI**

The command accepts no dataset arguments. It returns 0 with a JSON summary containing dataset count and mismatch count, or 1 with bounded diagnostics. It must not call `load_evaluation_env`.

Run:

```bash
uv run pytest -q packages/relationship-quest-eval/tests/test_repository_gate.py
uv run relationship-quest-eval validate-repository
```

Expected: tests pass and the repository command exits 0 on the normalized baseline.

- [ ] **Step 4: Introduce fail-fast shell ordering**

Create `scripts/gate_contracts.sh`:

```bash
#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
BASE_REF="${RQC_CONTENT_BASE_REF:-origin/main}"
git cat-file -e "${BASE_REF}^{commit}" 2>/dev/null || {
  echo "content contract lane: unavailable base Git object: ${BASE_REF}" >&2
  exit 2
}
uv run relationship-quest-content validate-revisions --base-ref "$BASE_REF"
uv run relationship-quest-eval validate-repository
echo "content contract lane: OK"
```

Change `scripts/gate_evaluation.sh` so `validate-repository` is its first command and remove the three hardcoded dataset paths. Keep evaluation pytest second. Change `scripts/gate_all.sh` to run `gate_contracts.sh`, `gate_serving.sh`, then `gate_evaluation.sh`.

Run:

```bash
RQC_CONTENT_BASE_REF=HEAD scripts/gate_contracts.sh
scripts/gate_evaluation.sh
```

Expected: both commands pass without network access.

- [ ] **Step 5: Commit registry and scripts**

```bash
git add \
  data/evaluation/gate-registry-v1.json \
  packages/relationship-quest-eval/src/relationship_quest_eval/repository_gate.py \
  packages/relationship-quest-eval/src/relationship_quest_eval/cli.py \
  packages/relationship-quest-eval/tests/test_repository_gate.py \
  tests/test_gate_fail_fast.py \
  scripts/gate_contracts.sh scripts/gate_evaluation.sh scripts/gate_all.sh
git commit -m "feat(ci): fail fast on content contracts"
```

### Task 4: Isolate serving dependencies from evaluation dependencies

**Files:**
- Modify: `pyproject.toml`
- Modify: `uv.lock`
- Modify: `scripts/gate_serving.sh`
- Create: `tests/test_gate_dependency_isolation.py`

**Interfaces:**
- Consumes: uv dependency groups and `UV_NO_SYNC`.
- Produces: a `serving-test` group that can run the serving gate without installing `relationship-quest-eval`.

- [ ] **Step 1: Add a subprocess test for the isolated environment contract**

Test a temporary environment with these commands:

```python
commands = (
    ("uv", "sync", "--frozen", "--no-default-groups", "--group", "serving-test"),
    ("uv", "run", "--no-sync", "python", "-c", "import relationship_quest_chat"),
    (
        "uv", "run", "--no-sync", "python", "-c",
        "import importlib.util; assert importlib.util.find_spec('relationship_quest_eval') is None",
    ),
)
```

The test sets `UV_PROJECT_ENVIRONMENT` to a temporary directory and asserts all commands exit 0.

- [ ] **Step 2: Split the dependency groups and refresh the lock**

Change `pyproject.toml` to:

```toml
[dependency-groups]
serving-test = [
    "pytest>=8.4.0",
    "pyyaml>=6.0,<7",
    "ruff>=0.14.0",
]
dev = [
    "pytest>=8.4.0",
    "pyyaml>=6.0,<7",
    "ruff>=0.14.0",
    "relationship-quest-eval",
]
```

Run `uv lock` and verify that the resolved package versions do not change unexpectedly.

- [ ] **Step 3: Make prepared CI environments stable**

Keep local automatic sync behavior, but document and test that CI invokes the script with `UV_NO_SYNC=1`. Do not hardcode `--no-sync` inside the local script. Add this guard near the top of `gate_serving.sh`:

```bash
if [[ "${RQC_ASSERT_NO_EVAL_DIST:-0}" == "1" ]]; then
  uv run python -c "import importlib.util; assert importlib.util.find_spec('relationship_quest_eval') is None"
fi
```

- [ ] **Step 4: Run isolated and normal gates**

```bash
SERVING_ENV="$(mktemp -d)"
UV_PROJECT_ENVIRONMENT="$SERVING_ENV" \
  uv sync --frozen --no-default-groups --group serving-test
UV_PROJECT_ENVIRONMENT="$SERVING_ENV" UV_NO_SYNC=1 RQC_ASSERT_NO_EVAL_DIST=1 \
  scripts/gate_serving.sh
rm -rf "$SERVING_ENV"
uv sync --frozen
```

Expected: the isolated serving gate passes without the eval distribution; the normal developer environment restores successfully.

- [ ] **Step 5: Commit dependency isolation**

```bash
git add pyproject.toml uv.lock scripts/gate_serving.sh tests/test_gate_dependency_isolation.py
git commit -m "build(ci): isolate serving test dependencies"
```

### Task 5: Split the GitHub Actions jobs and add a stable summary gate

**Files:**
- Modify: `.github/workflows/backend.yml`
- Modify: `tests/test_backend_ci_contract.py`

**Interfaces:**
- Consumes: all shell gates from Tasks 3 and 4.
- Produces: jobs `content-contract`, `serving`, `evaluation`, `postgres`, and `test-summary`; `publish` depends on `test-summary`.

- [ ] **Step 1: Replace the one-job workflow expectations with graph assertions**

Add parsed-YAML assertions equivalent to:

```python
jobs = _jobs()
assert set(("content-contract", "serving", "evaluation", "postgres", "test-summary")) <= jobs.keys()
assert jobs["serving"]["needs"] == "content-contract"
assert jobs["evaluation"]["needs"] == "content-contract"
assert jobs["postgres"]["needs"] == "content-contract"
assert set(jobs["test-summary"]["needs"]) == {
    "content-contract", "serving", "evaluation", "postgres"
}
assert jobs["publish"]["needs"] == ["test-summary"]
```

Also assert that only `postgres` owns the PostgreSQL service, the content job receives the event base SHA, every job has a timeout, and no job contains provider credentials.

- [ ] **Step 2: Run the workflow test and confirm the old graph fails**

```bash
uv run pytest -q tests/test_backend_ci_contract.py
```

Expected: failure because the workflow still has one `test` job.

- [ ] **Step 3: Implement the new job graph**

Use this base expression only in `content-contract`:

```yaml
env:
  RQC_CONTENT_BASE_REF: ${{ github.event_name == 'pull_request' && github.event.pull_request.base.sha || github.event.before }}
```

Use `actions/checkout` with `fetch-depth: 0` for `content-contract`. The serving job runs:

```yaml
- run: uv sync --frozen --no-default-groups --group serving-test
- run: scripts/gate_serving.sh
  env:
    UV_NO_SYNC: "1"
    RQC_ASSERT_NO_EVAL_DIST: "1"
```

The evaluation job runs a normal frozen sync and `scripts/gate_evaluation.sh`.
The PostgreSQL job owns the existing pinned service and runs
`scripts/gate_postgres.sh`. Set `timeout-minutes: 5` on `content-contract`, 25 on
each test lane, and 5 on `test-summary`. Each lane records its result and elapsed
seconds in `$GITHUB_STEP_SUMMARY`; this makes the two-minute contract target and
the 25-minute lane budgets observable. The aggregate job uses
`if: ${{ always() }}` and fails unless all four `needs.*.result` values equal
`success`.

- [ ] **Step 4: Verify YAML and all local gates**

```bash
uv run pytest -q tests/test_backend_ci_contract.py
RQC_CONTENT_BASE_REF=HEAD scripts/gate_all.sh
RQC_PG_TEST_ADMIN_URL=postgresql+psycopg://postgres:postgres-ci-only@127.0.0.1:5432/postgres \
  scripts/gate_postgres.sh
```

Expected: workflow tests and all available gates pass. PostgreSQL must run with zero skips.

- [ ] **Step 5: Commit the workflow decomposition**

```bash
git add .github/workflows/backend.yml tests/test_backend_ci_contract.py
git commit -m "ci: split backend verification lanes"
```
