# Fleet control routing audit

Read-only source review, with initial live counters supplied separately by Raman.
No routing, capacity, deployment or remote changes were made.

The capacity fixture fixes process-local upstream URLs:

- scripts/capacity/runtime.py:374 enumerates HTTP0, HTTP1, control and maps their
  indices modulo the Chat replica count. With two HTTP and two Chat processes,
  the assignments are Chat0, Chat1, Chat0.
- scripts/capacity/runtime.py:550 writes that mapping into each API child CHAT_URL.
- scripts/capacity/api_server.py:129 converts CHAT_URL to CHAT_SVC_BASE_URL.
- API app/services/character/chat_svc_lifecycle.py:173 builds requests using that
  base URL. chat_svc_events.py:116 delegates to the same bounded transport.

Therefore control-origin receipt claim/ACK/release/resolve, lifecycle submission
and completion claim/ACK/release, recovery, and v2 run-control reads all target
Chat0. HTTP-origin generation and REST use the Chat assigned to that HTTP process.
The fixture does not independently balance control requests over Chat replicas.

Raman's initial saved counters support actual routing: Chat0 ACK4,511/claim659,
Chat1 neither; generation openings500/500 and messages735/736; DB checkouts
28,624/13,465 with no errors at that sample. Setup also sent 1,000 POST/GET only to
Chat0, which confounds cumulative checkout comparisons. These counters demonstrate
routing and workload asymmetry, not causality for queue rejection or latency.

Deployment configuration is different: isolated deployments commit2b85b994
`deployments/dev/api-svc.yaml:42` uses `${infra.endpoints.chat}`. Terraform
`envs/prod/20-platform/outputs.tf:29` exports `chat.<namespace>:<port>`;
`modules/_base/fargate-service/discovery.tf:14` declares Cloud Map MULTIVALUE DNS,
with service registry attachment in `service.tf:88`. This is service discovery,
not a guarantee of per-request load balancing: DNS caching and pooled connections
can retain backend affinity. This source review does not inspect deployed state.

The smallest future controlled experiment is to flip only the control process's
Chat target from Chat0 to Chat1, preserving workload, source revisions, all budgets,
and HTTP-to-Chat routing. Compare time-windowed control request counts, DB checkout
counts/waits, bounded-call queue waits/rejections and generation latency, excluding
setup or reporting it separately. Whether asymmetry follows control traffic is an
experimental result, not assumed here. A subsequent balanced control-hop experiment
should be distinct from SSE connection affinity; adding a routing component or
altering connection reuse changes the experiment and must be reported explicitly.
