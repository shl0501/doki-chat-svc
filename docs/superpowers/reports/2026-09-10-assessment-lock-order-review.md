# Assessment lock order: source-only review

Reviewed Chat7339d998 while the next workload was live; no PG test, thread,
container, timeout or capacity change. No concrete reverse lock edge was found in
the normal admission/projection/release/end paths reviewed. SQL55P03 alone does
not identify the blocked relation or prove a deadlock.

| Path | Acquisition order and references |
|---|---|
| New/retried message admission | Existing job if present, then run; generation trigger takes exact credit, assessment policy row, global/member/run/state counters. repository.py1187/1274/1335; migrations/sql/0020_assessment_counters.sql102–105,24–42. |
| Assessment enqueue/transfer | Caller already owns run; assessment_jobs insert trigger takes run, exact credit, policy and counters; producer/channel registration follows the insert. repository.py3641; 0020SQL152–156. |
| Assessment projection | Projection job, aggregate, run; cursor update trigger takes eligible credits ordered by turn, policy, counters; state channel/publication follows. repository.py2993–3011; assessment_projection.py206–216; 0020SQL166–175. |
| Failed generation release | Job, run, exact credit, policy, counters; failure event/state publication remains in the transaction. 0020SQL102–116. |
| Abandon/end transition | Run update/CAS causes ordered credit release and policy/counters before state publication. repository.py3555/3588; lifecycle.py667. |
| State ACK | Channel, state event, delivery reservation/counter; does not wait for run or assessment policy. run_state_delivery.py1–5, run_events.py ACK implementation. |
| Backfill | One run, one exact credit, then policy/counters; bounded one-credit invocation. 0020SQL70–85. |

Lifecycle acceptance enrolls the producer and reserves lifecycle capacity, but
explicitly returns before executing the transition; advancement is a separate
transaction (lifecycle.py260–263). This prevents treating those two phases as one
reverse assessment-policy acquisition path.

There is a concrete serialization boundary: the assessment policy SELECT FOR
UPDATE remains held until the transaction commits. Admission retains it through
accepted-event state enrollment/reservations and event insertion; projection retains
it through state publication and projection-job completion SQL. No provider call or
external network wait occurs in these transactions. The source demonstrates that
these tails extend the critical section; it does not measure their duration or
establish them as the observed rejection cause.

The inherited lock_assessment_admission_policy(bounded=true) temporarily sets a
250ms lock timeout for new admission (0011_assessment_admission.sql29–36), then
restores the prior value. Thus admission can emit55P03 under that bound even where
general connection lock_timeout is500ms. Existing statement/lock budgets remain
unchanged. A future controlled diagnostic should capture the exact blocked SQL and
blocking transaction/lock relation before proposing a lock-order reproduction or
changing the transaction structure; no concrete inversion reproduction is warranted
from this source review alone.
