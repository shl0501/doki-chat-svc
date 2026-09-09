# New fleet2 timeout archive: independent final-state audit

Deadline outcome remains FAIL_TIMEOUT. Source archive SHA256:
`9ccc14965dbcc743282853e1e0ff1982432320b2a03e1a9444b15136adacaabc`.
Chat7339d9988457b8d90608a212ce931eb8ff68bd43 and
APIa2e21630e857c0bc808283dc68a556f23c498edc were clean in the launch manifest.
Only offline COPY parsing was used; no database restore or services were started.

All3,626 accepted job/attempts have exactly one terminal:3,625READY and1FAILED.
There are also1,300pinned opening READY jobs. All4,926 generation terminal identities
match API receipts by job/attempt/terminal ID/digest/schema and exact ACK tombstones.
Every successful message has exactly one same-client-key canonical dialogue with
matching user text, committed segment text and committed turn number. The failed
key has no canonical row. Generation leases0; assessment jobs DONE3,625 and
assessment credits RELEASED3,625.

The one FAILED event has GENERATION_STORAGE_CAPACITY_EXCEEDED. Its terminalcommit
to receipt applied_at lag is0.074seconds, compared with roughly29seconds for the
two older missing-terminal failures. READY4,925 lag p50=.060s,p95=.263s,max=.469s.
These compare final timestamp intervals, not performance-qualified trials; normal
HTTP terminal application and control-feed application are not distinguished by
the final receipt row. No timer or causal improvement is inferred.

The workload did not complete: APIcalls866ended/434active, Chatruns868COMPLETED/
432ACTIVE. APIfinalizations866succeeded/431idle/3pending. The three pending records
have attempt_count1, no last error, no lifecycle_applied_at, and dispatch timestamps
near18:25:13UTC at the archive cutoff. Chat lifecycle commands868SUCCEEDED/1PENDING.
Five RUN_STATE events remain; three state receipts are applied but ACK-pending.
Of9,308receipts,9,305 match ACK tombstones. Nine reservations remain; scalar counters
are lifecycle3 and run_state_delivery6, plus one remaining state producer.

Owned process/container cleanup succeeded and archive exit code is0. That cleanup
fact is distinct from durable workflow drain, which was incomplete. The original
driver expected set/history audit is unavailable; this audit establishes internal
archive consistency only and cannot substitute for full driver canonical/history
validation. Adjacent JSON preserves aggregate counts without public identities.
