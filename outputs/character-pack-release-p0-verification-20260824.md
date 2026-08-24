# Character Pack release P0 verification — 2026-08-24

## Scope and status

- Branch: `codex/character-pack-release-p0`
- Runtime/gate baseline: `74dac84f43f252bec92e9c6d2b472addba3d6c24` — includes the
  Character Pack P0 foundation, the resolver-boundary fix, and the integrated final-review wave.
  Both full gates, the selected PostgreSQL contract set, `git diff --check`, and the read-only CLI
  passed on this tree.
- Evidence-only head reverified after commit: `56da5b1c2433408d0db37e50a745bad99692ba0a`
  — updates this verification artifact only; both full gates, the exact CLI, and the whitespace
  check passed on that committed tree. This follow-up names its parent rather than itself.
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
| focused domain/template/CLI tests | PASS | 61 passed, 4 PostgreSQL tests deselected |
| focused Ruff | PASS | no findings |
| selected disposable PostgreSQL contracts | PASS | 38 passed, 0 skipped |
| serving lane through `scripts/gate_all.sh` | PASS | 1176 passed, 178 skipped |
| evaluation lane through `scripts/gate_all.sh` | PASS | 904 passed |
| `scripts/gate_postgres.sh` | PASS | 181 passed, 0 skipped; 1173 deselected |
| exact `pack-validate` CLI | PASS | exit 0 |
| `git diff --check` | PASS | no output |

No 1 ms lease flake occurred, so no flake rerun was used and no generation-worker code was
changed.

The PostgreSQL gate migrated a disposable database, published and verified the repository tree,
ran every PostgreSQL-marked test without skips, and removed the database. The selected contract set
also validated the expanded pack through the domain resolver, resolved the new character and all
three chapters through the PostgreSQL source/catalog, and persisted a new run whose release and
content pins matched the new character. Old-run immutability, same-manifest idempotency, and failed
immutable-publish rollback remained covered. No DSN or release ID is recorded here.

The final-review regressions additionally prove:

- each ordered slot rejects another slot's complete schema-valid terminal-action block;
- candidate chapter IDs are checked against ACTIVE packs through `ContentDefinitionSource`, while
  the candidate character's own active quest is excluded;
- malformed chapter, persona, and bundle parser errors exit 1 without traceback or candidate body;
- placeholder markers in dictionary keys are rejected;
- digest stability holds across reversed pointer and decoded mapping order;
- the 11-file template inventory is exact and contains no copied bundle/frame/model definitions;
- a fail-on-access sentinel at the real author-client construction seam remains untouched.

## Boundedness and remaining ownership

The P0 branch adds zero migrations, zero Admin routes, and zero new runtime LLM calls. It contains
the Character Pack closure/templates/CLI and PostgreSQL contract evidence described by the P0
design, plus the separately reviewed import-only resolver-boundary fix already present before this
wave. The final review changed validation and proof coverage only; it did not add a manifest,
storage-specific pack API, shared content copies, or runtime provider behavior.

- Track A owns limited-beta safety adapters and policy, runtime middleware, API/worker health and
  metrics, alerts, restore/PITR evidence, and provider/load canaries. It does not own pack or
  publishing semantics.
- Track B owns Admin routes and application services, Draft/approval/audit persistence, production
  publishing authorization, environment promotion, request idempotency, expected-head concurrency,
  and all new database migrations. It consumes the P0 closure and validation APIs.

Do not create Track A or Track B worktrees until the P0 branch is merged to `main` and the merged
tree is green.
