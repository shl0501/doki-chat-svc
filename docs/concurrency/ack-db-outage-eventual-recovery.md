# Eventual assessment recovery after database outage

**Overall FAIL is preserved. Eventual recovery was observed separately.** The original target end request returned `503 CHAT_SETTLEMENT_UNAVAILABLE` after 45.033 seconds. The fixture retained that request and its `end failed` error, reported `passed=false`, and exited1. No earlier failure artifact was changed.

With observation enabled under the same 240-second fault-case deadline, the exact target assessment recovered naturally:

| Field | Before outage | After recovery |
|---|---|---|
| Assessment status | RUNNING | DONE |
| Claim version | 1 | 2 |
| Generation attempt | 1 | 1 |
| Assessment credit | ASSESSMENT | RELEASED |
| Assessed cursor | 0 | 1 |
| Lease expiry | 19:30:19.852484Z | cleared |
| Database observation time | 19:28:20.869777Z | 19:30:21.284885Z |

The run, turn, generation job, and generation attempt were identical across snapshots. The later observation occurred after the original lease expiry, with a higher claim version and released credit. These timestamps establish the observation order; they do not establish the exact instant the replacement claim was acquired.

The already verified ACK outage recovered its exact receipt/tombstone identity with unchanged canonical/API effects. After assessment recovery, one retry of the failed end returned200 in 1.095 seconds. Final canonical, history, and inventory audits were all complete and successful. Owned cleanup exited processes, archived the database with exit0, removed the container, and reported no errors.

Actual clean sources were Chat `8e8d8b293e1b04a9ef52e7574d03fdaa70530109` and API `e1c483b4441b40ffc0d536e9fa3edea8cdba1ac2`. Raw artifacts remain at `/private/tmp/rqc-control-ack-db-outage-eventual-20260910`; the accompanying sanitized JSON anchors the relevant files and database archive by SHA-256. Independent verification read those completed files only—no additional service, database query, or workload was run.

This closes the observation gap from the first outage trial, which stopped before assessment lease expiry. It does not erase the initial end failure, qualify capacity or N-1 availability, or prove recovery from an unknown ACK commit followed by response loss. No lease, normal-workload deadline, or capacity setting was changed for this observation.
