# v26 publication review

2026-09-07. Independent code reviewer found no actionable P0/P1/P2 issues.

- Compiled 5 characters and 20 chapters; every active generation profile uses v26.
- All 45 dependent revision payloads match the recorded plan. Research candidates are excluded.
- 119 targeted tests passed; 7 PostgreSQL-dependent tests skipped in that review. The main agent runs the full PostgreSQL gate separately.
- The exact frame parser from deployed source `4b49761` successfully materialized all 20 current v26 run bundles offline.
- Compiler, content SQL schema, publisher, aggregate types and materializers remain compatible with the deployed runtime and migration 0003. v26 retains frame-v2 and has no speechEdit.
- Deployed 4b49761 already provides single-call streaming. Migrations 0004–0006 and application rollout are unnecessary for this content-only publication.
- Use the current publisher for the full authoring tree; the old publisher may reject archived v25 speechEdit definitions. Existing pinned sessions retain their prompts.

Review performed no database writes or provider calls. Actual publication and verification are recorded separately.
