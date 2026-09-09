# Fleet high-100 role-source adjudication

The original `/private/tmp/rqc-fleet-high100-20260910/results/high-100/report.json` remains FAIL and unchanged. Its only operational errors were six absent durable-consumer event sources on the two HTTP-only API processes. HTTP processes intentionally do not run those consumers.

Fix `972a140e` requires stream and observer telemetry from every HTTP process, and completion, execution-budget, and finalization telemetry independently from the control process. Missing control sources cannot be supplied by HTTP event aggregation. The regression reproduced all six false errors before the fix; negative tests remove each required HTTP/control source. Fifty focused tests passed.

Separate evidence is at `/private/tmp/rqc-fleet-high100-role-adjudication-20260910/adjudication.json`. It anchors the original report and every telemetry file by SHA-256. Re-evaluation uses each captured owned PID/instance through its exact report health written count; two preflight records for each worker's distinct preflight process and post-report records are excluded. The corrected operational gate passes with zero errors. This is an offline operational-gate adjudication, not a live rerun or an overwrite of the original result.

The original clip snapshot did not expose `relay_retained_bytes`; no retroactive byte-specific proof is claimed. The final HTTP drain helper now rejects a nonzero or invalid value whenever this actual snapshot field is supplied.
