# Chat-svc CI Sustainability Design

Date: 2026-09-04
Status: in progress (Change 1·3 landed in part; Change 2 `scripts/gate_contracts.sh` not found as of 2026-09-07). Index audit 2026-09-07.


## Purpose

The chat-svc CI currently detects real content drift, but it reports a single
root cause as dozens of evaluation failures and repeats deployment behavior in
multiple places. A relationship-profile payload was changed in place while its
revision stayed fixed, so evaluation manifests retained valid historical
digests for bytes that no longer existed. The evaluation test suite then loaded
the same inconsistent source through many fixtures and produced 79 failures and
105 errors before the failure was diagnosed.

This design makes content identity explicit, validates cheap repository
contracts before expensive test suites, separates independently actionable CI
lanes, and makes PostgreSQL rehearsal consume the same deployment-job contract
as production. CI remains hermetic: it must not call model providers or connect
to RDS.

## Goals

- Preserve semantic and historical pins that make evaluation runs reproducible.
- Remove manual maintenance of digests that can be derived from repository
  assets.
- Reject modification or deletion of an existing content revision before the
  serving, evaluation, or PostgreSQL suites run.
- Report each distinct content-contract violation once with its source and
  affected manifests.
- Split serving, evaluation, and PostgreSQL coverage into independent CI jobs
  behind one cheap contract gate.
- Keep one stable aggregate CI result for image-publication dependencies.
- Execute PostgreSQL deployment jobs from `deploy/roles.yaml` rather than from
  a duplicated command tuple.
- Test production-like database-role boundaries without using a shared database
  or RDS.
- Rehearse the previous `main` revision upgrading to the candidate revision
  before publishing an image.
- Keep the existing local gate entry points useful and equivalent to CI.

## Non-goals

- Enabling or changing branch protection, merge queues, or repository admission
  policy.
- Calling live LLM, TTS, Langfuse, or other provider APIs from CI.
- Connecting CI to an RDS endpoint or mutating a staging or production database.
- Reproducing production volume, traffic, lock duration, RDS parameter groups,
  backups, or point-in-time recovery in a pull-request job.
- Replacing immutable evaluation expectations, model snapshots, rule versions,
  or deliberately selected dataset versions with moving references.
- Making CI edit files or commit generated digests.

## Chosen Approach

Adopt a contract-centered CI pipeline. A cheap, base-aware content contract job
precedes three independent test lanes. Pull requests use an empty disposable
PostgreSQL rehearsal with production-like roles. Pushes to `main` additionally
rehearse an upgrade from `github.event.before` before image publication.

Two alternatives are rejected:

1. Reordering shell commands and splitting jobs without enforcing content
   identity would improve diagnostics but allow the same revision mutation to
   recur.
2. Running a full production replica on every pull request would increase
   runtime and operational coupling without proving RDS-specific behavior.

The selected approach keeps pull-request feedback bounded while assigning the
more expensive sequential-upgrade evidence to `main`.

## CI Job Graph

Pull requests and pushes to `main` use this required graph:

```text
content-contract
       |
       +-- serving
       +-- evaluation
       +-- postgres
               |
          test-summary
```

`content-contract` is a dependency of all three expensive lanes. A contract
failure therefore stops pytest and PostgreSQL setup rather than merely adding
another failure beside them.

- `content-contract` installs the locked development environment and runs the
  repository content validator, revision-immutability comparison, evaluation
  registry validation, and evaluation pin check.
- `serving` runs Ruff and the root serving tests. Its environment must prove
  that the serving distribution does not require the evaluation distribution.
- `evaluation` runs the evaluation package tests and network-free dataset
  validation.
- `postgres` starts the digest-pinned PostgreSQL service and runs the isolated
  database gate.
- `test-summary` succeeds only when all four preceding jobs succeed. Image
  publication depends on this stable result instead of one particular test
  lane.

On a push to `main`, image publication has one additional predecessor:

```text
test-summary -> release-rehearsal -> publish
```

Every job has an explicit timeout. Pull-request concurrency continues to cancel
superseded commits, while `main` runs are not canceled by later pushes.

### Local entry points

Shell scripts remain the local and CI entry points. Workflow YAML does not copy
their internal commands.

- `scripts/gate_contracts.sh` runs repository content and evaluation contract
  checks. CI passes an explicit base SHA. A local caller may pass a base ref;
  an unavailable base is an error rather than a skipped check.
- `scripts/gate_serving.sh` runs only serving lint and tests.
- `scripts/gate_evaluation.sh` runs repository evaluation validation before the
  evaluation pytest tree.
- `scripts/gate_all.sh` runs contracts, serving, and evaluation in that order.
- `scripts/gate_postgres.sh` remains the isolated PostgreSQL entry point.

## Content Revision Contract

### Immutable identities

Every Git-authored content file that declares a revision has an immutable
identity. Once a revision exists in the base tree, the candidate may neither
change its canonical payload nor delete it. A candidate may add a new revision
and move an explicit pointer to that revision.

The comparison is semantic rather than byte-for-byte. Both base and candidate
JSON are parsed and rendered through one canonical JSON representation before
hashing. Whitespace, indentation, and object-key ordering do not create a new
payload. A revision field, schema version, value, array order, or other semantic
payload change does.

The checker receives the base Git object explicitly:

```bash
relationship-quest-content validate-revisions --base-ref <git-object>
```

For a pull request, `<git-object>` is the event's base SHA. For a push to
`main`, it is `github.event.before`. The workflow fetches the named object and
fails if it cannot prove that the object is available. The checker reads the
base tree without checking it out over the candidate working tree.

The error identifies the asset kind, revision, repository path, old canonical
digest, and new canonical digest. Digests are evidence and are not credentials.

### Authoring path

Content changes use the existing `relationship-quest-content bump` workflow:

1. Create a new revision file.
2. Preserve the old file unchanged.
3. Move the appropriate quest or content pointer explicitly.
4. Generate or verify any evaluation pins only when a new evaluation dataset
   version deliberately references the new revision.

Changing live content does not silently move a historical evaluation dataset.

## Evaluation Pin Contract

Evaluation manifests contain two different kinds of fixed values.

Semantic pins remain author-owned:

- dataset version and status;
- persona, profile, prompt, and quest revision selections;
- evaluator and rule-set versions;
- immutable provider model snapshots;
- Golden expectations and labels.

Derived pins are tool-owned:

- `relationshipProfileDigest`;
- `personaDigest`;
- `assetSources[].digest`;
- manifest and source hashes derived from repository files;
- other fields whose value is exactly the canonical digest of a selected
  repository asset.

The evaluation CLI adds these interfaces:

```bash
relationship-quest-eval sync-pins --dataset <path> --check
relationship-quest-eval sync-pins --dataset <path> --write
relationship-quest-eval validate-repository
```

`sync-pins --check` is read-only. It exits non-zero for drift and reports every
distinct source mismatch once, followed by the manifests that reference it.
`sync-pins --write` updates only derived fields, writes canonical deterministic
JSON, and is idempotent. It never changes semantic selections or Golden
expectations. CI invokes only `--check`.

`validate-repository` loads a single evaluation-gate registry under
`data/evaluation`. The registry records the dataset directory and loader kind
for every active CI dataset. The list is an intentional release policy and is
edited by an author when a dataset is promoted. Dataset paths and validation
commands no longer appear repeatedly in `scripts/gate_evaluation.sh`.

Validation runs before evaluation pytest. This ordering converts a fixture
cascade into one short contract failure and avoids spending time on tests whose
inputs are already invalid.

## One-time Baseline Normalization

The current repository must not establish already-mutated revisions as the new
immutable baseline. Normalization is a separate review unit completed before
the enforcement workflow is enabled.

1. Audit repository history for revisioned assets that have more than one
   canonical payload, including every existing relationship profile modified by
   the known schema-v2 change.
2. Restore each historical revision to its original canonical payload.
3. Create the next unused revision for content that must retain the new schema
   or behavior.
4. Move only the intended current quest and content pointers to the new
   revision.
5. Leave historical evaluation datasets pinned to their original revisions and
   digests.
6. Issue a new evaluation dataset version only when the new content behavior
   itself needs evaluation coverage.
7. Run the existing serving, evaluation, and PostgreSQL gates and record the
   normalized `main` commit as the base from which enforcement begins.

The normalization change does not update an old manifest merely to accept new
bytes under an old revision.

## PostgreSQL Gate

### Deployment jobs as a single source of truth

`deploy/roles.yaml` remains the canonical ordered list of one-shot deployment
jobs. A focused parser validates its schema and returns job names and commands.
`scripts/postgres_gate.py` consumes that parser instead of keeping
`GATE_COMMANDS`.

The gate executes these repository-owned jobs in declared order:

```text
migrate -> admin-grant -> content-publish (publish && verify)
```

Consequently, a production command change and its CI rehearsal change in the
same commit. The current CI-only `--allow-placeholder-uids` bypass is removed.

### Pull-request database topology

The GitHub Actions PostgreSQL service remains version- and digest-pinned. The
gate creates a unique database and four unique login roles:

- migration owns the database and migration-created objects;
- runtime has runtime DML and published-content read access;
- content has content publication access;
- admin receives control-plane privileges only through `admin-grant`.

A test-only infrastructure bootstrap grants the runtime and content privileges
that production infrastructure supplies. It is visibly separate from the
deployment jobs. `admin-grant` itself must then create the Admin boundary.

The gate performs these operations:

1. Validate that the admin endpoint is the explicitly allowed disposable test
   server before any DDL.
2. Create unique roles and a database owned by the migration role.
3. Execute the declared migration job as migration.
4. Apply the test-only runtime and content infrastructure grants.
5. Execute the declared Admin grant and content publication jobs with their
   respective role DSNs.
6. Probe permitted runtime, content, and Admin operations and selected denied
   cross-role operations.
7. Run the `pg` contract suite with the exact disposable-database identity
   guard still active.
8. Dispose all engines and connections, then remove the database and roles.

The PostgreSQL fixtures are split by database responsibility as part of this
change. Runtime cleanup uses the runtime DSN, content publication and cleanup
use the content DSN, Admin cleanup uses the Admin DSN, and schema administration
uses the migration DSN. A fixture must not regain broad privileges merely to
keep an existing test helper working.

The gate keeps the existing fail-closed safeguards: safe generated identifiers,
explicit `CREATEDB` preflight, removal of ambient libpq variables, exact
`current_database()` verification, no skipped PostgreSQL tests, cleanup after
body failures and interrupts, and credential redaction.

In GitHub Actions, the allowed disposable endpoint is the loopback service
container. A caller that supplies a non-loopback endpoint to the CI mode is
rejected before database or role creation. Local non-loopback test servers
require a separate explicit opt-in plus the existing disposable identity
checks; production and system database names remain invalid.

### Failure reporting

Every child command has a bounded phase name. A failure retains the phase,
sanitized command, and exit status or bounded exception message:

```text
postgres gate failed: content-publish
command: relationship-quest-content publish
reason: immutable generation_profile_versions changed: <identity>
```

The gate does not replace this evidence with only `PostgreSQL gate failed`.
When body and cleanup both fail, it reports both while retaining the body error
as the primary diagnostic. Complete URLs, passwords, DSNs, and ambient secret
values never appear.

JUnit reports are uploaded as CI artifacts on success or failure. Job logs and
the GitHub summary show lane, phase, duration, and result without repeating all
individual test failures.

## Main Release Rehearsal

The `release-rehearsal` job runs only after all pull-request-equivalent lanes
succeed on `main`. It uses a disposable local PostgreSQL service, never RDS.

1. Resolve and fetch `github.event.before`. A missing or all-zero prior object
   fails with a bounded configuration message unless this is an explicitly
   handled repository-initialization event.
2. Export the prior repository state into an isolated temporary workspace and
   create a separate uv environment from its committed lockfile.
3. Use the prior code to migrate an empty disposable database to its head and
   publish its repository content.
4. Retain that database while switching child execution to the candidate code.
5. Execute the candidate deployment jobs from the candidate
   `deploy/roles.yaml` in order.
6. Verify the candidate Alembic head, release head, release memberships,
   immutable payload hashes, content drift count, and role permissions.
7. Remove both temporary environments, the database, and temporary roles.

Previous and candidate environment variables are constructed independently so
one checkout cannot import the other checkout's editable packages. No provider
credentials are supplied. A rehearsal failure blocks image publication.

This is an upgrade and content-compatibility rehearsal, not a load test or an
RDS certification. RDS configuration and operational migration behavior remain
deployment and staging responsibilities.

## Test Strategy

### Content revision tests

- Changing an existing revision's semantic payload fails.
- Deleting an existing revision fails.
- Whitespace and object-key formatting changes pass.
- Adding a revision and moving a pointer pass.
- A missing or unreadable base Git object fails closed.
- Errors identify the revision and both canonical digests without exposing
  unrelated file content.

### Evaluation tests

- `sync-pins --check` detects drift and performs no write.
- `sync-pins --write` changes only derived fields and is idempotent.
- Multiple manifests referencing one bad source produce one source diagnostic
  with an affected-manifest list.
- Semantic pin and Golden-expectation values remain unchanged after a write.
- Every evaluation-gate registry entry resolves to a supported loader and an
  existing dataset.
- Repository validation performs no network access.

### PostgreSQL tests

- Job names, order, and commands are derived from `deploy/roles.yaml`.
- The placeholder-UID bypass is absent from the CI deployment path.
- Migration, runtime, content, and Admin DSNs use distinct roles.
- Each role can perform its allowed probes and cannot perform selected
  cross-boundary operations.
- Every child phase failure still triggers database and role cleanup.
- A non-disposable endpoint is rejected before DDL.
- Simultaneous body and cleanup failures both remain diagnosable.
- A missing, malformed, skipped, or empty JUnit report fails the gate.

### Workflow tests

Workflow tests parse YAML and assert the job graph rather than relying on broad
substring checks. They verify dependencies, event conditions, timeouts, pinned
actions and images, base-SHA propagation, network-free credentials, release
rehearsal ordering, and publication blocking.

### End-to-end regression

A fixture recreates the current failure mode by modifying an existing profile
without changing its revision. `content-contract` must report the immutable
revision violation before evaluation pytest or PostgreSQL starts. A companion
fixture adds a new revision, updates its pointer, writes derived pins for a new
evaluation version, and passes all contract checks.

## Rollout

The work is delivered in three independently reviewable changes.

### Change 1: baseline normalization

Audit and repair all historically overwritten revisions, create replacement
revisions for current behavior, update intended pointers, and restore the
existing gates to green. Revision enforcement is not enabled until this change
is merged, because its pull-request base necessarily contains the state being
repaired.

### Change 2: content contracts and CI decomposition

Add revision validation, evaluation pin synchronization, the evaluation gate
registry, fail-fast ordering, separate CI jobs, serving dependency isolation,
and `test-summary`. Enable immutable comparison against the normalized base.

### Change 3: deployment parity and release rehearsal

Make the PostgreSQL gate consume `deploy/roles.yaml`, add temporary role
topology and permission probes, improve phase errors and artifacts, and add the
`main` sequential-upgrade rehearsal.

No rollout step enables branch protection or changes repository admission
settings.

## Completion Criteria

- The known profile-digest regression produces one deduplicated contract report
  before pytest begins.
- Authors do not calculate or copy SHA-256 values for derived evaluation fields.
- A changed or deleted existing revision fails before serving, evaluation, or
  PostgreSQL jobs start.
- A correctly added revision and intentionally issued evaluation version pass
  all gates.
- Serving, evaluation, and PostgreSQL failures have separate job status and
  logs.
- Contract violations are reported within two minutes on the hosted runner.
- Every pull-request lane stays within the existing 25-minute upper bound.
- PostgreSQL CI executes production-declared job commands without the
  placeholder bypass.
- A `main` image is not published unless the previous-to-candidate rehearsal
  succeeds.
- CI has no provider credentials and makes no connection to RDS.
- `scripts/gate_all.sh` and `scripts/gate_postgres.sh` remain supported local
  commands and agree with CI behavior.
