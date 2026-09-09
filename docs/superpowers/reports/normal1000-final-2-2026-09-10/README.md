# Normal1000 two-Chat/two-HTTP final run: deadline FAIL

Frozen Chat `7339d9988457b8d90608a212ce931eb8ff68bd43` and API `a2e21630e857c0bc808283dc68a556f23c498edc` both had clean source manifests. The 1200-second launcher deadline expired (`TimeoutExpired`, exit 1). No final report or completed business audit was produced. This remains **FAIL**, not a capacity qualification.

| Operation | Recorded attempts | Successful | Failed |
|---|---:|---:|---:|
| Call start | 1300 | 1300 | 0 |
| Opening | 1351 | 1300 | 51 |
| Message | 3726 | 3625 | 101 |
| Clip | 3625 | 3625 | 0 |
| History | 876 | 876 | 0 |
| End | 1203 | 852 | 351 |

Recorded failures: 351 end `CHAT_SETTLEMENT_UNAVAILABLE` 503; 83 message and 16 opening `GENERATION_CAPACITY_EXCEEDED` 429; 35 opening `CHAT_STREAM_CAPACITY_EXCEEDED` 503; 17 message `ASSESSMENT_CAPACITY_EXCEEDED` 503; one message HTTP200 with terminal `GENERATION_STORAGE_CAPACITY_EXCEEDED`. These are failed attempts, including retryable 503s; later success does not erase them. End successes were 300 paced plus 552 cleanup, and failures were 338 paced plus 13 cleanup.

The recorded message rows contain 3626 accepted streams: 3625 READY plus one FAILED, with zero accepted-without-terminal rows. This does not cover any in-flight request killed before it wrote a result row. Pinned opening rows contain 1300 READY and no accepted frames; the frame count is not the durable admission count.

The last existing database sample at 1199.185 seconds showed Chat ACTIVE434/COMPLETED866, generation READY4925/FAILED1, all3625 assessments DONE, zero outstanding credits and zero assessment/projection gaps. API showed active calls435/ended865, finalization pending4/idle431/succeeded865, and four pending end intents. These are pre-cleanup, non-atomic cross-database observations, not a final audit or completed call drain.

Runtime cleanup subsequently confirmed all owned processes exited, the owned container was removed, archive exit0, and no cleanup errors. The supplemental observer also exited0 and was reaped. Runtime cleanup is distinct from business completion: active calls remained in the last sample.

A supplemental read-only capacity observer queried every15 seconds (2-second request deadline), producing77 snapshots; the previous run did not include it. Tiny source/unit tasks overlapped but no other live load was reported. Its recent64 records are a biased tail and cumulative counters start above zero. Do not directly compare this partial cohort with the older full604 or partial482 cohorts.

`report.json` contains sanitized aggregate counts and hashes of the exact source artifacts. No raw request IDs, member data, credentials, runtime configuration, or database archives are copied. Original artifacts remain at `/private/tmp/rqc-fleet-normal1000-final-2-20260910`. Counts were derived solely from existing JSONL rows and the last existing resource snapshot; no services or databases were queried.
