# Test scope

Keep tests that exercise user-visible behavior or a failure boundary: ownership,
call creation/end/history, duplicate requests, concurrent claims, retries,
projection, recovery, overload, and data preservation across migrations.
Use the real PostgreSQL lane when transactions, constraints, locks, or roles
are part of the behavior.

Do not add tests that merely repeat a table/column list, a source-code fragment,
a workflow layout, or documentation wording. Execute a script when its behavior
matters. Preserve actual permission-denial and invalid-write tests.

Do not pin which content is active or how much of it there is: no active quest,
persona, profile, or asset revision names, and no character, locale, chapter, or
asset counts. Read "what is active now" from the pointer manifest through
`tests/support/active_content.py` (it takes `locale=`), or iterate `data/` directly.
Swapping a persona or adding a character or language must not require a test edit.
A test that checks the body of one specific revision may name that revision,
because revisions are immutable.

## Gates

- `scripts/gate_serving.sh` (wrapped by `gate_all.sh`): Ruff, the deterministic canaries
  alone, then every other non-PG test (`-m 'not pg and not capacity_probe'`).
- `scripts/gate_postgres.sh`: create an isolated database, migrate, publish and
  verify content, run all `pg` tests with zero skips, then drop that database.
  Set `RQC_PG_TEST_ADMIN_URL` to a test server role with `CREATEDB`.
  Opt-in probes carry `capacity_probe` instead of `pg`, so both lanes deselect
  them by marker and the zero-skip proof stays about the contract lane.
- CI runs these two gates as independent jobs. Publishing requires both to pass.
  The PG lane is excluded from the general gate, including when a DB is available.
- On a pull request the PG job picks its scope with `scripts/pg_gate_scope.sh`.
  If no DB-touching path changed (migrations, storage/content/draft-stream adapters,
  `content_cli`, `operations`, the assessment worker, ports, config, `scripts/db_ops`,
  the gate scripts, `tests/support`, `tests/conftest.py`, the schema fixture, a
  `pg`-marked test file, dependencies, or workflows), it runs with
  `RQC_PG_GATE_SCOPE=release`: migrate, publish, and verify content only. A push to
  `main` always runs the full lane, and publishing waits for it.
- Both suites print their slowest tests to make future runtime work measurable.

## Layout

`tests/` mirrors the hexagonal `src/` tree. Put a test where the code it exercises
lives: `domain/<subpackage>/`, `application/`, `adapters/<adapter>/`, `content_cli/`,
`workers/` (worker loops on their own), `operations/` (canaries, db_ops, config,
CI/compose contracts). A test that assembles three or more layers — HTTP plus storage
plus workers — goes under `integration/<feature>/`. `capacity/` tests the load harness
in `scripts/capacity/`. No `test_*.py` may sit directly under `tests/`.

`tests/architecture/test_test_layers.py` holds the one table (`ALLOWED`) of which
production layers each directory may import. Register a new directory there; an
unregistered one fails the guard. `integration/` and `operations/` may import anything.
The `pg` marker stays on the file, never on a directory, because the gates select by
marker.

## Helpers

Shared code lives only in `tests/support/`; tests never import another test module or
`tests.conftest`. Fixtures live in `tests/conftest.py`, which also seeds `RQC_ENV=local`
at import time (the setting has no default and the HTTP app parses it on import). Repository paths come from
`tests.support.paths` (`REPO_ROOT`, `DATA_DIR`, `FIXTURES_DIR`, …) — never from
`Path(__file__).parents[N]`, which breaks when a test moves. Catalogue identities come
from `tests.support.content` and `tests.support.free_chat_ids`; counts and the current
prompt frame derive from the pointer manifest (`active_chapter_count()`,
`active_frame_revision()`) instead of being repeated as literals. HTTP tests obtain a
client through `tests.support.http_app.install_app`, which is the one place that knows
the app's module globals; a test that runs the real lifespan wraps it in
`isolate_lifespan` so shared runners are not left closed for the next test.

## Reviewed schema

`test_head_schema_matches_metadata_and_reviewed_ddl` checks both the application
metadata and `fixtures/postgres-schema.sql` against a freshly migrated database.
The single DDL snapshot includes checks, foreign-key actions, partial-index
predicates, functions and triggers. Data/backfill/replay tests remain separate;
a DDL comparison does not prove their behavior.

CI dumps with `pg_dump` from its pinned PostgreSQL 16.15 service container via
`RQC_PG_TEST_CONTAINER`. Locally use that same server/client image, or install
a matching `pg_dump`. Dump ownership and ACL statements are excluded because
test roles vary; actual role-enforcement tests remain in the PG lane. A fixed
psql guard key makes dumps deterministic. SQL is preserved verbatim, including
whitespace inside function bodies; only trailing file newlines are normalized.
Keep client/server versions aligned when generating or reviewing the snapshot.

After an intentional migration change, point these variables at a **new, empty,
disposable test database**: `RQC_DATABASE_URL`, `RQC_MIGRATION_DATABASE_URL`,
`RQC_CONTENT_DATABASE_URL`, `RQC_ADMIN_DATABASE_URL`, and `RQC_PG_TEST_DATABASE`
(the last value is its `rqc_test_*` database name). If using Docker, set
`RQC_PG_TEST_CONTAINER` to the container hosting that exact database. Then run:

```sh
uv run python -m tests.support.postgres_schema_snapshot --write
git diff -- tests/fixtures/postgres-schema.sql
```

Review the DDL change; do not accept a snapshot update just to silence a failure.
The normal test never rewrites the snapshot. Remove the disposable database
afterward, then run both gates before merging.
