# Reserved receipt slot: matched local OFF/ON trial

**Both workloads FAIL.** OFF and ON each exceeded the unchanged 1,200-second driver deadline (`TimeoutExpired`, launcher exit 1). The pair verdict is FAIL/exit 1. Neither phase has a final driver report or completed final audit. The default-OFF reservation remains an experiment, not a production recommendation or a validated process-capacity setting.

The saved request ledger contains finished attempts, including failures and retries. It does not contain requests still in flight at termination. Cleanup succeeded in both phases: owned processes exited, runtime and observer were reaped, the container was removed, and archive exit was 0 with no cleanup errors. **Infrastructure cleanup is not call completion.** Archive business-state audit is a separate deliverable.

## Matched inputs and scope

Both clean manifests name Chat `723d8a8e7f240fea6c3aeaf5f1e37e680b42d8bc` and API `e1c483b4441b40ffc0d536e9fa3edea8cdba1ac2`. The profile differs only in `reserve_receipt_slot`: OFF false, ON true. Seed identities match; raw seed hashes differ because disposable credentials differ. The private preflight `sources.json` retains `executed=false`; actual execution and outcomes come from `pair-status.json`, `pair-result.json`, and launcher logs, not that stale preflight field.

This sequential OFF-then-ON trial used 1,000 users, 300 active actors, scheduled 15 turns/s for 300 seconds, two API HTTP processes, one API control process, two Chat processes and seven assessment workers. Control execution/HTTP/DB limits stayed 4/4/6. ON partitions the existing execution slots into three normal and one receipt slot; there is no additional total slot. Both phases used the same supplemental read-only observer every 15 seconds, with 80 validated samples, stable process identity and verified flag activation. Both observers exited 0 at their deadline. Tiny source/unit review work overlapped, as disclosed by the coordinator; no other live load was scheduled. Host CPU was not constrained. One ordered trial does not establish repeatability, causal isolation from all host variation, or vendor/voice/multihost capacity.

## All recorded attempts

Counts are attempts, not distinct users or completed calls. `ok=false` includes an HTTP 200 carrying a FAILED generation terminal in each phase.

| Operation | OFF attempts / successful / failed | ON attempts / successful / failed |
|---|---:|---:|
| call_start | 1298 / 1298 / 0 | 1300 / 1300 / 0 |
| clip | 3483 / 3483 / 0 | 3762 / 3762 / 0 |
| end | 1313 / 884 / 429 | 1144 / 883 / 261 |
| history | 847 / 847 / 0 | 954 / 954 / 0 |
| message | 3590 / 3483 / 107 | 3836 / 3762 / 74 |
| opening | 1367 / 1298 / 69 | 1392 / 1300 / 92 |
| **Total** | **11898 / 11293 / 605** | **12388 / 11961 / 427** |

| Failed operation / HTTP / code | OFF | ON |
|---|---:|---:|
| end / 503 / CHAT_SETTLEMENT_UNAVAILABLE | 429 | 261 |
| message / 200 / GENERATION_STORAGE_CAPACITY_EXCEEDED | 1 | 1 |
| message / 429 / GENERATION_CAPACITY_EXCEEDED | 86 | 64 |
| message / 503 / ASSESSMENT_CAPACITY_EXCEEDED | 20 | 9 |
| opening / 429 / GENERATION_CAPACITY_EXCEEDED | 9 | 13 |
| opening / 503 / CHAT_STREAM_CAPACITY_EXCEEDED | 60 | 79 |

These codes identify recorded wire outcomes, not a unique internal cause: assessment capacity can include SQL lock timeout; no lock or actor attribution is inferred here.

## Phase separation and latency

Paced end attempts: OFF 717 = 299 successful + 418 failed; ON 548 = 300 successful + 248 failed. Cleanup end attempts: OFF 596 = 585 successful + 11 failed; ON 596 = 583 successful + 13 failed. Cleanup concurrency is four, not a globally sequential loop. A successful end may repeat an earlier end; these counts must not be read as unique completed calls.

The following nearest-rank percentiles include **every recorded finished attempt**, successful or failed. They exclude unfinished attempts lost at launcher termination, so they are conditional on a response having been recorded, not censored completion-time estimates. No success-only median is presented.

| Operation | OFF p50 / p95 / p99 / max seconds | ON p50 / p95 / p99 / max seconds |
|---|---:|---:|
| call_start | 0.011 / 0.030 / 0.051 / 0.090 | 0.011 / 0.030 / 0.045 / 0.103 |
| clip | 0.108 / 0.114 / 0.136 / 0.213 | 0.107 / 0.113 / 0.133 / 0.224 |
| end | 2.627 / 45.037 / 45.047 / 45.133 | 2.944 / 39.219 / 45.031 / 45.042 |
| history | 0.040 / 0.102 / 0.147 / 0.224 | 0.039 / 0.088 / 0.127 / 0.189 |
| message | 0.804 / 1.427 / 1.668 / 2.043 | 0.776 / 1.340 / 1.632 / 1.869 |
| opening | 1.007 / 2.756 / 4.351 / 5.295 | 1.007 / 4.213 / 5.739 / 6.476 |

Cleanup end p95/p99: OFF 6.041/45.025 seconds; ON 6.070/45.029 seconds. JSON includes minimum, maximum, total attempt-seconds and all phase counts. Summed attempt-seconds overlap across concurrent requests and are not wall-clock duration.

The driver keeps start/busy schedule rows in memory and writes its final report later. Only `requests.jsonl` and `resources.jsonl` survived in each results directory. Therefore exact workload-started turns, missed-busy starts and unfinished in-flight request counts are **unavailable**, not zero. The configured 4,500 schedule opportunities are not observed starts. Recorded message attempts are not a substitute for that scheduler count. Full-workload results are right-truncated by timeout, and the different achieved partial cohorts prevent a capacity PASS comparison.

## Separate observer/cohort analysis

Raman's saved `observer-cohort-summary.json` reports receipt permit rejections OFF 95 versus ON 0, and acquired permit wait totals 14.643 versus 0.035 seconds. The 95 one-second retry sleeps are nominal scheduled backoff, not a measured elapsed duration. These diagnostics support a receipt-admission effect; they do not erase the workload failures.

His independently constructed 300-call paced cohort has all 300 eventual first HTTP-200 end observations in each arm, including retries: OFF first-end-to-first-200 mean/p50/p95/max 57.630/54.719/89.072/265.258 seconds; ON 38.274/38.530/49.977/79.188 seconds, zero censored within that cohort. This differs from phase-local attempt counts because an eventual success can be recorded during cleanup. It is a scoped cohort metric, not the completion time for all 1,000 users. See that separate analysis for cohort methodology; no identity-bearing rows are copied here.

## Evidence and verification

[Sanitized aggregate JSON](report.json) includes exact operation/HTTP/code counts, all-attempt latency summaries, phase counts, cleanup, observer activation and SHA-256 hashes of the raw inputs. Original files remain unchanged under `/private/tmp/rqc-receipt-ab-pair-20260910`. No raw tokens, runtime credentials, call/member identities, dialogue, or database rows are published.

This report was produced from saved files only; no database, container, service or live workload was started. Arithmetic was checked against each raw request ledger: operation and phase sums equal total attempts, successes plus failures equal attempts, and each status/code partition totals exactly. Both FAIL outcomes and absent final reports are preserved.
