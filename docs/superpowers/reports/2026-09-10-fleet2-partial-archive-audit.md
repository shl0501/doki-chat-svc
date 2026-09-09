# Partial fleet2 archive audit after launcher timeout

Source archive SHA256:
`a57887d7154dc3e45b569d48ddd594378b46ec202faca0d4a0e5895841a8b1a1`.
Derived offline from the archive, without PostgreSQL/services. The adjacent JSON
preserves aggregate counts. This is not the missing original driver expected.json
canonical/history audit, and is not a whole-call cleanup PASS.

All 3,686 accepted job/attempt identities have one accepted event and exactly one
terminal: 3,684 READY and two FAILED. Another 1,300 READY jobs are pinned openings
without accepted events. All 4,986 terminal delivery identities match API receipts
by job, attempt, terminal event ID, digest and schema; every receipt is applied,
not ACK-pending, and matches its ACK tombstone. Across generation and state events,
all 9,290 archived receipts match 9,290 tombstones.

Every one of the 3,684 successful message jobs has exactly one dialogue row under
its run/client key, with exact user text, joined committed segment text, and
committed turn number. The two failed message keys have no canonical dialogue.
No generation lease remains. All 3,684 assessment jobs are DONE and all 3,684
assessment credits are RELEASED.

Call completion was interrupted: API calls are 802 ended and 498 active; Chat runs
are 804 COMPLETED and 496 ACTIVE. API finalizations are 802 succeeded, 495 idle,
and three pending. Two RUN_STATE delivery rows remain, with two channels reserving
four slots; two lifecycle reservations also remain. The nonzero capacity counters
agree: run_state_delivery=4 and lifecycle=2. Resource ownership therefore has not
fully drained at the archived cutoff, despite terminal generation completion.

The canonical content comparison above validates archive-internal consistency; it
does not compare an independently preserved original driver expectation or HTTP
history response for the full workload. No latency or overall workload PASS is
inferred from these final-state counts.
