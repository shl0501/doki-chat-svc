# Task 7 report: pinned Aggregate workers and operational checks

## Outcome

- Generation and assessment workers now build pipeline/persona state only from
  `PersistedRun.content`; worker code no longer reads current head, generic pointers,
  persona revisions, `resolve_quest*`, or content files.
- Both worker caches are keyed by character/chapter/generation-profile version IDs plus
  each carryover archive's digest.
- API/generation/assessment process wiring uses the Aggregate repository stack on one
  runtime engine. Presentation wiring constructs only the run repository and media clients.
- Dependency checks, readiness, provider canary, and canary reset use the baseline Aggregate
  tables and `runtime.run_content_snapshots`.

## RED / GREEN evidence

RED before implementation:

- The brief suite failed during collection because worker mains and readiness imported
  `PostgresContentSource`, whose removed generic tables (`content_definitions` and
  `content_pointers`) no longer exist.
- `test_pipeline_text_generator_builds_from_the_persisted_bundle_only` failed because
  `PipelineTextGenerator` still required `content_source`.
- `test_assessment_worker_builds_from_the_persisted_bundle_only` failed because
  `AssessmentWorker` still required `content_source`.

GREEN after implementation:

- Focused pinned-bundle tests passed after removing the source dependency and passing
  `content=` / `prior_archives=` to `PipelineFactory.make`.
- Final brief suite: `219 passed, 12 skipped` in 18.61s. The skips are PostgreSQL-gated
  tests; no local PostgreSQL fixture was enabled.
- Final scoped Ruff run: `All checks passed!`.
- `git diff --check` passed.

## No-current-head and corruption evidence

- Generation and assessment tests construct workers without any content source and assert
  that the exact stored bundle is passed to the pipeline factory.
- The cache test proves an unchanged three-version tuple reuses the pipeline after a
  conceptual head publish, while a changed carryover archive digest creates a new pipeline.
- Bundle/run identity and chapter-contract coherence are validated before provider calls.
  Invalid pinned content becomes `ContentReleaseInvalid`.
- Generation corruption is terminal after one attempt, records `retryable=false`, and emits
  no `provider.failed` event. Assessment corruption is marked failed immediately and likewise
  never enters provider telemetry/retry handling.

## Process wiring, readiness, and canary evidence

- Generation and assessment mains no longer import or construct `PostgresContentSource`.
- Presentation main does not construct a content repository/source.
- Worker dependency checks verify database/migration head, release head, non-empty character
  and chapter membership, and every `apiKeyEnv` named by model configs in head Generation
  Profiles.
- Readiness queries only release head and membership counts; it does not load Aggregate
  payloads or require provider credentials. Operational snapshot responses still own the
  existing `contentReleaseId` field.
- Provider canary uses pinned `content.ref` as its durable invariant. Reset verification uses
  migration `0001_initial_schema`, empty `runtime.run_content_snapshots`, and non-empty head
  release character/chapter memberships.

## Files changed

- Worker runtime and mains: generation, assessment, presentation.
- Operational paths: worker dependency check, readiness, provider canary, canary reset.
- API process assembly only (no Task 8 route/error mapping).
- Task 7 worker/readiness/canary/reset tests and this report.

## Database cleanup

No database was created, mutated, or dropped. The permitted disposable Task 7 database was
not needed. PostgreSQL-gated tests remained skipped.

## Concerns

- The skipped PostgreSQL tests should run in the later full gate with its controlled database
  fixture. No focused local database was created in this task.
- The existing Starlette/httpx deprecation warning remains unchanged and is unrelated to the
  Aggregate cutover.
