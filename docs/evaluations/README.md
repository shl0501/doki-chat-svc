# Evaluation documents moved

Evaluation ownership moved to the Backoffice repository under `eval-svc/` on 2026-09-08.

- Current migration and command status: Backoffice `eval-svc/MIGRATION.md`
- Preserved evaluation documents: Backoffice `eval-svc/docs/evaluations/`
- Byte-preserving historical source and evidence: Backoffice
  `eval-svc/archive/chat-eval-20260908/`
- Provenance: archive `MANIFEST.tsv`, source commit
  `2022dbcebf6061b102a608196f6c105a31da0731`

Chat continues to own runtime generation, assessment, finalization, content resolution, and
serving regression tests. Evaluation observations do not promote content; the existing
Backoffice authoring review and publication flow remains authoritative.

## Open requests to eval-svc

This repository records requests only. Execution lives in Backoffice `eval-svc/`.

### Golden v6.0.0 re-pin (requested 2026-09-15, chat-svc)

Chat-svc shipped Phase A of the affinity progression work
(`docs/specs/09-affinity-progression-vocab-v3-parallel-assessor-sdd-v1.md`), which changes what a
settlement judges and what an assessor may emit. The current golden sets predate all of it.

What changed:

- Settlement readiness moved from counts — 4 positive meaningful turns and 2 distinct positive
  reasons — to a single score: `affinity_score >= affinity_target`. Reason code
  `FAIL_RELATIONSHIP_READINESS_UNMET` is unchanged.
- Reason vocabulary grew from 13 to 22 codes (`relationship-rules-v3`; the 13 earlier codes are
  byte-identical inside it) and the assessor response schema is now `turn-assessment-v2`.
- Frame `split-frame-r5-v30` and new bundle revisions for the 15 gated chapters.
- The 15 gated chapter definitions publish `runtime.gate.affinity`: targets 50 / 50 / 55 for
  chapters 1–3, chapter-1 category weights 1.2 / 1.2 / 1.0 / 0.8 / 0.6, character coefficients
  still 1.0.

The request: re-pin the golden set at v6.0.0 and re-run baseline and candidate under the new
metric catalog. PASS scenarios must stay PASS and FAIL scenarios must stay FAIL. On the five real
chapter-1 sessions used to calibrate the score, the published weights put the target-50 crossing
between turns 6 and 9, so a candidate whose passes cluster outside that band is a signal, not
noise.

Two notes for whoever picks this up:

- The chat-svc half of that version move shipped on 2026-09-16, ahead of the re-pin. The 15 gated
  chapter definitions now pin `affinity-settlement-rules-v1` and `affinity-metrics-v6`; the ch2 and
  ch3 strings (`first-date-*`, `some-date-*`) collapsed into the same pair, since all three
  chapters are judged by the one affinity score table. PRD §9.1.2 asks for the metric catalog
  version, the judge rule set version, and the golden version to move together, and the golden
  side is the half this repository cannot publish. Details and the resulting mismatch window:
  [golden-v6-repin-request.md](golden-v6-repin-request.md).
- Contracts without an affinity gate — archived definitions and the golden v5 fixtures — keep the
  old 4/2 judgment, and their decision digests are byte-identical to before the gate existed. Golden
  v5 regressions stay valid as historical baselines.
