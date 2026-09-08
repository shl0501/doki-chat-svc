# Capacity Items 1–5 Implementation Plan

> **For agentic workers:** Use superpowers:subagent-driven-development for isolated task implementation and review.

**Goal:** Complete the approved lookup, assessment recovery, provider budgets, API runner and durable admission changes.
**Architecture:** Preserve PostgreSQL raw results/projection and API finalization ledger. Bound work at actual external-call/claim boundaries; add transactional admission reservations whose release follows durable state. Ship admission in shadow first with an explicit allowlisted enforcement cohort.
**Tech Stack:** Existing Python/FastAPI/SQLAlchemy/PostgreSQL, pytest, ECS deployment tooling.
**Spec:** `../specs/2026-09-07-chat-capacity-100-to-1000-design.md`, and the latest user-approved 1–5 scope; history retrieval supersedes old delivery-worker assumptions.

## Global Constraints

Preserve existing iOS POST/SSE and completed-only 200 end contract; preserve durable finalization ledger, lease token/version and identity; preserve C2 immutable raw results, ordered projection cursor, content/model/prompt pins and FAILED gaps. FREE_CHAT gets no assessment credits. Never rebuild generation/delivery workers. No prompt/content changes. Use bounded waits and cancellation-safe permits. Tests use fake providers, not paid live calls. Preserve original user worktrees. User authorized implementation 1-5 and delegated decomposition; do not pause for routine design confirmation. Do not deploy or push from a subagent. Root coordinates integration and rollout. Work in your assigned isolated worktree only. Use test-first regression cases and relevant existing suites. Record baseline and red/green evidence. Do not spawn agents.

## Task 1: API lookup and finalization resources
- [x] Read api-brief.md, baseline related tests, implement shared bounded lookup/REST resources with finalization reserve.
- [x] Route all finalization claim execution through the shared runner, coalesce observers and release DB before external clip calls.
- [x] Preserve upstream 503 ASSESSMENT_CAPACITY_EXCEEDED and Retry-After.
- [x] Prove concurrency, cancellation, lease and DB checkout behavior, run repository validation, commit and review.

## Task 2: Assessment recovery
- [x] Read recovery-brief.md; add deterministic failure policy tests before implementation.
- [x] Implement retry metadata, bounded retry lifetime and raw-first audited recovery with migration0012 if needed.
- [x] Run C2 and PostgreSQL recovery regressions; commit and review.

## Task 3: Provider budgets and measurements
- [x] Read provider-brief.md; test real call boundary across roles, retry and streams.
- [x] Add bounded permits/start-rate/token admission and cancellation-safe lifecycle; disable unaccounted SDK retries.
- [x] Add operational measurements and fleet budget validator; verify fake provider saturation/recovery; commit and review.

## Task 4: Durable admission (root)
Files: extend ports/chapter_run_repository.py and create storage/postgres/admission.py, migration0011_assessment_admission; integrate generation reservation/terminal save, projection, non-settling closure, in-memory parity and HTTP errors/config.
- [x] Test concurrent independent connections: global/member limit cannot be oversold; duplicate generation retries cannot double reserve.
- [x] Reserve at generation acceptance in the same transaction; transfer on committed assessment task; release only on cursor progress or durable failed generation/non-settling close. Backfill accepted work, count existing FAILED gaps.
- [x] Use stable member allowlist for enforce cohort, off/shadow/enforce mode; retain run3 outside cohort. Shadow records decisions while preserving old behavior. FREE_CHAT bypasses assessment admission.
- [x] Test cancel-versus-shielded-commit, crash/restart, generation retry attempt, raw out-of-order/FAILED gap, abandoned close, cohort transition/old API writes and lock ordering.
- [x] Observe overload metrics and API contract; commit and independent review.

## Task 5: Integration and rollout readiness
- [x] Integrate isolated commits, resolve overlaps deliberately; chain migrations0010→0011→0012.
- [x] Final combined gates passed: Chat serving43+2634, PostgreSQL331; API732 and separate PostgreSQL/migration53. Bounded fake concurrency tests do not establish a 100-user production claim.
- [x] Review full diff and fleet/pool budgets. Refresh mains and deployment manifests before integration.
- [ ] Apply dev rollout through existing CI and non-overlap worker drain rules after final user approval; record actual revisions/digests. Automatic approval review rejected the main push before execution because implementation authorization did not include this final remote change.
- [x] Configure shadow as the deployment default and require an explicit verification cohort for replacing run3. Operational enforcement awaits confirmed quotas and measurements.
