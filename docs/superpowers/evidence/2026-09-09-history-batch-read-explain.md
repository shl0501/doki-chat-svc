# History batch read EXPLAIN evidence — 2026-09-09

This evidence was generated against the disposable `chatall` PostgreSQL database via `.venv/bin/python /private/tmp/durable-lifecycle-20260909/run-tests.py chatall ...`.

It measures fixture query plans for 20 fixed canonical generation references while varying historical READY jobs/events in one run. These timings are local fixture measurements and are not production latency claims.

Finding: with 10,000 historical jobs/events on the requested run, both queries returned 20 rows and used VALUES-driven index probes into `generation_jobs` and `generation_events`; no full run-history scan appeared in that long-history plan. With only 200 rows in the relation, PostgreSQL chose a small sequential scan for the metadata job join, so the 200-row case is recorded as tiny-table planner behavior rather than bounded-history proof.

## 200 historical READY jobs/events on one run

Requested references: 20
Metadata rows returned: 20
Payload rows returned: 20

| Query | Top actual rows | Planning ms | Execution ms | First buffer lines |
| --- | ---: | ---: | ---: | --- |
| metadata | 20 | 0.136 | 0.164 | `Buffers: shared hit=47<br>Buffers: shared hit=47<br>Buffers: shared hit=7` |
| payload | 20 | 0.126 | 0.156 | `Buffers: shared hit=113<br>Buffers: shared hit=113<br>Buffers: shared hit=73` |

Access evidence:

- metadata: ->  Values Scan on "*VALUES*"  (cost=0.00..0.25 rows=20 width=68) (actual time=0.002..0.006 rows=20 loops=1); ->  Index Scan using idx_chapter_runs_owner on chapter_runs  (cost=0.14..8.16 rows=1 width=32) (actual time=0.005..0.005 rows=1 loops=1); Index Cond: (user_id = 'history-owner'::text); ->  Index Scan using idx_generation_events_terminal on generation_events  (cost=0.14..8.17 rows=1 width=80) (actual time=0.001..0.001 rows=1 loops=20); Index Cond: (job_id = generation_jobs.job_id)
- payload: ->  Values Scan on "*VALUES*"  (cost=0.00..0.25 rows=20 width=68) (actual time=0.001..0.006 rows=20 loops=1); ->  Index Scan using idx_chapter_runs_owner on chapter_runs  (cost=0.14..8.16 rows=1 width=32) (actual time=0.004..0.004 rows=1 loops=1); Index Cond: (user_id = 'history-owner'::text); ->  Index Scan using uq_generation_jobs_client_message on generation_jobs  (cost=0.27..4.50 rows=1 width=200) (actual time=0.004..0.004 rows=1 loops=20); Index Cond: (client_message_id = "*VALUES*".column3); ->  Index Scan using idx_generation_events_terminal on generation_events  (cost=0.14..8.17 rows=1 width=80) (actual time=0.001..0.001 rows=1 loops=20); Index Cond: (job_id = generation_jobs.job_id)

Metadata EXPLAIN:

```text
Sort  (cost=186.99..187.04 rows=20 width=185) (actual time=0.129..0.131 rows=20 loops=1)
  Sort Key: "*VALUES*".column1
  Sort Method: quicksort  Memory: 27kB
  Buffers: shared hit=47
  ->  Nested Loop Left Join  (cost=8.92..186.56 rows=20 width=185) (actual time=0.059..0.121 rows=20 loops=1)
        Buffers: shared hit=47
        ->  Hash Right Join  (cost=8.78..22.11 rows=20 width=168) (actual time=0.033..0.061 rows=20 loops=1)
              Hash Cond: ((generation_jobs.run_id = chapter_runs.id) AND (generation_jobs.client_message_id = "*VALUES*".column3))
              Buffers: shared hit=7
              ->  Seq Scan on generation_jobs  (cost=0.00..11.90 rows=190 width=196) (actual time=0.003..0.014 rows=200 loops=1)
                    Buffers: shared hit=5
              ->  Hash  (cost=8.48..8.48 rows=20 width=68) (actual time=0.025..0.025 rows=20 loops=1)
                    Buckets: 1024  Batches: 1  Memory Usage: 10kB
                    Buffers: shared hit=2
                    ->  Hash Left Join  (cost=8.17..8.48 rows=20 width=68) (actual time=0.013..0.021 rows=20 loops=1)
                          Hash Cond: ("*VALUES*".column2 = chapter_runs.id)
                          Buffers: shared hit=2
                          ->  Values Scan on "*VALUES*"  (cost=0.00..0.25 rows=20 width=68) (actual time=0.002..0.006 rows=20 loops=1)
                          ->  Hash  (cost=8.16..8.16 rows=1 width=32) (actual time=0.008..0.008 rows=1 loops=1)
                                Buckets: 1024  Batches: 1  Memory Usage: 9kB
                                Buffers: shared hit=2
                                ->  Index Scan using idx_chapter_runs_owner on chapter_runs  (cost=0.14..8.16 rows=1 width=32) (actual time=0.005..0.005 rows=1 loops=1)
                                      Index Cond: (user_id = 'history-owner'::text)
                                      Buffers: shared hit=2
        ->  Limit  (cost=0.14..8.17 rows=1 width=80) (actual time=0.001..0.001 rows=1 loops=20)
              Buffers: shared hit=40
              ->  Index Scan using idx_generation_events_terminal on generation_events  (cost=0.14..8.17 rows=1 width=80) (actual time=0.001..0.001 rows=1 loops=20)
                    Index Cond: (job_id = generation_jobs.job_id)
                    Filter: (((payload ->> 'attempt'::text))::integer = generation_jobs.attempts)
                    Buffers: shared hit=40
Planning:
  Buffers: shared hit=4
Planning Time: 0.136 ms
Execution Time: 0.164 ms
```

Payload EXPLAIN:

```text
Sort  (cost=21.19..21.19 rows=1 width=284) (actual time=0.128..0.129 rows=20 loops=1)
  Sort Key: "*VALUES*".column1
  Sort Method: quicksort  Memory: 31kB
  Buffers: shared hit=113
  ->  Nested Loop Left Join  (cost=8.59..21.18 rows=1 width=284) (actual time=0.026..0.122 rows=20 loops=1)
        Buffers: shared hit=113
        ->  Nested Loop Left Join  (cost=8.44..12.99 rows=1 width=204) (actual time=0.021..0.098 rows=20 loops=1)
              Join Filter: (generation_jobs.run_id = chapter_runs.id)
              Buffers: shared hit=73
              ->  Hash Join  (cost=8.17..8.48 rows=1 width=68) (actual time=0.012..0.020 rows=20 loops=1)
                    Hash Cond: ("*VALUES*".column2 = chapter_runs.id)
                    Buffers: shared hit=2
                    ->  Values Scan on "*VALUES*"  (cost=0.00..0.25 rows=20 width=68) (actual time=0.001..0.006 rows=20 loops=1)
                    ->  Hash  (cost=8.16..8.16 rows=1 width=32) (actual time=0.007..0.007 rows=1 loops=1)
                          Buckets: 1024  Batches: 1  Memory Usage: 9kB
                          Buffers: shared hit=2
                          ->  Index Scan using idx_chapter_runs_owner on chapter_runs  (cost=0.14..8.16 rows=1 width=32) (actual time=0.004..0.004 rows=1 loops=1)
                                Index Cond: (user_id = 'history-owner'::text)
                                Buffers: shared hit=2
              ->  Index Scan using uq_generation_jobs_client_message on generation_jobs  (cost=0.27..4.50 rows=1 width=200) (actual time=0.004..0.004 rows=1 loops=20)
                    Index Cond: (client_message_id = "*VALUES*".column3)
                    Buffers: shared hit=71
        ->  Limit  (cost=0.14..8.17 rows=1 width=80) (actual time=0.001..0.001 rows=1 loops=20)
              Buffers: shared hit=40
              ->  Index Scan using idx_generation_events_terminal on generation_events  (cost=0.14..8.17 rows=1 width=80) (actual time=0.001..0.001 rows=1 loops=20)
                    Index Cond: (job_id = generation_jobs.job_id)
                    Filter: (((payload ->> 'attempt'::text))::integer = generation_jobs.attempts)
                    Buffers: shared hit=40
Planning:
  Buffers: shared hit=4
Planning Time: 0.126 ms
Execution Time: 0.156 ms
```

## 10000 historical READY jobs/events on one run

Requested references: 20
Metadata rows returned: 20
Payload rows returned: 20

| Query | Top actual rows | Planning ms | Execution ms | First buffer lines |
| --- | ---: | ---: | ---: | --- |
| metadata | 20 | 0.159 | 0.160 | `Buffers: shared hit=122<br>Buffers: shared hit=122<br>Buffers: shared hit=62` |
| payload | 20 | 0.150 | 0.136 | `Buffers: shared hit=122<br>Buffers: shared hit=122<br>Buffers: shared hit=62` |

Access evidence:

- metadata: ->  Values Scan on "*VALUES*"  (cost=0.00..0.25 rows=20 width=68) (actual time=0.002..0.011 rows=20 loops=1); ->  Index Scan using idx_chapter_runs_owner on chapter_runs  (cost=0.14..8.16 rows=1 width=32) (actual time=0.010..0.010 rows=1 loops=1); Index Cond: (user_id = 'history-owner'::text); ->  Index Scan using uq_generation_jobs_client_message on generation_jobs  (cost=0.28..8.30 rows=1 width=196) (actual time=0.002..0.002 rows=1 loops=20); Index Cond: ((run_id = chapter_runs.id) AND (client_message_id = "*VALUES*".column3)); ->  Index Scan using idx_generation_events_terminal on generation_events  (cost=0.28..8.31 rows=1 width=80) (actual time=0.002..0.002 rows=1 loops=20); Index Cond: (job_id = generation_jobs.job_id)
- payload: ->  Values Scan on "*VALUES*"  (cost=0.00..0.25 rows=20 width=68) (actual time=0.001..0.010 rows=20 loops=1); ->  Index Scan using idx_chapter_runs_owner on chapter_runs  (cost=0.14..8.16 rows=1 width=32) (actual time=0.010..0.011 rows=1 loops=1); Index Cond: (user_id = 'history-owner'::text); ->  Index Scan using uq_generation_jobs_client_message on generation_jobs  (cost=0.28..8.30 rows=1 width=200) (actual time=0.001..0.001 rows=1 loops=20); Index Cond: ((run_id = chapter_runs.id) AND (client_message_id = "*VALUES*".column3)); ->  Index Scan using idx_generation_events_terminal on generation_events  (cost=0.28..8.31 rows=1 width=80) (actual time=0.001..0.001 rows=1 loops=20); Index Cond: (job_id = generation_jobs.job_id)

Metadata EXPLAIN:

```text
Sort  (cost=342.16..342.21 rows=20 width=185) (actual time=0.127..0.128 rows=20 loops=1)
  Sort Key: "*VALUES*".column1
  Sort Method: quicksort  Memory: 27kB
  Buffers: shared hit=122
  ->  Nested Loop Left Join  (cost=8.74..341.73 rows=20 width=185) (actual time=0.039..0.121 rows=20 loops=1)
        Buffers: shared hit=122
        ->  Nested Loop Left Join  (cost=8.46..174.53 rows=20 width=168) (actual time=0.026..0.069 rows=20 loops=1)
              Buffers: shared hit=62
              ->  Hash Left Join  (cost=8.17..8.48 rows=20 width=68) (actual time=0.018..0.030 rows=20 loops=1)
                    Hash Cond: ("*VALUES*".column2 = chapter_runs.id)
                    Buffers: shared hit=2
                    ->  Values Scan on "*VALUES*"  (cost=0.00..0.25 rows=20 width=68) (actual time=0.002..0.011 rows=20 loops=1)
                    ->  Hash  (cost=8.16..8.16 rows=1 width=32) (actual time=0.014..0.014 rows=1 loops=1)
                          Buckets: 1024  Batches: 1  Memory Usage: 9kB
                          Buffers: shared hit=2
                          ->  Index Scan using idx_chapter_runs_owner on chapter_runs  (cost=0.14..8.16 rows=1 width=32) (actual time=0.010..0.010 rows=1 loops=1)
                                Index Cond: (user_id = 'history-owner'::text)
                                Buffers: shared hit=2
              ->  Index Scan using uq_generation_jobs_client_message on generation_jobs  (cost=0.28..8.30 rows=1 width=196) (actual time=0.002..0.002 rows=1 loops=20)
                    Index Cond: ((run_id = chapter_runs.id) AND (client_message_id = "*VALUES*".column3))
                    Buffers: shared hit=60
        ->  Limit  (cost=0.28..8.31 rows=1 width=80) (actual time=0.002..0.002 rows=1 loops=20)
              Buffers: shared hit=60
              ->  Index Scan using idx_generation_events_terminal on generation_events  (cost=0.28..8.31 rows=1 width=80) (actual time=0.002..0.002 rows=1 loops=20)
                    Index Cond: (job_id = generation_jobs.job_id)
                    Filter: (((payload ->> 'attempt'::text))::integer = generation_jobs.attempts)
                    Buffers: shared hit=60
Planning:
  Buffers: shared hit=4
Planning Time: 0.159 ms
Execution Time: 0.160 ms
```

Payload EXPLAIN:

```text
Sort  (cost=25.11..25.12 rows=1 width=284) (actual time=0.101..0.102 rows=20 loops=1)
  Sort Key: "*VALUES*".column1
  Sort Method: quicksort  Memory: 31kB
  Buffers: shared hit=122
  ->  Nested Loop Left Join  (cost=8.74..25.10 rows=1 width=284) (actual time=0.033..0.094 rows=20 loops=1)
        Buffers: shared hit=122
        ->  Nested Loop Left Join  (cost=8.46..16.78 rows=1 width=204) (actual time=0.025..0.063 rows=20 loops=1)
              Buffers: shared hit=62
              ->  Hash Join  (cost=8.17..8.48 rows=1 width=68) (actual time=0.018..0.029 rows=20 loops=1)
                    Hash Cond: ("*VALUES*".column2 = chapter_runs.id)
                    Buffers: shared hit=2
                    ->  Values Scan on "*VALUES*"  (cost=0.00..0.25 rows=20 width=68) (actual time=0.001..0.010 rows=20 loops=1)
                    ->  Hash  (cost=8.16..8.16 rows=1 width=32) (actual time=0.014..0.014 rows=1 loops=1)
                          Buckets: 1024  Batches: 1  Memory Usage: 9kB
                          Buffers: shared hit=2
                          ->  Index Scan using idx_chapter_runs_owner on chapter_runs  (cost=0.14..8.16 rows=1 width=32) (actual time=0.010..0.011 rows=1 loops=1)
                                Index Cond: (user_id = 'history-owner'::text)
                                Buffers: shared hit=2
              ->  Index Scan using uq_generation_jobs_client_message on generation_jobs  (cost=0.28..8.30 rows=1 width=200) (actual time=0.001..0.001 rows=1 loops=20)
                    Index Cond: ((run_id = chapter_runs.id) AND (client_message_id = "*VALUES*".column3))
                    Buffers: shared hit=60
        ->  Limit  (cost=0.28..8.31 rows=1 width=80) (actual time=0.001..0.001 rows=1 loops=20)
              Buffers: shared hit=60
              ->  Index Scan using idx_generation_events_terminal on generation_events  (cost=0.28..8.31 rows=1 width=80) (actual time=0.001..0.001 rows=1 loops=20)
                    Index Cond: (job_id = generation_jobs.job_id)
                    Filter: (((payload ->> 'attempt'::text))::integer = generation_jobs.attempts)
                    Buffers: shared hit=60
Planning:
  Buffers: shared hit=4
Planning Time: 0.150 ms
Execution Time: 0.136 ms
```
