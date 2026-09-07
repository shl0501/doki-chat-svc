# Late Upstream Voice and Dialogue Integration Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Integrate the explicitly approved late BO voice and CHAT dialogue commits into the completed authoring feature branches, preserving upstream schema/runtime ownership and proving current content remains authorable and publishable.

**Architecture:** This is a follow-on to the approved authoring architecture, not a new feature design. Preserve BO voice upstream as an independent subsystem and CHAT upstream as the runtime/content authority; reconcile CHAT documentation/removal conflicts and update only the BO canonical validator mirror needed to consume the new contracts. Keep independent review, immutable partial release snapshots, platform activation, and minimum database privileges.

**Tech Stack:** Python 3.12, uv, FastAPI, SQLAlchemy/Alembic, PostgreSQL 16, Node.js/pnpm/Vite.

**Spec:** /Users/johnhuh619/projects/backoffice/.worktrees/chat-authoring-backoffice/docs/superpowers/specs/2026-09-05-chat-authoring-control-plane-design.md, amended by the user's approved actual-ledger (not fixed 3+1) policy and 2026-09-07 approval to additionally integrate BO c19cab0 and CHAT ddf025e.

**Approved amendment:** On 2026-09-07 the user additionally approved repairing the three imported voice defects and adding PostgreSQL regressions. Task1's initial merge remains byte-identical to its upstream pin; a separate reviewed fix commit may now change voice code/tests/docs, but never upstream SQL schemas. Task1 evidence must be refreshed at the fix HEAD. Tasks2–3 preserve that reviewed voice subtree.

## Authority and frozen inputs

The original six-task reconciliation and its final review/fix/re-review are complete. Do not repeat them. User answered “ㅇㅇ” to the explicit late-upstream integration question. This authorizes this local integration and regression verification, not main integration, push/PR, deployment, live RDS, voice seed, external provider generation, or activation.

| Repo | Worktree | Starting HEAD | Approved upstream |
| --- | --- | --- | --- |
| BO | /Users/johnhuh619/projects/backoffice/.worktrees/chat-authoring-backoffice | 760544ff7857e38759335570020ba00a370abfa2 | c19cab0a97e2d67d4bf3708481f2fb829bbf7162 |
| CHAT | /Users/johnhuh619/projects/relationship-quest-chat/.worktrees/chat-authoring-control-plane | 37ecd227b09c7fb14b2d64f1fd91b7ee26c1c648 | ddf025e8b65c1a50106051aee2d37649970f0115 |
| API | /Users/johnhuh619/projects/api-svc/.worktrees/chat-authoring-audit | 5b7ffa692b59419fb4596cbd7d4737f3d5faf4df | e82a2bf1b3f5f5800d3a33b8b780ea4877fb2ae2 (already included) |

The commits are present locally and origin/main currently matches these pins. Do not chase newer tips or reset/rebase the completed feature work. The original root CHAT checkout is user-owned and dirty; do not touch it.

## Global Constraints

- “chat-svc RDS의 스키마 및 Alembic 이력은 계속 chat-svc 저장소가 소유한다.”
- “영향받지 않은 캐릭터와 챕터는 기존 content version을 그대로 참조한다. 과거 content version과 release membership은 수정하거나 삭제하지 않는다.”
- “플랫폼 캐릭터 자동 활성화는 하지 않는다.”
- Preserve platform head `057_drop_stage_opening_columns` and CHAT head `0007_authoring_workspace`; API migrations/models must remain byte-identical to e82a2bf, CHAT upstream migrations0001–0006 and existing local0007 unchanged.
- Preserve actual authoritative UID/order/mode validation, flexible layouts, independent reviewer/evidence gate, read-only readiness, sole-field emergency disable, run ownership/release pins, and retired CHAT Admin/writer entrypoints.
- FREE_CHAT-only authoring does not change existing owner-history/prior-archive runtime eligibility. Do not add unapproved common evidence scenarios or reintroduce mandatory3+1.
- Local source integration only. Do not run live seed/publish/migrate/activate, real LLM/TTS calls, external messages, main merge, push, or PR.
- Tests may use fresh uniquely named localhost-only PostgreSQL16 containers/databases. Unset ambient database/provider variables when applicable; inspect safety gates first. Remove only exact task-owned resources in finally and prove absence.
- Sandbox permits CHAT worktree files but restricts git metadata and BO/API writes. Use the platform's scoped escalation for authorized blocked writes/commands. Use apply_patch for source edits, including via the approved escalated command when necessary. Do not work around rejected permissions or edit another checkout instead.
- Every implementer writes the exact commands/results, counts, warnings/skips, commits, and resource cleanup to its report. No subagents from workers. Never stage scratch, secrets, .env, or foreign plan artifacts.
- Imported upstream historical reports/content are not fresh local test evidence. Do not inspect foreign .superpowers/sdd plans. Preserve upstream data bytes; validate them through the real loader/compiler rather than rewriting authored content.

## File and interface map

| Owner | Files | Responsibility |
| --- | --- | --- |
| Task1 | BO voice-svc/** | Unmodified upstream voice ledger/publish/seed/UI source integration and offline regression/build |
| Task2 | CHAT README.md and merge intersections | Preserve current authoring deployment ownership while adopting upstream current-content/runtime facts |
| Task2 | BO chat-svc/app/services/canonical_content.py | Mirror writerRegisterv3 and prompt-frame-v2 optional writer contracts |
| Task2 | BO chat-svc/tests/test_prompt_frame_contract.py (new), test_pack_validation.py, test_import_git_authoring.py | Positive/negative parser, real revision validation and historical full-tree import compatibility |
| Task2 | BO chat-svc/tests/test_control_plane_acceptance_pg.py and existing acceptance helpers if required | Make the current runtime acceptance fixture carry v3/new frame data without removing existing nine stages |
| Task3 | CHAT docs/deployment/late-upstream-integration-20260907.md (new) | Durable exact integrated commits, execution evidence, skips/warnings and operational boundaries |

### Task 1: Merge independent BO voice upstream and verify it

**Files:** Merge the approved `voice-svc/**` delta only; no new handwritten production code expected.

**Interfaces:**
- Consumes: BO starting HEAD and approved upstream from the frozen table.
- Produces: a true merge commit containing c19cab0 with voice-svc byte-identical to that pin and existing BO chat-svc/api-svc unchanged.

- [ ] Inspect voice package scripts and test environment usage before executing; do not run db:apply, db:seed-voices, storage:migrate, serve, or voice-lab production generation.
- [ ] Record clean BASE and inspect the two incoming commit summaries. Run existing offline voice tests as baseline if dependencies are available; use pinned lockfile installation only if needed and authorized.
- [ ] Merge the exact approved pin:
```bash
git merge --no-ff c19cab0a97e2d67d4bf3708481f2fb829bbf7162 -m "merge: integrate approved voice authoring upstream"
```
Expected: no conflicts. Stop to report an unexpected overlapping conflict rather than taking whole-file ours/theirs.
- [ ] Check integration boundaries:
```bash
git diff --exit-code c19cab0a97e2d67d4bf3708481f2fb829bbf7162 HEAD -- voice-svc
git diff --exit-code 760544ff7857e38759335570020ba00a370abfa2 HEAD -- chat-svc api-svc
git merge-base --is-ancestor c19cab0a97e2d67d4bf3708481f2fb829bbf7162 HEAD
```
- [ ] Run `pnpm test` and `pnpm build` in BO/voice-svc, using the repository lockfile and local fake adapters/test fixtures. Record all package-level counts and skips, not merely the aggregate command exit. If unavailable dependencies require installation, use `pnpm install --frozen-lockfile` and preserve manifests/lockfile.
- [ ] Self-review diff, ensure clean tree and diff-check; write the task report. Pure upstream merge uses upstream tests and byte-identity checks; do not invent a new production feature solely to force a RED test.

### Task 2: Merge CHAT dialogue upstream and reconcile BO authoring contracts

**Files:**
- Merge CHAT approved runtime/data/test/docs delta.
- Resolve CHAT README.md conflict; inspect auto-merged docs/deployment/chat-svc-internal-api.md, scripts/chat_restore_smoke.sh, and tests/test_db_ops_role_grants_pg.py.
- Modify BO chat-svc/app/services/canonical_content.py.
- Create BO chat-svc/tests/test_prompt_frame_contract.py; extend existing pack/import/acceptance tests only where required by the real flow.

**Interfaces:**
- Consumes: Task1 BO HEAD, frozen CHAT pin, existing validate_prompt_frame/validate_split_bundle/ValidationService/CanonicalGitCompiler.
- Produces: runtime source/data at ddf025e, with prior admin extraction intact; BO accepts the same new valid frame/bundle contracts and rejects invalid variants, including actual source import.

- [ ] Record both BASEs and merge CHAT exact pin with `git merge --no-ff --no-commit ddf025e8b65c1a50106051aee2d37649970f0115`.
- [ ] Resolve README semantically: keep local0007, backoffice writer ownership, retired runtime Admin roles; take upstream active Quest versions v19/v20/v20/v23/v20 and updated runtime/content facts. Preserve new upstream one-call streaming and historical speechEdit-metadata behavior; do not implement a second model call. Inspect auto-merges for resurrected quest_playthroughs/admin entrypoints.
- [ ] Run CHAT targeted changed runtime/prompt/gate/retirement tests before committing the merge. Preserve incoming runtime/data bytes; investigate any conflict-driven regression before changing upstream behavior.
- [ ] Reproduce the BO incompatibility before production edits. Controller already observed v26 fail with `GENERATION_PROFILE:promptFrame.writer`; create committed fail-first regressions using real public validators:
```python
import pytest
from app.services.canonical_content import CanonicalContentError, validate_prompt_frame, validate_split_bundle
from tests.test_pack_validation import prompt_frame_body, prompt_frame_v2_body, split_bundle_body

def extended_frame():
    frame = prompt_frame_v2_body()
    frame["writer"]["currentHistoryStatusBlocks"] = {"EMPTY": "현재 이력이 없다", "PRESENT": "현재 이력을 따른다"}
    frame["writer"]["currentResponsePriority"] = "{character_name} / {character_voice}"
    return frame

def test_current_frame_writer_contract_is_accepted():
    frame = extended_frame()
    assert validate_prompt_frame(frame) == frame["promptFrameRevision"]

def test_writer_register_v3_is_accepted():
    bundle = split_bundle_body(1, free_chat=False)
    bundle["compilerOptions"]["writerRegister"] = "v3"
    assert validate_split_bundle(bundle, expected_revision=bundle["splitPromptBundleRevision"], free_chat=False) == bundle.get("frameRevision", "split-frame-r5-v1")

def test_v1_still_rejects_v2_optional_writer_fields():
    frame = prompt_frame_body()
    frame["writer"]["currentResponsePriority"] = "현재 응답을 우선한다"
    with pytest.raises(CanonicalContentError):
        validate_prompt_frame(frame)
```
- [ ] Add parameterized positive/negative tests for each new field independently (not only an all-fields fixture). Cover missing/unknown history statuses, blank/nontext values, forbidden placeholders/stray braces, unknown writer fields, and v1 rejection. Keep old v1/v2 optional-absent fixtures passing.
- [ ] Add speechEdit tests for exact fields `instruction,targetSentenceCount,targetCharacters,maxSentenceCount,maxCharacters`: nonempty plain instruction; positive plain integers (not bool); target<=max for both axes; maxSentenceCount<=4; maxCharacters<=400. Valid instruction braces remain plain text because upstream does not template it. Reject missing/unknown keys, null/wrong types, zero/negative/over-ceiling values.
- [ ] Implement only validator parity, using existing _fields/_exact/_object/_text/_template/_fail helpers:
```python
# Bundle compiler rule
allowed_writer_registers = {"v1", "v2", "v3"}
# v2 writer optional set; v1 keeps exact existing fields
optional_writer_fields = {"currentHistoryStatusBlocks", "currentResponsePriority", "speechEdit"}
# currentHistoryStatusBlocks: exact EMPTY/PRESENT, each _template with no placeholders
# currentResponsePriority: _template with no required placeholders and only
# {"character_name", "character_voice"} allowed
# speechEdit: dedicated structural helper matching upstream parse_speech_edit_policy
```
Read the current CHAT parser and speech policy parser completely before mirroring; do not copy executable speech selection/LLM code or import the runtime package into BO production.
- [ ] Exercise new frame/v3 fields through actual ValidationService revision validation and CanonicalGitCompiler full-tree import. Preserve historical importer-only CHAPTER/FREE_CHAT turn/opening restrictions; do not broaden unrelated content rules.
- [ ] Update the real acceptance fixture to contain v3 and valid v2 optional writer data, preserving every existing nine-stage/product gate/owner/pin assertion. New acceptance assertions must prove persisted generation-profile/frame fields, not only input construction.
- [ ] Run covering BO pack/import/acceptance-parser tests, new field tests, and full BO/chat default suite; run CHAT full default suite and Ruff on changed sources. A failing integration test is diagnosed under systematic-debugging and fixed under TDD, not skipped or loosened.
- [ ] Verify API models/migrations and CHAT migration files unchanged; verify CHAT production runtime/data match ddf025e in unchanged authority paths. Commit merge resolution and BO parity/tests separately; write both BASE..HEADs and complete evidence to task report.

### Task 3: Execute current-content acceptance and record release boundaries

**Files:** Create CHAT docs/deployment/late-upstream-integration-20260907.md. Verification helper scripts may live only in this plan's ignored workspace; do not commit synthetic results as production quality evidence.

**Interfaces:**
- Consumes: Task1+2 final branches, explicit product API source path, current CHAT data and real BO parser/compiler/publisher.
- Produces: durable source-level integration evidence and a clean final review input.

- [ ] Verify all three frozen upstream ancestry and source-only migration heads, with no live DB access.
- [ ] Use the actual CHAT loader/compiler to enumerate current active characters and authoritative character/chapter mappings from the source fixture. Feed explicit fixture AuthoringLedger objects to BO CanonicalGitCompiler for all current active packs. Compare manifests/compiled payloads against the real runtime compiler in a separate process; do not copy either compiler's predicate. Include historical framev25 speechEdit and active framev26/v3 parsing in positive/negative contract evidence.
- [ ] Run exact-path real control-plane acceptance in BO/chat-svc:
```bash
uv run python scripts/run_control_plane_acceptance.py \
  --runtime-repo /Users/johnhuh619/projects/relationship-quest-chat/.worktrees/chat-authoring-control-plane \
  --product-api-dir /Users/johnhuh619/projects/api-svc/.worktrees/chat-authoring-audit
```
Its owned PostgreSQL16 resource must be removed even on failure. Verify new frame/profile persistence, actual product chat false-before/true-after, owner, restart pin, newer release, audit, evidence, and all existing nine stages. Clearly label synthetic transcript quality fixtures.
- [ ] Run CHAT supported PostgreSQL16 gate on a uniquely owned localhost-only server:
```bash
RQC_PG_TEST_ADMIN_URL='postgresql://postgres:<test-password>@127.0.0.1:<owned-port>/postgres' ./scripts/gate_postgres.sh
```
The angle-bracket values are runtime-generated fixture credentials/port, never operational configuration. Record migrated0007, current active5characters/20chapters if source enumeration confirms it, drift0, testcounts/warnings and childDB/container cleanup. Run the BO PostgreSQL release rehearsal/authoring contract lane using the same safe-role separation as its existing runner/tests. Do not reuse ambient operational DSNs.
- [ ] Refresh complete defaults in BO/chat, BO/api, product API and CHAT with known opt-in DSNs unset:
```bash
env -u RQC_TEST_DATABASE_URL -u RQC_ADMIN_DATABASE_URL -u RQC_CONTENT_DATABASE_URL -u RQC_ACCEPTANCE_ADMIN_DATABASE_URL -u MIGRATION_TEST_DATABASE_URL uv run pytest -q
```
Record exact counts/skips/warnings. Voice Task1 unchanged subtree evidence remains valid; API migration code is unchanged so source identity plus the prior real057 migration gate is historical supporting evidence, not a fresh migration run claim.
- [ ] Write the durable report with actual tested SHAs/pins, commands/counts, current-content parity, synthetic-vs-runtime distinction, cleanup and no-live-operations statement. Record that operational heads, old0004-unshipped premise, private caller identity/network, credentials, backup/PITR and writer cutover remain rollout prerequisites. Do not claim imported upstream live-publication reports as this execution.
- [ ] Run documentation/retirement tests covering changed docs, diff-check and clean-tree verification; commit the report. Task report must contain all exact evidence required by final review.

## Controller preflight and review

Record one consistency row per task and each shared Task1–2, Task1–3, Task2–3 boundary in this plan's ledger. Previous phase rulings remain binding as stated above; its completed tasks/final review are not reopened. This follow-on receives task-scoped reviews and one broad review of the additional integration, using complete source/test/doc packages while excluding foreign plan scratch from reviewer input. Hand imported generated content to actual parser/compiler tests; describe any sampling/coverage limits honestly.
