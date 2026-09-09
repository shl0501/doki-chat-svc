# Fixed C7 commit and renewal burst reruns

Both targeted product TCP scenarios are OBSERVED on clean frozen Chat revision
`30ccddabaf08f77e12172cd4aab28366e9085254`. The 25-idle synchronized completion
actually rejected one commit admission at 16 running calls plus 8 waiters, and
still produced all 25 READY results. The 400-heartbeat paced completion recorded
14 renewal admission rejections and produced all 400 READY results. These are
exercised recovery paths, not merely successful runs without queue pressure.

| Scenario | Hold | Sustained SSE | READY / canonical | Normal request | Peak RSS | Peak CPU, one core |
|---|---:|---:|---:|---:|---:|---:|
| 25 idle, synchronized completion | 10 s | 25 | 25 / 25 | 17.8 ms | 107.3 MB | 12.0% |
| 400 heartbeat, completion 4 per 50 ms | 3 s | 400 | 400 / 400 | 16.2 ms | 121.6 MB | 23.6% |

Both runs had zero client errors. All workload generation attempts remained 1,
all generation leases were absent at completion, and active owners, owner tasks,
capacity permits, retained bytes, DB call waiters and DB call futures returned to
zero. The probe's separate normal request used the declared extra owner reserve.
No call/executor/queue caps were increased: 16 DB workers, 8 waiting calls,
250 ms call admission wait and admission ramp concurrency 4.

The 400-heartbeat case preserves the failed paced baseline's 3-second hold,
heartbeat and completion parameters. The 25 case uses the explicitly requested
10-second hold; the latest queue-counter diagnostic artifact used a 1-second
hold, so these values are not presented as a controlled numerical before/after
performance comparison. Prior synchronized-25 and paced-400 failures remain
unchanged; successful reruns do not replace them.

Evidence under `c7-fixed-reruns-2026-09-10/` contains every cell, sample, client
outcome, matrix manifest and server log. `provenance.json` records exact source
hashes, caps and UTC start/end times. Runs used separate new output directories
after the API full regression and root PG suite had finished. The measurement
window ran 16:23:46–16:24:21 UTC on September 9 (September 10 in Korea), with no
other team heavy work scheduled during those cells.

This is a short observation of one real TCP Chat process using an in-memory
repository and synthetic provider. It does not validate 400 or 1,000 concurrent
product calls, PostgreSQL/provider capacity, paired API↔Chat isolation, replica
fault recovery, or real iOS voice. The full 28-cell fixed matrix has not been run
by this report; escalation is a separate gate after these two targeted results.
