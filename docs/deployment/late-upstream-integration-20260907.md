# Late upstream integration verification — 2026-09-07

## Result

The frozen voice and dialogue upstreams are integrated, the standalone product API source remains
at the audited revision, and the current CHAT authored tree compiles identically through the CHAT
runtime compiler and the BO canonical import/promotion compiler. The new disposable PostgreSQL 16
lanes passed. No live system or provider was contacted, and no live seed, publication, migration,
activation, external message, main merge, push, or pull request was performed. All publication and
migration work described below was confined to disposable local fixtures.

This report is source-level and disposable-fixture evidence. It is not a live RDS or editorial
dialogue-quality certification.

## Tested revisions and immutable boundaries

| Source | Tested revision | Verification |
| --- | --- | --- |
| CHAT | `425e82ae9268376a3ec0a594f452cb1296b12a0f` | Contains frozen dialogue upstream `ddf025e8b65c1a50106051aee2d37649970f0115`; its runtime/data authority paths are byte-identical to that pin. Later CHAT commits through this revision change only this durable evidence. |
| BO | `40e422d453dd97c8fbd4615d9d14be49e97bb545` | Contains frozen voice upstream `c19cab0a97e2d67d4bf3708481f2fb829bbf7162` plus the reviewed voice fix `b8e70905e7f2a85c6257ec407c60812e63729295` and the bounded final lifecycle/UI fix at this revision. |
| Product API | `5b7ffa692b59419fb4596cbd7d4737f3d5faf4df` | Contains source baseline `e82a2bf1b3f5f5800d3a33b8b780ea4877fb2ae2`; `alembic/` and `app/models/` are byte-identical to it. |

Source-only checks (no database connection) returned:

```text
CHAT Alembic: 0007_authoring_workspace (head)
Product API Alembic: 057_drop_stage_opening_columns (head)
CHAT ddf025e ancestor: yes
BO c19cab0 ancestor: yes
Product API e82a2bf ancestor: yes
```

The exact identity commands were:

```bash
git merge-base --is-ancestor ddf025e8b65c1a50106051aee2d37649970f0115 HEAD
.venv/bin/alembic heads
git diff --exit-code 26c913f0197076c1e8eee21158b99ed93a1d7941 HEAD -- migrations
git diff --exit-code ddf025e8b65c1a50106051aee2d37649970f0115 HEAD -- \
  data src/relationship_quest_chat/domain/prompting \
  src/relationship_quest_chat/application/chapter_generation.py \
  src/relationship_quest_chat/application/spoken_dialogue.py \
  src/relationship_quest_chat/adapters/llm/gemini_native.py \
  src/relationship_quest_chat/ports/author.py

git -C /Users/johnhuh619/projects/backoffice/.worktrees/chat-authoring-backoffice \
  merge-base --is-ancestor c19cab0a97e2d67d4bf3708481f2fb829bbf7162 HEAD
git -C /Users/johnhuh619/projects/backoffice/.worktrees/chat-authoring-backoffice \
  diff --exit-code 90d57d5bf0e4d982af68beed88d9e1ce3bae4c37 HEAD -- \
  chat-svc api-svc voice-svc/voice-lab voice-svc/backoffice/backend/database/schema

git -C /Users/johnhuh619/projects/api-svc/.worktrees/chat-authoring-audit \
  merge-base --is-ancestor e82a2bf1b3f5f5800d3a33b8b780ea4877fb2ae2 HEAD
git -C /Users/johnhuh619/projects/api-svc/.worktrees/chat-authoring-audit \
  diff --exit-code e82a2bf1b3f5f5800d3a33b8b780ea4877fb2ae2 HEAD -- alembic app/models
(cd /Users/johnhuh619/projects/api-svc/.worktrees/chat-authoring-audit && \
  .venv/bin/alembic heads)
```

All returned exit 0. Thus CHAT still owns its schema and Alembic history, CHAT migrations 0001–0006
and local 0007 are unchanged, and the product API model/migration baseline and head 057 are
unchanged. BO did not acquire a second copy of the CHAT schema or migrations.

## Current authored content and compiler parity

The explicit source was
`/Users/johnhuh619/projects/relationship-quest-chat/.worktrees/chat-authoring-control-plane/data`.
Three separate Python processes were used so no compiler imported or called the other:

1. In CHAT, `relationship_quest_chat.content_cli.loader.load_data_tree(Path)` loaded the complete
   tree and `AggregateCompiler(data_dir).compile(tree,
   GenerationModelConfigSelection.application_policy())` produced the runtime release.
2. A BO process first compared CHAT `application_policy().by_role()` with BO
   `DEFAULT_MODEL_CONFIG_REVISIONS`; both were exactly:

   ```text
   dialogue=dialogue-gemini-3-6-flash-native-minimal-v1
   assessor=assessor-gemini-3-6-flash-low-v1
   final=final-dialogue-gemini-3-6-flash-minimal-v1
   user_final=dialogue-gemini-3-6-flash-minimal-v1
   ```

   It then constructed one explicit `AuthoringLedger` per active source character and passed each
   to `scripts.import_git_authoring.CanonicalGitCompiler().compile(data_dir, ledger)`. Each returned
   target document set was validated with BO `validate_snapshot`, then compiled with the real BO
   promotion compiler `app.db.publisher._compile_revision`.
3. A third process compared both compilers' complete character, chapter, generation-profile and
   membership projections, including every nested payload, aggregate revision and payload hash.
   It independently required every one of the five BO whole-tree manifests to equal the CHAT
   `manifest_hash`; no compiler predicate or payload-building logic was copied into the comparator.

The helper programs and raw JSON lived only in this plan's ignored SDD evidence directory. To
reconstruct the check, serialize the public fields of CHAT `CompiledRelease`, transport only the
ledger rows described below, serialize BO `_CompiledRevision` for each target, sort memberships,
and compare the four arrays plus all five global manifest hashes for exact JSON equality.

Final result:

```text
PARITY=PASSED
manifest=dc843b26f3b3d73c52e54519484f1035a7eabb2205f717422487ddf4b691e9d6
characters=5
chapters=20
generation_profiles=20
targets=5
target_documents=120 (24 per target)
```

The five fixture ledgers used the source character UID, source chapter UID/order/slug, and the
source chapter definition's mode and `entryStage`. The numeric platform IDs 1–5, `is_active=true`,
`chat_ready=true`, and BO's CHAPTER fixture turn limit 30 were synthetic transport values required
to instantiate `AuthoringLedger`; they were not fetched from, and make no claim about, a live
platform ledger. FREE_CHAT turn limits were null. This comparison did not activate any character.

### Active source mapping

| Order | Character / active Quest | Chapter | Chapter UID | Source chapter revision | Mode / entry |
| ---: | --- | ---: | --- | --- | --- |
| 1 | 이서연 `c6fca6ba-406f-4ec2-a3dd-9677f7215dfe` / `lee-seoyeon-quest-v19` | 1 | `74d2ca6b-83b0-4cc4-94c2-5d61e0962166` | `lee-seoyeon-first-meeting-cafe-v16` | CHAPTER / STRANGER |
| 1 | 이서연 | 2 | `4b0be885-922a-406c-9f66-31a048155c93` | `lee-seoyeon-first-date-exhibition-v16` | CHAPTER / ACQUAINTANCE |
| 1 | 이서연 | 3 | `d0a2c19d-3ea5-4d37-9f7a-0fcea8a37ac5` | `lee-seoyeon-some-date-yajang-v16` | CHAPTER / FLIRTING |
| 1 | 이서연 | 4 | `0a7c5ad6-a7a4-42aa-b1a7-f582ee0d6afa` | `lee-seoyeon-video-call-v8` | FREE_CHAT / DATING |
| 2 | 이하은 `481c1c0e-d1c8-46c1-bd9c-823660c1e39a` / `lee-haeun-quest-v20` | 1 | `4a0d2292-c644-42ad-852f-97a892854fdd` | `lee-haeun-reunion-cafe-v17` | CHAPTER / STRANGER |
| 2 | 이하은 | 2 | `6eb9ae63-edb9-474f-98ce-53157c52098c` | `lee-haeun-date-bookstore-v16` | CHAPTER / ACQUAINTANCE |
| 2 | 이하은 | 3 | `d6d0bf24-001e-4b74-9990-a1307f684c57` | `lee-haeun-date-home-v16` | CHAPTER / FLIRTING |
| 2 | 이하은 | 4 | `ca9ccf9d-bdf1-428c-b010-9bf2728c06ba` | `lee-haeun-video-call-v8` | FREE_CHAT / DATING |
| 3 | 한소민 `b505a441-2f48-4616-9c87-d6a16589d7b5` / `han-somin-quest-v20` | 1 | `495aea8d-fd46-474b-a1b3-62d718020e03` | `han-somin-first-meeting-cafe-v17` | CHAPTER / STRANGER |
| 3 | 한소민 | 2 | `e9558ae6-4120-4e5c-a683-9d578d428cf6` | `han-somin-date-park-v16` | CHAPTER / ACQUAINTANCE |
| 3 | 한소민 | 3 | `75a6e87b-601b-4a5b-90bc-4dd8e71dd9d1` | `han-somin-date-rehearsal-room-v16` | CHAPTER / FLIRTING |
| 3 | 한소민 | 4 | `754c4f04-d557-4b10-a025-9550766b57e7` | `han-somin-video-call-v8` | FREE_CHAT / DATING |
| 4 | 박세라 `79a8a81a-aa02-4a97-b4de-36e37bd923ae` / `park-sera-quest-v23` | 1 | `8912e677-4f33-47b5-9cc3-a4a5c4c2a9e9` | `park-sera-first-meeting-club-v19` | CHAPTER / STRANGER |
| 4 | 박세라 | 2 | `e91b589c-5f3a-47eb-a5f7-1cb27fc5ffe1` | `park-sera-date-hotel-cafe-v19` | CHAPTER / ACQUAINTANCE |
| 4 | 박세라 | 3 | `63d777c8-a83c-430f-b58b-8dd2911e3c4a` | `park-sera-date-hotel-lounge-v19` | CHAPTER / FLIRTING |
| 4 | 박세라 | 4 | `a7c0f1e2-5d3b-4c9e-9f21-7b6e2d4c8a10` | `park-sera-video-call-v8` | FREE_CHAT / DATING |
| 5 | 서지안 `d52fae6c-e439-4b47-beb7-8c00485be58f` / `seo-jian-quest-v20` | 1 | `d999f04d-58ec-47d5-863f-551d92f977b2` | `seo-jian-study-library-v17` | CHAPTER / STRANGER |
| 5 | 서지안 | 2 | `a680cd90-ccf9-4e4e-9001-be0b2a9c95b3` | `seo-jian-walk-campus-street-v17` | CHAPTER / ACQUAINTANCE |
| 5 | 서지안 | 3 | `290a798c-aa11-4d8b-815f-a69594e25f01` | `seo-jian-date-walk-home-v17` | CHAPTER / FLIRTING |
| 5 | 서지안 | 4 | `9780c8c6-9beb-4ed8-af13-1bc067105012` | `seo-jian-video-call-v8` | FREE_CHAT / DATING |

The runtime loader parsed 990 definitions, enumerated 5 active Quest pointers and 11 retired
pointers, and compiled 20 active chapters; it did not use a handwritten character list.

### Frame and bundle contracts

Loading the complete tree through the real CHAT loader parsed unused historical definitions as
well as active packs. Historical `split-frame-r5-v25` retained `speechEdit` with the exact five
fields and values `targetSentenceCount=3`, `targetCharacters=120`, `maxSentenceCount=4`, and
`maxCharacters=400`; its instruction is nonempty source prose. Every current active chapter uses
`split-frame-r5-v26`, every current active bundle uses `writerRegister=v3`, and v26 has no
`speechEdit` field.

Positive and negative parser contracts were also exercised directly:

```bash
# CHAT
env -u RQC_DATABASE_URL -u RQC_MIGRATION_DATABASE_URL \
  -u RQC_CONTENT_DATABASE_URL -u RQC_ADMIN_DATABASE_URL \
  -u RQC_TEST_DATABASE_URL -u RQC_ACCEPTANCE_ADMIN_DATABASE_URL \
  -u MIGRATION_TEST_DATABASE_URL -u RQC_PG_TEST_ADMIN_URL \
  -u GOOGLE_API_KEY -u GEMINI_API_KEY -u OPENAI_API_KEY \
  -u ANTHROPIC_API_KEY -u FISH_AUDIO_API_KEY \
  -u LANGFUSE_SECRET_KEY -u LANGFUSE_PUBLIC_KEY \
  .venv/bin/python -m pytest -q tests/test_spoken_content.py \
  tests/test_prompt_frame.py tests/test_actor_dialogue_prompting.py
# 51 passed in 0.39s; no skips or warning summary

# BO/chat-svc
env -u RQC_DATABASE_URL -u RQC_MIGRATION_DATABASE_URL \
  -u RQC_CONTENT_DATABASE_URL -u RQC_ADMIN_DATABASE_URL \
  -u RQC_TEST_DATABASE_URL -u RQC_ACCEPTANCE_ADMIN_DATABASE_URL \
  -u MIGRATION_TEST_DATABASE_URL -u RQC_PG_TEST_ADMIN_URL \
  -u GOOGLE_API_KEY -u GEMINI_API_KEY -u OPENAI_API_KEY \
  -u ANTHROPIC_API_KEY -u FISH_AUDIO_API_KEY \
  -u LANGFUSE_SECRET_KEY -u LANGFUSE_PUBLIC_KEY \
  .venv/bin/python -m pytest -q tests/test_prompt_frame_contract.py \
  tests/test_import_git_authoring.py::test_canonical_git_compiler_imports_current_writer_contract_and_historical_speech_edit
# 73 passed, 1 PytestCacheWarning in 0.41s
```

The BO warning is sandbox-only: pytest could not write BO's `.pytest_cache`. The suite covers valid
v2 optional fields and v3, v1 rejection, wrong/missing/unknown history fields, invalid templates,
all `speechEdit` type/range/ceiling failures, and a full import containing current and historical
frames. It was not hidden or described as zero warnings.

## Exact-path control-plane acceptance

The source trees above remained unchanged, so the corrected Task 2 run was reused rather than
duplicated solely for the report date. Its exact command was:

```bash
env -u RQC_DATABASE_URL -u RQC_MIGRATION_DATABASE_URL \
  -u RQC_CONTENT_DATABASE_URL -u RQC_ADMIN_DATABASE_URL \
  -u RQC_TEST_DATABASE_URL -u RQC_ACCEPTANCE_ADMIN_DATABASE_URL \
  -u RQC_ACCEPTANCE_CONTENT_DATABASE_URL -u RQC_ACCEPTANCE_RUNTIME_DATABASE_URL \
  -u RQC_ACCEPTANCE_RUNTIME_REPO -u RQC_ACCEPTANCE_API_SVC_DIR \
  -u RQC_ACCEPTANCE_PRODUCT_API_DIR -u RQC_ALLOW_DESTRUCTIVE_TEST_DB \
  -u GOOGLE_API_KEY -u GEMINI_API_KEY -u OPENAI_API_KEY \
  -u ANTHROPIC_API_KEY -u FISH_AUDIO_API_KEY \
  -u LANGFUSE_SECRET_KEY -u LANGFUSE_PUBLIC_KEY \
  .venv/bin/python scripts/run_control_plane_acceptance.py \
  --runtime-repo /Users/johnhuh619/projects/relationship-quest-chat/.worktrees/chat-authoring-control-plane \
  --api-svc-dir /Users/johnhuh619/projects/backoffice/.worktrees/chat-authoring-backoffice/api-svc \
  --product-api-dir /Users/johnhuh619/projects/api-svc/.worktrees/chat-authoring-audit \
  --postgres-image postgres:16-alpine
```

Result: `1 passed in 5.44s`, 9 stages passed, 32 audit events, product chat false before and true
after activation, platform activation only after readiness, owner `acceptance-user`, restart pin
preserved across a newer release, release lineage preserved, and 5 evidence artifacts. It persisted
and re-read the current v3/frame fields. The standalone product predicate came from the audited
product API worktree, while the disposable platform server came from BO's API fixture; the earlier
wrong-product-path run is not accepted as product API evidence. The runner removed its exact
`rqc-authoring-acceptance-*` container.

The five transcript/evidence artifacts were synthetic fixture inputs. The actual observations were
the service processes, database persistence, product predicate, owner, release/audit lifecycle and
restart pin; the run did not measure natural-dialogue quality and made no provider call.

## PostgreSQL 16 execution

One task-owned `postgres:16-alpine` container was started with a runtime-generated password and a
dynamic loopback-only binding. The image ID was
`sha256:57c72fd2a128e416c7fcc499958864df5301e940bca0a56f58fddf30ffc07777`; an auto-removed
version probe reported `postgres (PostgreSQL) 16.14`.

### CHAT supported gate

The required public entrypoint was used with the fixture credential and port substituted only at
runtime:

```bash
RQC_PG_TEST_ADMIN_URL='postgresql://postgres:<runtime-generated-test-password>@127.0.0.1:<owned-port>/postgres' \
  ./scripts/gate_postgres.sh
```

The gate created child database `rqc_test_78533a5db159`, migrated through
`0007_authoring_workspace`, published 45 aggregate versions (`5` characters, `20` chapters),
verified `driftCount=0`, and ran `240 passed, 0 skipped, 2550 deselected, 1 warning in 124.44s`.
The warning was the existing Starlette/httpx TestClient deprecation. The gate then explicitly
dropped `rqc_test_78533a5db159` and printed its `OK (... removed)` marker.

### BO full role-separated lane

The same owned PG16 server then received four distinct login roles:
`rqc_migration`, `rqc_runtime`, `rqc_content`, and `rqc_admin`, each
`NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT`. The independently named parent database was
`rqc_test_4923b76ac6ff452b`, owned by `rqc_migration`. CHAT Alembic applied 0007 and the real
`scripts.db_ops.role_grants` command applied its 109-statement least-privilege contract.

BO/chat-svc full pytest then ran with asyncpg URLs for the migration owner, exact `rqc_admin`, and
exact `rqc_content`, with `RQC_ALLOW_DESTRUCTIVE_TEST_DB=1`. All acceptance-specific variables,
ambient runtime/migration URLs and provider variables were unset:

```bash
env -u RQC_DATABASE_URL -u RQC_MIGRATION_DATABASE_URL \
  -u RQC_ACCEPTANCE_ADMIN_DATABASE_URL \
  -u RQC_ACCEPTANCE_CONTENT_DATABASE_URL -u RQC_ACCEPTANCE_RUNTIME_DATABASE_URL \
  -u RQC_ACCEPTANCE_RUNTIME_REPO -u RQC_ACCEPTANCE_API_SVC_DIR \
  -u RQC_ACCEPTANCE_PRODUCT_API_DIR -u MIGRATION_TEST_DATABASE_URL \
  -u GOOGLE_API_KEY -u GEMINI_API_KEY -u OPENAI_API_KEY \
  -u ANTHROPIC_API_KEY -u FISH_AUDIO_API_KEY \
  -u LANGFUSE_SECRET_KEY -u LANGFUSE_PUBLIC_KEY \
  RQC_TEST_DATABASE_URL='postgresql+asyncpg://rqc_migration:<test-password>@127.0.0.1:<owned-port>/rqc_test_4923b76ac6ff452b' \
  RQC_ADMIN_DATABASE_URL='postgresql+asyncpg://rqc_admin:<test-password>@127.0.0.1:<owned-port>/rqc_test_4923b76ac6ff452b' \
  RQC_CONTENT_DATABASE_URL='postgresql+asyncpg://rqc_content:<test-password>@127.0.0.1:<owned-port>/rqc_test_4923b76ac6ff452b' \
  RQC_ALLOW_DESTRUCTIVE_TEST_DB=1 .venv/bin/python -m pytest -q
```

Result: `512 passed, 1 skipped in 17.86s`, exit 0, no warning summary. The single skip was the
standalone nine-stage acceptance test because its explicit acceptance environment was intentionally
absent in this lane; that test ran separately in the exact-path harness above. The release
rehearsal and other PostgreSQL tests executed rather than silently skipping.

The cleanup trap targeted only the owned parent database for connection termination and drop, then
removed exact container
`rqc-task3-pg16-4923b76ac6ff452b`. A filtered post-run Docker check proved both that container and
the auto-removed version-probe container absent; container removal also guarantees its exact
database scope no longer exists. Unrelated containers were neither inspected for content nor
modified.

## Source-matched default suites and prior migration evidence

The unchanged source checks above make the following fresh 2026-09-07 executions reusable. They
were not duplicated merely to change the report date. Each used its repository virtual environment
with `RQC_TEST_DATABASE_URL`, `RQC_ADMIN_DATABASE_URL`, `RQC_CONTENT_DATABASE_URL`,
`RQC_ACCEPTANCE_ADMIN_DATABASE_URL`, and `MIGRATION_TEST_DATABASE_URL` unset (and provider variables
scrubbed where relevant).

The shared command for CHAT, product API and BO API was:

```bash
env -u RQC_TEST_DATABASE_URL -u RQC_ADMIN_DATABASE_URL \
  -u RQC_CONTENT_DATABASE_URL -u RQC_ACCEPTANCE_ADMIN_DATABASE_URL \
  -u MIGRATION_TEST_DATABASE_URL .venv/bin/python -m pytest -q
```

The BO chat execution used the same five unset opt-ins (plus the additional runtime/provider unsets
recorded in its Task 2 evidence) but invoked `.venv/bin/pytest -q`; this distinction is retained
rather than rewriting the actual command as the shared form.

| Suite | Source identity | Result |
| --- | --- | --- |
| CHAT default | `2637226bece65b48aca2b8512f1d9fb404dfb8f3` | `2553 passed, 237 skipped, 1 warning in 77.90s`; existing Starlette/httpx warning. Full Ruff: `All checks passed!`. |
| BO chat default | BO chat tree `d9ec32c634502b8813fb28ed151158988ec20271` at BO `40e422d453dd97c8fbd4615d9d14be49e97bb545`, unchanged from the tested source | `427 passed, 86 skipped in 4.20s`; no warning summary. |
| BO API default | BO API tree `9a9dd073551eb84fb1169821ab6b7973a20ef5c0` at BO `782ebc9f4d85c40038312bad52303d78f2cad670`, unchanged through current HEAD | `137 passed, 56 warnings in 5.28s`; 55 prior-baseline warnings and 1 sandbox-only PytestCacheWarning. |
| Product API default | `5b7ffa692b59419fb4596cbd7d4737f3d5faf4df` | `573 passed, 20 skipped, 274 warnings in 25.94s`; 273 prior-baseline warnings and 1 sandbox-only PytestCacheWarning. |

Product API `.venv/bin/python scripts/llmwiki validate` and
`.venv/bin/python scripts/sync-agent-skills --check` also returned exit 0 at that exact source; the
wiki validator retained three source-newer warnings for CONTRACT-0001, ADR-0008, and ADR-0009.

The API migration implementation is byte-identical to e82a2bf. Its earlier real 057 migration gate
is historical supporting evidence only; this task performed the source-only head check and does
not claim a fresh API migration or any live database head observation.

Final voice evidence at BO `40e422d` supersedes the earlier Task 1 voice count: 351/351 workspace
tests (API 15, backoffice 93, voice-lab 243), 15/15 PostgreSQL tests, 4/4 real-view tests, zero
skips/failures, and a 627-module build. The existing Vite chunk warning remains at 637.14 kB
(gzip 191.78 kB). The test-only jsdom 30.0.1 pin was tested with Node 26.4.0, requires Node
`^22.22.2 || ^24.15.0 || >=26.0.0`, and did not change production images.

## Documentation and retirement verification

After this report was added, the affected CHAT documentation, retired Admin surface, Compose,
restore-smoke, backend-CI and PostgreSQL gate contracts were run together:

```bash
env -u RQC_DATABASE_URL -u RQC_MIGRATION_DATABASE_URL \
  -u RQC_CONTENT_DATABASE_URL -u RQC_ADMIN_DATABASE_URL \
  -u RQC_TEST_DATABASE_URL -u RQC_ACCEPTANCE_ADMIN_DATABASE_URL \
  -u MIGRATION_TEST_DATABASE_URL -u RQC_PG_TEST_ADMIN_URL \
  -u GOOGLE_API_KEY -u GEMINI_API_KEY -u OPENAI_API_KEY \
  -u ANTHROPIC_API_KEY -u FISH_AUDIO_API_KEY \
  -u LANGFUSE_SECRET_KEY -u LANGFUSE_PUBLIC_KEY \
  .venv/bin/python -m pytest -q \
  tests/test_chat_svc_contract_docs.py tests/test_admin_surface_retired.py \
  tests/test_chat_svc_compose_contract.py tests/test_restore_smoke_script.py \
  tests/test_backend_ci_contract.py tests/test_postgres_gate.py
```

Complete scoped reruns were `135 passed in 3.88s` and, after the final report wording change,
`135 passed in 4.76s`; a final-current-file check was `135 passed in 4.16s`. All three exited 0
with no skips or warning summary. The first sandboxed
attempt stalled after 35 tests when a test opened its localhost stub; only that exact owned pytest
process was stopped, and the identical scrubbed command produced the complete result with scoped
loopback permission.

The committed report was then checked at the known immutable
`d14e5763127092f69e83f4988f3920d808580d79^..d14e5763127092f69e83f4988f3920d808580d79`
range. These commands do not predict or describe any later evidence-only correction commit:

```bash
git diff --check \
  d14e5763127092f69e83f4988f3920d808580d79^ \
  d14e5763127092f69e83f4988f3920d808580d79
git diff --name-only \
  d14e5763127092f69e83f4988f3920d808580d79^ \
  d14e5763127092f69e83f4988f3920d808580d79
git show --stat --oneline --no-renames \
  d14e5763127092f69e83f4988f3920d808580d79
test -z "$(git status --short)"
```

Results:

```text
DIFF_CHECK_EXIT=0
docs/deployment/late-upstream-integration-20260907.md
d14e576 docs: record late upstream integration evidence
 .../late-upstream-integration-20260907.md | 399 +++++++++++++++++++++
 1 file changed, 399 insertions(+)
WORKTREE_STATUS=CLEAN
```

The diff check emitted no diagnostic and exited 0. The name/range checks prove the commit contained
only this durable report; the status check emitted no porcelain entry and exited 0. Ignored SDD
helpers and raw logs were not staged or committed.

## Final voice lifecycle and visible-intent correction

The final broad source review found two Important voice boundaries and one README contradiction.
They are corrected by BO commit `40e422d453dd97c8fbd4615d9d14be49e97bb545`; no schema, remote
request/response contract, dependency, pool capacity, provider configuration, or non-voice service
changed.

Same-voice publish, retry, and retire now acquire a PostgreSQL session advisory lock with
`pg_try_advisory_lock` on a voice-specific key. Contention returns 409 before a retire remote call.
The scoped ledger reuses that checked-out client for every short local transaction, so the
two-connection pool does not deadlock and the remote call remains outside a SQL transaction.
Retirement checks durable pending state under the lock before its remote effect and repeats the
guard in its terminal local transition. A checked-out-client error is handled explicitly: session
loss races and aborts the operation, the client is discarded, and durable pending state remains for
a fresh instance to recover.

Retry still identifies the immutable remote version by `source.publication_id`. A matching active
remote version completes locally as published/active. A matching inactive remote version uses the
existing statuses and columns to close locally as retired/inactive without republishing. An unknown
remote publication status fails closed with the local publication still pending. The Voice detail
view separately compares the visible baseline and model-ID set to the persisted draft; changed
selection disables Publish with a save-first explanation, set-equivalent reversion restores it,
and explicit Save refreshes the revision used by Publish. The README now states that backoffice
audition also requires an external provider key.

Meaningful fail-first evidence against unchanged production source was:

```text
actual React view: 1 test, 0 pass, 1 fail
  changed model set left Publish enabled (false !== true)
real PostgreSQL: 3 tests, 0 pass, 3 fail
  in-flight retire did not reject; crash-left pending reached remote retire;
  remotely inactive recovery became locally active
real PostgreSQL session-loss boundary: 1 test, 0 pass, 1 fail
  Connection terminated unexpectedly from an unchecked checked-out pg client
```

Fresh final evidence with Node 26.4.0 and credential/provider variables scrubbed was:

```text
pnpm test: 351 tests, 351 pass, 0 fail, 0 skipped
  api-tests 15; backoffice 93; voice-lab 243
  backoffice includes PostgreSQL 15/15 and actual React view 4/4
  real FFmpeg concat passed
pnpm build: exit 0; Vite 7.3.6; 627 modules; built in 1.05s
  existing warning: index-B56rzoZA.js 637.14 kB (gzip 191.78 kB) exceeds 500 kB
```

The PostgreSQL fixture was the exact task-owned container
`voice-ledger-finalfix-90d57d5`, id
`78d0047c2a79b3826348d48a419e3d2497a802bca618e77529246f0bff338579`, label
`codex.task=late-upstream-voice-dialogue-final-fix`, image
`sha256:57c72fd2a128e416c7fcc499958864df5301e940bca0a56f58fddf30ffc07777`, bound
only to `127.0.0.1:59564`, with database `voice_ledger_test_finalfix_90d57d5` and role
`voice_ledger_test_finalfix` on PostgreSQL 16.14. It was removed with
`docker rm --force voice-ledger-finalfix-90d57d5`; an exact-name `docker ps -a` query returned no
row. The task-owned `/private/tmp/late-upstream-voice-finalfix-tools` was removed and `test ! -e`
passed. The verified media bytes were the cached `imageio-ffmpeg==0.6.0` ARM64 wheel
(`b1ae3173414b5fc5f538a726c4e48ea97edc0d2cdc11f103afee655c463fa742`), its FFmpeg 7.1
binary (`6d175a4743ca50256e89a8cdd731100f9cee33bd79aeea46894d209410dc6617`), and the
previously pinned ffprobe 9.0.1 archive
(`d13f35db03456b7f65b7edb6437c86e23810fbfe91795e571f5b77211343b4f1`) with binary
`a1508faa028bfb8e20c9d182c3d41fcff29ee7584ae21b2d6c357472a3ecbc24`.

This coordination does not claim cross-system crash atomicity. Remote publish success followed by
process or database-session loss intentionally remains durable pending until retry. Remote retire
success followed by local-process failure can still require an explicit retirement retry or
operator reconciliation. Deployment must use direct/session-affine PostgreSQL connections for this
path; transaction-pooling proxies can swap backend sessions and are unsupported. All old BO
instances must be quiesced/replaced before reopening publish/retire traffic because old code does
not acquire the advisory lock.

## Rulings preserved from this plan

- Preserve the exact upstream merge commit and layer the bounded voice correctness fix as a
  separate commit while keeping upstream SQL schemas byte-identical. The reviewed downstream voice
  evidence therefore uses `b8e70905`, and that fix can be reverted independently if the ruling is
  wrong.
- Candidate registration treats a repeated generation-job/emotion/index as exact replay and
  returns 409 for changed identity or evidence, retaining the original approval. A client that
  intentionally changes a candidate must use a new identity and obtain a new review.
- PostgreSQL transition coverage includes pending-save and delayed terminal-response interleavings;
  the approved minimal pending-state guards prevent saved-edit loss and post-publication mutation.
  A racing client receives 409 and must reload/retry; schemas and existing payloads remain
  unchanged.
- Same-voice publish, retry, and retire coordinate across BO instances and fail closed before a
  remote retirement while another operation or durable pending publication exists. Operators may
  receive 409 and must finish recovery before retirement; a bounded database connection, but no SQL
  transaction, is held across the remote request.
- Unsaved baseline/model selections require explicit Save before Publish, with model identity
  compared as a set. No hidden autosave occurs; reverting to the persisted selection restores
  Publish, and the server draft-revision CAS remains authoritative after Save.
- Recovery honors the existing remote `publication_status`: inactive closes locally as
  retired/inactive, while an unknown value fails closed and remains pending. Recovery never
  reactivates an inactive remote Voice; that requires a new explicit publication.

## Release boundary and remaining prerequisites

Before any operational rollout, operators must independently verify all of the following against
the real environment:

- platform head `057_drop_stage_opening_columns` and CHAT head `0007_authoring_workspace`;
- the old `0004` authoring premise was unshipped and requires no live data reconciliation;
- private caller identity, authenticated network path/allowlist and service-to-service policy;
- distinct production credentials for migration, runtime, content writer and Admin roles, with
  rotation/revocation procedures;
- backup and point-in-time recovery readiness before schema or content operations;
- the writer cutover order, including removal of retired CHAT Admin/writer routes, jobs, secrets
  and mounts only after the replacement path is healthy;
- platform ledgers, current Content HEAD and target release readiness in read-only mode before any
  import, publication or activation decision.
- direct/session-affine PostgreSQL connectivity for the voice publication advisory-lock path; a
  transaction-pooling proxy is not supported there;
- a quiesced replacement of every older BO instance before publish/retire traffic resumes, so no
  process can bypass the new cross-instance coordination.

Operational heads, credentials, private networking, backup/PITR and the old-0004 premise were not
available to this local execution and remain explicit blockers to calling the rollout ready. The
platform must not auto-activate characters. Unaffected characters/chapters must retain their
existing version references, and historical versions and release memberships must never be edited
or deleted.

## Evidence hygiene and setup diagnostics

Ambient database and provider credentials were scrubbed from executable lanes and are not recorded
here. All displayed passwords and ports are placeholders; actual fixture credentials were generated
at runtime and never printed. No paid evaluation or natural-dialogue generator was invoked.

Two non-evidence helper diagnostics occurred before the final parity run: the first BO process
lacked BO cwd on `sys.path`, and an early comparator assumed membership list order and an obsolete
historical instruction literal. The ignored helper was corrected to load BO modules from its cwd,
sort memberships, and inspect the actual current v25 structure; the complete final comparison then
passed. No production parser, compiler, data, or test changed. Separately, the first combined
source-head shell block invoked product API Alembic from CHAT cwd and then printed an invalid marker
because that diagnostic block was not fail-fast. It was discarded and rerun with `set -euo
pipefail` plus an explicit API cwd, producing the valid 057 result recorded above.
