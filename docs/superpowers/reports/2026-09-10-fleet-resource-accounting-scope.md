# Fixed fleet budgets: scope and replica-local limits

“Fixed budget” in the fleet fixture means selected aggregate DB/provider/generation
and API request limits. It does not mean every thread, waiter, buffer, process or
CPU resource is fixed. The table compares normal1000 with one HTTP/one Chat against
two HTTP/two Chat; both retain one API control process and seven assessment workers.
No runtime limits or archived reports were changed by this audit.

| Resource | Fleet1/1 total | Fleet2/2 total | Source / qualification |
|---|---:|---:|---|
| Chat general SQLAlchemy connections | 8 | 8 (4 each) | fleet_load.py:9–27, overflow0 |
| Chat inline DB executor workers / waiters | 8 / 8 | 8 / 8 | fleet_load.py:10,24 |
| Chat generation owners / admission waiters | 16 / 16 | 16 / 16 | fleet_load.py:12,25 |
| Chat provider concurrency / waiters | 16 / 16 | 16 / 16 | fleet_load.py:13,26; RPM/TPM also divided |
| Chat lifecycle executor workers / waiters | 2 / 8 | 4 / 16 | HTTP app.py:331–337, not apportioned; run_ready uses this runner at370 |
| Chat canonical-read workers / waiters | 2 / 8 | 4 / 16 | config.py:300–305, HTTP app.py:323; includes control-read route at1446 |
| Chat lifecycle background loops | 1 | 2 | HTTP app.py:366–370; one per process |
| Chat generation subscription process byte ceiling | 8MiB | 16MiB | generation_execution_owner.py:104; per-subscription64KiB/32frames and two subscribers per execution remain unchanged |
| API DB connections, HTTP + control | 8 + 6 | 8 + 6 | replica_fixture.py:29,54; overflow0 |
| API provider concurrency / waiters | 4 / 8 | 4 / 8 | replica_fixture.py:33; fleet_load.py:108; HTTP roles only, RPM/TPM divided |
| API request/preparing/active stream slots | 100 each | 100 each | replica_fixture.py:18–21 |
| API binding waiters / end observers | 32 / 128 | 32 / 128 | replica_fixture.py:20,22 |
| API stream HTTP connection ceiling | 100 | 100 | replica_fixture.py:23 |
| API stream idle keepalive ceiling | 20 | 40 | replica_fixture.py:92, min(20, per-process connections); within connection ceiling |
| API HTTP-role REST connections / lane slots | 16 / (4 short,4 history,8 finalization) | same | replica_fixture.py:24–27 |
| API HTTP-role REST waiters per lane | 32 | 32 | fleet_load.py:107, equally divided |
| API control REST connections / waiters per lane | 8 / 32 | 8 / 32 | one control process, replica_fixture.py:49; fleet_load.py:109 |
| API control execution slots / waiters | 4 / 4 | 4 / 4 | replica_fixture.py:53; fixed consumer task counts, HTTP roles have no durable consumers |
| API HTTP relay process byte ceilings | 8MiB | 8MiB | replica_fixture.py:31, divided; per-frame ceiling unchanged |
| API HTTP observation loops | 1 | 2 | one local observer loop per HTTP role; end-observer total remains128 |
| Diagnostic rings/caches, interpreter and HTTP server overhead | per process | more processes | e.g. API lifecycle/observer rings512 each; not aggregate-apportioned |

Chat executor counts above are submission limits, not extra independent database
connections. They ultimately contend for the same fixed Chat DB connection pool;
increasing their aggregate threads/waiters can change contention and CPU behavior
without increasing DB connections. Similarly, the Chat8MiB ceiling is an upper
bound; owner/subscriber limits can yield a lower reachable buffer total.

The manifest itself does not claim all resources fixed: runtime.py:384–408 records
selected allocations and explicitly says host CPU is unconstrained. The broad
module/doc shorthand “fixed-budget” must be interpreted through this table, not as
a fixed-CPU, fixed-thread, fixed-buffer or linear-scaling claim. Existing raw
artifacts retain their original wording; this document qualifies it rather than
rewriting historical evidence.

A matched future fleet1/1 versus2/2 comparison must report these multiplying limits
alongside fixed totals, use the same source revisions and offered workload, and
separate setup traffic and control-to-Chat routing. If an all-executor/all-buffer
fixed comparison is desired, that is a separate explicitly configured experiment,
not a description of the current fixture. No cap, role, deadline or behavior change
was made here.
