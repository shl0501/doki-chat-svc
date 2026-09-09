# Cross-Chat durable replay fixture

Prepared fixture only; no live proof yet.

Run `python -m scripts.capacity.cross_chat_replay_fixture --api-source /absolute/frozen/api --output /new/exclusive/output` from an installed frozen Chat checkout. It reuses the owned fleet runtime with two HTTP API processes, one control process, two Chat processes sharing PostgreSQL, and unchanged assessment workers and fixed allocations. Runtime owns process/container cleanup.

One fresh user's opening and original message use HTTP1 → Chat1. Dialogue delay is declared as three seconds before the message. After the decoded accepted event, the original observer disconnects. Before GET-only replay via HTTP0 → Chat0, PostgreSQL must still report the original attempt as GENERATING_TEXT and the two Chat `/internal/operations` admission-active values must be `[0, 1]`. Missing the boundary is NOT_EXERCISED/FAIL. These are actual counted admission permits, not a fabricated internal execution-map metric.

The proof requires exact API turn/run/job/attempt/turn/client-message identity, one original accepted event, one terminal event bound to the API marker, one exact canonical NORMAL row with a SHA-256, one started and completed dialogue-provider call, completed end, history/canonical/global inventory audits, and zero final process resource gauges including API relay bytes. The initial disconnected wire observation is retained. Replay never falls back to POST.

The asynchronous case deadline is 90 seconds. HTTP calls use a 15-second timeout; existing read-only database helpers retain their query deadlines. There is no live draft fanout, process-loss, throughput, or fixed-CPU claim. The original artifact directory is exclusive; any unsuccessful case remains a failure report.
