# Test scope

Keep tests that exercise user-visible behavior or a failure boundary: ownership,
call creation/end/history, duplicate requests, concurrent claims, retries,
projection, recovery, overload, and data preservation across migrations.
Use the real PostgreSQL lane when transactions, constraints, locks, or roles
are part of the behavior.

Do not add tests that merely repeat a table/column list, a source-code fragment,
a workflow layout, or documentation wording. Execute a script when its behavior
matters. Preserve actual permission-denial and invalid-write tests.

## Gates

- `scripts/gate_all.sh`: Ruff, deterministic canaries, then all other non-PG tests.
- `scripts/gate_postgres.sh`: create an isolated database, migrate, publish and
  verify content, run all `pg` tests with zero skips, then drop that database.
  Set `RQC_PG_TEST_ADMIN_URL` to a test server role with `CREATEDB`.
- CI runs these two gates as independent jobs. Publishing requires both to pass.
  The PG lane is excluded from the general gate, including when a DB is available.
- Both suites print their slowest tests to make future runtime work measurable.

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
