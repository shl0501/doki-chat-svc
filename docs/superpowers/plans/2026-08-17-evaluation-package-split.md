# Evaluation Package Split Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Move the evaluation harness (`src/relationship_quest_chat/evaluation`) and the combined-runtime archive (`src/relationship_quest_chat/legacy`) into a separate uv-workspace distribution `relationship-quest-eval` (import path `relationship_quest_eval`) so the serving image, the deploy test gate, and the evaluation lane are separated — with zero serving-logic change.

**Architecture:** Same repository, two distributions. Root `relationship-quest-chat` stays the serving package; new workspace member `packages/relationship-quest-eval` depends on it and is listed only in the root `dev` dependency group, so `uv sync` (dev) installs both while the Dockerfile's existing `uv sync --frozen --no-dev` excludes it structurally. Repository-root path derivation inside the harness is centralised in `relationship_quest_eval.paths`. Tests split into a serving lane (`tests/`, must not import eval) and an evaluation lane (`packages/relationship-quest-eval/tests/`, may import serving).

**Tech Stack:** Python 3.12, uv 0.11 workspaces, setuptools `src/` layout, pytest (root `pyproject` config, `pythonpath = ["src", "."]`), ruff, Docker (`docker/chat-svc.Dockerfile`).

**Spec:** `docs/superpowers/specs/2026-08-17-evaluation-package-split-design.md` (§14 migration order, §15 completion criteria, §16 old→new path map).

## Global Constraints

- Serving tree `src/relationship_quest_chat/` changes are **deletions only** (plus one comment wording in `application/run_support.py`). No logic edits.
- **No compatibility shim**: `relationship_quest_chat.evaluation` and `relationship_quest_chat.legacy` must not exist or be importable after the move (hex alias-gone list locks it).
- Rule: *serving `tests/` never imports `relationship_quest_eval`; eval tests may import serving.*
- Data stays in place: `data/evaluation/`, `data/evaluators/`, `data/models/*` paths are unchanged; they are only excluded from the Docker image.
- Every provider-calling eval command stays dry-run by default (untouched by this plan).
- Commit after each task with the repo template (`type(scope): summary` + `[왜]/[무엇을]/[영향]`, no `Refs:`), trailer `Co-Authored-By: Claude Fable 5 <noreply@anthropic.com>`. Never use destructive git commands.
- Run everything from the repository root with `uv run …`. Use the session scratchpad (not `/tmp`) for throwaway files.
- Baseline to preserve: `uv run pytest -q` = **1802 passed, 161 skipped** (measured at `e79f638` in the worktree; CLAUDE.md §6 still quotes the older 1778/158); `uv run ruff check .` clean. After the split, serving lane + eval lane totals must equal the baseline plus the tests this plan adds (Task 2: 6, Task 6: 1).
- `CLAUDE.md` currently carries **uncommitted edits from another session** (tts voice channel, §5·§9-21). Task 9 must edit the live file with targeted `Edit`s and never rewrite it; if unrelated hunks are present when committing Task 9, stop and ask the user how to stage (do not commit foreign hunks).

---

### Task 0: Baseline capture and pre-flight

**Files:**
- Read only.

- [ ] **Step 1: Record the baseline counts**

Run:
```bash
uv run pytest -q 2>&1 | tail -1
uv run ruff check . | tail -1
git rev-parse --short HEAD
```
Expected: `1802 passed, 161 skipped …`, `All checks passed!`, HEAD = `e79f638` or later. Write the three lines into `<scratchpad>/split-baseline.txt`.

- [ ] **Step 2: Confirm the working tree state**

Run: `git status --short`
Expected: `M CLAUDE.md` (foreign tts hunks — leave alone) plus untracked dirs (`.claude/`, `_workspace/`, `outputs/`, older plans/specs). Nothing else modified. If other tracked files are modified, stop and ask the user.

- [ ] **Step 3: Confirm the file inventory this plan moves**

Run:
```bash
ls src/relationship_quest_chat/evaluation | wc -l          # 57 entries incl. observability/, __pycache__
ls src/relationship_quest_chat/legacy                        # __init__ author_turn in_memory managed_prompt replay repository
grep -rl "relationship_quest_chat.evaluation\|relationship_quest_chat.legacy" tests | wc -l   # 64
```
Expected: 64 test files reference the two packages (60 evaluation + 4 legacy-only, with `test_hexagonal_boundaries.py`, `test_poc_generation.py`, `test_poc_live_generation.py` among the 60 — those three stay in `tests/`).

---

### Task 1: Workspace skeleton (no code moves)

**Files:**
- Create: `packages/relationship-quest-eval/pyproject.toml`
- Create: `packages/relationship-quest-eval/src/relationship_quest_eval/__init__.py`
- Modify: `pyproject.toml` (root)
- Modify: `uv.lock` (regenerated)

**Interfaces:**
- Produces: importable empty package `relationship_quest_eval`; root dev group depends on `relationship-quest-eval` (workspace); pytest `pythonpath = ["src", "."]`.

- [ ] **Step 1: Create the member pyproject**

Write `packages/relationship-quest-eval/pyproject.toml`:
```toml
[project]
name = "relationship-quest-eval"
version = "0.1.0"
description = "Evaluation harness for relationship-quest-chat: Golden datasets, live runners, Langfuse mirrors, judges, release gate."
requires-python = ">=3.12,<3.13"
dependencies = [
    "relationship-quest-chat",
]

[build-system]
requires = ["setuptools>=69"]
build-backend = "setuptools.build_meta"

[tool.setuptools]
package-dir = {"" = "src"}

[tool.setuptools.packages.find]
where = ["src"]

[tool.uv.sources]
relationship-quest-chat = { workspace = true }

[tool.ruff]
extend = "../../pyproject.toml"
```
(No `readme` field on purpose — the Docker build stage copies only this file. `[project.scripts]` is added in Task 3 together with removing it from the root, so two distributions never claim the same console script.)

- [ ] **Step 2: Create the empty package**

Write `packages/relationship-quest-eval/src/relationship_quest_eval/__init__.py`:
```python
"""Evaluation harness distribution for relationship-quest-chat (populated in the split cycle)."""
```

- [ ] **Step 3: Register the workspace in the root pyproject**

Edit root `pyproject.toml`:
- Under `[dependency-groups]`, change `dev` to:
```toml
[dependency-groups]
dev = [
    "pytest>=8.4.0",
    "ruff>=0.14.0",
    "relationship-quest-eval",
]
```
- Append after the `[tool.setuptools.packages.find]` block:
```toml
[tool.uv.workspace]
members = ["packages/*"]

[tool.uv.sources]
relationship-quest-eval = { workspace = true }
```
- Change `[tool.pytest.ini_options]` `pythonpath = ["src"]` to `pythonpath = ["src", "."]`.

- [ ] **Step 4: Lock and sync**

Run: `uv lock && uv sync`
Expected: `uv.lock` gains a `relationship-quest-eval` package entry; sync installs both projects (editable). Then:
```bash
uv run python -c "import relationship_quest_eval, relationship_quest_chat; print(relationship_quest_eval.__file__)"
```
Expected: prints `…/packages/relationship-quest-eval/src/relationship_quest_eval/__init__.py`.

- [ ] **Step 5: Prove `--no-dev` excludes the member**

Run (throwaway environment in the scratchpad):
```bash
NODEV="$(mktemp -d "${TMPDIR:-/tmp}/rqc-nodev.XXXX")"
UV_PROJECT_ENVIRONMENT="$NODEV" uv sync --frozen --no-dev
"$NODEV/bin/python" -c "import relationship_quest_chat; print('serving ok')"
"$NODEV/bin/python" -c "import relationship_quest_eval" ; echo "exit=$?"
rm -rf "$NODEV"
```
Expected: `serving ok`; the second command prints `ModuleNotFoundError: No module named 'relationship_quest_eval'` and `exit=1`.

- [ ] **Step 6: Full suite still green**

Run: `uv run pytest -q 2>&1 | tail -1 && uv run ruff check .`
Expected: `1802 passed, 161 skipped`; ruff clean.

- [ ] **Step 7: Commit**

```bash
git add pyproject.toml uv.lock packages/relationship-quest-eval/pyproject.toml packages/relationship-quest-eval/src/relationship_quest_eval/__init__.py
git commit -F - <<'EOF'
build(workspace): add relationship-quest-eval workspace member

[왜]
평가 하네스를 서빙 distribution 밖으로 옮기려면 먼저 별도 distribution이 있어야
한다. 루트 dev 그룹에만 의존시켜 Dockerfile의 기존 --no-dev가 제외 경계가 되게 한다.

[무엇을]
- packages/relationship-quest-eval (빈 패키지) + uv workspace members
- 루트 dev 그룹에 relationship-quest-eval, pytest pythonpath에 "." 추가

[영향]
코드 이동 없음. 서빙 동작 불변. uv.lock 재생성.

Co-Authored-By: Claude Fable 5 <noreply@anthropic.com>
EOF
```

---

### Task 2: `relationship_quest_eval.paths` — root resolution and evaluation dotenv (TDD)

**Files:**
- Create: `packages/relationship-quest-eval/src/relationship_quest_eval/paths.py`
- Create: `packages/relationship-quest-eval/tests/test_paths.py` (directory has **no** `__init__.py`)

**Interfaces:**
- Produces:
  - `repo_root() -> Path` — repository root (dir whose `pyproject.toml` contains `name = "relationship-quest-chat"`), overridable by env `RQC_REPO_ROOT`; raises `RepoRootNotFound`.
  - `eval_package_root() -> Path` — `packages/relationship-quest-eval`.
  - `load_evaluation_env(root: Path | None = None) -> Path | None` — loads `<root>/.env.eval` if present, else `<root>/.env` with a stderr warning, else nothing; returns the file loaded.
  - `REPO_ROOT_ENV = "RQC_REPO_ROOT"`.

- [ ] **Step 1: Write the failing tests**

Create `packages/relationship-quest-eval/tests/test_paths.py`:
```python
from __future__ import annotations

import os
from pathlib import Path

import pytest

from relationship_quest_eval.paths import (
    REPO_ROOT_ENV,
    RepoRootNotFound,
    eval_package_root,
    load_evaluation_env,
    repo_root,
)


def test_repo_root_is_the_serving_project_directory(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(REPO_ROOT_ENV, raising=False)
    root = repo_root()
    assert (root / "pyproject.toml").is_file()
    assert 'name = "relationship-quest-chat"' in (root / "pyproject.toml").read_text()
    assert (root / "data" / "evaluation").is_dir()
    assert (root / "src" / "relationship_quest_chat").is_dir()


def test_repo_root_env_override_wins(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "x"\n')
    monkeypatch.setenv(REPO_ROOT_ENV, str(tmp_path))
    assert repo_root() == tmp_path.resolve()


def test_repo_root_env_override_must_point_at_a_project(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(REPO_ROOT_ENV, str(tmp_path / "missing"))
    with pytest.raises(RepoRootNotFound):
        repo_root()


def test_eval_package_root_is_the_workspace_member() -> None:
    root = eval_package_root()
    assert root.name == "relationship-quest-eval"
    assert (root / "pyproject.toml").is_file()
    assert (root / "src" / "relationship_quest_eval" / "paths.py").is_file()


def test_load_evaluation_env_prefers_env_eval(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / ".env").write_text("RQC_SPLIT_TEST_VAR=from-env\n")
    (tmp_path / ".env.eval").write_text("RQC_SPLIT_TEST_VAR=from-env-eval\n")
    monkeypatch.delenv("RQC_SPLIT_TEST_VAR", raising=False)
    loaded = load_evaluation_env(tmp_path)
    assert loaded == tmp_path / ".env.eval"
    assert os.environ["RQC_SPLIT_TEST_VAR"] == "from-env-eval"
    assert capsys.readouterr().err == ""
    monkeypatch.delenv("RQC_SPLIT_TEST_VAR", raising=False)


def test_load_evaluation_env_falls_back_to_env_with_warning(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / ".env").write_text("RQC_SPLIT_TEST_VAR=from-env\n")
    monkeypatch.delenv("RQC_SPLIT_TEST_VAR", raising=False)
    loaded = load_evaluation_env(tmp_path)
    assert loaded == tmp_path / ".env"
    assert os.environ["RQC_SPLIT_TEST_VAR"] == "from-env"
    assert ".env.eval" in capsys.readouterr().err
    monkeypatch.delenv("RQC_SPLIT_TEST_VAR", raising=False)
    assert load_evaluation_env(tmp_path / "empty-dir-that-does-not-exist") is None
```

- [ ] **Step 2: Run to verify they fail**

Run: `uv run pytest -q packages/relationship-quest-eval/tests/test_paths.py`
Expected: FAIL with `ModuleNotFoundError: No module named 'relationship_quest_eval.paths'`.

- [ ] **Step 3: Implement `paths.py`**

Create `packages/relationship-quest-eval/src/relationship_quest_eval/paths.py`:
```python
"""Repository- and package-root resolution for the evaluation harness.

The harness reads git-authored content (`data/`), evaluation datasets
(`data/evaluation`), judge definitions (`data/evaluators`) and dotenv files from
the *repository* root. Since the split into `packages/relationship-quest-eval`
that root is no longer an ancestor at a fixed depth, so every path derivation
goes through this module instead of `Path(__file__).parents[n]`.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

from dotenv import load_dotenv

REPO_ROOT_ENV = "RQC_REPO_ROOT"
_ROOT_PROJECT_MARKER = 'name = "relationship-quest-chat"'
ENV_EVAL_FILENAME = ".env.eval"
ENV_FALLBACK_FILENAME = ".env"


class RepoRootNotFound(RuntimeError):
    """The serving repository root could not be located."""


def repo_root() -> Path:
    """Return the repository root (the directory holding the serving pyproject)."""

    override = os.environ.get(REPO_ROOT_ENV)
    if override:
        root = Path(override).expanduser().resolve()
        if not (root / "pyproject.toml").is_file():
            raise RepoRootNotFound(f"{REPO_ROOT_ENV}={override!r} has no pyproject.toml")
        return root
    here = Path(__file__).resolve()
    for candidate in (here.parent, *here.parents):
        pyproject = candidate / "pyproject.toml"
        if pyproject.is_file() and _ROOT_PROJECT_MARKER in pyproject.read_text(encoding="utf-8"):
            return candidate
    raise RepoRootNotFound(
        "could not find the relationship-quest-chat repository root above "
        f"{here}; set {REPO_ROOT_ENV} explicitly"
    )


def eval_package_root() -> Path:
    """Return `packages/relationship-quest-eval` (this distribution's root)."""

    return Path(__file__).resolve().parents[2]


def load_evaluation_env(root: Path | None = None) -> Path | None:
    """Load `.env.eval` (preferred) or `.env` (fallback, with a warning) from ``root``.

    Evaluation runs must use their own Langfuse project and provider keys —
    see docs/evaluations/evaluation-environment-policy.md. Returns the file that
    was loaded, or None when neither exists.
    """

    base = root if root is not None else repo_root()
    preferred = base / ENV_EVAL_FILENAME
    fallback = base / ENV_FALLBACK_FILENAME
    if preferred.is_file():
        load_dotenv(preferred)
        return preferred
    if fallback.is_file():
        print(
            f"warning: {ENV_EVAL_FILENAME} not found under {base}; falling back to "
            f"{ENV_FALLBACK_FILENAME}. Evaluation runs should use their own keys "
            "(docs/evaluations/evaluation-environment-policy.md).",
            file=sys.stderr,
        )
        load_dotenv(fallback)
        return fallback
    return None


__all__ = [
    "ENV_EVAL_FILENAME",
    "ENV_FALLBACK_FILENAME",
    "REPO_ROOT_ENV",
    "RepoRootNotFound",
    "eval_package_root",
    "load_evaluation_env",
    "repo_root",
]
```

- [ ] **Step 4: Run to verify they pass**

Run: `uv run pytest -q packages/relationship-quest-eval/tests/test_paths.py`
Expected: `6 passed`.

- [ ] **Step 5: Ruff and commit**

Run: `uv run ruff check packages`
Expected: clean.
```bash
git add packages/relationship-quest-eval/src/relationship_quest_eval/paths.py packages/relationship-quest-eval/tests/test_paths.py
git commit -F - <<'EOF'
feat(eval): add paths module for repo-root and .env.eval resolution

[왜]
evaluation/ 안의 Path(__file__).parents[3] 15군데는 패키지가 packages/ 아래로
내려가면 전부 틀린 루트를 가리킨다. 루트 해석과 평가 전용 dotenv 로드를 한 곳에 둔다.

[무엇을]
- relationship_quest_eval.paths: repo_root()(RQC_REPO_ROOT override), eval_package_root(),
  load_evaluation_env()(.env.eval 우선, .env 폴백 + 경고)
- 첫 eval 레인 테스트 6건 (packages/relationship-quest-eval/tests, __init__ 없음)

[영향]
아직 호출부 없음. 서빙 불변.

Co-Authored-By: Claude Fable 5 <noreply@anthropic.com>
EOF
```

---

### Task 3: Move `evaluation/` into the eval package and rename imports

**Files:**
- Move: `src/relationship_quest_chat/evaluation/**` → `packages/relationship-quest-eval/src/relationship_quest_eval/**`
- Modify: every `*.py` under `packages/relationship-quest-eval/src`, `src/relationship_quest_chat` (comment only), `tests/` (import strings), except `tests/test_hexagonal_boundaries.py` (manual edit)
- Modify: `packages/relationship-quest-eval/src/relationship_quest_eval/{cli.py,split_golden_loader.py,modular_golden.py,response_contract_judge.py,judge_evaluators.py,causal_challenge_loader.py,completion_model_identity_policy.py}` (root/dotenv sites)
- Modify: `pyproject.toml` (root, remove script), `packages/relationship-quest-eval/pyproject.toml` (add script)
- Modify: `tests/test_response_contract_judge.py` (component directories), `tests/test_hexagonal_boundaries.py` (observability assertion), and the four CLI tests that monkeypatch `cli.load_dotenv` by name — `tests/test_evaluation_cli.py`, `tests/test_assessor_vocabulary_cli.py`, `tests/test_writer_register_cli.py`, `tests/test_r5_evaluation_cli.py` — whose patch target becomes `load_evaluation_env` (execution note: `cli.py` actually has 23 dotenv sites, not 11)

**Interfaces:**
- Consumes: `relationship_quest_eval.paths.repo_root`, `load_evaluation_env` (Task 2).
- Produces: `relationship_quest_eval.<module>` for every former `relationship_quest_chat.evaluation.<module>`; console script `relationship-quest-eval` served by the eval package.

- [ ] **Step 1: Move the files with git**

```bash
DST=packages/relationship-quest-eval/src/relationship_quest_eval
git mv -f src/relationship_quest_chat/evaluation/__init__.py "$DST/__init__.py"
for f in src/relationship_quest_chat/evaluation/*.py; do git mv "$f" "$DST/"; done
git mv src/relationship_quest_chat/evaluation/observability "$DST/observability"
rm -rf src/relationship_quest_chat/evaluation        # only __pycache__ remains
git status --short | grep -c "^R"                    # expect 57 renames (56 modules + observability files counted individually → ≥ 57)
```
Expected: `src/relationship_quest_chat/evaluation` no longer exists; `git status` shows renames (`R`), no deletions of tracked files.

- [ ] **Step 2: Rename the import path everywhere except the hex boundary test**

```bash
git ls-files 'packages/relationship-quest-eval/src/**/*.py' 'src/**/*.py' 'tests/*.py' 'tests/**/*.py' \
  | grep -v '^tests/test_hexagonal_boundaries.py$' \
  | xargs perl -pi -e 's/relationship_quest_chat\.evaluation/relationship_quest_eval/g'
grep -rn "relationship_quest_chat.evaluation" src packages tests --include='*.py' | grep -v test_hexagonal_boundaries
```
Expected: the final grep prints nothing. (`application/run_support.py` lines 411-413 comment now says `relationship_quest_eval.*` — that is the intended wording.)

- [ ] **Step 3: Replace the 15 repo-root derivations**

```bash
cd packages/relationship-quest-eval/src/relationship_quest_eval
perl -pi -e 's/Path\(__file__\)\.resolve\(\)\.parents\[3\]/repo_root()/g; s/Path\(__file__\)\.parents\[3\]/repo_root()/g' \
  cli.py split_golden_loader.py modular_golden.py response_contract_judge.py judge_evaluators.py causal_challenge_loader.py completion_model_identity_policy.py
cd - >/dev/null
grep -rn "parents\[3\]" packages/relationship-quest-eval/src
```
Expected: no output. Then add the import to each of the seven files (place it with the other first-party imports; ruff will sort):
```python
from relationship_quest_eval.paths import repo_root
```
For module-level constants this makes e.g. `split_golden_loader.py:77` read `_DATA_DIR = repo_root() / "data"` and `judge_evaluators.py:14` `_DEFAULT_ROOT = repo_root() / "data" / "evaluators"`.

- [ ] **Step 4: Fix the effective-evaluator component roots (`response_contract_judge.py`)**

The digest hashes `evaluation/*.py` and `domain/**` files relative to one package directory. After the split those live in two packages. Replace the `directory = package_directory or …` block: change the signature `package_directory: Path | None = None` → keep the parameter name but resolve per component. Edit `_effective_evaluator_digest`:
```python
def _component_path(parent: str, name: str) -> Path:
    if parent == "evaluation":
        return Path(__file__).resolve().parent / name
    import relationship_quest_chat

    return Path(relationship_quest_chat.__file__).resolve().parent / parent / name
```
and inside `_effective_evaluator_digest` replace
```python
    directory = package_directory or Path(__file__).resolve().parents[1]
    component_names = tuple(f"{parent}/{name}" for parent, name in _EFFECTIVE_EVALUATOR_COMPONENTS)
    components = component_bytes or {
        f"{parent}/{name}": (directory / parent / name).read_bytes()
        for parent, name in _EFFECTIVE_EVALUATOR_COMPONENTS
    }
```
with
```python
    component_names = tuple(f"{parent}/{name}" for parent, name in _EFFECTIVE_EVALUATOR_COMPONENTS)
    components = component_bytes or {
        f"{parent}/{name}": (
            (package_directory / parent / name) if package_directory is not None
            else _component_path(parent, name)
        ).read_bytes()
        for parent, name in _EFFECTIVE_EVALUATOR_COMPONENTS
    }
```
Component *names* (`evaluation/response_contract_judge.py`, `domain/prompting/models.py`, …) stay identical so artifact keys do not change; the digest value changes because file bytes changed (import renames) — no test pins the literal digest.

Update `tests/test_response_contract_judge.py` lines 19-21:
```python
PROJECT_ROOT = Path(__file__).parents[1]
EVAL_SOURCE_DIRECTORY = (
    PROJECT_ROOT / "packages" / "relationship-quest-eval" / "src" / "relationship_quest_eval"
)
SERVING_SOURCE_DIRECTORY = PROJECT_ROOT / "src" / "relationship_quest_chat"
```
and replace every `PACKAGE_SOURCE_DIRECTORY / path` with `_component_file(path)` where:
```python
def _component_file(path: str) -> Path:
    parent, name = path.split("/", 1)
    if parent == "evaluation":
        return EVAL_SOURCE_DIRECTORY / name
    return SERVING_SOURCE_DIRECTORY / path
```
(`EVALUATION_SOURCE_DIRECTORY`/`PACKAGE_SOURCE_DIRECTORY` are removed.)

- [ ] **Step 5: Route dotenv through `load_evaluation_env`**

In `cli.py`: replace all ten `load_dotenv(project_root / ".env")` and the one `load_dotenv(repo_root() / ".env")` (former line 971) with `load_evaluation_env(project_root)` / `load_evaluation_env(repo_root())`; add `from relationship_quest_eval.paths import load_evaluation_env, repo_root` (merge with the import from Step 3); delete `from dotenv import load_dotenv` if it is now unused.
```bash
grep -n "load_dotenv" packages/relationship-quest-eval/src/relationship_quest_eval/cli.py
```
Expected: no output.

- [ ] **Step 6: Move the console script**

Root `pyproject.toml` `[project.scripts]`: delete the line `relationship-quest-eval = "relationship_quest_chat.evaluation.cli:main"`.
`packages/relationship-quest-eval/pyproject.toml`: add after `dependencies`:
```toml
[project.scripts]
relationship-quest-eval = "relationship_quest_eval.cli:main"
```
Run: `uv lock && uv sync && uv run relationship-quest-eval --help | head -3`
Expected: usage text prints.

- [ ] **Step 7: Minimal hex-boundary edit (observability location)**

In `tests/test_hexagonal_boundaries.py` add after `SRC = …`:
```python
ROOT = Path(__file__).resolve().parents[1]
EVAL_SRC = ROOT / "packages" / "relationship-quest-eval" / "src" / "relationship_quest_eval"
```
and change `test_adapters_observability_package_is_gone` to:
```python
def test_adapters_observability_package_is_gone() -> None:
    assert not (SRC / "adapters" / "observability").exists()
    assert not (SRC / "evaluation").exists()
    assert (EVAL_SRC / "observability" / "__init__.py").exists()
```

- [ ] **Step 8: Ruff-fix import ordering, then full verification**

```bash
uv run ruff check --fix . && uv run ruff check .
uv run pytest -q 2>&1 | tail -1
uv run pytest -q packages/relationship-quest-eval/tests 2>&1 | tail -1
grep -rn "relationship_quest_chat.evaluation" src packages --include='*.py'
```
Expected: ruff clean; `tests/` = `1802 passed, 161 skipped`; eval lane `6 passed`; last grep empty (the only remaining textual references are inside `tests/test_hexagonal_boundaries.py`, handled in Task 6).

- [ ] **Step 9: Commit**

```bash
git add -A src packages tests pyproject.toml uv.lock
git commit -F - <<'EOF'
refactor(eval): move evaluation harness into relationship_quest_eval

[왜]
서빙 wheel과 이미지에서 평가 하네스를 구조적으로 빼내기 위해 evaluation/을 별도
workspace distribution으로 옮긴다. 하네스는 서빙 컴파일러·엔진을 그대로 쓰므로 같은
repo에 남고 import 경로만 바뀐다(호환 shim 없음).

[무엇을]
- git mv src/relationship_quest_chat/evaluation → packages/relationship-quest-eval/src/relationship_quest_eval
- import relationship_quest_chat.evaluation.* → relationship_quest_eval.*
- Path(__file__).parents[3] 15군데 → paths.repo_root(); load_dotenv → load_evaluation_env
- effective evaluator digest 컴포넌트를 두 패키지 루트로 해석(키 이름 불변)
- relationship-quest-eval 콘솔 스크립트를 eval 패키지로 이동

[영향]
서빙 트리는 삭제 + run_support 주석 문구뿐. 평가 CLI 사용법 불변.

Co-Authored-By: Claude Fable 5 <noreply@anthropic.com>
EOF
```

---

### Task 4: Move `legacy/` into the eval package

**Files:**
- Move: `src/relationship_quest_chat/legacy/**` → `packages/relationship-quest-eval/src/relationship_quest_eval/legacy/**`
- Modify: eval src + `tests/` import strings (except hex test), `packages/…/relationship_quest_eval/legacy/__init__.py` docstring, `tests/test_hexagonal_boundaries.py` (three functions)

**Interfaces:**
- Produces: `relationship_quest_eval.legacy.{author_turn,in_memory,managed_prompt,replay,repository}`.

- [ ] **Step 1: Move and rename**

```bash
git mv src/relationship_quest_chat/legacy packages/relationship-quest-eval/src/relationship_quest_eval/legacy
rm -rf packages/relationship-quest-eval/src/relationship_quest_eval/legacy/__pycache__
git ls-files 'packages/relationship-quest-eval/src/**/*.py' 'src/**/*.py' 'tests/*.py' 'tests/**/*.py' \
  | grep -v '^tests/test_hexagonal_boundaries.py$' \
  | xargs perl -pi -e 's/relationship_quest_chat\.legacy/relationship_quest_eval.legacy/g'
grep -rn "relationship_quest_chat.legacy" src packages tests --include='*.py' | grep -v test_hexagonal_boundaries
```
Expected: last grep empty; `src/relationship_quest_chat/legacy` gone.

- [ ] **Step 2: Update the legacy package docstring**

Replace the docstring of `packages/relationship-quest-eval/src/relationship_quest_eval/legacy/__init__.py` with:
```python
"""Combined-turn (dialogue + assessment + objective offer) Core runtime, kept for the
historical evaluation runners (`relationship_quest_eval.live`,
`relationship_quest_eval.chapter_live`) and Golden v1~v4 regression material. It ships
only in the `relationship-quest-eval` distribution; serving packages under
`relationship_quest_chat` must not import it — `tests/test_hexagonal_boundaries.py`
locks that."""
```

- [ ] **Step 3: Hex-boundary edits for legacy**

In `tests/test_hexagonal_boundaries.py`:
- `test_application_does_not_import_adapters` and `test_domain_does_not_import_outer_layers`: change `or name.startswith("relationship_quest_chat.legacy")` → `or name.startswith("relationship_quest_eval.legacy")`.
- `test_serving_does_not_import_legacy`: replace the set comprehension condition with
```python
        if n == "relationship_quest_eval.legacy" or n.startswith("relationship_quest_eval.legacy.")
```
- `test_legacy_package_holds_the_combined_runtime`: change the first loop to
```python
    for name in ("author_turn", "replay", "managed_prompt", "repository", "in_memory"):
        assert (EVAL_SRC / "legacy" / f"{name}.py").exists(), name
    assert not (SRC / "legacy").exists()
```
(keep the stale-path assertions and the trailing comment).

- [ ] **Step 4: Verify**

```bash
uv run ruff check --fix . && uv run ruff check .
uv run pytest -q 2>&1 | tail -1
grep -rn "relationship_quest_chat.legacy\|relationship_quest_chat.evaluation" src packages --include='*.py'
```
Expected: ruff clean; `1802 passed, 161 skipped`; grep empty.

- [ ] **Step 5: Commit**

```bash
git add -A src packages tests
git commit -F - <<'EOF'
refactor(eval): move legacy combined runtime into relationship_quest_eval.legacy

[왜]
legacy/는 서빙 import 0, 평가의 은퇴 러너만 쓴다. 서빙 distribution에서 빼면 이미지에
서빙 코드만 남는다.

[무엇을]
- git mv src/relationship_quest_chat/legacy → relationship_quest_eval/legacy, import rename
- hex 경계 테스트의 legacy 규칙을 새 이름으로 유지

[영향]
서빙 트리 삭제뿐.

Co-Authored-By: Claude Fable 5 <noreply@anthropic.com>
EOF
```

---

### Task 5a: Extract shared test helpers (files stay in `tests/`)

**Files:**
- Create: `tests/support/__init__.py`, `tests/support/archives.py`
- Create: `packages/relationship-quest-eval/src/relationship_quest_eval/testing/__init__.py`, `…/testing/langfuse_fakes.py`, `…/testing/journey_runtime.py`
- Modify: `tests/test_poc_generation.py`, `tests/chapter_unlock.py`, `tests/test_poc_carryover_lineage.py`, `tests/test_poc_live_generation.py`, `tests/test_langfuse_split_prompt_gateway.py`, `tests/test_r5_langfuse_gateway.py`, `tests/test_cross_chapter_live.py`, and the importers listed below

**Interfaces:**
- Produces:
  - `tests.support.archives.make_pass_archive(chapter_id: str, resulting_stage: Stage, quest_session_id: str = "quest_test") -> ChapterDialogueArchive`
  - `relationship_quest_eval.testing.langfuse_fakes.{NotFoundError, FakeChatPrompt, FakeLangfusePromptClient, FakeLangfuseJourneyClient}`
  - `relationship_quest_eval.testing.journey_runtime.DeterministicAttemptRuntimeFactory`

- [ ] **Step 1: `tests/support/archives.py`**

Create `tests/support/__init__.py` (empty) and `tests/support/archives.py`:
```python
"""Serving-side test helpers shared by several test modules (no evaluation imports)."""

from __future__ import annotations

from relationship_quest_chat.domain.chapter.transcript import (
    SUCCESSFUL_CHAPTER_TRANSCRIPT_SCHEMA_VERSION,
    ChapterDialogueArchive,
)
from relationship_quest_chat.domain.prompting.models import ChatMessage, ChatRole
from relationship_quest_chat.domain.relationship.models import Stage


def make_pass_archive(
    chapter_id: str, resulting_stage: Stage, quest_session_id: str = "quest_test"
) -> ChapterDialogueArchive:
    return ChapterDialogueArchive(
        schema_version=SUCCESSFUL_CHAPTER_TRANSCRIPT_SCHEMA_VERSION,
        quest_session_id=quest_session_id,
        run_id=f"run_{chapter_id.lower()}",
        chapter_id=chapter_id,
        resulting_stage=resulting_stage,
        messages=(
            ChatMessage(role=ChatRole.USER, content="안녕하세요"),
            ChatMessage(role=ChatRole.ASSISTANT, content="안녕하세요, 반가워요"),
        ),
    )
```
Delete the `make_pass_archive` definition from `tests/test_poc_generation.py` (lines 104-118) and change its importers:
```bash
perl -pi -e 's/from tests\.test_poc_generation import make_pass_archive/from tests.support.archives import make_pass_archive/' tests/chapter_unlock.py tests/test_poc_carryover_lineage.py tests/test_poc_live_generation.py
grep -rn "make_pass_archive" tests | grep import
```
Expected: three importers now import from `tests.support.archives`; `test_poc_generation.py` imports it too if it still uses it (`grep -n make_pass_archive tests/test_poc_generation.py` — if used, add the same import; if unused, nothing).

- [ ] **Step 2: `relationship_quest_eval.testing.langfuse_fakes`**

Create `packages/relationship-quest-eval/src/relationship_quest_eval/testing/__init__.py`:
```python
"""Test doubles shared by the evaluation lane's tests (installed so tests in
`packages/relationship-quest-eval/tests`, which is not a package, can import them)."""
```
Create `…/testing/langfuse_fakes.py` by moving **verbatim**:
- from `tests/test_langfuse_split_prompt_gateway.py`: `class NotFoundError`, `class FakeChatPrompt`, `class FakeLangfusePromptClient` (lines 26 through the end of `FakeLangfusePromptClient`, i.e. up to but excluding `def _persona():`), plus the `import re` they need;
- from `tests/test_r5_langfuse_gateway.py`: `class FakeLangfuseJourneyClient` (line 43 through the line before `def _snapshot():`). Its own `NotFoundError` is a duplicate of the first — keep one class and delete the second definition.
Then in the two source test files replace the moved classes with
```python
from relationship_quest_eval.testing.langfuse_fakes import (
    FakeChatPrompt,  # only where used
    FakeLangfusePromptClient,
    NotFoundError,   # only where used
)
```
/ `from relationship_quest_eval.testing.langfuse_fakes import FakeLangfuseJourneyClient, NotFoundError` and update the four importers:
```bash
perl -pi -e 's/from tests\.test_langfuse_split_prompt_gateway import FakeLangfusePromptClient/from relationship_quest_eval.testing.langfuse_fakes import FakeLangfusePromptClient/' tests/test_langfuse_first_date_prompt_gateway.py tests/test_langfuse_modular_prompt_gateway.py tests/test_langfuse_some_date_prompt_gateway.py tests/test_r5_evaluation_cli.py
perl -pi -e 's/from tests\.test_r5_langfuse_gateway import FakeLangfuseJourneyClient/from relationship_quest_eval.testing.langfuse_fakes import FakeLangfuseJourneyClient/' tests/test_r5_evaluation_cli.py
```

- [ ] **Step 3: `relationship_quest_eval.testing.journey_runtime`**

Create `…/testing/journey_runtime.py` by moving `class DeterministicAttemptRuntimeFactory` **verbatim** from `tests/test_cross_chapter_live.py` (line 358 through the line before `def test_cross_runner_rejects_runtime_persona_drift_before_stub_call`), together with the imports that class body needs (copy the relevant `from relationship_quest_…` / stdlib imports from the top of the test file; run ruff afterwards to drop the ones the test file no longer needs). In `tests/test_cross_chapter_live.py` add `from relationship_quest_eval.testing.journey_runtime import DeterministicAttemptRuntimeFactory`, and:
```bash
perl -pi -e 's/from tests\.test_cross_chapter_live import DeterministicAttemptRuntimeFactory/from relationship_quest_eval.testing.journey_runtime import DeterministicAttemptRuntimeFactory/' tests/test_r5_evaluation_cli.py tests/test_r5_langfuse_gateway.py
```

- [ ] **Step 4: Verify (everything still in `tests/`)**

```bash
uv run ruff check --fix . && uv run ruff check .
uv run pytest -q 2>&1 | tail -1
grep -rn "from tests.test_langfuse_split_prompt_gateway import\|from tests.test_r5_langfuse_gateway import\|from tests.test_cross_chapter_live import\|from tests.test_poc_generation import make_pass_archive" tests
```
Expected: ruff clean; `1802 passed, 161 skipped`; grep empty.

- [ ] **Step 5: Commit**

```bash
git add -A tests packages
git commit -F - <<'EOF'
test: extract shared helpers ahead of the serving/eval test split

[왜]
평가 테스트가 서빙 테스트 모듈에서, 서빙 테스트가 평가 CLI를 import하는 교차 의존이
있어 디렉터리를 나누기 전에 헬퍼를 각자 소유하는 자리로 옮겨야 한다.

[무엇을]
- tests/support/archives.make_pass_archive (서빙 공용)
- relationship_quest_eval.testing.{langfuse_fakes,journey_runtime} (평가 공용, 설치 모듈)

[영향]
테스트 수·통과 불변.

Co-Authored-By: Claude Fable 5 <noreply@anthropic.com>
EOF
```

---

### Task 5b: Move the evaluation and legacy tests into the eval lane

**Files:**
- Move: 61 test files `tests/test_*.py` → `packages/relationship-quest-eval/tests/`
- Create: `packages/relationship-quest-eval/tests/conftest.py`, `packages/relationship-quest-eval/tests/test_response_context_parity.py`, `packages/relationship-quest-eval/tests/test_evaluation_arm_pins.py`
- Modify: `tests/conftest.py`, `tests/test_poc_live_generation.py`, `tests/test_poc_generation.py`, moved files (`PROJECT_ROOT` derivations)

**Interfaces:**
- Consumes: `relationship_quest_eval.paths.repo_root`, `relationship_quest_eval.testing.*`, `tests.content_contracts`, `tests.support.archives`, `tests.test_poc_live_generation.{ScriptedPipeline, ScriptedPipelineFactory}`, `tests.chapter_unlock.seed_chapter_unlock` (via `pythonpath = "."`).

- [ ] **Step 1: Move the 61 files**

```bash
EVT=packages/relationship-quest-eval/tests
for t in test_ab_evaluation test_annotation_queue test_assessor_vocabulary_cli test_causal_challenge_execution test_causal_challenge_langfuse test_causal_challenge_live test_causal_challenge_loader test_causal_challenge_report test_causal_challenge_sources test_chapter_draft test_chapter_golden_dataset test_chapter_live_evaluation_runner test_character_eval_release test_claim_policy_audit test_claim_policy_calibration test_completion_model_identity_policy test_cross_chapter_journey test_cross_chapter_live test_deterministic_evaluator test_evaluation_cli test_expanded_golden_datasets test_first_date_chapter_live test_first_date_replay test_golden_conversation_schema test_golden_dataset test_judge_evaluators test_judge_report test_judge_scores test_langfuse_first_date_prompt_gateway test_langfuse_gateway test_langfuse_modular_prompt_gateway test_langfuse_prompt_gateway test_langfuse_some_date_prompt_gateway test_langfuse_split_dataset test_langfuse_split_prompt_gateway test_legacy_path_retired test_live_evaluation_runner test_live_play_reference_dataset test_local_prompt_blueprint test_model_ab_evaluation test_modular_golden_loaders test_paired_statistics test_persona_r5_candidate_golden test_r5_evaluation_candidate test_r5_evaluation_cli test_r5_langfuse_gateway test_response_contract_judge test_response_contract_scoring test_response_contract_worker test_roundtrip_golden_datasets test_score_catalog test_some_date_chapter_live test_some_date_replay test_some_date_v03_dataset test_split_chapter_live test_split_golden_dataset test_writer_register_cli test_replay test_chapter_judge test_author_turn_generator test_in_memory_repository; do
  git mv "tests/$t.py" "$EVT/$t.py"
done
ls "$EVT" | wc -l   # 61 moved + test_paths.py = 62
```
Expected: 62 files in the eval tests dir; still no `__init__.py` there.

- [ ] **Step 2: Fix repo-root derivations in the moved files**

```bash
cd packages/relationship-quest-eval/tests
perl -pi -e 's/Path\(__file__\)\.resolve\(\)\.parents\[1\]/repo_root()/g; s/Path\(__file__\)\.parents\[1\]/repo_root()/g' *.py
grep -ln "repo_root()" *.py | xargs -I{} perl -0pi -e 's/^(from __future__ import annotations\n)/$1\nfrom relationship_quest_eval.paths import repo_root\n/m' {}
grep -Ln "^from relationship_quest_eval.paths import repo_root" $(grep -ln "repo_root()" *.py)   # files that lacked the __future__ line
cd - >/dev/null
```
For any file the last grep lists, add `from relationship_quest_eval.paths import repo_root` by hand near the other imports. Then `uv run ruff check --fix packages` (sorts imports, drops now-unused `from pathlib import Path`). Special case: `test_response_contract_judge.py` from Task 3 already computes `EVAL_SOURCE_DIRECTORY`/`SERVING_SOURCE_DIRECTORY` from `PROJECT_ROOT` — with `PROJECT_ROOT = repo_root()` those stay correct. `test_legacy_path_retired.py` line 203 becomes `root = repo_root() / "src" / "relationship_quest_chat"`.

- [ ] **Step 3: Eval conftest**

Create `packages/relationship-quest-eval/tests/conftest.py` with this header, then move **verbatim** the block from `tests/conftest.py` starting at `class ExternalCallSentinel:` (line 24) through the end of `hold_proposals` (line 172) beneath it, and delete that block (and the then-unused domain imports) from `tests/conftest.py`:
```python
from __future__ import annotations

import pytest

from relationship_quest_chat.domain.objective.models import (
    ObjectiveAct,
    ObjectiveActivity,
    ObjectiveActor,
    ObjectiveEventCandidate,
)
from relationship_quest_chat.domain.relationship.models import (
    CoreTurnProposal,
    Direction,
    ImpactProposal,
    Magnitude,
    RelationshipAxis,
)
```
Root `tests/conftest.py` keeps `os`, `Path`, `pytest`, `_REPO_ROOT`, and the three pg fixtures unchanged. Run `uv run ruff check --fix tests packages` to prune imports.

- [ ] **Step 4: Move the eval-dependent fragments out of the two serving test files**

Create `packages/relationship-quest-eval/tests/test_response_context_parity.py` containing, moved verbatim from `tests/test_poc_live_generation.py`: `def _fake_settlement(...)` (line 1037 block) and the three parametrized tests `test_response_context_matches_evaluation_source_ch1/ch2/ch3` (lines ~1069-1140), plus the imports they need — copy the exact import lines for `pytest`, `ObjectiveAct`, `ChapterOutcome`, `ChapterCompletionAction`, `FinalSettlementDecision`, `FinalSettlementMetrics` from the header of `tests/test_poc_live_generation.py`, and add `from relationship_quest_chat.application.run_support import response_context` at module level (the three tests currently import it inside their bodies; the `relationship_quest_eval.…` imports inside the bodies stay as they are). Delete the four moved definitions from `tests/test_poc_live_generation.py` and let `ruff --fix` drop the imports that became unused there.

Create `packages/relationship-quest-eval/tests/test_evaluation_arm_pins.py` containing, moved verbatim from `tests/test_poc_generation.py`: `test_evaluation_arm_pins_match_the_quest_it_measures` with a local header:
```python
from __future__ import annotations

from relationship_quest_chat.adapters.content.file_source import FileContentSource
from relationship_quest_chat.domain.content.resolvers import quest_for_character
from relationship_quest_eval import cli as evaluation_cli
from relationship_quest_eval.paths import repo_root

REPO = repo_root()


def _file_source() -> FileContentSource:
    return FileContentSource(REPO / "data")
```
(`quest_for_character` really lives in `relationship_quest_chat.domain.content.resolvers`, as imported at `tests/test_poc_generation.py:38-39`). Delete the test and `from relationship_quest_eval import cli as evaluation_cli` from `tests/test_poc_generation.py`.

- [ ] **Step 5: Serving lane must be eval-free**

```bash
uv run ruff check --fix . && uv run ruff check .
grep -rn "relationship_quest_eval" tests --include='*.py' | grep -v test_hexagonal_boundaries
```
Expected: empty (hex test is updated in Task 6).

- [ ] **Step 6: Run both lanes and reconcile counts**

```bash
uv run pytest -q 2>&1 | tail -1
uv run pytest -q packages/relationship-quest-eval/tests 2>&1 | tail -1
```
Expected: both green. `passed_serving + passed_eval = 1802 + 6` and `skipped_serving + skipped_eval = 161` (the six are Task 2's `test_paths.py`). Record the two lines in `<scratchpad>/split-baseline.txt`.

- [ ] **Step 7: Commit**

```bash
git add -A tests packages
git commit -F - <<'EOF'
test: split evaluation tests into packages/relationship-quest-eval/tests

[왜]
배포 게이트(uv run pytest)는 서빙 테스트만 돌아야 하고, 평가 테스트는 eval 패키지와
함께 움직여야 한다. 규칙: 서빙 tests는 eval을 import하지 않는다.

[무엇을]
- eval·legacy 테스트 61파일 git mv, PROJECT_ROOT → repo_root()
- eval conftest(sentinel·legacy proposal fixture), root conftest는 pg fixture만
- response_context parity 3건·r5 arm 비교 1건을 eval 테스트로 분리

[영향]
두 레인 합계 = 기존 전체 + test_paths 6건. 서빙 로직 불변.

Co-Authored-By: Claude Fable 5 <noreply@anthropic.com>
EOF
```

---

### Task 6: Hex boundary lock — new names, alias-gone list, serving-tests guard

**Files:**
- Modify: `tests/test_hexagonal_boundaries.py`

**Interfaces:**
- Produces: `test_serving_tests_do_not_import_evaluation_package` (new).

- [ ] **Step 1: Write the new guard (fails until the rename below? — it should already pass; write it first anyway)**

Append to `tests/test_hexagonal_boundaries.py`:
```python
TESTS = Path(__file__).resolve().parent


def test_serving_tests_do_not_import_evaluation_package() -> None:
    """The deploy gate (`uv run pytest` = tests/) must run without the eval distribution.
    Evaluation-lane tests live in packages/relationship-quest-eval/tests and may import
    serving; the reverse is forbidden."""

    offenders: list[str] = []
    for path in sorted(TESTS.rglob("*.py")):
        if path == Path(__file__).resolve():
            continue
        for name in _imported_modules(path):
            if name == "relationship_quest_eval" or name.startswith("relationship_quest_eval."):
                offenders.append(f"{path.relative_to(TESTS)}: {name}")
    assert offenders == []
```

- [ ] **Step 2: Rename the remaining evaluation rules and extend the alias-gone list**

Still in `tests/test_hexagonal_boundaries.py`:
- In `test_application_does_not_import_adapters`, `test_domain_does_not_import_outer_layers`, `test_ports_do_not_import_application`: replace `or name.startswith("relationship_quest_chat.evaluation")` with `or name.startswith("relationship_quest_eval")` (this now also forbids `relationship_quest_eval.legacy`, so the separate `.legacy` clause added in Task 4 may be dropped from those two functions; keep `test_serving_does_not_import_legacy` as is).
- In `test_driven_adapters_do_not_import_evaluation`: `n.startswith("relationship_quest_chat.evaluation")` → `n.startswith("relationship_quest_eval")`.
- Add to `ALIAS_MODULES`:
```python
    "relationship_quest_chat.evaluation",
    "relationship_quest_chat.legacy",
```
- In `test_alias_modules_and_packages_are_gone`, add to the `for path in (…)` tuple:
```python
        SRC / "evaluation",
        SRC / "legacy",
```

- [ ] **Step 3: Verify**

```bash
uv run pytest -q tests/test_hexagonal_boundaries.py
uv run pytest -q 2>&1 | tail -1
uv run ruff check .
grep -rn "relationship_quest_chat.evaluation\|relationship_quest_chat.legacy" src packages tests --include='*.py'
```
Expected: hex file green (19 tests); serving lane count = previous serving count + 1; ruff clean; the grep shows only the two `ALIAS_MODULES` string literals in the hex test.

- [ ] **Step 4: Commit**

```bash
git add tests/test_hexagonal_boundaries.py
git commit -F - <<'EOF'
test(hex): lock the evaluation package boundary

[왜]
분리는 테스트가 잠가야 유지된다 — 서빙 계층이 relationship_quest_eval을 import하거나,
서빙 tests가 eval을 import하거나, 옛 relationship_quest_chat.evaluation/.legacy가
되살아나면 실패해야 한다.

[무엇을]
- evaluation/legacy 규칙을 relationship_quest_eval* 이름으로 유지
- ALIAS_MODULES에 relationship_quest_chat.evaluation, .legacy 추가
- 신규 가드 test_serving_tests_do_not_import_evaluation_package

[영향]
테스트만.

Co-Authored-By: Claude Fable 5 <noreply@anthropic.com>
EOF
```

---

### Task 7: Docker image excludes the harness

**Files:**
- Modify: `.dockerignore`, `docker/chat-svc.Dockerfile`

- [ ] **Step 1: `.dockerignore`**

Append:
```
# evaluation harness: workspace member sources/tests and evaluation-only data never enter the image
packages/*/src
packages/*/tests
data/evaluation
data/evaluators
```
(`packages/*/pyproject.toml` stays in the build context.)

> Deviation from spec §4/§10 wording, same outcome: the spec described `packages/**` + `!packages/*/pyproject.toml` and `COPY packages ./packages`. This plan excludes only `packages/*/src` and `packages/*/tests` and copies the member pyproject by explicit path — no reliance on `.dockerignore` negation semantics, and the runtime stage still never copies `packages/`. Task 10 Step 2 records this in the spec.

- [ ] **Step 2: Dockerfile build stage**

In `docker/chat-svc.Dockerfile` change
```dockerfile
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --frozen --no-dev --no-install-project
```
to
```dockerfile
COPY pyproject.toml uv.lock README.md ./
# Workspace member metadata only (sources are .dockerignore'd); lets uv resolve the
# workspace while --no-dev keeps relationship-quest-eval out of the environment.
COPY packages/relationship-quest-eval/pyproject.toml packages/relationship-quest-eval/pyproject.toml
RUN uv sync --frozen --no-dev --no-install-project
```
Nothing else changes (runtime stage copies `/opt/rqc-venv`, `src`, `migrations`, `data` as before).

- [ ] **Step 3: Build and verify absence**

```bash
docker build -f docker/chat-svc.Dockerfile -t rqc-chat:split-check .
docker run --rm rqc-chat:split-check python -c "import relationship_quest_chat.adapters.http.app; print('serving import ok')"
docker run --rm rqc-chat:split-check sh -c 'command -v relationship-quest-chat-api && command -v relationship-quest-assessment-worker && command -v relationship-quest-generation-worker && command -v relationship-quest-content'
docker run --rm rqc-chat:split-check python -c "import relationship_quest_eval" ; echo "exit=$?"
docker run --rm rqc-chat:split-check sh -c 'if command -v relationship-quest-eval; then echo PRESENT; exit 1; else echo absent; fi'
docker run --rm rqc-chat:split-check sh -c 'test ! -e /app/data/evaluation && test ! -e /app/data/evaluators && test -d /app/data/personas && echo data-ok'
docker run --rm rqc-chat:split-check sh -c 'test ! -d /app/packages && echo no-packages-dir'
```
Expected: `serving import ok`; four entrypoint paths printed; `ModuleNotFoundError` with `exit=1`; `absent`; `data-ok`; `no-packages-dir`. If the build fails inside `uv sync --frozen --no-dev --no-install-project`, the workspace member metadata is not being found — check the `COPY packages/…/pyproject.toml` line and that `.dockerignore` does not exclude it.

- [ ] **Step 4: Commit**

```bash
git add .dockerignore docker/chat-svc.Dockerfile
git commit -F - <<'EOF'
build(docker): keep the evaluation harness out of the chat-svc image

[왜]
배포 이미지에 평가 코드·데이터셋·judge 정본·relationship-quest-eval 엔트리포인트가
들어가고 있었다. 분리 목적의 절반은 이미지에서 빠지는 것이다.

[무엇을]
- .dockerignore: packages/*/src, packages/*/tests, data/evaluation, data/evaluators
- Dockerfile: workspace 멤버 pyproject만 COPY(uv workspace 해석용); --no-dev가 제외

[영향]
이미지 내 서빙 엔트리포인트·data/(personas 등) 불변. 검증: import relationship_quest_eval
실패, relationship-quest-eval 부재, /app/data/evaluation 부재.

Co-Authored-By: Claude Fable 5 <noreply@anthropic.com>
EOF
```

---

### Task 8: Lane scripts, `.env.eval` example, environment policy page

**Files:**
- Create: `scripts/gate_serving.sh`, `scripts/gate_evaluation.sh`, `scripts/gate_all.sh`, `.env.eval.example`, `docs/evaluations/evaluation-environment-policy.md`
- Modify: `.gitignore` (allow the example)

- [ ] **Step 1: Scripts**

`scripts/gate_serving.sh`:
```bash
#!/usr/bin/env bash
# Deploy gate: serving package only. Must pass without the relationship-quest-eval distribution.
set -euo pipefail
cd "$(dirname "$0")/.."
uv run ruff check .
uv run pytest -q
```
`scripts/gate_evaluation.sh`:
```bash
#!/usr/bin/env bash
# Evaluation lane: harness tests + two network-free dataset validations.
set -euo pipefail
cd "$(dirname "$0")/.."
uv run pytest -q packages/relationship-quest-eval/tests
uv run relationship-quest-eval validate-split-chapter-dataset \
  --dataset data/evaluation/core-split-chapter-golden-v5.3.1 >/dev/null
uv run relationship-quest-eval validate-causal-challenge \
  --dataset data/evaluation/character-chat-causal-challenge-v1.0.0 >/dev/null
echo "evaluation lane: OK"
```
`scripts/gate_all.sh`:
```bash
#!/usr/bin/env bash
# Both lanes, serving first. Never mix the two pytest trees in one session.
set -euo pipefail
cd "$(dirname "$0")/.."
scripts/gate_serving.sh
scripts/gate_evaluation.sh
```
`chmod +x scripts/gate_*.sh`, then run `scripts/gate_all.sh`. Expected: serving lane green, eval lane green, `evaluation lane: OK`.

- [ ] **Step 2: `.env.eval.example` and gitignore exception**

Create `.env.eval.example` (variable names are the ones the code reads: `LangfuseEvaluationGateway.from_environment` requires `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY`, `LANGFUSE_BASE_URL`; `data/models/*.json` `apiKeyEnv` values are `GEMINI_API_KEY`, `OPENAI_API_KEY`, `XAI_API_KEY`):
```
# Evaluation-lane environment. Copy to .env.eval — never reuse serving/production values.
# Langfuse: a project dedicated to evaluation (environment=evaluation traces/scores/queues).
LANGFUSE_PUBLIC_KEY=
LANGFUSE_SECRET_KEY=
LANGFUSE_BASE_URL=https://cloud.langfuse.com
# Provider keys with their own budget (data/models/*.json apiKeyEnv).
GEMINI_API_KEY=
OPENAI_API_KEY=
XAI_API_KEY=
# Optional: only if a runner explicitly needs a repo root other than the checkout.
# RQC_REPO_ROOT=
```
Add `!.env.eval.example` to `.gitignore` after `!.env.chat.example`.

- [ ] **Step 3: Policy page**

Create `docs/evaluations/evaluation-environment-policy.md`:
```markdown
# 평가 환경 규약 (evaluation-environment-policy)

- 작성일: 2026-08-17 · 근거: `docs/superpowers/specs/2026-08-17-evaluation-package-split-design.md` §11

## 1. 원칙

평가는 서빙과 **다른 환경**에서 돈다. 서빙 DB(`RQC_DATABASE_URL`)와 프로덕션 Langfuse
프로젝트에는 절대 붙지 않는다.

## 2. 규칙

1. 평가 실행은 `.env.eval`을 쓴다 — 자체 Langfuse 프로젝트 키(`environment=evaluation`),
   자체 provider 키·예산. 템플릿은 `.env.eval.example`.
2. `relationship-quest-eval` CLI는 `.env.eval`을 우선 로드하고, 없으면 `.env`를 읽되 stderr에
   경고를 낸다(`relationship_quest_eval.paths.load_evaluation_env`). 강제(없으면 오류)는 별도
   Langfuse 프로젝트가 실제로 생기는 re-pin 사이클에서 켠다.
3. 평가 코드는 `relationship-quest-eval` distribution에만 있고 서빙 이미지에 없다
   (`docker/chat-svc.Dockerfile`, `.dockerignore`). 서빙 `tests/`는 eval을 import하지 않는다
   (`tests/test_hexagonal_boundaries.py::test_serving_tests_do_not_import_evaluation_package`).
4. release-gate artifact의 정본은 `character_eval_release`의 결정(`PROMOTE/HOLD/REJECT` + 사유)이며
   `evaluation-runs/<run>/release-decision.json`으로 기록한다. 소비자(배포 파이프라인)는 후속.

## 3. 레인

| 레인 | 명령 |
|---|---|
| 배포 게이트 | `scripts/gate_serving.sh` (= `uv run ruff check .` + `uv run pytest -q`) |
| 평가 | `scripts/gate_evaluation.sh` (= eval 테스트 + `validate-*` 2개, 네트워크 0) |
| 전체 | `scripts/gate_all.sh` |

live provider 호출은 이 규약과 무관하게 `--execute` + dry-run 예산 확인이 선행된다.
```

- [ ] **Step 4: Commit**

```bash
git add scripts/gate_serving.sh scripts/gate_evaluation.sh scripts/gate_all.sh .env.eval.example .gitignore docs/evaluations/evaluation-environment-policy.md
git commit -F - <<'EOF'
chore(eval): add lane scripts, .env.eval template and environment policy

[왜]
레인 분리는 명령이 고정돼야 지켜진다. 평가는 자체 키·자체 Langfuse 프로젝트로 돌아야
하고 그 규약이 한 페이지에 있어야 한다.

[무엇을]
- scripts/gate_serving.sh · gate_evaluation.sh · gate_all.sh
- .env.eval.example, .gitignore 예외
- docs/evaluations/evaluation-environment-policy.md

[영향]
문서·스크립트만.

Co-Authored-By: Claude Fable 5 <noreply@anthropic.com>
EOF
```

---

### Task 9: Living docs (CLAUDE.md, README, hex spec §16)

**Files:**
- Modify: `CLAUDE.md` (targeted edits only — file has foreign uncommitted hunks), `README.md`, `docs/superpowers/specs/2026-08-15-hexagonal-package-alignment-design.md`

- [ ] **Step 1: Pre-flight on CLAUDE.md**

Run: `git diff --stat CLAUDE.md`. If it shows changes, they are the other session's tts hunks — proceed with `Edit` calls only (never `Write`), and at commit time see Step 5.

- [ ] **Step 2: CLAUDE.md edits**

- §5 paths (lines ~283, 286, 289): `src/relationship_quest_chat/evaluation/` → `packages/relationship-quest-eval/src/relationship_quest_eval/`; line ~291 `evaluation/observability/` → `relationship_quest_eval/observability/`; lines ~303/317 `legacy/in_memory.py`, `legacy/managed_prompt.py` → `relationship_quest_eval/legacy/in_memory.py`, `relationship_quest_eval/legacy/managed_prompt.py`; line ~304 bullet `src/relationship_quest_chat/legacy/` → `packages/relationship-quest-eval/src/relationship_quest_eval/legacy/`; line ~437 `src/relationship_quest_chat/legacy/` → `packages/relationship-quest-eval/src/relationship_quest_eval/legacy/`.
- §6 code block → 
```bash
scripts/gate_serving.sh      # 배포 게이트 = uv run ruff check . + uv run pytest -q (서빙 tests/만)
# N_serving passed, N_serving_skipped skipped
scripts/gate_evaluation.sh   # 평가 레인 = uv run pytest -q packages/relationship-quest-eval/tests + validate-* 2개
# N_eval passed, N_eval_skipped skipped
```
with the real numbers from `<scratchpad>/split-baseline.txt`, followed by one sentence: "두 레인 합계가 이전 전체(1802/161)와 같아야 하며(+ 이 사이클이 추가한 7건), `uv run pytest -q`만 치면 서빙 레인만 돈다."
- §8 hex section: append a paragraph:
```
**평가 패키지 분리 (2026-08-17)**: `evaluation/`·`legacy/`는 uv workspace 멤버
`packages/relationship-quest-eval`(import `relationship_quest_eval`)로 나갔다. 루트 dev 그룹만
의존하므로 서빙 이미지(`--no-dev`)에는 없다. 규칙: 서빙 `tests/`는 eval을 import하지 않는다,
eval tests는 서빙을 import해도 된다. 정본은
`docs/superpowers/specs/2026-08-17-evaluation-package-split-design.md`, 옛→새 경로 대조는 그
§16. hex 경계 테스트는 19건.
```
and change "경계는 `tests/test_hexagonal_boundaries.py` 18건이 잠근다" → "19건".
- §9: append item (next free number in the live file — currently 22 if the tts item 21 is present, else 21):
```
NN. **평가 코드는 `relationship_quest_eval` 패키지에 있다.** `relationship_quest_chat.evaluation`/
    `.legacy`는 존재하지 않고 shim도 없다(hex alias-gone). `uv run pytest -q`는 서빙 레인만 돌므로
    평가 변경 뒤에는 `scripts/gate_evaluation.sh`(또는 `scripts/gate_all.sh`)를 돌린다. 평가
    실행은 `.env.eval`을 쓴다(`docs/evaluations/evaluation-environment-policy.md`).
```
- §11 command block → `git status --short` / `scripts/gate_all.sh`.

- [ ] **Step 3: README edits**

- Line ~231 block: replace `uv run pytest -q` + `uv run ruff check .` with `scripts/gate_all.sh   # 서빙 게이트 + 평가 레인` and add the sentence "배포 게이트만 보려면 `scripts/gate_serving.sh`(= `uv run pytest -q`는 서빙 `tests/`만 돈다)."
- "## 평가" section: add before the code block: "평가 하네스는 별도 distribution `relationship-quest-eval`(`packages/relationship-quest-eval`, import `relationship_quest_eval`)이며 `uv sync`가 함께 설치한다. 명령 이름은 그대로다. 평가 실행 환경은 `.env.eval`(`docs/evaluations/evaluation-environment-policy.md`)."

(`docs/evaluations/evaluation-criteria-and-langfuse-runbook.md` §8 lists CLI subcommands only — names unchanged — so it needs no edit; do not touch it.)

- [ ] **Step 4: Hex spec §16 footnote**

At the end of `docs/superpowers/specs/2026-08-15-hexagonal-package-alignment-design.md` §16 append:
```
> **개정 (2026-08-17)**: `evaluation/`(observability 포함)과 `legacy/`는 서빙 distribution
> 밖 uv workspace 멤버 `packages/relationship-quest-eval`(import `relationship_quest_eval`)로
> 이동했다. 위 표의 두 행은 그 패키지를 가리킨다. 정본:
> `docs/superpowers/specs/2026-08-17-evaluation-package-split-design.md`.
```

- [ ] **Step 5: Commit (CLAUDE.md caution)**

Run `git diff CLAUDE.md | grep '^[+-]' | grep -v '^+++\|^---' | grep -c "tts\|음성\|audioRef"`. If > 0, the foreign tts hunks are still in the working tree: **stop and ask the user** whether to (a) commit their tts CLAUDE.md hunks first, or (b) let you commit only README/hex-spec now and leave CLAUDE.md for them. Do not commit foreign hunks. Otherwise:
```bash
git add CLAUDE.md README.md docs/superpowers/specs/2026-08-15-hexagonal-package-alignment-design.md
git commit -F - <<'EOF'
docs: point living docs at the relationship-quest-eval package and lanes

[왜]
경로·명령이 바뀐 것을 CLAUDE.md/README/hex 스펙이 말하지 않으면 다음 작업자가 옛
경로로 실패한다. 역사 문서(평가 일지·과거 스펙)는 그 시점의 사실이라 손대지 않는다.

[무엇을]
- CLAUDE.md §5 경로, §6/§11 레인 명령, §8 분리 요약, §9 함정 항목
- README 실행·평가 절, hex 스펙 §16 개정 각주

[영향]
문서만.

Co-Authored-By: Claude Fable 5 <noreply@anthropic.com>
EOF
```

---

### Task 10: Final verification and spec status

**Files:**
- Modify: `docs/superpowers/specs/2026-08-17-evaluation-package-split-design.md` (status line + §15 결과)

- [ ] **Step 1: Completion criteria (spec §15)**

```bash
scripts/gate_all.sh
git diff --stat main -- src/relationship_quest_chat | tail -3      # only deletions + application/run_support.py (comment)
git diff main -- src/relationship_quest_chat/application/run_support.py | grep '^[+-]' | grep -v '^+++\|^---'   # comment lines only
grep -rn "parents\[" packages/relationship-quest-eval/src           # empty
grep -rn "relationship_quest_chat.evaluation\|relationship_quest_chat.legacy" src packages tests --include='*.py'   # only ALIAS_MODULES literals in the hex test
docker build -f docker/chat-svc.Dockerfile -t rqc-chat:split-check . && docker run --rm rqc-chat:split-check python -c "import relationship_quest_eval"; echo "exit=$?"   # exit=1
```
Expected: all as commented. Also confirm serving + eval passed totals = 1802 + 7 (6 paths tests + 1 hex guard) and skipped total = 161.

- [ ] **Step 2: Record the result in the spec**

Edit the spec header `- 상태: 설계 승인됨 (구현 전)` → `- 상태: 구현 완료 (<실행일>, 결과는 §15 아래)` and append under §15 a short "실행 결과" block with: the two lane counts, ruff, image checks (from Step 1), and the commit range. In §4 and §10 replace the `packages/**` + `!packages/*/pyproject.toml` / `COPY packages ./packages` wording with what Task 7 actually did (`packages/*/src`, `packages/*/tests` ignored; explicit `COPY packages/relationship-quest-eval/pyproject.toml …`).

- [ ] **Step 3: Commit**

```bash
git add docs/superpowers/specs/2026-08-17-evaluation-package-split-design.md
git commit -F - <<'EOF'
docs(spec): record evaluation package split results

[왜]
완료 기준 충족 근거(레인 수치·이미지 검증·서빙 diff 0)를 정본에 남긴다.

[무엇을]
- 상태 → 구현 완료, §15 실행 결과

[영향]
문서만.

Co-Authored-By: Claude Fable 5 <noreply@anthropic.com>
EOF
```

- [ ] **Step 4: Hand back**

Report to the user: commit list, the two lane counts, image verification lines, and the one open item this plan deliberately left (foreign CLAUDE.md hunks if Task 9 stopped there; `data/models/*judge*` configs still in the image as recorded in spec §10).
