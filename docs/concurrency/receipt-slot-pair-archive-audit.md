# Reserved receipt slot pair: final archive audit

Both OFF and ON executions ended **FAIL_TIMEOUT** at the unchanged launcher deadline. Successful owned-process/container cleanup and archive creation do not make either workload pass. This audit derives sets from completed SQL COPY archives only; no database restore, service, or live query was performed. It is not the original driver's expected-set, full canonical/history, latency, or whole-call cleanup audit.

Both manifests identify clean Chat `723d8a8e7f240fea6c3aeaf5f1e37e680b42d8bc` and API `e1c483b4441b40ffc0d536e9fa3edea8cdba1ac2`. These are the actual pair sources, not the later post-pair fault/test snapshot. The reserved receipt slot flag is respectively false and true.

| Independently derived final state | OFF | ON |
|---|---:|---:|
| Accepted job/attempt identities | 3,484 | 3,763 |
| Exactly one READY terminal | 3,483 | 3,762 |
| Exactly one FAILED terminal | 1 | 1 |
| Accepted attempts above 1 / duplicate acceptance | 0 / 0 | 0 / 0 |
| Exact READY message canonical key/text/turn matches | 3,483 | 3,762 |
| Terminal payload versus committed job segment mismatch | 0 | 0 |
| Generation terminal exact APPLIED receipt and ACK, including pinned openings | 4,782 | 5,063 |
| FAILED terminal commit → receipt apply | 0.234713 s | 0.197734 s |
| Active generation lease / unreleased assessment credit | 0 / 0 | 0 / 0 |
| Assessment DONE and RELEASED credit rows | 3,483 | 3,762 |
| Run current-turn versus assessed-cursor gaps | 0 | 0 |
| API calls ended / active | 898 / 400 | 897 / 403 |
| Chat runs completed / active | 899 / 399 | 900 / 400 |
| API finalization succeeded / idle / pending | 898 / 399 / 1 | 897 / 400 / 3 |
| Residual RUN_STATE events | 4 | 1 |
| APPLIED receipts still ACK-pending | 3 | 0 |
| Exact receipt/tombstone matches, all kinds | 9,068 | 10,048 |
| Reserved state-delivery / lifecycle capacity | 8 / 3 | 2 / 3 |

Each FAILED generation has `GENERATION_STORAGE_CAPACITY_EXCEEDED` and no canonical dialogue. All accepted identities have one terminal; no attempt2 exists in either archive, so these data do not exercise the older frozen source's stale-attempt terminal-shortcut defect. OFF has 106 failed API turns without a job binding plus the one bound FAILED generation; ON has 73 plus one. These are final-row classifications, not HTTP request-attempt counts.

The archive populations differ: OFF has 1,298 call/run rows and ON has 1,300. This table describes their final durable state and cannot by itself establish a latency, throughput, or capacity improvement. Residual state delivery and pending finalization remain; neither archive demonstrates complete durable drain.

Archive anchors:

- OFF: `/private/tmp/rqc-receipt-ab-pair-20260910/off/database-archive.sql`, SHA-256 `86181e657bfaed6ff938a01591d0c6a4924fb885db7713b5b01bb9b4e0930956`.
- ON: `/private/tmp/rqc-receipt-ab-pair-20260910/on/database-archive.sql`, SHA-256 `bdd505e0f191f2a9592fb7b4387d627e41906e1b99e834173aed84fb9220d808`.

The accompanying aggregate JSON contains only counts, scope, and source hashes. Parsing reused `scripts/capacity/accepted_eof_archive.py` with added inventory tables. Matching uses exact event ID, job, attempt, terminal ID, digest, and schema; canonical checks join run/client-message identity and compare committed user text, dialogue, turn number, and terminal segments. No payloads, public user identifiers, credentials, or database dumps are committed.
