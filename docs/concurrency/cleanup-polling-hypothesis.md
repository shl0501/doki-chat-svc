# Remaining cleanup delay: evidence and polling hypothesis

Both matched receipt-slot workloads **failed** the unchanged 1,200-second driver
deadline. Infrastructure cleanup succeeded, but neither run produced a final
business-state audit or final driver report. The default-off receipt reservation
is still experimental. This note uses saved files only; no service, database
query, or live test was run for this analysis.

## Measured evidence

The [compact evidence](cleanup-polling-evidence.json) records raw paths, SHA-256
hashes and exact arithmetic. Inputs are under
`/private/tmp/rqc-receipt-ab-pair-20260910/{off,on}/results/normal-1000-probe/requests.jsonl`.
The [matched trial report](../superpowers/reports/receipt-slot-pair-2026-09-10/README.md)
preserves the broader failures and cohort limitations.

| Finished cleanup attempts | OFF | ON |
|---|---:|---:|
| Count | 596 | 596 |
| Recorded elapsed span | 625.67 s | 622.10 s |
| Summed request seconds / span | 3.993 | 3.989 |
| Median attempt latency | 3.007 s | 3.008 s |
| Mean attempt latency | 4.192 s | 4.164 s |

Cleanup concurrency was four. Summed request duration divided by the recorded
span is an occupancy estimate, not a wall-clock sum; it shows nearly all four
cleanup lanes occupied throughout that interval. Throughput remained about
0.95 recorded attempts/second despite receipt-permit rejections falling from 95
to zero in the separate observer interval. Those facts do not establish a
service-wide capacity ceiling.

Of the 583 successful ON cleanup attempts, 551 finished within 100ms of an
integer-second duration. This timing pattern supports investigating polling.
It does not prove that polling caused those durations. Finished attempts exclude
requests still in flight at termination. Success-only timing is not used to
claim a whole-run improvement. The separate paced 300-call cohort improved its
retry-inclusive time to first successful end, but does not represent every idle
original call waiting for cleanup.

## Source-supported hypothesis, not established cause

Frozen API source is `e1c483b4441b40ffc0d536e9fa3edea8cdba1ac2`, located at
`/private/tmp/api-receipt-ab-metrics-frozen-20260910`. Relevant exact source points:

- `app/config.py:123`: finalization polling defaults to one second.
- `app/services/conversation/finalization_worker.py:903`: the control worker waits
  for its wake signal or the polling timeout.
- `app/services/conversation/finalization_worker.py:907` and `:940`: HTTP observers
  detect externally committed changes through a bounded query loop followed by
  that polling sleep.
- `app/services/conversation/finalization_lifecycle.py:625` and `:627`: completion
  consumers retain idle polling/revision-wake fallback.

The hypothesis is that multiple asynchronous handoffs and observation intervals
contribute to the multi-second cleanup floor. Receipt admission was one delay,
but removing its observed rejections did not materially change cleanup attempt
throughput. Database work, Chat lifecycle-runner contention, remote completion
availability and other scheduling delays remain alternative or additive causes.
The current saved logs do not link each call's Chat commit, API commit and HTTP
observation timestamps, so no exact delay decomposition is asserted.

## Next evidence before an experiment

First reconstruct per-call accepted-end, Chat completion commit, API completion
commit, and first HTTP observation/response timestamps from preserved evidence
where available. Keep paced and idle-original cohorts distinct; include retries,
backoff and right-censored calls. Missing timestamps must remain unavailable.
This should determine whether time accumulates before Chat completion, between
commits, or after API commit while HTTP waits to observe it.

Only after that decomposition supports a polling explanation, a possible
single-factor experiment would hold reservation ON, sources, workload, cleanup
concurrency four, total budgets and the 1,200-second deadline fixed, while changing
only API polling from one second to 250ms. Measure cleanup throughput and
retry-inclusive completion time together with added DB/HTTP demand and rejections.
**This experiment is not implemented, not run, and not recommended for rollout.**
Faster polling can increase contention. Extending the deadline alone would not
test the hypothesis or resolve the measured cleanup service rate.
