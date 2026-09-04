# Chat-svc CI Deployment Parity Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make PostgreSQL CI execute the declared deployment jobs with production-like roles and block `main` image publication unless a previous-to-candidate upgrade rehearsal succeeds.

**Architecture:** Parse `deploy/roles.yaml` once and expose its ordered one-shot jobs to both PostgreSQL gates. Extend the disposable database lifecycle with four temporary roles, role-specific fixtures, phase-aware errors, and a `main`-only rehearsal that seeds the database with the prior commit before running candidate deployment jobs.

**Tech Stack:** Python 3.12, PyYAML, psycopg 3, SQLAlchemy 2, Alembic, pytest, uv 0.11.28, PostgreSQL 17.6, GitHub Actions.

**Spec:** `docs/superpowers/specs/2026-09-04-chat-svc-ci-sustainability-design.md`

## Global Constraints

- Begin only after the content-contracts plan is merged and green.
- `deploy/roles.yaml` is the sole ordered source for production one-shot job commands.
- CI must use a disposable PostgreSQL service and must never connect to RDS.
- Migration, runtime, content, and Admin DSNs must contain four distinct roles on one server and database.
- The CI-only infrastructure grant is not a deployment job and must be visibly labeled as test setup.
- Remove `--allow-placeholder-uids` from the CI publication path.
- Preserve credentials, complete URLs, and authored content bodies outside logs and exceptions.
- Preserve both a primary phase error and a cleanup error when both occur.
- Pin every newly added GitHub Action to a full commit SHA.
- Do not change branch protection or repository admission settings.

---

### Task 1: Parse and validate deployment jobs from `deploy/roles.yaml`

**Files:**
- Create: `scripts/deployment_contract.py`
- Create: `tests/test_deployment_job_contract.py`
- Modify: `tests/test_admin_deployment_contract.py`

**Interfaces:**
- Consumes: `deploy/roles.yaml` schema 1.
- Produces: `DeploymentJob`, `DeploymentContractError`, and `load_deployment_jobs(path: Path) -> tuple[DeploymentJob, ...]`.

- [ ] **Step 1: Write strict parser tests**

```python
def test_loads_declared_jobs_in_order(tmp_path):
    path = write_roles(tmp_path, jobs=[
        {"name": "migrate", "command": ["alembic", "upgrade", "head"]},
        {"name": "admin-grant", "command": ["relationship-quest-admin-grant"]},
        {"name": "content-publish", "command": [
            "sh", "-ec", "relationship-quest-content publish && relationship-quest-content verify"
        ]},
    ])
    assert load_deployment_jobs(path) == (
        DeploymentJob("migrate", ("alembic", "upgrade", "head")),
        DeploymentJob("admin-grant", ("relationship-quest-admin-grant",)),
        DeploymentJob("content-publish", (
            "sh", "-ec", "relationship-quest-content publish && relationship-quest-content verify"
        )),
    )


@pytest.mark.parametrize("mutation", ["wrong-schema", "wrong-service", "duplicate-job", "empty-command", "unknown-field"])
def test_rejects_malformed_deployment_contract(tmp_path, mutation):
    with pytest.raises(DeploymentContractError):
        load_deployment_jobs(write_mutated_roles(tmp_path, mutation))
```

- [ ] **Step 2: Run the new test and verify the parser is absent**

```bash
uv run pytest -q tests/test_deployment_job_contract.py
```

Expected: collection fails because `scripts.deployment_contract` does not exist.

- [ ] **Step 3: Implement the focused parser**

```python
@dataclass(frozen=True, slots=True)
class DeploymentJob:
    name: str
    command: tuple[str, ...]


class DeploymentContractError(ValueError):
    pass


def load_deployment_jobs(path: Path) -> tuple[DeploymentJob, ...]:
    payload = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict) or set(payload) != {
        "schema", "service", "jobs", "roles"
    }:
        raise DeploymentContractError("roles.yaml has invalid root fields")
    if payload["schema"] != 1 or payload["service"] != "chat-svc":
        raise DeploymentContractError("roles.yaml identity is invalid")
    if not isinstance(payload["jobs"], list) or not isinstance(payload["roles"], list):
        raise DeploymentContractError("roles.yaml jobs and roles must be lists")
    jobs: list[DeploymentJob] = []
    for raw in payload["jobs"]:
        if not isinstance(raw, dict) or set(raw) != {"name", "command"}:
            raise DeploymentContractError("deployment job fields are invalid")
        name, command = raw["name"], raw["command"]
        if not isinstance(name, str) or not name.strip():
            raise DeploymentContractError("deployment job name is invalid")
        if not isinstance(command, list) or not command or not all(
            isinstance(part, str) and part for part in command
        ):
            raise DeploymentContractError("deployment job command is invalid")
        jobs.append(DeploymentJob(name, tuple(command)))
    if tuple(job.name for job in jobs) != (
        "migrate", "admin-grant", "content-publish"
    ):
        raise DeploymentContractError("deployment job order is invalid")
    if any("--allow-placeholder-uids" in part for job in jobs for part in job.command):
        raise DeploymentContractError("deployment jobs may not allow placeholder UIDs")
    return tuple(jobs)
```

Require the exact production job sequence `("migrate", "admin-grant", "content-publish")`. Reject `--allow-placeholder-uids` anywhere in the parsed command strings. Do not interpret or execute shell text in this module.

- [ ] **Step 4: Make the existing deployment contract test use the parser**

Replace duplicate command assertions in `tests/test_admin_deployment_contract.py` with `load_deployment_jobs(ROLES)` and assert the three typed values. Run:

```bash
uv run pytest -q tests/test_deployment_job_contract.py tests/test_admin_deployment_contract.py
```

Expected: all tests pass.

- [ ] **Step 5: Commit the deployment parser**

```bash
git add scripts/deployment_contract.py tests/test_deployment_job_contract.py tests/test_admin_deployment_contract.py
git commit -m "refactor(deploy): centralize one-shot job contract"
```

### Task 2: Add disposable role topology and phase-aware PostgreSQL execution

**Files:**
- Modify: `scripts/postgres_gate.py`
- Modify: `src/relationship_quest_chat/admin/postgres_database.py`
- Modify: `src/relationship_quest_chat/admin/canary_reset.py`
- Modify: `tests/test_postgres_gate.py`
- Modify: `tests/test_postgres_database_admin.py`
- Modify: `tests/test_canary_privileges.py`

**Interfaces:**
- Consumes: `load_deployment_jobs`, application-only privilege statements, and `RQC_PG_TEST_ADMIN_URL`.
- Produces: `GateRoleUrls`, `GatePhaseError`, role create/drop helpers, and `run_gate` executing production-declared jobs.

- [ ] **Step 1: Write lifecycle, safety, role, and error tests**

Add tests that assert:

```python
def test_gate_uses_distinct_roles_and_declared_jobs(fake_gate):
    run_gate(fake_gate.env, random_token=lambda: "abc123", run_command=fake_gate.run)
    environments = [env for _, env in fake_gate.commands]
    assert len({make_url(environments[0][name]).username for name in (
        "RQC_DATABASE_URL", "RQC_MIGRATION_DATABASE_URL",
        "RQC_CONTENT_DATABASE_URL", "RQC_ADMIN_DATABASE_URL",
    )}) == 4
    assert [phase for phase, _, _ in fake_gate.phase_commands] == [
        "migrate", "admin-grant", "content-publish", "pytest-pg"
    ]


def test_ci_mode_rejects_remote_admin_before_ddl(fake_gate):
    env = {**fake_gate.env, "RQC_PG_TEST_ADMIN_URL": "postgresql://admin:secret@db/prod"}
    with pytest.raises(PostgresGateError, match="disposable test server"):
        run_gate(env, ci_mode=True)
    assert fake_gate.created_roles == []
    assert fake_gate.created == []


def test_phase_and_cleanup_failures_are_both_retained(fake_gate):
    fake_gate.fail_phase = "content-publish"
    fake_gate.fail_drop = True
    with pytest.raises(PostgresGateCleanupError) as raised:
        run_gate(fake_gate.env, run_command=fake_gate.run)
    assert raised.value.primary_error.phase == "content-publish"
    assert "cleanup" in str(raised.value)
```

- [ ] **Step 2: Add safe PostgreSQL role primitives**

Implement in `postgres_database.py` with `psycopg.sql.Identifier` and `sql.Literal`:

```python
def create_login_role(connection: psycopg.Connection, role: str, password: str) -> None:
    with connection.cursor() as cursor:
        cursor.execute(
            sql.SQL("CREATE ROLE {} LOGIN PASSWORD {}").format(
                sql.Identifier(role), sql.Literal(password)
            )
        )


def drop_role(connection: psycopg.Connection, role: str) -> None:
    with connection.cursor() as cursor:
        cursor.execute(sql.SQL("DROP ROLE IF EXISTS {}").format(sql.Identifier(role)))
```

Test identifier quoting and confirm exceptions never interpolate the password.

- [ ] **Step 3: Construct four role URLs and execute named phases**

Add these types:

```python
@dataclass(frozen=True, slots=True)
class GateRoleUrls:
    runtime: str
    migration: str
    content: str
    admin: str


class GatePhaseError(PostgresGateError):
    def __init__(self, phase: str, command: Sequence[str], cause: BaseException) -> None:
        self.phase = phase
        self.command = tuple(command)
        self.reason = (
            f"exit status {cause.returncode}"
            if isinstance(cause, subprocess.CalledProcessError)
            else type(cause).__name__
        )
        super().__init__(
            f"postgres gate failed: {phase}; "
            f"command: {' '.join(command)}; reason: {self.reason}"
        )
```

Generate the four names with
`f"rqc_test_{token}_migration"`, `f"rqc_test_{token}_runtime"`,
`f"rqc_test_{token}_content"`, and `f"rqc_test_{token}_admin"`, plus one
process-local random password. Create the migration role first, create the
database with that owner, then create the other roles. Render all URLs through
SQLAlchemy `URL.set`; never concatenate credentials manually.

First split the existing grant composition in `canary_reset.py` into
`application_privilege_statements(owner, runtime_role, content_role)` and the
existing `admin_privilege_statements(owner, admin_role)`. Keep
`privilege_statements` as their concatenation so canary behavior does not
change. Add tests proving that the application-only function grants no Admin
schema access and that the combined function renders the same SQL as before.

Load jobs from `deploy/roles.yaml`. After the `migrate` phase, execute only
`application_privilege_statements` as the migration owner and label it
`test-infrastructure-grants`; then continue with the real `admin-grant` and
`content-publish` jobs. This ensures the Admin job itself creates the Admin
boundary under test. Run
`pytest -q -m pg --junitxml=.artifacts/junit/postgres.xml` last. Allow the
artifact root to be overridden with `RQC_JUNIT_DIR`, create it before pytest,
and retain the report after gate cleanup. Wrap each child failure in
`GatePhaseError` without exposing environment values.

- [ ] **Step 4: Clean up in safe reverse order**

Dispose child processes, drop the gate-created database, then drop roles in reverse creation order. Drop only identities that this invocation recorded as successfully created. Keep `primary_error` if cleanup also fails. In CI mode, accept only loopback hosts; local remote test servers require `RQC_PG_TEST_ALLOW_REMOTE=1`.

Run:

```bash
uv run pytest -q tests/test_postgres_gate.py tests/test_postgres_database_admin.py
```

Expected: all lifecycle, redaction, interruption, no-skip, and dual-error tests pass.

- [ ] **Step 5: Commit the role-aware gate**

```bash
git add \
  scripts/postgres_gate.py \
  src/relationship_quest_chat/admin/postgres_database.py \
  src/relationship_quest_chat/admin/canary_reset.py \
  tests/test_postgres_gate.py \
  tests/test_postgres_database_admin.py \
  tests/test_canary_privileges.py
git commit -m "feat(ci): rehearse postgres jobs with isolated roles"
```

### Task 3: Split PostgreSQL fixtures by production role

**Files:**
- Modify: `tests/conftest.py`
- Modify: `tests/test_pg_fixture_safety.py`

**Interfaces:**
- Consumes: the four role DSNs exported by the gate.
- Produces: session fixtures `pg_runtime_engine`, `pg_migration_engine`, `pg_content_engine`, and `pg_admin_engine`; backward-compatible alias `pg_engine = pg_runtime_engine` for runtime tests.

- [ ] **Step 1: Write role-resolution and fail-closed fixture tests**

```python
@pytest.mark.parametrize(
    ("fixture_name", "variable"),
    [
        ("pg_runtime_engine", "RQC_DATABASE_URL"),
        ("pg_migration_engine", "RQC_MIGRATION_DATABASE_URL"),
        ("pg_content_engine", "RQC_CONTENT_DATABASE_URL"),
        ("pg_admin_engine", "RQC_ADMIN_DATABASE_URL"),
    ],
)
def test_role_engine_uses_its_exact_dsn(fixture_name, variable, role_engine_factory, environment):
    engine = role_engine_factory(variable, environment)
    assert engine.url.username == make_url(environment[variable]).username
```

Retain the existing same-server, same-database, exact `rqc_test_*`, and credential-redaction tests for every role URL.

- [ ] **Step 2: Introduce one guarded engine factory**

Implement:

```python
def _role_engine(variable: str, environ: Mapping[str, str]):
    raw = environ.get(variable)
    if not raw:
        pytest.fail(f"{variable} is required inside the PostgreSQL gate")
    endpoint = _validated_postgres_endpoint(raw, variable=variable)
    engine = sa.create_engine(endpoint.url, future=True)
    try:
        verify_disposable_postgres_database(engine, environ)
    except BaseException:
        engine.dispose()
        raise
    return engine
```

Build four session fixtures from this factory. Remove the current
`command.upgrade(Config(str(_REPO_ROOT / "alembic.ini")), "head")` call from
the runtime fixture because the declared `migrate` job must have already run;
instead query `alembic_version` read-only and require the sole current head.

- [ ] **Step 3: Bind cleanup fixtures to the correct role**

Use `pg_runtime_engine` for `pg_clean`, `pg_content_engine` for `pg_content_clean`, and `pg_admin_engine` for `pg_admin_clean`. Use `pg_migration_engine` only for schema-administration tests. Do not grant content deletion to runtime or Admin access to content merely to preserve old fixture behavior.

- [ ] **Step 4: Run the fixture safety suite and complete PostgreSQL lane**

```bash
uv run pytest -q tests/test_pg_fixture_safety.py tests/test_postgres_gate.py
RQC_PG_TEST_ADMIN_URL=postgresql+psycopg://postgres:postgres-ci-only@127.0.0.1:5432/postgres \
  scripts/gate_postgres.sh
```

Expected: all tests pass with zero skips; role-denial probes fail only when wrapped in their expected assertions.

- [ ] **Step 5: Commit role-specific fixtures**

```bash
git add tests/conftest.py tests/test_pg_fixture_safety.py
git commit -m "test(postgres): bind fixtures to database roles"
```

### Task 4: Implement previous-to-candidate release rehearsal

**Files:**
- Create: `scripts/release_rehearsal.py`
- Create: `scripts/gate_release_rehearsal.sh`
- Create: `tests/test_release_rehearsal.py`

**Interfaces:**
- Consumes: `RQC_RELEASE_BASE_REF`, `RQC_PG_TEST_ADMIN_URL`, current checkout, prior Git tree, deployment jobs, and disposable role topology.
- Produces: `run_rehearsal(environ: Mapping[str, str], base_ref: str, *, collaborators: RehearsalCollaborators | None = None) -> None` and shell entry point `scripts/gate_release_rehearsal.sh`.

- [ ] **Step 1: Write orchestration tests with recording collaborators**

```python
def test_rehearsal_seeds_base_then_runs_candidate_jobs(recording_rehearsal):
    run_rehearsal(recording_rehearsal.env, "base-sha", collaborators=recording_rehearsal)
    assert recording_rehearsal.phases == [
        "export-base", "sync-base", "base-migrate", "base-publish",
        "candidate-migrate", "candidate-admin-grant", "candidate-content-publish",
        "candidate-invariants", "cleanup",
    ]


def test_missing_base_object_fails_before_database_creation(recording_rehearsal):
    recording_rehearsal.base_exists = False
    with pytest.raises(ReleaseRehearsalError, match="base Git object"):
        run_rehearsal(recording_rehearsal.env, "missing", collaborators=recording_rehearsal)
    assert recording_rehearsal.created_databases == []


def test_all_zero_base_object_fails_before_database_creation(recording_rehearsal):
    with pytest.raises(ReleaseRehearsalError, match="prior Git object"):
        run_rehearsal(recording_rehearsal.env, "0" * 40, collaborators=recording_rehearsal)
    assert recording_rehearsal.created_databases == []
```

Also test base sync failure, base publish failure, candidate migration failure, invariant failure, cleanup after each failure, environment isolation, and credential redaction.

- [ ] **Step 2: Export and synchronize the prior tree without changing checkout**

Within `TemporaryDirectory(prefix="rqc-release-rehearsal-")`, define
`base_tar = temporary / "base.tar"`, `base_root = temporary / "base"`, and
`base_venv = temporary / "base-venv"`. Create `base_root` and execute these
argument arrays with `check=True`:

```python
subprocess.run(("git", "cat-file", "-e", f"{base_ref}^{{commit}}"), check=True)
subprocess.run(
    ("git", "archive", "--format=tar", f"--output={base_tar}", base_ref),
    check=True,
)
subprocess.run(("tar", "-xf", str(base_tar), "-C", str(base_root)), check=True)
base_sync_env = sanitized_process_env(environ) | {
    "UV_PROJECT_ENVIRONMENT": str(base_venv)
}
subprocess.run(
    ("uv", "sync", "--frozen", "--project", str(base_root)),
    check=True,
    env=base_sync_env,
)
```

Do not use `git checkout`, `git restore`, or a worktree that can overlap the
user's checkout.

- [ ] **Step 3: Seed with base code and upgrade with candidate code**

Construct two complete child environments that share only the disposable role URLs:

```python
base_env = sanitized_child_env(environ, role_urls) | {
    "UV_PROJECT_ENVIRONMENT": str(base_venv),
    "RQC_REPO_ROOT": str(base_root),
}
candidate_env = sanitized_child_env(environ, role_urls) | {
    "RQC_REPO_ROOT": str(candidate_root),
}
```

Run base `alembic upgrade head`, base `relationship-quest-content publish`, then the candidate deployment jobs from the current `deploy/roles.yaml`. Use the same role and test-infrastructure grant sequence as Task 2. Do not pass `--allow-placeholder-uids`.

- [ ] **Step 4: Verify candidate invariants, emit JUnit, and add the shell entry point**

Reject an empty or all-zero base ref before export or database creation. Check
exactly one current Alembic head, `content_release_head`, positive release
character/chapter memberships, and role access probes. Parse the JSON output of
`relationship-quest-content verify` and require `driftCount == 0`; its character,
chapter, and generation-profile hash comparisons are the immutable payload-hash
invariant. Record one JUnit testcase per phase in
`.artifacts/junit/release-rehearsal.xml`, including the failing phase when the
rehearsal fails; allow the root to be overridden with `RQC_JUNIT_DIR`. The XML
must contain bounded phase names and exception types, never commands,
environment values, DSNs, or credentials. Create:

```bash
#!/usr/bin/env bash
set -Eeuo pipefail
cd "$(dirname "$0")/.."
: "${RQC_RELEASE_BASE_REF:?set RQC_RELEASE_BASE_REF to github.event.before}"
: "${RQC_PG_TEST_ADMIN_URL:?set RQC_PG_TEST_ADMIN_URL to the disposable admin DSN}"
uv run python scripts/release_rehearsal.py --base-ref "$RQC_RELEASE_BASE_REF"
```

Run:

```bash
uv run pytest -q tests/test_release_rehearsal.py
```

Expected: all orchestration and cleanup tests pass.

- [ ] **Step 5: Commit the release rehearsal**

```bash
git add scripts/release_rehearsal.py scripts/gate_release_rehearsal.sh tests/test_release_rehearsal.py
git commit -m "feat(ci): rehearse main database upgrades"
```

### Task 5: Gate image publication on rehearsal and retain CI evidence

**Files:**
- Modify: `.github/workflows/backend.yml`
- Modify: `tests/test_backend_ci_contract.py`
- Modify: `docs/runbooks/chat-svc-deploy-rollback.md`

**Interfaces:**
- Consumes: `test-summary`, `scripts/gate_release_rehearsal.sh`, PostgreSQL JUnit reports.
- Produces: `release-rehearsal` workflow job, artifact retention, and `publish.needs == [release-rehearsal]`.

- [ ] **Step 1: Add red workflow graph and artifact assertions**

```python
jobs = _jobs()
rehearsal = jobs["release-rehearsal"]
assert rehearsal["needs"] == ["test-summary"]
assert "github.event_name == 'push'" in rehearsal["if"]
assert "scripts/gate_release_rehearsal.sh" in _run_text(rehearsal)
assert jobs["publish"]["needs"] == ["release-rehearsal"]
assert "actions/upload-artifact@ea165f8d65b6e75b540449e92b4886f43607fa02" in WORKFLOW.read_text()
```

Also assert that rehearsal owns a pinned PostgreSQL service, receives `github.event.before`, has no AWS or provider credentials, and runs only on `main` pushes.

- [ ] **Step 2: Run the workflow test and verify the job is absent**

```bash
uv run pytest -q tests/test_backend_ci_contract.py
```

Expected: failure because `release-rehearsal` is not defined.

- [ ] **Step 3: Add release rehearsal and artifact upload**

Add a `release-rehearsal` job with `needs: [test-summary]`, the pinned PostgreSQL 17.6 service, full-history checkout, frozen uv sync, and:

```yaml
- run: scripts/gate_release_rehearsal.sh
  env:
    RQC_RELEASE_BASE_REF: ${{ github.event.before }}
    RQC_PG_TEST_ADMIN_URL: postgresql+psycopg://postgres:postgres-ci-only@127.0.0.1:5432/postgres
    RQC_PG_TEST_CI_MODE: "1"
```

Also set `RQC_PG_TEST_CI_MODE: "1"` on the PR PostgreSQL job. Upload the stable
JUnit file from each database job with:

```yaml
- if: ${{ always() }}
  uses: actions/upload-artifact@ea165f8d65b6e75b540449e92b4886f43607fa02 # v4.6.2
  with:
    name: ${{ github.job }}-junit
    path: .artifacts/junit/*.xml
    if-no-files-found: error
```

Change `publish.needs` to `[release-rehearsal]`. Preserve the existing push-only success condition.
Append a phase/result/duration table to `$GITHUB_STEP_SUMMARY` in both database
jobs, and include the artifact name there even on failure. Set
`timeout-minutes: 25` on `release-rehearsal` so it follows the approved lane
budget.

- [ ] **Step 4: Run complete verification and update the runbook**

```bash
uv run pytest -q tests/test_backend_ci_contract.py tests/test_deployment_job_contract.py \
  tests/test_postgres_gate.py tests/test_pg_fixture_safety.py tests/test_release_rehearsal.py
RQC_CONTENT_BASE_REF=HEAD scripts/gate_all.sh
```

Then run both PostgreSQL gates against the local disposable service. Update the runbook to state that PRs prove fresh installation and `main` proves previous-to-candidate upgrade, neither connects to RDS, and any red lane blocks image publication.

- [ ] **Step 5: Commit the workflow and operational contract**

```bash
git add .github/workflows/backend.yml tests/test_backend_ci_contract.py \
  docs/runbooks/chat-svc-deploy-rollback.md
git commit -m "ci: block image publish on release rehearsal"
```
