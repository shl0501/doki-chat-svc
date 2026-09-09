# Cross-Chat durable replay live result

PASS, process exit0. Private artifact:
`/private/tmp/rqc-cross-chat-live-proof-20260910`.
Frozen clean Chat `0af5ed4f34e55d8ea582e7d92cd6d9996081edbb` and API
`b08cd18190967e9a9163550912a56a8ffbd30642`.

One user, two HTTP processes, one control process, two Chat processes, shared PG,
synthetic dialogue provider delay3s, existing case deadline90s. Original accepted
stream was disconnected on HTTP1→Chat1; GET-only replay used HTTP0→Chat0.
At the pre-GET sample the exact job was GENERATING_TEXT, Chat0 admission active0,
Chat1 active1. Actual distinct Chat PID/port pairs were 56189/50123 and56195/50128;
HTTP pairs56199/50124 and56211/50126.

Accepted event2 and terminal event4 retained the same API turn/run/job/attempt1.
Exactly one dialogue provider call started and completed; provider active0.
Canonical content SHA256:
`c10dc8f2d0da1ed9046ef8c58965dfe6ff8b5f68cb7f4f43baf5bfc6fc21d28b`.
Canonical, final history and inventory audits all passed. Both HTTP relay bytes0;
Chat admission active0, assessment credits0; control active0 and checked-out DB0.
Runtime cleanup records processes_exited=true, owned_container_removed=true,
archive_exit_code=0, errors=[].

This proves cross-replica durable replay for this bounded functional trial, not live
draft fanout, sustained capacity, or full API qualification. The separately reported
API full-suite upstream-close failure remains outside this trial's conclusion.

The adjacent complete sanitized JSON preserves every report and cleanup field plus
source revisions and SHA256 anchors of the original report/cleanup artifacts.
Origin activity was sampled immediately before GET; the snapshot is not an atomic
race guarantee covering the entire request interval.
