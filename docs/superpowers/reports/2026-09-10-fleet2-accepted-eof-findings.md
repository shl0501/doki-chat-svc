# Final archive findings: fleet2 normal1000 accepted-only EOF

Source archive SHA256:
`a57887d7154dc3e45b569d48ddd594378b46ec202faca0d4a0e5895841a8b1a1`.
Pure offline extraction; no database or process launched. Private full extraction:
`/private/tmp/rqc-fleet-normal1000-2-accepted-eof-private.json`.

| Member | Accepted event | FAILED event | Accepted UTC | Failed UTC | Receipt applied UTC | ACK UTC |
|---|---|---|---|---|---|---|
| 100100 | 7524 | 7571 | 17:36:22.719915 | 17:36:23.986238 | 17:36:53.275191 | 17:36:55.265258 |
| 100122 | 7584 | 7624 | 17:36:24.214962 | 17:36:25.471723 | 17:36:54.621632 | 17:36:58.338303 |

All timestamps are 2026-09-09 UTC. Both exact original API turns bind attempt1;
accepted and FAILED event payloads match attempt1. Both failed with
GENERATION_STORAGE_CAPACITY_EXCEEDED, retryable true. No READY event and no canonical
dialogue exists for either exact client_message_id. Receipt/tombstone digests match.
Both final API turns are failed with the exact terminal event ID. Both runs finally
have used=assessed=applied=cutoff=8 and status COMPLETED.

Terminal events retain embedded runEvent committedAt matching the timestamps above;
source writes the event and delivery fact in one transaction. API commits accepted
identity before yielding accepted to the client. This rules against inferring that
identity was necessarily absent until a later recovery just because terminal receipt
application was delayed. However, receipts have no created_at/updated_at/retry-count
history; payload is cleared after apply and next_due changes during ACK processing.
Thus the ~29.29/29.15s commit-to-apply interval cannot distinguish first-claim delay
from earlier deferred application. It does not prove a 30-second timer.

The deterministic pre-submission rejection reproduction establishes the accepted-only
EOF mechanism; the archive establishes these exact outcomes. It does not identify
the exact rejected call in those two executions.

Worst GENERATION_PENDING retry counts in control log are 56,55,54 for runs
run_1b3e1f44edba14966cf36580, run_f16ff3a7dae6d053b4f462c4,
run_356b34edeca88cab2a8a7c9a respectively. All finally completed, with equal
used/assessed/applied/cutoff 5,5,4. Chat lifecycle completion to API lifecycle apply
was approximately 61.98,59.87,59.38 seconds. This locates substantial latency after
Chat lifecycle work completed, but does not identify the historical readiness guard.
The latest RUN_STATE receipt was applied after API completion for the first two;
its delivery delay cannot alone explain their completion gate.

## All generation terminal receipt latency

All 4,986 embedded generation terminal runEvents match a receipt by event ID,
job ID, attempt, terminal event ID and digest. None lacks applied_at; no negative
lag. Aggregates use linearly interpolated quantiles on timestamp differences.
READY=4,984: p50 0.066s, p95 0.255s, max 0.408s. FAILED=2: p50 29.219s,
p95 29.282s, max 29.289s. Detailed counts by UTC commit minute are in the adjacent
2026-09-10-fleet2-terminal-receipt-lag.json, anchored to the same archive SHA.

| Commit minute UTC | READY count | p50 seconds | p95 seconds | max seconds |
|---|---:|---:|---:|---:|
| 17:29 | 164 | .051 | .075 | .103 |
| 17:30 | 213 | .050 | .074 | .101 |
| 17:31 | 214 | .050 | .075 | .093 |
| 17:32 | 215 | .050 | .078 | .109 |
| 17:33 | 248 | .047 | .085 | .145 |
| 17:34 | 901 | .045 | .069 | .130 |
| 17:35 | 883 | .202 | .286 | .391 |
| 17:36 | 586 | .194 | .306 | .408 |
| 17:37 | 714 | .113 | .233 | .299 |
| 17:38 | 846 | .061 | .149 | .276 |

The two FAILED events were both committed during 17:36. Their ~29s lag is not
shared by READY receipt applications in that same minute. However, READY terminal
SSE frames apply receipts through the HTTP path, while these two missing terminal
frames require the independent feed/recovery path. This comparison therefore does
NOT rule out feed backlog and does NOT isolate an outcome-specific timer.

RUN_STATE timing cannot be reconstructed comprehensively: all 4,304 applied state
receipts have cleared JSON payloads, while acknowledged source rows are removed.
Only two unacknowledged source RUN_STATE rows remain, committed at
17:49:12.156599Z and 17:49:12.161191Z, with no corresponding archived receipt.
Do not substitute mutable available_at or tombstone ACK time for publication time.
