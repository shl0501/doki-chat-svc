# Failure terminal admission retry

Base: 93ef847e. Deterministic in-memory product-service reproduction uses the real
PipelineTextGenerator preparation boundary. Reject preparation before submission,
then reject the first terminal lookup before submission, and permit cleanup.
Before the fix the observer saw only `accepted` and EOF although the repository
contained FAILED/GENERATION_STORAGE_CAPACITY_EXCEEDED and ownership was released.
The red assertion was `['accepted'] == ['accepted', 'failed']` (1 failed, 0.60s).
Original output is preserved locally at /private/tmp/rqc-failure-terminal-before.txt.
This establishes a product mechanism, not exact attribution of the two recorded
fleet normal1000 missing-terminal requests; their archive identity join is separate.

Failure lookup and failure write now use the existing finite pre-submission
capacity retry helper, each with the configured terminal commit wait budget.
Provider close still precedes persistence, claim_attempt fencing is unchanged,
and only BoundedCallCapacityExceeded is retried. Legacy mode still makes one call.
No new task, queue, owner, or submitted-operation retry is introduced.

Tests cover one rejected lookup or write delivering FAILED, exhausted budget
falling back to existing cleanup and eventual terminal/owner release, and a write
which committed but raised before acknowledgement being observed by cleanup
without executing the write again. Persistent rejection can still end the live
observer without a terminal; durable replay/recovery remains necessary. This
change does not claim guaranteed live terminal delivery under sustained overload.
