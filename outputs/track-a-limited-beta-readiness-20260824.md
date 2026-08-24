# Track A limited-beta readiness evidence — 2026-08-24

## Decision

**RELEASE BLOCKED — not deployable.** Repository-owned deterministic gates and the local logical
restore exercise pass, but required external/operator evidence is absent. A green repository does
not prove managed PITR, production gateway enforcement, a real-provider canary, deployed load
behavior, provider tracing retention policy, or an immutable release image.

## Source identity and call topology

- Tasks 1–7 source/base commit verified: `51a2729dff626aedcc6c39efcfe4d57d47b98d4b`
- Task 8 evidence/docs commit: the commit containing this artifact (a Git commit cannot contain its
  own content-derived SHA; resolve with `git log -1 --format=%H -- outputs/track-a-limited-beta-readiness-20260824.md`)
- Final whole-branch safety fix: `b200573` (`fix(safety): guard finalization output`)
- Final whole-branch operations fix: `297bca1` (`fix(ops): harden beta readiness checks`)
- Final fix round 2 code/test fix: `7657bca`
  (`fix(ops): close residual logging and admission gaps`)
- Final fix round 3 code/test fix: `d451b64`
  (`fix(canary): fail stop before HTTP error close`)
- Immutable release image digest: `not built`
- The restore smoke built a disposable local image tag. It was not pushed or recorded as one
  immutable release digest for the five deployment roles, so it is not release-image evidence.
- The final fix changed application/worker/operations source but did not change provider adapters,
  prompts/personas, or call topology. Normal serving remains one dialogue generation plus one
  assessment, with no new LLM or moderation call.
- The initial provider alert uses top-level operations: its denominator is
  `provider.completed + provider.failed`. It is not a raw transport-call metric, and bounded repair
  attempts are not separately counted.

## Repository-verified evidence

All commands ran from the requested worktree. No known failure was filtered or accepted.

| Command | Result | Exact observed count/evidence |
|---|---|---|
| `uv run ruff check src tests` | PASS | `All checks passed!` |
| `uv run pytest -q tests/test_chat_canaries.py` | PASS | 38 passed in 11.95s; no live-provider invocation |
| `scripts/gate_serving.sh` | PASS | deterministic canary suite 38 passed in 13.21s; remaining serving suite 1,313 passed, 180 expected non-PG skips, one pre-existing warning, in 8.14s; no live-provider invocation |
| `scripts/gate_evaluation.sh` | PASS | 904 passed in 6.29s; both network-free dataset validations completed; `evaluation lane: OK` |
| `RQC_PG_TEST_ADMIN_URL="$DISPOSABLE_PG_ADMIN_URL" scripts/gate_postgres.sh` | PASS | disposable DB `rqc_test_57c722314d3f` created and removed; publish created 86 definitions and updated 5 pointers; verify `driftCount=0`; 183 passed, 1,347 deselected, **0 PostgreSQL skips**, one pre-existing warning, in 15.32s |
| `scripts/chat_restore_smoke.sh` | PASS | final-fix-round-2 tree exited 0; local custom-format backup/restore; content verify `driftCount=0`; source and restore pin fingerprints match |
| `scripts/gate_all.sh` | PASS | serving: 38 deterministic canary + 1,313 other tests passed, 180 expected non-PG skips; evaluation: 904 passed; total 2,255 passed; no filtered known failures and no live-provider invocation |

The first `scripts/gate_serving.sh` attempt found one Task 8 documentation regression: the Docker
document no longer named the existing `RQC_TTS_DISPATCH_MODE` setting. The existing focused contract
test failed, the document was corrected without enabling TTS for the beta, that focused test passed,
and the full serving and aggregate gates above were rerun successfully.

### Restore result

- Alembic head: `0014_assessment_lease_fencing`
- Restored content release ID: `release-2d78ddd686484332982f45a678f84b80`
- `relationship-quest-content verify`: PASS, `driftCount=0`
- playthroughs: 1
- runs: 1
- open-run pins: 13
- turns / assessment jobs / settlements: 0 / 0 / 0
- source pin fingerprint:
  `8825573cf7b11b7356eb97a034b5416ba65665c992fc044c8d3c756de074fc5b`
- restore pin fingerprint:
  `8825573cf7b11b7356eb97a034b5416ba65665c992fc044c8d3c756de074fc5b`
- fingerprint result: MATCH

This proves only the repository's local custom-format logical restore contract. It is not managed
PostgreSQL WAL/PITR, branch restore, RPO, or RTO evidence.

## External/operator evidence gaps

| Required evidence | Status | Recorded value |
|---|---|---|
| Managed PostgreSQL PITR drill within 30 days | ABSENT — release blocker | evidence link: absent; evidence date: absent; enabled state/retention/RPO/RTO: not observed |
| Pre-migration managed recovery point or verified backup | ABSENT — release blocker | operator backup/recovery-point ID: absent |
| Adults-only invite/auth/rate-limit/header-stripping gateway policy | ABSENT — release blocker | deployment policy/config proof: absent |
| `/internal/operations` private-network exposure policy | ABSENT — release blocker | network/auth policy proof: absent |
| Provider tracing configured not to retain raw production response | ABSENT — release blocker | provider/operator policy evidence: absent |
| Bounded real-provider canary | NOT RUN — no authorization or canary credentials | provider-call count: **0**; elapsed/generation-drain/assessment-drain timings: unavailable; media-reference count is not a canary result metric and no zero count is claimed; no PASS claimed |
| Deterministic 20-run deployed load smoke | NOT RUN — no disposable deployed base URL/internal token supplied | runs/turns: 0/0; provider-call count: 0; generation/assessment timings: unavailable; in-process load contract is covered by the 38-test deterministic canary suite but is not deployed load evidence |
| Immutable clean-commit release image used by all five roles | NOT BUILT | image digest: `not built`; role digest parity: not observed |
| Vendor alert collection/paging wiring | ABSENT, deployment-platform work | Slack/PagerDuty/Prometheus/Datadog wiring: not observed; repository threshold/response runbook exists |

No real provider was called. No canary worker scale-to-zero state was observed. No customer/user text,
generated text, provider body, credential, token, DSN, or backup URI is included in this artifact.

## Final-review disposition

The six initial Important findings and fix-now Minors A–F were resolved in final fix round 1. Final
fix round 2 then closed the residual generation-worker log paths, bounded CONNECT/unknown HTTP
methods, and made transport-failure active decrement plus first stop-code recording atomic. Those
round-2 changes are committed in `7657bca`. Final fix round 3 closed the remaining fallible
`HTTPError.close()` ordering defect: active decrement and first bounded failure/stop state now occur
atomically before best-effort close, whose exception cannot escape or replace the original code.
That change is committed in `d451b64`, and the exact repository gates above pass. The accepted Minor
remains unchanged: the restore-script static gate does not directly pin the source and restored
fingerprint variable comparison. The runtime restore smoke performs that comparison and passed on
the final-fix-round-2 tree; no migration/content/restore code changed in round 3.

## Release handoff

Before changing this decision to deployable, attach every missing operator artifact above, rerun
the real-provider canary only with explicit authorization after both deployed workers are at zero,
run the deterministic load smoke in a disposable deployed environment, build one immutable image
from a clean commit, and rerun `scripts/gate_all.sh` plus `scripts/gate_postgres.sh` with zero selected
PostgreSQL skips on that combined release commit. Follow
[`docs/runbooks/chat-svc-deploy-rollback.md`](../docs/runbooks/chat-svc-deploy-rollback.md),
[`docs/runbooks/chat-db-backup-restore.md`](../docs/runbooks/chat-db-backup-restore.md), and
[`docs/runbooks/chat-svc-alerts.md`](../docs/runbooks/chat-svc-alerts.md).
