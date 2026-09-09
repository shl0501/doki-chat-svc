# C4 execution preparation and commit checkpoint

This checkpoint adds an opt-in `execution_state_enabled=False` repository option. When enabled, the normal inline text generator reads a thin execution aggregate, then owner-scoped keyset dialogue pages and canonical ancestor archives. It builds the same complete `DialoguePromptInput` without fabricating an empty-ledger `ChapterSnapshot`. Opening generation retains its existing path. No environment flag is enabled.

`RunExecutionState.state_version` is the existing CAS version; `control_version` remains the independent receipt/version trigger value introduced by 0017. The single execution SELECT captures aggregate and cursor together and rejects cursor disagreement. Dialogue pages release the database connection before yielding; the accepted generation's used-turn boundary excludes later appends. Ancestor archives retain the existing strict completed/PASS, stage, contiguous-turn, and terminal-pair checks through the same domain archive builders. Neither assessment rows nor relationship/topic/objective event histories are hydrated for this prompt path.

Normal inline execution now commits an immutable `DialogueDelta` through `commit_generation_delta`. That name deliberately preserves the pre-existing, unrelated `commit_turn(run_id, before, after, ...)` port. The legacy `commit_generation_text` entrypoint also validates and serializes only its new dialogue row. Assessment enqueue still precedes generation terminal publication, preserving the 0017 producer reservation handoff. READY replay now rejects an incorrect attempt instead of returning a terminal from a different attempt. CAS, terminal storage, immutable sentence events, and delivery hooks share the original transaction.

Verification used only synthetic local PostgreSQL 17.6 on port 55444. The broader regression command passed **133 tests** covering execution, generation worker compatibility, ASGI disconnects, real cleanup connection loss, assessment projection, run-state delivery, and carryover (one existing Starlette deprecation warning). A final focused command passed **13 tests**, including the last gated turn's exact snapshot parity, full 1000-turn prompt history with opening, canonical gated-plus-FREE ancestor equality, connection release between 73-row pages, version/attempt fencing, one-row serialization parity at 0/10/100/1000 turns, and rejection of historical dialogue rewrites. Changed-file Ruff and `git diff --check` passed.

A local 100-iteration CPU-only measurement at 1000 FREE turns serialized 2001 dialogue rows per old before/after operation versus 1 per delta. Mean measured time was 0.4105 ms versus 0.1161 ms. This is a serialization microbenchmark, not a provider throughput or fleet-capacity claim. Full prompt memory still grows with complete history; no messages are truncated or summarized.

Remaining C4 work is independent projector preparation and serialization. The current deterministic projector still hydrates the historical snapshot; its `EvidenceLedger` enforces contiguous append/version/rules and computes full digest, while topic/objective state is ledger-derived. Those semantics remain untouched in this checkpoint. The next step is removing duplicate projector serialization and establishing the exact minimal domain representation before changing hydration. C4 is not declared complete by this checkpoint, and no remote rollout has occurred.

## Assessment projection serialization checkpoint

Projection now serializes only new assessment submissions and suffix records for the
relationship, topic, and objective ledgers. Objective sequence numbers retain their
global offset. Full domain ledgers remain intact, historical prefix rewrites are
rejected, and the existing aggregate update, canonical append, cursor advance, and
assessment producer completion transaction remain together. The aggregate is still
computed from the complete after-ledger once; snapshot hydration remains unchanged.

Evidence: 66 tests passed across PostgreSQL assessment projection/state delivery and
serde suites; the final focused serializer suite passed 10 tests after adding the
historical rewrite guard. The PostgreSQL guard forbids `snapshot_to_rows` during
projection and verifies exact snapshot and EvidenceLedger digest equality. Canonical
row parity includes 0, 10, 100, and 1,000 prior turns with topic events.

A synthetic CPU-only 100-iteration measurement with 1,000 prior turns observed
3.863 ms per legacy serialization/diff operation versus 0.189 ms for the delta.
Serialized dialogue rows fell from 2,002 to zero and relationship records from
2,001 to one. This is not an end-to-end throughput claim. Raw measurement is in
`/private/tmp/rqc-projector-serde-measurement.json`.

Remaining thin-projector work requires an explicit domain prefix representation:
EvidenceLedger append checks record count, last state version, and first rule-set
version; its exact digest hashes the complete canonical record array. Topic and
objective append operations need cursor/rules and accumulate records whose derived
keys and digests remain relevant to settlement. Replacing these with empty ledgers
would violate those semantics. The next stage must keep canonical records as the
ordered source while representing the append boundary explicitly.

## Compact assessment projector integration

The canonical built-in projector now uses `AssessmentProjectionState` when the
execution-state flag is enabled and the run is ACTIVE or RESOLVING. Custom
projectors and terminal-run handling retain the compatibility path. The compact
state explicitly holds the evidence append boundary, relationship aggregate, and
topic/objective cursors. It does not pretend to be a ledger and exposes no digest.
Full ledgers and their original digest algorithms remain the settlement/read
source. Existing full-ledger engine APIs and the compact path share record
validation and generation, including source evidence checks and rule versions.

The storage path reads the current aggregate, indexed first/last evidence
envelopes, and dialogue/canonical/raw assessments after the assessed cursor. It
advances only a contiguous prefix, validates raw metadata against immutable pinned
content, preserves legacy out-of-order canonical submissions, and appends exact
canonical rows. Axes, meaningful count, distinct positive reasons, flags, blockers,
and novelty windows advance from the existing aggregate using the newly generated
records. The aggregate update, canonical append, run cursor, and
`finish_assessments` remain in the existing locked transaction/savepoint. No
migration or digest format change is needed.

Validation:

- 233 tests passed across PostgreSQL execution/projection/state delivery, shared
  repository contracts, pure projector validation, domain boundaries and serde.
- After the final boundary/duplicate validation changes, 58 focused tests passed.
- PostgreSQL projection tests run both execution-flag lanes, including gap,
  out-of-order, retry, conflict, and custom projector cases.
- Synthetic persisted histories of 0, 10, 100, and 1,000 turns produce exactly the
  same complete snapshots and evidence/topic/objective digests after one append.
  History-table SELECT results total at most four rows for that append, independent
  of prefix length; full snapshot hydration is forbidden during the tested path.
- Compact domain parity additionally covers mixed positive/negative impacts,
  repeated pressure blockers, accumulated reasons, and novelty state.
- Ruff and `git diff --check` pass. Dedicated PostgreSQL 17.6 remains on port 55444.

The long synthetic history fixture deliberately seeds a complete canonical prefix
beyond an authored chapter's normal budget to test storage scaling; production
turn admission/budget semantics are unchanged. This evidence establishes query
shape and exact semantics, not a fleet throughput or p95 claim. Root integration,
paired fault/capacity tests, deployment flag activation, and rollout remain parent
owned. Opening/final settlement compatibility paths continue to load complete
snapshots as before.
