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
- Immutable release image digest: `not built`
- The restore smoke built a disposable local image tag. It was not pushed or recorded as one
  immutable release digest for the five deployment roles, so it is not release-image evidence.
- Runtime source files, provider adapters, prompts/personas, and call topology changed by Task 8:
  none. Normal serving remains one dialogue generation plus one assessment, with no new LLM or
  moderation call.
- The initial provider alert uses top-level operations: its denominator is
  `provider.completed + provider.failed`. It is not a raw transport-call metric, and bounded repair
  attempts are not separately counted.

## Repository-verified evidence

All commands ran from the requested worktree. No known failure was filtered or accepted.

| Command | Result | Exact observed count/evidence |
|---|---|---|
| `uv run ruff check src tests` | PASS | `All checks passed!` |
| `uv run pytest tests/test_safety_policy.py tests/test_operational_events.py tests/test_operations_snapshot.py tests/test_chat_canaries.py -q` | PASS | 69 passed in 11.74s |
| `scripts/gate_serving.sh` | PASS | deterministic canary suite 31 passed in 11.75s; remaining serving suite 1,273 passed, 180 skipped, one pre-existing `StarletteDeprecationWarning`, in 7.35s; no live-provider invocation |
| `scripts/gate_evaluation.sh` | PASS | 904 passed in 5.49s; both network-free dataset validations completed; `evaluation lane: OK` |
| `RQC_PG_TEST_ADMIN_URL="$DISPOSABLE_PG_ADMIN_URL" scripts/gate_postgres.sh` | PASS | disposable DB created and removed; publish created 86 definitions and updated 5 pointers; verify `driftCount=0`; 183 passed, 1,301 deselected, **0 PostgreSQL skips**, one pre-existing warning, in 14.80s |
| `scripts/chat_restore_smoke.sh` | PASS | local custom-format backup/restore; content verify `driftCount=0`; source and restore pin fingerprints match |
| `scripts/gate_all.sh` | PASS | serving: 31 deterministic canary + 1,273 other tests passed, 180 non-PG skips; evaluation: 904 passed; total 2,208 passed; no filtered known failures and no live-provider invocation |

The first `scripts/gate_serving.sh` attempt found one Task 8 documentation regression: the Docker
document no longer named the existing `RQC_TTS_DISPATCH_MODE` setting. The existing focused contract
test failed, the document was corrected without enabling TTS for the beta, that focused test passed,
and the full serving and aggregate gates above were rerun successfully.

### Restore result

- Alembic head: `0014_assessment_lease_fencing`
- Restored content release ID: `release-4d54e5ada61243bfb5cf6a154b9908c5`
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
| Deterministic 20-run deployed load smoke | NOT RUN — no disposable deployed base URL/internal token supplied | runs/turns: 0/0; provider-call count: 0; generation/assessment timings: unavailable; in-process load contract is covered by the 31-test deterministic canary suite but is not deployed load evidence |
| Immutable clean-commit release image used by all five roles | NOT BUILT | image digest: `not built`; role digest parity: not observed |
| Vendor alert collection/paging wiring | ABSENT, deployment-platform work | Slack/PagerDuty/Prometheus/Datadog wiring: not observed; repository threshold/response runbook exists |

No real provider was called. No canary worker scale-to-zero state was observed. No customer/user text,
generated text, provider body, credential, token, DSN, or backup URI is included in this artifact.

## Deferred Minor findings for final review

These ledger findings were not expanded or resolved because Task 8 does not require their code
changes:

- Task 4: assessment-worker dependency-check Alembic `CommandError` is not normalized to
  `EXIT_MISCONFIGURED`.
- Task 6: the restore-script static gate does not itself prove that source and restored fingerprint
  variables are explicitly compared; the actual restore smoke did compare them and passed.
- Task 7: load fail-stop admission checks the stop signal outside the admission lock, allowing a
  race for one extra request.
- Task 7: provider-canary production functions expose broad test-only seams, and the current live
  success test can bypass construction of real workers.

## Release handoff

Before changing this decision to deployable, attach every missing operator artifact above, rerun
the real-provider canary only with explicit authorization after both deployed workers are at zero,
run the deterministic load smoke in a disposable deployed environment, build one immutable image
from a clean commit, and rerun `scripts/gate_all.sh` plus `scripts/gate_postgres.sh` with zero selected
PostgreSQL skips on that combined release commit. Follow
[`docs/runbooks/chat-svc-deploy-rollback.md`](../docs/runbooks/chat-svc-deploy-rollback.md),
[`docs/runbooks/chat-db-backup-restore.md`](../docs/runbooks/chat-db-backup-restore.md), and
[`docs/runbooks/chat-svc-alerts.md`](../docs/runbooks/chat-svc-alerts.md).
