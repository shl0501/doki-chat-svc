# Character Pack release P0 verification — 2026-08-24

## Scope and status

- Branch: `codex/character-pack-release-p0`
- Runtime/gate baseline: `a3233e9b907b415d0554b71e1dd2ec265cf7ff88` — includes the
  Character Pack P0 implementation and the import-only resolver-boundary fix; both full gates,
  `git diff --check`, and the read-only CLI passed on this commit.
- Evidence-only head reverified after commit: `84b8d29e7a43c14e478fc41ab07e3bed3b5a3aea`
  — updates this verification artifact only; the same full gates, whitespace check, and read-only
  CLI passed on that committed tree.
- Status: **VERIFIED** — serving, evaluation, PostgreSQL, read-only CLI, and whitespace gates pass.

## Character Pack v1 closure report

`character-pack-closure-v1` emits these bounded fields and no definition bodies:

- `schemaVersion`
- `characterId`
- `questRevision`
- `personaRevision`
- `chapterIds`
- `relationshipProfileRevisions`
- `chapterDefinitionRevisions`
- `chapterAssetRevisions`
- `splitPromptBundleRevisions`
- `promptFrameRevision`
- `modelConfigRevisions`
- `activityRevisions`
- `definitionDigests` (`kind`, `revision`, and digest only)
- `closureDigest`

Read-only CLI verification:

```bash
uv run relationship-quest-content pack-validate --data-dir data --quest han-seoyun-quest-v7
```

Exit status: `0`.

## Gate evidence

| Gate | Result | Actual count |
|---|---|---|
| serving lane through `scripts/gate_all.sh` | PASS | 1161 passed, 178 skipped |
| evaluation lane through `scripts/gate_all.sh` | PASS | 904 passed |
| `scripts/gate_postgres.sh` | PASS | 181 passed, 0 skipped; 1158 deselected |
| `git diff --check` | PASS | no output |

No 1 ms lease flake occurred, so no flake rerun was used and no generation-worker code was
changed.

The PostgreSQL gate migrated a disposable database, published and verified the repository tree,
ran every PostgreSQL-marked test without skips, and removed the database. Its synthetic character
publish test did not emit a release ID in the test report, so no release ID is recorded here.

## Boundedness and remaining ownership

The P0 branch adds zero migrations, zero Admin routes, and zero new runtime LLM calls. It contains
the Character Pack closure/templates/CLI and PostgreSQL contract evidence described by the P0
design, plus the separately reviewed import-only fix in `a3233e9`. That fix is included solely to
preserve the repository's enforced resolver port boundary and unblock the Task 5 gates; it does not
expand the Character Pack contract or release scope.

- Track A owns limited-beta safety adapters and policy, runtime middleware, API/worker health and
  metrics, alerts, restore/PITR evidence, and provider/load canaries. It does not own pack or
  publishing semantics.
- Track B owns Admin routes and application services, Draft/approval/audit persistence, production
  publishing authorization, environment promotion, request idempotency, expected-head concurrency,
  and all new database migrations. It consumes the P0 closure and validation APIs.

Do not create Track A or Track B worktrees until the P0 branch is merged to `main` and the merged
tree is green.
