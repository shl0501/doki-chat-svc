# C6 durable generation receipts: local implementation evidence

This increment implements the generation-terminal feed, its admission-time delivery reservation,
and the internal HTTP router. Admission remains off by default (`RQC_RUN_EVENTS_ENABLED=false`).
The parent integration owns router registration, managed executor lifecycle, configuration and
public capacity-error mapping.

## Implemented behavior

- Every enabled generation attempt reserves one of 10,000 delivery slots before its admission
  transaction commits. Replay does not charge twice. Rejection rolls back jobs and accepted events.
- READY and FAILED terminal facts commit with canonical generation events. Pinned opening replies
  also produce a receipt without inventing an accepted event. Existing reserved attempts still
  produce terminal facts when a later process has admission disabled.
- The immutable `RunEventV1` JSON is copied into terminal `payload.runEvent`; serialization does not
  perform another database read. Receipt owner, version and timestamp come from canonical rows.
- Claim is bounded to 20 facts, each at most 16 KiB, and a 384 KiB response budget; lease duration
  is 120 seconds. Eligibility and lease checks use PostgreSQL time. ACK requires event ID, token,
  schema version and digest, and deletes active payload/reservation atomically with a compact
  exact-token tombstone. Release retains data and delays eligibility 1–60 seconds.
- Two claimers cannot lease the same fact. A later committed lower ID is still selected. There
  is no consumption high-water mark. HTTP authentication, strict request shape, 4 KiB body and
  finite request/executor waits bound the internal boundary.
- RUN_STATE store primitives preserve an already claimed fact even after release and coalesce
  only an unseen successor. At most one state fact per run is claimable until ACK; at most two
  active state facts exist. ACKed replay does not leak capacity.

## Explicit remaining gates

This is not the complete C5 conversion: legacy assessment/lifecycle COUNT and trigger paths,
member/global policy migration, policy backfill/drain and large historical active-set EXPLAIN
remain separate work. Delivery reservations currently use the new transactional counter adapter.

RUN_STATE production is not enabled or wired to the projector. It requires state-version changes
and future-state reservation at admission across producer paths. The store primitive alone does
not satisfy that gate. FAILED receipts with committed dialogue require an extension of the
bounded canonical read and API hydration; the existing reader only permits READY. These are
being implemented as subsequent increments, not silently acknowledged as complete.

No flag was enabled globally. No production database, pre-existing local stack, remote push,
CI, deployment or Terraform was touched. PostgreSQL tests used an owned container bound to
127.0.0.1:55441 and exact disposable `rqc_test_feed*` identities. Initial red tests failed because
features were missing; subsequent tests exposed and fixed reservation cleanup and released-state
immutability bugs. Fresh migration 0001–0015 was exercised on `rqc_test_feedv2`.

Final validation for this increment: 175 tests passed across domain, feed PostgreSQL/HTTP,
lifecycle PostgreSQL, canonical batch HTTP, opening and exact-attempt suites. One pre-existing
Starlette/httpx deprecation warning remains. Targeted Ruff and `git diff --check` passed.

## Increment: failed output with already committed dialogue

The bounded canonical batch now accepts exact FAILED terminals when the current attempt has a
committed turn. Point and batch serialization retain the failure outcome and original timestamp,
and expose `terminal.data.committedTurnNo` plus the original committed `segments`. The receipt
and durable terminal payload are not rewritten. READY output retains its existing representation.

The two-phase PostgreSQL read includes committed segment byte size in its metadata guard before
loading dialogue, retaining the 48 KiB per-result and 20-result bounds. Wrong owner, job, attempt
or terminal references still fail closed; a failed attempt with no committed turn is not history.
A real PostgreSQL test proves retrying the committed failed turn raises `TurnSuperseded` and does
not increment its attempt, preserving the canonical history reference. API still must prevent a
local retry from overwriting its own history binding before Chat rejects it.

## Lost acceptance identity resolution

`POST /internal/run-events:resolve` accepts authenticated `{references:[{ownerId,
runId,jobId,attempt,terminalEventId}]}` with 1–20 unique references, a 16 KiB body
and 64 KiB response ceiling. It returns `{manifests:[...]}` in the same order,
adding `clientMessageId`, `turnNo`, `executionMode`, and `kind` (`OPENING` or
`MESSAGE`). This permits API recovery to bind an already-existing immutable local
request after its accepted frame was lost. It does not create API requests or
start a generation.

The one-statement lookup joins exact owner/run/job/terminal event/attempt and
selects scalar fields only. Execution mode comes from the immutable accepted
attempt; a pinned opening uses its immutable terminal mode. The current job mode
is never substituted for a historical attempt. Unknown references fail the whole
batch with 404; ambiguous immutable metadata yields 409. Malformed/duplicate
references fail before DB access. Tests include a failed inline attempt followed
by a worker retry: the old manifest still reports inline.

## Increment: complete run-state producer ownership (0017)

RUN_STATE production now participates in generation, direct commit/transition, assessment
projection and lifecycle transactions. A run receives two durable slots at its first enabled
admission; lifecycle-only and pinned-opening runs are included. The fixed global state capacity
is 10,000 slots (at most 5,000 enrolled runs). Generation terminal delivery retains its independent
10,000-event capacity.

The implementation ruling approved during execution is to retain these two slots while any
exact generation attempt, assessment turn or lifecycle operation can still publish. ACK compacts
an event but cannot release future publication space. The pair is returned exactly once only
when all producer references have finished and all outstanding state facts are acknowledged.
Generation credit moves to an assessment producer before the generation publisher finishes.
Raw assessment completion does not clear that producer: only contiguous projection (or lawful
abandon) does. This prevents an ACK between generation commit and projection from losing reserved
space. Unseen successors coalesce; claimed or released facts remain immutable.

A separate nullable `control_version` advances atomically on scalar/cursor/lifecycle-barrier
changes using database triggers. Generation CAS retains its existing semantics. Reads use the
CAS version only for pre-backfill rows; first mutation assigns the control version. The migration
does not issue a full-table UPDATE. `backfill_control_versions` handles bounded, restartable
keyset batches and never overwrites an already assigned control version. A fresh 0001–0017
migration was verified on the owned disposable `rqc_test_feedv3` database.

New admission flags remain off. Existing enrolled runs continue publishing with the admission
flag off, so rollback does not abandon pending facts. Legacy direct repository paths join the
same state channel. Older binaries that lack this protocol are not a supported rollback target.
The broader C5 lifecycle/assessment counter conversion remains the next increment.

Validation: 231 tests passed across state/feed, scalar controls, lifecycle PostgreSQL/HTTP,
assessment projector, canonical PostgreSQL, opening and exact-attempt suites. Additional tests
cover partial two-slot reservation rollback, lifecycle-only end, out-of-order raw assessment,
repeated failure after idle ACK, bounded backfill and concurrent ACK/publication. One existing
Starlette/httpx deprecation warning remains.

## C5 lifecycle counter conversion (0019)

Lifecycle INSERT now reserves its exact operation identity through a database
trigger, including legacy writers. Failed/pending/unacknowledged commands retain
capacity. Only the first exact completion ACK releases it; replay does not charge
or release again. The global historical COUNT and advisory lock are removed.
Bounded ACK batches acquire all command identities in sorted order before the first
counter mutation. Delivery reservations now use the same database-owned reserve
and release functions; full capacity returns a normal refusal without poisoning
an otherwise usable caller transaction.

Migration 0019 does not enumerate historical commands. Its partial index finds
legacy unacknowledged commands without a reservation. New admission pauses while
those exist. `capacity_accounting.backfill_lifecycle(engine, batch=100)` processes
at most 1000 identities per transaction with 500ms lock/2s statement deadlines;
repeat until zero and confirm no indexed unaccounted rows remain. Concurrent
batches skip locked rows, so one zero batch alone is not a global completion
certificate. Existing accepted work may produce policy debt above the fixed
10000 limit; it is preserved, and new work waits for ACKs to repay that debt.
Run the backfill before enabling new lifecycle admission on an upgraded database.

Independent review also identified Python materialization/per-row writes while
enrolling existing assessment producers. Enrollment now uses one INSERT SELECT,
with a statement deadline capped at 2s while preserving a stricter caller timeout.
It retains every unprojected assessment; timeout rolls the transaction back rather
than truncating accepted work. The enrollment test covers both zero and twenty
pending assessments with the same statement count.

Assessment global/member/per-run historical COUNT conversion remains C5 work for
0020. Historical-size EXPLAIN/load gates are not yet claimed complete.

Verification for 0019: fresh 0001–0019 upgrade on isolated PostgreSQL 17 database
`rqc_test_feedv4` (own port 55441), 82 feed/state/lifecycle/assessment real-PG tests
passed, followed by 17 final capacity/state tests including opposite-order ACK
batches. Ruff and whitespace checks passed for changed implementation files.

## C5 assessment counter conversion (0020)

The exact existing assessment credit remains the durable reservation identity.
One database transition trigger owns counters for global outstanding credits,
member outstanding credits, per-run unprojected assessments, and global RESERVED
and ASSESSMENT counts. RESERVED→ASSESSMENT transfers do not consume another slot.
Raw DONE and failed assessment gaps retain credit; contiguous projection and
abandonment release it. A stale generation failure still cannot release another
attempt's credit or committed assessment credit. Generation admission reads only
scalar counters under the policy lock; the legacy three-assessment limit and
cohort bypass are decided in that same database transaction. The duplicate Python
COUNT gate is removed. Policy shrink preserves accepted debt.

Lock order is job/run/existing credit before policy, then global/member counters.
Legacy generation, direct-assessment, and projector trigger entry points remain
installed, so rolling writers share the same counter owner. Existing credits are
locked before the policy boundary; new identities are serialized by their run.
`pending_assessment_stats` explicitly filters PENDING/FAILED before aggregation,
so DONE history does not participate in worker operation metrics.

0020 adds an unaccounted partial index without scanning accepted history. Run
`admission.backfill(engine, batch=100)` repeatedly before opening new generation
admission after upgrade. Each exact credit has its own transaction, a 500ms lock
deadline, and a 2s statement deadline; maximum batch is 1000. Transfers and releases
can race backfill safely under run/credit locks. Existing accepted work continues;
new generation admission pauses until no active unaccounted credits remain.
`assessment_admission_snapshot().accountingReady` makes partial cutover explicit.
`admission.reconcile(engine)` is an explicit bounded diagnostic, never an admission
or polling path: it holds the policy boundary, compares only active credits with
counter rows, returns at most 20 discrepancies, and never repairs/deletes work.
A large active set can exceed its 2s deadline and must be audited during a quieter
window; this does not affect normal scalar admission.

Historical metadata probe: opt-in `RQC_CAPACITY_PLAN_PROBE=1` runs against the
existing disposable PG fixture gate. At 0, 100,000, and 1,000,000 retired assessment
jobs and retired credits with two active jobs, actual repository read plans visited
at most two assessment metadata rows. Max individual EXPLAIN execution times were
0.037, 0.025, and 0.027ms respectively on local PostgreSQL17. These are query-plan
microbenchmarks, not service latency or production load claims. Full ANALYZE and
BUFFERS JSON artifacts are in `capacity-plans-2026-09-10/`. Seeded history is retired
metadata; live transfer triggers are suppressed only during disposable fixture
loading and restored in the same transaction. No dialogue is truncated or read by
these probes. The separate C8 end-to-end SSE/load gate remains parent-owned.

Each post-cutover assessment reservation records its accepting policy version;
retry creates the next attempt's version, while transfer and policy shrink preserve
the original. Legacy credits acquire the backfill adoption version because the
pre-0020 schema did not record historical policy provenance. This does not pretend
to reconstruct the policy under which old work was originally accepted.

Final 0020 verification: fresh 0001–0020 upgrade on own PostgreSQL17 feedv6,
210 assessment/projection/repository regression tests passed, followed by 28
receipt/state/historical-plan checks. Included 20 simultaneous admissions at
capacity one, exact credit lifetime, policy shrink/provenance, bounded backfill,
old-writer migration races, and reconciliation drift detection without repair.
Ruff and whitespace checks passed. Schema-head snapshot regeneration and combined
cross-service load review remain parent-owned integration gates.
