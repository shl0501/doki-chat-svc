# Character Pack release P0 verification — 2026-08-24

## Scope and status

- Branch: `codex/character-pack-release-p0`
- Commit under test: `e790f5fe3af8a5a40de76e7edadaee4ba945e9ed`
- Working tree under test: that commit plus Task 5 documentation only
- Status: **BLOCKED** — the PostgreSQL and evaluation lanes pass, but the serving lane fails one hexagonal-boundary test. This report does not claim a green P0 handoff.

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
| serving lane through `scripts/gate_all.sh` | FAIL | 1160 passed, 1 failed, 178 skipped |
| evaluation lane, run directly because `gate_all.sh` stopped after serving | PASS | 904 passed |
| `scripts/gate_postgres.sh` | PASS | 181 passed, 0 skipped; 1158 deselected |
| `git diff --check` | PASS | no output |

The serving failure is
`tests/test_hexagonal_boundaries.py::test_domain_imports_ports_only_from_content_resolvers`:
`domain/content/character_pack.py` imports `ports.content_registry`, but the boundary contract
allows only `domain/content/resolvers.py` to import from `ports`. It is not the known 1 ms lease
flake, so no flake rerun was used and no generation-worker code was changed.

The PostgreSQL gate migrated a disposable database, published and verified the repository tree,
ran every PostgreSQL-marked test without skips, and removed the database. Its synthetic character
publish test did not emit a release ID in the test report, so no release ID is recorded here.

## Boundedness and remaining ownership

The P0 branch adds zero migrations, zero Admin routes, and zero new runtime LLM calls. It contains
only the Character Pack closure/templates/CLI and PostgreSQL contract evidence described by the P0
design.

- Track A owns limited-beta safety adapters and policy, runtime middleware, API/worker health and
  metrics, alerts, restore/PITR evidence, and provider/load canaries. It does not own pack or
  publishing semantics.
- Track B owns Admin routes and application services, Draft/approval/audit persistence, production
  publishing authorization, environment promotion, request idempotency, expected-head concurrency,
  and all new database migrations. It consumes the P0 closure and validation APIs.

Do not create Track A or Track B worktrees until this boundary failure is resolved, the P0 branch
is merged to `main`, and the merged tree is green.
