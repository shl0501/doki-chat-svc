# Paired Chat/API process-owned transport smoke

Two isolated runs exercised the actual API and Chat HTTP applications, PostgreSQL, canonical history audit and lifecycle cleanup. Providers were synthetic; no vendor, voice or iOS qualification. Both runs used normal-10: 10 logical calls, 3 active actors, 0.15 TPS and an 80-second dispatch window. This is not 10 or 1,000 sustained SSE connections.

Baseline uses both feature flags OFF; candidate enables Chat process-owned generation and API bounded relay together. Both passed the harness canonical audit with zero request failures and zero scheduled misses. This is one run per variant on a shared development host, so the latency values are descriptive, not evidence of a performance improvement.

```json
{
  "baseline": {
    "chat_commit": "2d9e6cdea87c3a6de5a95e24c585ff5d1a21de22",
    "api_commit": "9471684c7a000ca91c295c22194bc070566749da",
    "duration": 80.0,
    "started": 12,
    "misses": 0,
    "failures": 0,
    "message_p95_ms": 718.256,
    "end_p95_ms": 1231.916,
    "cleanup": {
      "owned_container_removed": true,
      "archive_exit_code": 0,
      "processes_exited": true,
      "errors": []
    }
  },
  "candidate": {
    "chat_commit": "2d9e6cdea87c3a6de5a95e24c585ff5d1a21de22",
    "api_commit": "9471684c7a000ca91c295c22194bc070566749da",
    "duration": 80.0,
    "started": 12,
    "misses": 0,
    "failures": 0,
    "message_p95_ms": 715.123,
    "end_p95_ms": 623.987,
    "cleanup": {
      "owned_container_removed": true,
      "archive_exit_code": 0,
      "processes_exited": true,
      "errors": []
    }
  }
}
```

Private full artifacts remain in the corresponding `/private/tmp/rqc-concurrency-{baseline,paired}-normal10-20260910` directories. The manifests identify exact source revisions and profile settings. Each owned container and process exited successfully. No existing developer stack was touched.

Outstanding: real blocked-write behavior across both product TCP hops, repeatable 0/1/10/50% slow cohorts, 25–1,000 actual SSE capacity, per-PID operating limits, replica loss/drain and real iOS/voice gates. Earlier normal1000-03 FAIL remains unchanged.
