# Backend PostgreSQL Reset and CI Design

Date: 2026-08-21
Status: implemented. Migration head `0013` named here was removed by the baseline rewrite in `2026-09-01-aggregate-content-storage-cutover-design.md` (current head `0006`). Index audit 2026-09-07.


## Purpose

The backend has completed the binary chapter-outcome change at Alembic head
`0013_binary_chapter_outcome`. That migration intentionally rejects a database
whose `runtime.settlements` table contains rows. Existing local and canary data
does not need to survive this release, so deployment must reset storage instead
of adding a compatibility conversion for the old three-outcome contract.

The repository also needs a repeatable PostgreSQL gate. The default serving
gate skips PostgreSQL tests when `RQC_DATABASE_URL` is absent, and pointing it
at a long-lived development database makes the result depend on stale schema
and content. The new gate must always start from an isolated empty database.

## Goals

- Keep `0013_binary_chapter_outcome` as a strict reset-only migration.
- Make local reset intentionally simple by deleting the local Compose volume.
- Provide a guarded, PostgreSQL-native canary reset that can later work with
  Amazon RDS without changing its workflow.
- Run the complete PostgreSQL migration, content, and test gate in GitHub
  Actions for pull requests and pushes to `main`.
- Prevent PostgreSQL tests from mutating a developer, canary, or production
  application database.
- Align current deployment and schema documentation with Alembic head `0013`.

## Non-goals

- Preserving existing local or canary runs, settlements, content pins, or
  published content.
- Converting old `HOLD` settlements to the binary outcome model.
- Resetting a production database automatically.
- Adding frontend, provider live-call, safety, TTS, or media verification.
- Designing RDS provisioning, networking, IAM, backup retention, or PITR.
- Replacing the existing non-PostgreSQL serving and evaluation gates.

## Deployment Model

Reset behavior is intentionally different for local, canary, and production
environments.

### Local

Local state is disposable. The supported reset is:

```bash
docker compose -f compose.yaml -f compose.local.yaml down -v
docker compose -f compose.yaml -f compose.local.yaml up -d \
  chat-api chat-worker chat-generation-worker
```

Before reset, `RQC_CHAT_IMAGE` must identify an image built from the current
checkout. For the default local tag, run
`docker build -f docker/chat-svc.Dockerfile -t relationship-quest-chat:local .`.
Resetting the volume while reusing an older image would recreate that older
image's migration head and repeat the schema/content mismatch.

The existing Compose dependency chain runs the singleton migration and content
jobs before the API and workers. No confirmation prompt or custom reset program
is added for local development. The command deletes every volume owned by this
Compose project, which currently includes the local chat PostgreSQL volume.

### Canary

Canary uses a dedicated reset entry point, `scripts/chat_canary_reset.py`. It is
implemented with the repository's Python and psycopg dependencies rather than
Docker or cloud-provider commands, so the same interface works with the current
standalone PostgreSQL server and a future RDS PostgreSQL database.

Required inputs are:

- `RQC_DEPLOY_ENV=canary`
- `RQC_CANARY_ADMIN_DATABASE_URL`, connected to a maintenance database such as
  `postgres`
- `RQC_DATABASE_URL`, naming the disposable chat database
- `RQC_MIGRATION_DATABASE_URL`, the migration role for the same database
- `RQC_CONTENT_DATABASE_URL`, the content publish role for the same database
- `RQC_CANARY_DATABASE_OWNER`, the owner for the recreated database
- `--confirm-destructive-reset <database-name>`, whose value must exactly match
  the target DSN database name

The reset program performs these steps in order:

1. Refuse every environment value except exact `canary`.
2. Parse both DSNs without logging credentials.
3. Require the confirmation value to equal the target database name.
4. Reject `postgres`, `template0`, `template1`, and an empty database name.
5. Require the admin, runtime, migration, and content DSNs to identify the same
   host and port, require runtime/migration/content to name the exact same
   database, and require the migration DSN username to equal
   `RQC_CANARY_DATABASE_OWNER`. The recreated database is owned by that role, so
   proving the equality before any connection prevents a post-DROP DDL failure.
   There is no fallback to the runtime credential.
6. Check `pg_stat_activity` and refuse reset while non-admin sessions remain on
   the target database. The operator must stop API and worker traffic first.
7. Drop and recreate the target database with
   `RQC_CANARY_DATABASE_OWNER` as owner.
8. Run `alembic upgrade head` against the recreated target.
9. Connect as the validated migration/owner endpoint and grant least-privilege
   access derived from the validated endpoint usernames, in one transaction:
   USAGE plus DML on `content` for the content role; USAGE plus DML on
   `runtime`, read-only `content`, and SELECT on `public.alembic_version` for
   the runtime role; and matching `ALTER DEFAULT PRIVILEGES` for future owner
   objects. No CREATE or ownership is granted. Without this stage publish and
   the runtime invariants fail after the destructive DROP, because migration
   owns every new object.
10. Run `relationship-quest-content publish` and then `verify` against it.
11. Verify the database revision is `0013_binary_chapter_outcome`, settlement
    count is zero, and at least one ACTIVE quest pointer exists.

Service rollout and the `/ready` probe remain deployment-orchestrator actions
documented in the runbook. The reset program does not start or stop services,
because those operations differ between the current server and future RDS
deployment environments.

Production is never a valid reset environment. A production value, missing
environment value, or unknown value fails before any database mutation even
when the confirmation argument is present.

## PostgreSQL Test Gate

Add `scripts/gate_postgres.sh` as the single local and CI entry point for the
database lane. It consumes `RQC_PG_TEST_ADMIN_URL`, which points to a PostgreSQL
maintenance database and a role allowed to create temporary databases.

The gate must not consume a long-lived application `RQC_DATABASE_URL` as its
test target. It creates a unique `rqc_test_<random>` database, exports a derived
`RQC_DATABASE_URL` only to child verification processes, and registers cleanup
before running migrations. Cleanup drops the temporary database on success,
test failure, interruption, or migration failure.

The gate runs:

```text
create isolated database
  -> alembic upgrade head
  -> relationship-quest-content publish
  -> relationship-quest-content verify
  -> pytest -m pg
  -> drop isolated database
```

Each phase prints a short label so CI failures identify migration, content, or
contract-test failure. Secrets and complete DSNs are never printed.

Preflight verifies that PostgreSQL is reachable and the test role can create a
database. A missing or insufficient role is a hard gate failure, not a pytest
skip. The test run must execute PostgreSQL tests rather than reporting a green
result made entirely from deselection or skips.

## GitHub Actions

Add a backend workflow with two independent required jobs:

### `backend-fast`

- Check out the repository.
- Install the pinned uv environment.
- Run `scripts/gate_all.sh`.

This preserves the existing Ruff, serving, network-free dataset, and evaluation
coverage.

### `backend-postgres`

- Start a PostgreSQL 17.6 service container with a health check.
- Check out the repository and install the pinned uv environment.
- Set `RQC_PG_TEST_ADMIN_URL` from CI-only service credentials.
- Run `scripts/gate_postgres.sh`.

The workflow runs for pull requests and pushes to `main`. It does not provide
LLM provider credentials and does not make network provider calls. Frontend,
TTS, and media checks are outside both jobs.

## Error Handling and Recovery

### Canary reset

- Every preflight failure occurs before the target database is dropped.
- Active target sessions cause a refusal instead of forced termination.
- Once the drop begins, any later migration, publish, or verification failure
  leaves traffic stopped and the database unavailable to the application.
- Recovery is to correct the cause and rerun the reset from the beginning.
- A backup is optional because data preservation is not required. If an
  operator creates one as a rollback artifact, it follows the existing backup
  runbook and is never written to the repository or logs.

### PostgreSQL gate

- Creation failure exits before tests.
- A cleanup handler attempts to remove the isolated database for every exit
  path.
- Cleanup failure is reported and makes the gate fail, preventing abandoned CI
  databases from being silently ignored.
- The gate never drops the maintenance database or a caller-provided
  application database.

## Verification

### Reset program tests

Unit tests cover:

- exact `canary` environment acceptance
- production, local, missing, and unknown environment rejection
- exact confirmation-name matching
- system-database rejection
- admin/target host and port mismatch
- credential redaction in errors
- active-session refusal
- ordered invocation of drop, create, migrate, publish, verify, and invariants
- stopping immediately after each failed stage

Database integration coverage runs the reset only against a disposable test
database, never against the repository's configured application database.

### Migration and content tests

- A completely empty PostgreSQL database reaches Alembic head `0013`.
- A database at `0012` with a settlement row is rejected by `0013`.
- A reset database starts with zero settlements.
- Content publish followed by verify reports zero drift.
- The complete `pg` marker suite executes against the isolated database.

### Workflow checks

- The fast and PostgreSQL jobs can fail independently.
- The PostgreSQL service health check completes before the gate starts.
- Neither job requires frontend or provider credentials.
- Workflow and shell syntax are validated by repository tests or static checks.

## Documentation Changes

Update current operational documentation as part of the same change:

- `README.md`: identify `0013_binary_chapter_outcome` as head, replace the old
  `0001...0010` statement, and document local volume reset.
- `docs/deployment/chat-svc-schema.md` and generated HTML: identify `0013` as
  head and describe the binary settlement columns and constraint.
- `docs/runbooks/chat-svc-deploy-rollback.md`: separate ordinary additive
  deployment from the one-time reset-only `0013` canary deployment.
- `docs/deployment/chat-svc-docker.md`: document the local `down -v` reset and
  canary reset entry point.
- `docs/runbooks/chat-db-backup-restore.md`: clarify that an `0012` backup is a
  rollback artifact for the old image, not input to the `0013` application.

The Markdown schema document remains authoritative. Its checked-in HTML mirror
must be updated in the same commit so the two do not advertise different
migration heads.

## Acceptance Criteria

- Local developers can recreate the stack from an empty volume with the two
  documented Compose commands.
- Canary reset refuses production and refuses a mismatched confirmation name.
- Canary reset works through PostgreSQL DSNs without Docker-specific behavior.
- An empty canary database reaches `0013`, publishes current content, verifies
  with zero drift, and satisfies reset invariants before service rollout.
- Pull requests and pushes to `main` run both backend jobs.
- The PostgreSQL job creates and deletes an isolated database and executes the
  complete PG test lane without skips caused by missing database configuration.
- No active documentation identifies `0010` or `0012` as the current head.
- The existing strict non-empty-settlement guard in migration `0013` remains in
  place.
- No frontend, live LLM, safety, TTS, or media work is introduced.
