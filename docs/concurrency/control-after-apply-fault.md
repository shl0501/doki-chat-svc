# API control loss after receipt commit, before ACK

Implementation checkpoint only. No live PostgreSQL/process run has been performed for this scenario.

The replica fixture accepts `--fault control-after-apply-kill` with its existing 240-second control-fault budget. The unchanged pre-apply case remains `control-claim-kill`. No product code, capacity, or lease duration changes are made.

The client disconnects after the original accepted frame. The harness arms that job and attempt, observes its exact event/digest from the real control claim, and records the control apply outcome. It pauses only the target ACK call. In API `run_event_consumer.consume_once`, the effect and receipt commit before the subsequent `flush_event_acks` obtains an APPLIED receipt in another session and invokes the transport ACK. An independent PostgreSQL read must confirm the exact live source claim, committed APPLIED receipt, original turn identity, one canonical dialogue, and two history rows (this fixture's one-segment message). A duplicate outcome from an HTTP fast-path apply cannot satisfy the required control APPLIED outcome. If that prerequisite loses the race, the scenario fails as NOT_EXERCISED.

Only the retained control Popen is killed. The harness waits for the unchanged 120-second source lease to expire, restarts the owned role, and lets the existing consumer reject the stale ACK/reclaim naturally. It requires the replacement's exact-event/digest DUPLICATE observation, the receipt's completed ACK, an exact source tombstone, and unchanged turn/history/canonical rows. The observation alone is insufficient: ACK and independent state checks must follow. Existing immutable GET replay, source accepted/terminal identity, end/history/inventory audits, and owned cleanup still apply.

The deliberate expiry exercises duplicate recognition without repeating domain effects; it is not a faster-recovery or capacity claim. The original failure artifacts are never rewritten. Local proof snapshots are private, and may contain synthetic row identities; they are not intended for public publication.

Focused validation: 47 tests across `test_after_apply_fault.py`, `test_replica_fixture.py`, and `test_api_role_wrapper.py`; no PostgreSQL tests or service processes started. Initial oracle collection failed before the new module existed. Live execution remains a separate required gate after the coordinated load window.
