# Actual API HTTP replica smoke

Three synthetic loopback runs passed with 1, 2 and 4 distinct HTTP processes and
one control process. Each run completed eight create/opening/message/end/history
sequences, with zero failed wire operations. Canonical identity, complete history
and run inventory audits passed. Every owned process exited, the private database
archive succeeded and the disposable PostgreSQL container was removed.

Sources were Chat fixture `05b8e956967dfc13a7244afc9b26d6b35dd3edbf` and API
`ca88c211e8e5178c08ef7127916cd337fb073347`. All concurrency rollout flags, including
execution-state ownership, were enabled. Seven assessment workers, one Chat
process and one synthetic provider stayed fixed. Each member used a deterministic
HTTP endpoint; this does not measure load-balancer fairness.

| Allocation | Every topology |
| --- | ---: |
| HTTP steady database connections | 8 |
| Control database connections | 6 |
| HTTP replacement allowance | 8 |
| Reserved Chat/assessment/admin database connections | 58 |
| Maximum declared database total | 80 |
| HTTP provider slots | 4 |
| Control execution slots | 4 |
| HTTP request/SSE slots | 100 |
| HTTP relay payload budget | 8 MiB |

The API steady database allocation is intentionally one connection smaller than
the former combined 5+10 pool. Each HTTP process exposed zero durable consumer
coroutines and one database observation loop. The control process exposed four
finalization consumers, four completion consumers, one receipt consumer, one
recovery consumer and zero HTTP observation loops.

Sampled fleet RSS peaks were 1,421,520 / 1,547,120 / 1,828,000 KiB. Individual
process peaks stayed below 164 MiB. These are sampled application-process RSS,
not container memory or worst-case RSS. Open FD counts and physical DB checkout
latency were not measured and remain null in the JSON evidence. Startup checked
declared descriptor budgets against the OS soft limit. These runs establish
functional process separation, not throughput or capacity qualification.

The separately implemented fault oracle was strengthened after these smoke runs
in `f70f037a`. It requires unchanged original accepted/API turn/run/job/attempt/turn
identity, exact canonical accepted and READY events, and matching API terminal
markers. The control crash requires source claim identity plus pending API state
and no target history before the kill. SIGTERM must exit gracefully without a
SIGKILL fallback. Replacement waits use the remaining scenario deadline.

Fault cases deliberately exercise one target among eight initialized calls; the
other seven message operations begin after target recovery. This is a functional
recovery probe, not residual availability under failure or N-1 load capacity.
No live fault outcome is claimed in this smoke report.

The full API suite on `ca88c21` passed 1,261 tests, with 87 skipped, in 135.07 seconds.
Anonymized counts and resource samples are retained in the adjacent JSON report.
Private full artifacts remain under `/private/tmp/rqc-api-replicas-{1,2,4}-smoke-20260910`.
