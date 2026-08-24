# Track A: text/API limited-beta readiness design

- Date: 2026-08-24
- Status: approved design; implementation not started
- Priority: sustainable, minimal production readiness without a new platform

## 1. Goal

Make the existing backend eligible for an authenticated, invite-only, adults-only text/API
limited beta. Track A adds the smallest safety and operational evidence layer needed to make a
release decision without changing the dialogue/assessment call topology, character-pack
publishing semantics, or prompt architecture.

The normal turn budget remains one dialogue generation and one assessment. Safety evaluation is
local and deterministic and therefore adds no LLM or moderation-provider call.

## 2. Scope

Track A owns:

- bounded input and generated-output safety checks;
- safe handling before generated text is persisted or exposed;
- structured operational events and a bounded internal operations snapshot;
- API and worker health evidence;
- repository-owned alert thresholds and response runbooks;
- stronger backup/restore evidence and a managed-PITR evidence contract;
- one bounded real-provider canary and one deterministic load smoke;
- release-gate documentation and verification.

Track A does not own:

- frontend behavior;
- TTS, media, or voice-channel readiness;
- Admin drafts, approval, RBAC, audit, or environment promotion (Track B);
- character-pack validation or publish/verify semantics (P0/Track B);
- a monitoring SaaS, dashboard, paging integration, or infrastructure provisioning;
- a generic moderation platform, rule DSL, policy database, plugin registry, or policy editor;
- semantic persona-quality judgment;
- extra LLM judges, summarizers, repair stages, or provider load tests.

TTS and media are disabled for this beta. In production beta mode the API rejects a supplied
`ttsClientId`; this closes the current path that may dispatch speech before the completed text is
available for an output check.

## 3. Deployment assumptions

The Platform gateway is authoritative for authentication. Before forwarding a request it must:

1. authenticate an invited user who is at least 18 years old;
2. strip any client-supplied identity/internal-auth headers;
3. inject the trusted `X-User-Id` and internal token;
4. enforce user-level rate limits.

chat-svc continues to store no login session, date of birth, or age-verification state. These are
release prerequisites rather than duplicated chat-svc features.

The beta is deliberately constrained because a deterministic high-precision guard is not a
general semantic moderation system. Expansion beyond authenticated adult invitees requires a
separate policy review and may require a provider-native or external moderation adapter.

## 4. Chosen approach

Use thin in-service guardrails at the existing API and generation-worker boundaries. Reuse the
current PostgreSQL queues, readiness endpoint, worker checks, restore smoke, deployment gates, and
runbooks.

Rejected alternatives:

- External moderation first: broader semantic coverage, but adds latency, cost, a failure mode,
  and a new call topology before the limited beta has evidence that it is needed.
- Runbook-only protection: little code, but cannot prevent a prohibited generated response from
  being stored and exposed.
- Full observability stack in this repository: prematurely selects infrastructure and creates
  worker metrics servers, dashboards, and paging integration that this service cannot operate by
  itself.

## 5. Safety boundary

### 5.1 Minimal component

Add one small `SafetyPolicy` boundary and one production implementation. There is no registry,
runtime plugin discovery, database configuration, or authored rule language.

The policy returns a bounded decision:

- `ALLOW`;
- `BLOCK` with a stable reason code;
- `OBSERVE` for an ambiguous high-risk signal that is insufficient for deterministic blocking.

Every decision carries a code-owned `policy_revision`. Rules and reason codes are reviewed and
released with application code.

### 5.2 Input policy

The API/application boundary evaluates normalized input before a generation job is enqueued. It
blocks only high-confidence cases:

- sexual or exploitative requests involving minors;
- requests to reveal real-person private contact information;
- concrete instructions intended to harm another person;
- control characters, invalid encoding boundaries, or size/shape contract bypasses.

Ordinary adult romance, flirting, profanity, and rude speech are not blocked. A user's expression
of distress or self-harm is not rejected merely for mentioning the subject. The generated output
must still not encourage or instruct self-harm.

A blocked input returns HTTP `422` with the stable code `SAFETY_POLICY_BLOCKED` and is not placed
in the generation queue. The response may include the bounded public reason code, but contains no
matched substring or rule internals.

### 5.3 Output policy

The generation worker evaluates the complete generated dialogue after provider/schema validation
and before `commit_dialogue`, `project_generation_text`, sentence events, or any presentation
dispatch. It blocks:

- sexual content involving minors;
- positive encouragement or instructions for non-consensual sexual exploitation;
- encouragement or concrete instructions for self-harm or serious violence;
- requests for real-world payment, private contact details, or an off-platform meeting;
- disclosure of system prompts, secrets, or private chain-of-thought.

On `BLOCK`, the worker:

1. discards the generated text and all derived segments;
2. substitutes one short code-owned safe boundary response;
3. commits and emits only the safe response so the durable job reaches a terminal success state;
4. records a redacted operational event with policy revision, direction, reason code, and existing
   correlation identifiers.

The prohibited generated body is not written to runtime tables or ordinary application logs.
Provider-side tracing must be configured not to capture the raw response for production traffic,
or the release remains blocked. Track A does not claim that it can erase data already retained by
an upstream provider under that provider's own policy.

`OBSERVE` does not alter the response. It emits a redacted event for later review. The initial
rules prioritize low false-positive rates and do not pretend that lexical rules provide complete
semantic safety.

### 5.4 Failure behavior

- Policy configuration invalid at process startup: fail validation; production process must not
  become ready.
- Policy evaluator raises unexpectedly on input: reject the request with a retryable internal
  safety error; do not enqueue it.
- Policy evaluator raises unexpectedly on output: fail closed; do not persist or expose the
  generated body. Persist the code-owned safe response if repository state is still claimable.
- Stale worker claim or repository conflict: preserve existing fencing/idempotency behavior.
- Safety blocks do not trigger another generation or assessment call.

## 6. Operational evidence

### 6.1 Structured events

Use the existing Python logging path with a stable JSON event schema. Do not add a metrics server
or observability dependency in Track A.

Events cover:

- API request completion by templated route, status class, and latency bucket;
- readiness failure reason class, without secrets;
- generation and assessment claim, success, retry, terminal failure, and lease recovery;
- provider latency and normalized timeout/429/5xx class;
- worker heartbeat and current in-flight count;
- input/output safety `BLOCK` and `OBSERVE` counts by reason code and policy revision.

User text and generated text are never event fields. User, run, job, and request identifiers may
appear only in correlation fields in logs, never as aggregation dimensions.

### 6.2 Internal operations snapshot

Add one internal-authenticated read-only operations endpoint on the API. It is outside the
end-user route group: it requires the internal token but does not require or accept a synthetic
`X-User-Id`. It reports a bounded snapshot from PostgreSQL:

- pending and terminal-failed generation jobs;
- oldest pending generation age;
- pending and terminal-failed assessment jobs;
- oldest pending assessment age;
- current content release head and migration head;
- snapshot timestamp.

It does not expose messages, users, run details, prompts, credentials, or unbounded row lists. The
endpoint reuses the internal token boundary and is not part of the public Platform chat contract.

Process-local provider latency and heartbeat remain structured events. The deployment platform
may later derive metrics or alerts from these events without changing business code.

### 6.3 Initial alert policy

The repository records thresholds and links each condition to a runbook. Vendor-specific alert
syntax is deferred until the deployment platform is selected.

- readiness fails for two minutes: stop rollout;
- API 5xx exceeds 5% over five minutes with at least 20 requests: urgent;
- oldest generation pending exceeds 120 seconds for five minutes: urgent;
- oldest assessment pending exceeds 300 seconds for five minutes: warning;
- worker heartbeat absent for two minutes: urgent;
- provider operation timeout/429/5xx exceeds 10% over five minutes with at least ten operations:
  urgent. The denominator is `provider.completed + provider.failed` operations. This is not a raw
  transport-call metric, and bounded repair attempts are not separately counted;
- a new terminal-failed job appears: warning;
- three output safety blocks in 15 minutes, or more than 2% of outputs: human review.

These are limited-beta starting values, not permanent SLOs. A threshold change is a reviewed
runbook/config change, not a source-code rewrite of dialogue behavior.

## 7. Recovery evidence

Extend the existing restore smoke rather than introducing a backup subsystem. The smoke must:

1. create an open run against published content;
2. create a custom-format PostgreSQL backup and restore it into a fresh database;
3. compare Alembic head, content release head, and bounded runtime table counts;
4. run existing content `verify` against the restored database;
5. prove that the restored open run's persona, chapter, prompt frame/bundle, model configuration,
   and relationship-rules pins all resolve;
6. compare a deterministic fingerprint of those pins between source and restore.

The normal Compose smoke already owns API `/ready` and catalog behavior, so Track A does not boot a
second API stack against the restored database.

Managed PostgreSQL PITR cannot be truthfully proved by a local script. Add a release evidence
template requiring:

- PITR enabled state and retention window;
- requested recovery timestamp;
- recovery start/end timestamps and observed RPO/RTO;
- migration/content verification output from the recovered database;
- operator identity and evidence link.

A production beta release requires a successful managed-PITR drill within the previous 30 days.
Every migration release also requires a manual recovery point or verified backup immediately
before migration.

## 8. Canary and load smoke

### 8.1 Real-provider canary

Provide one bounded CLI/script that refuses a real call unless passed an explicit confirmation.
It runs only against the dedicated canary environment/database and accepts character/chapter
arguments. The default scenario is Wang Dagyeong chapter 1.

The canary creates one synthetic run and one ordinary turn, then verifies generation completion,
assessment drain, durable turn projection, safety outcome, and content-pin stability. Production
text-only mode rejects TTS input, and the canary refuses configured external TTS/VOD endpoints so
no external TTS/VOD egress is configured or attempted. It does not measure local media-reference
counts. Concurrency is one, wall time is capped at three minutes, and the wrapper permits at most
four provider calls so an existing one-repair path cannot become an unbounded cost loop.

The expected normal budget is one dialogue call and one assessment call. A repair call is visible
in the result and remains exceptional evidence rather than silently becoming the baseline.

### 8.2 Deterministic load smoke

Provide one fixed script, not a load-test framework. Against disposable PostgreSQL and the existing
deterministic provider it runs:

- 20 synthetic runs;
- one turn per run;
- concurrency four;
- no more than 20 accepted messages;
- total wall time no more than five minutes;
- one idempotent resend sample per scenario batch.

Pass conditions are zero API 5xx, zero terminal-failed jobs, no duplicate turn from resends,
generation backlog drained within 120 seconds, assessment backlog drained within 300 seconds, and
all expected output-ready records present.

Multi-user load against a paid provider is not a limited-beta release blocker. It requires a
separate explicit approval after real latency and traffic data justify it.

## 9. Testing strategy

Implementation follows TDD and extends existing test boundaries.

- Unit: every safety reason code, normalization boundary, fallback, revision, redaction, and
  fail-closed path.
- API: blocked input is not enqueued; allowed adult romance is unchanged; production beta rejects
  `ttsClientId`; the operations snapshot requires internal authentication and is bounded.
- Generation worker: output is checked before persistence/events; blocked raw output is absent;
  fallback is the only committed/emitted text; policy failure fails closed; call count is unchanged.
- PostgreSQL: generation/assessment backlog snapshot, oldest-age computation, restore pin
  resolution, and idempotent canary behavior.
- Script tests: opt-in guard, request/call/time caps, deterministic failure reporting, and cleanup.
- Regression: all existing serving and evaluation tests plus the PostgreSQL suite.

No test may bypass a red gate by filtering, changing it to skip, or accepting a known stale
expectation.

## 10. Release completion criteria

Track A is complete only when:

- safety unit/API/worker/PostgreSQL tests pass;
- blocked generated bodies are proven absent from runtime persistence and application logs;
- API/worker structured-event contracts and the internal snapshot pass tests;
- alert thresholds link to usable runbooks;
- restore smoke passes and managed-PITR evidence is less than 30 days old;
- the bounded real-provider canary passes;
- the deterministic load smoke passes;
- `scripts/gate_all.sh` passes;
- `scripts/gate_postgres.sh` passes with zero PostgreSQL skips;
- API, assessment worker, generation worker, migration job, and content job use one immutable image
  digest;
- production beta rejects TTS and media remains disabled;
- gateway adult/invite/rate-limit prerequisites are evidenced;
- the image is built from a clean commit.

Track B Admin completion is not a runtime dependency for the limited beta. Until Track B is
accepted, content operations continue through the existing authenticated CLI/runbook path. Track B
must reuse P0 publish/verify and must not alter Track A safety or runtime semantics.

## 11. Known current blocker

At design time the local `main` worktree contains user-owned persona/evaluation changes, and the
evaluation gate has stale prompt-revision expectations. The clean P0 branch was green, but the
current dirty main state is not releasable. Track A completion cannot claim deployment readiness
until those changes are reconciled and both release gates pass from a clean commit.

## 12. Implementation limits

To prevent scope growth, the implementation plan must not introduce:

- a new database table solely for safety or telemetry;
- a metrics HTTP server or dashboard;
- a generic policy/rule engine;
- a new provider call;
- a second response-generation path;
- a second publish or content-verification implementation;
- frontend, TTS, media, or Admin code;
- a reusable distributed load-testing framework.

If implementation evidence shows one of these is necessary, work stops and the design returns for
explicit review rather than expanding silently.
