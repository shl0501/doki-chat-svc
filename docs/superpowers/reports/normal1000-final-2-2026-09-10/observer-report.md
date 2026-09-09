# Supplemental receipt observer diagnostics

The 15-second read-only observer captured75 valid snapshots plus two connection failures. The usable interval is `2026-09-09T18:06:36.022061Z` through `2026-09-09T18:25:06.291528Z`, **1110.300 seconds**. Its first sample already included155 receipt loops and572 ACKs; these are interval deltas, not whole-run totals. The observer exited0 and was reaped after two connection failures. This extra observer was absent from the prior run; tiny source/unit tasks overlapped, with no other live load reported.

| Receipt phase | Interval events | Interval items | Cumulative duration delta |
|---|---:|---:|---:|
| Permit requested | 1763 | — | — |
| Permit acquired | 1667 | — | 13.180 s |
| Permit rejected | 96 | — | 0.006 s |
| ACK HTTP completed | 8709 | 8709 | 136.168 s |
| ACK batch completed | 1667 | 8709 successful ACK updates | 190.269 s |
| Claim completed | 1667 | 8999 claims | 21.721 s |
| Apply returned normally | 8999 | 8999 attempts | 155.962 s |
| Release completed | 290 | 290 | 2.990 s |
| Loop completed | 1667 | — | 389.332 s |

The96 rejected receipt admissions schedule an existing one-second backoff: **96 nominal seconds**, not measured sleep duration or observed receipt lag. Boundary cancellation and scheduler delay are not captured. Backoff is outside acquired-permit wait totals. Across all control actors, queue-full increased5045 and wait-expired30; those aggregate rejections cannot all be assigned to the receipt actor.

ACK HTTP time is nested inside ACK batch time. The approximate54.100-second difference also includes local work and measurement boundaries; it is not isolated database time. The136.168 seconds of HTTP includes Chat work, locks and admission as well as transport, so batch ACK would not necessarily remove it. Successful ACK batch item counts are durable successful updates, not attempts. Apply normal returns can include deferred, duplicate or quarantined dispositions rather than new product effects.

Readiness counter deltas were `local_due_future=2079`, `control_nonterminal=1466`, and `unfinished_reference=267`; the other four fixed reasons remained zero. These3812 dispositions may revisit the same work. They are not per-run timestamps, durations, or proof of which condition caused end latency. Cumulative maxima are not interval percentiles, and the biased recent64 tail is not used as a distribution.

`observer-report.json` preserves exact first/last counters and deltas with input hashes, without process IDs, request identities, credentials or raw payloads. The earlier request report was self-checked against unchanged raw input: 503 failed attempts comprise403 HTTP503,99 HTTP429, and one HTTP200 failed terminal. Cleanup still describes runtime shutdown, not business drain. No service or database queries were issued for this report.
