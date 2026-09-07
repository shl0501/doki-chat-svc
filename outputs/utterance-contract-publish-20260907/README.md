# v25 publication preflight — 2026-09-07

The user authorized production publication. The target still needs identification: the latest deployments `origin/main` (`c1306f3`) has no prod role ARN, cluster, chat service or image digest. Its configured AWS target is `influencer-dev`; previous RP rollouts in this task used `dokilabs-clean` at localhost:5173. No cloud or existing local application was changed during this preflight.

The v25 implementation and evidence were committed as `d339364`; latest chat-svc main `db0a32f` was merged without conflicts as `a34d104`. No main-branch push was performed. Publishing v25 requires the new application code as well as content, because the new policy activates a structured sentence-selection stage.

Verification on the merged candidate:

- Serving gate: 43 canaries plus 2,895 ordinary tests passed; 254 skipped.
- Isolated PostgreSQL gate: 257 passed, zero skips. Migration to 0006, publishing all five characters/20 chapters/45 versions, and verify drift zero succeeded. The temporary database was removed.
- Compose image, migrate/publish/verify, actual Gemini dialogue SSE, API restart, replay and content verification passed. The first attempt found port18010 already allocated; the successful attempt used available ports without changing the listener.
- Backup/restore smoke passed: one open run retained its content snapshot, no open run lacked a snapshot, immutable membership resolved, and source/restore fingerprints matched. Content verify drift was zero. This is local restore evidence, not managed-PITR evidence.
- Eight restore-specific regression checks passed; Ruff and diff checks passed.

Two stale deployment checks were fixed: a PostgreSQL test expected the previous chapter revision v14, and the restore script queried quest_playthroughs after migration0006 removed that table. No production data or runtime behavior was changed by those two fixes. First failing and corrected passing logs are both retained as lossless xz files.

The smoke image is `relationship-quest-chat:rp-a34d1040`, local image ID `sha256:1609493689af748e8774005d06877ffdc0885c893544c302eeff8228658f28fa`. Detailed measurements are in `preflight.json`. The source/evidence commits and prepared local image are not a production content release; a successful target publish/verify and new-session check must be recorded separately before claiming rollout completion.
