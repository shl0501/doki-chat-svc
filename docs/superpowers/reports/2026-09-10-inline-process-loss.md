# Actual Chat process-loss recovery probe

Result: PASS, all 12 checks. Source `03ed19a905dac53abb8fe7b7427d16f939f0c446`, clean before execution.
Synthetic provider, real loopback TCP, product InlineGenerationService and
InlineStreamingResponse, dedicated PostgreSQL 17.6 database `rqc_test_process_loss`
on local port 55444. This is a functional fault test, not a latency measurement.
No API receipt, end, cross-service or vendor behavior is claimed.

The harness started a held provider in its own child process, read and validated
accepted on the decoded HTTP/SSE stream, and independently checked PostgreSQL:
GENERATING_TEXT, attempt 1, RESERVED assessment credit, no dialogue. It then
SIGKILLed only that Popen child (return code -9). The client received an incomplete
chunked-body RemoteProtocolError, retained in the evidence.

The configured lease was 2 seconds. An independent subprocess invoked the
existing inline lease recovery function under a 5-second sweep deadline. Recovery
returned 1, then 0 on repetition. Attempt 1 became INLINE_LEASE_EXPIRED/FAILED,
with one failed ledger event and its attempt-bound credit RELEASED.

A fresh product process accepted the identical run/message key as attempt 2 of
the same job. Its provider remained held while a separate process tried an
attempt-1 commit. The stale commit was rejected. Before/after PostgreSQL reads
matched: attempt 2 stayed GENERATING_TEXT with RESERVED credit for attempt 2,
no dialogue and no new terminal. After explicit provider release, attempt 2
produced READY and exactly one NORMAL dialogue: user `hello`, character
`Recovered response.` The terminal wire ID matched the database event ID.

The raw immutable ledger retained failed attempt 1 and output_ready attempt 2
(events [7, 10]). The final credit belongs to ASSESSMENT for
attempt 2; it remains legitimate pending assessment work, not a leaked generation
reservation. Lease, process owner, owner tasks, provider permits and queued bytes
were all released. The replacement synthetic provider closed. Both child
processes were reaped, return codes [-9, -15]; termination cleanup
is bounded at 5 seconds plus a 5-second kill fallback.

Evidence: `process-loss-2026-09-10/verified/report.json` and server logs. The first
run's FAIL is preserved in `initial-oracle-failure`: its audit accidentally used
the public latest-attempt replay view, hiding the prior failed event. The corrected
oracle reads all terminal attempts directly from PostgreSQL. Negative unit checks
reject missing/wrong attempt terminals, wrong dialogue, credit mutation and a
non-SIGKILL exit. No product code changed for this probe.

Run against an already migrated dedicated database with
`RQC_PROCESS_LOSS_DATABASE_URL` set, then invoke
`scripts/probe_inline_process_loss.py --output NEW_EXCLUSIVE_DIRECTORY`.
