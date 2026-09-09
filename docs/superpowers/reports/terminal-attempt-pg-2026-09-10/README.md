# PostgreSQL terminal-attempt fence regression

**24 tests passed in 13.14 seconds.** The saved pytest log confirms that result with no failure or skip summary. The coordinator identifies the executed frozen Chat source as `1bcd6ea5a5071535e5d68872c3f7a3f494ebd647`; the quiet log itself does not embed the command or source SHA. This independent review read the saved log and committed tests only, without rerunning PostgreSQL or starting services.

The selected files are `tests/test_assessment_admission_postgres.py` and `tests/test_opening_terminal_attempt_postgres.py`. Their 24 parameter-expanded cases cover assessment admission and the new terminal guards. The four terminal scenarios use real repository transitions: fail attempt 1, retry attempt 2, finish attempt 2 as READY or FAILED, then reject stale attempt 1. Same-attempt terminal idempotency remains valid after terminal lease removal. Opening READY preserves its exact dialogue; opening FAILED leaves it absent and neither creates an assessment reservation. The message test also retains the earlier check that stale failure cannot release a currently retried credit.

Before/after equality checks cover generation jobs/events, assessment credits/jobs, canonical dialogue, capacity counters and the run row. They do **not** snapshot all RUN_STATE delivery, producer, reservation or tombstone tables. This is focused durable fencing evidence, not a complete cross-feature or capacity qualification.

This later focused result is separate from the earlier full regression evidence at Chat `7339`; it must not be described as a new full-suite run at `1bcd`. The matched load trial's frozen source and FAIL outcomes are unchanged.

[Sanitized evidence JSON](evidence.json) records the raw log SHA-256, size, source attribution and scope. Original log: `/private/tmp/rqc-terminal-fence-pg-20260910.log`. No credentials, database identifiers or synthetic dialogue are copied into this report.
