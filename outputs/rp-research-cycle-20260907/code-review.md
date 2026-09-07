# Independent review of the RP research pilot

Reviewed 2026-09-07. Scope: `arms.json`, `rubric.json`, `run_cycle.py`, `plan.json`, the research-method document, frozen dataset items, and the local provider adapter/release-gate code needed to check their claims. This review used offline JSON/hash checks and public primary research sources. It did not run the experiment, call a generation provider, access secret environment files, or mutate Langfuse. The live experiment was still progressing during review; this is not a final result-count or hosted-score reconciliation.

**Disposition: acceptable as an exploratory DEVELOPMENT pilot and a source of examples for human review. No P0/P1 defect or evidence of actor-label leakage was found. Keep `HOLD_RESEARCH_ONLY`; this run does not establish a quality winner, human-validated golden set, calibrated judge, or serving SSE behavior.**

## Findings

### P2 — Failed streams lose the partial output needed to audit failures

`run_cycle.py:275–279` retains deltas in memory, but the exception record at `311–318` contains only item identity, metadata, error class, and a literal call count. It loses received text, first-delta time, latency, delta count, and request hash. In `gemini_native.py`, `_require_normal_finish` runs after the provider text has been delivered to the callback; truncation or another abnormal finish can therefore produce a failed record after text was received.

The resulting error rate remains countable, but an errored item's already-received output cannot be reconstructed or reviewed. This matters if an arm produces longer replies and reaches the common 600-token cap more often. Report errors separately using the full planned denominator, and do not silently compare only successful survivors. For a future frozen runner, preserve the accumulated partial text, timing, request hash, and sanitized finish/status metadata on error, with an explicit incomplete-output status. Do not change or rerun this frozen experiment to retrofit those fields. At the reviewed snapshot, all inspected completed records were successful, so this was a coverage gap rather than observed loss.

### P2 — The execution fingerprint does not cover all code that determines the request and result

`run_cycle.py:176–182` verifies the dataset snapshot and runner bytes; `244–247` also validates the model config digest and minimal/600/no-retry settings. These are useful controls. However, the experiment does not record or validate the native adapter/factory, wire-conversion code, sentence counter, installed `google-genai`/Langfuse versions, or dependency lock digest. `gitHead` alone cannot recover dirty or untracked code; this working tree contains concurrent changes. The rubric is also outside the frozen plan's hashes, which matters when human or model scores are added later.

`requestHash` covers the abstract messages, not the actual native request envelope. The adapter's `TextAuthorCompletion.model` is assigned from `self._config.model`; it is not a captured provider-returned model version. Thus the artifacts establish the configured model alias, not an immutable remote model release.

The frozen messages remain recoverable and comparison inputs are intact. For subsequent cycles, fingerprint the small execution dependency set and relevant package versions; hash the exact scoring rubric with the review bundle; capture native config/wire hashes and provider model/version metadata when available. For this cycle, state the narrower provenance rather than implying full-environment reproducibility.

## Limits that constrain interpretation

- **Provider callback integrity is not HTTP SSE verification.** The callback only appends to a list, and the adapter constructs the final text by joining the same provider parts. `deltaTextEqualsCompletion` checks a useful internal invariant, but does not exercise the application service, SSE serialization, network flush, or client receipt. The parent's separate serving checks are the appropriate evidence for those properties. The research code does not alter serving.
- **`actorCalls` is a task counter, not independent network telemetry.** It is incremented before client construction and written as `1` in records. Inspection of the current adapter supports one `generate_content_stream` request, one SDK attempt (`max_retries + 1 == 1`), disabled automatic function calling, and no repair/reroll. Phrase the conclusion as one actor invocation under this configuration; do not treat the numeric field alone as proof of network request count.
- **The sample is 20 contexts built from 10 scenario templates.** Each selected template appears in two character/stage contexts; two generations per context do not create additional independent scenarios. The sample covers every character/stage cell, but category and history type are not crossed with every character or stage. It supports paired descriptive comparisons on these contexts, not isolated character/stage/category effects. Any uncertainty analysis should preserve repeated generations within context and acknowledge shared scenario families. New holdouts should split by family, as the document already recommends.
- **Scheduling is not a randomized blocked comparison.** `run` executes one named arm and the plan does not freeze interleaving, a randomization seed, per-request start timestamps, or a time-block analysis. Provider load, warm-up, and time can confound latency and potentially alias behavior. Do not interpret small latency differences causally. Future comparisons can randomize balanced arm order within context/time blocks while preserving the one-call actor limit.
- **This is next-response evaluation, not a generated conversation journey.** The 40 dataset items contain 20 EMPTY, 12 AUTHORED_OPENING, and 8 MESSAGES histories, counting the two repeats. There is no generated-response chain. Longitudinal idiolect, relationship transitions, and long-context persistence remain untested. `idiolect_across_turns` should be NA for this item-level view or explicitly evaluated through a separate grouped view; repeated samples are not consecutive turns.
- **No quality inference is available yet.** Sentence and character counts are descriptive measurements. Human labels, calibrated judge scores, held-out generalization, and human-reviewed golden semantics remain missing. The current draft/gate labels correctly say so. A blinded comparison must hide arm names, alternative prompts, model/score metadata, and the experiment hypothesis; the hosted raw traces themselves are unblinded. The parent is preparing a separate review bundle.

## Controls verified offline

- Recomputed `datasetItemsHash`, `armsHash`, `runnerSha256`, and the source corpus SHA-256; all matched `plan.json`.
- Reconstructed the original manifest rows from dataset items; the resulting hash matched `manifestHash`.
- Found 40 unique item IDs, 20 distinct case IDs, two repetitions per context, and all 20 character/stage cells. The source is DEVELOPMENT and selected cases have no generated-response dependency.
- Checked every frozen variant against baseline: the only message change is replacement of the intended `writer.spokenRegisterNorm` text; all non-system messages are identical. Successful inspected result request hashes matched their frozen arm messages.
- Actor requests contain the selected arm's messages only. `expectedOutput.behaviorContract` is stored separately and is not passed by the task; no literal expected-behavior string occurred in the frozen actor messages. This checks this path, not historical exposure of DEVELOPMENT examples during earlier prompt work.
- Confirmed current native config: `gemini-3.6-flash`, minimal thinking, 600 maximum output tokens, zero retries, no automatic function calls. No output editor or judge is invoked by this runner. Inspected completed outputs reported streaming and matching callback/final text.
- `open("x")`, the per-item duplicate guard, and final item-set checks protect against accidental local repeat execution and missing outcomes during normal use. Remote items are compared against local IDs, inputs, metadata, and expected outputs before generation. Hosted results still need final reconciliation by the experiment owner.
- The existing release gate requires human pairwise completion and matching calibrated judge identity, among other checks; this pilot does not call or bypass that gate.

## Research claim check

No core paper claim inspected exceeded its cited evidence. The applications are explicitly presented as product hypotheses, not proven effects of a new prompt sentence or linguistic terminology.

- [CoSER](https://arxiv.org/html/2502.09082v3) supports given-circumstance acting and literary character dialogue as a training/evaluation framework. Bibliographic precision: the initial work is 2025, while the linked v3 is dated January 2026.
- [When Instructions Multiply](https://aclanthology.org/2025.findings-emnlp.896/) supports degradation as simultaneous instructions increase on its text/code benchmarks. It does not establish that fewer instructions improve Korean RP; the document preserves that distinction.
- [RAIDEN](https://aclanthology.org/2025.coling-main.735/) supports dimension-targeted multi-turn dialogues and paired response evaluation. Importing its topic-progression preferences is correctly avoided.
- [PersonaEval, §4.4](https://arxiv.org/html/2508.10014v1) confirms human items were sampled from high-confidence DeepSeek-R1 errors. The document correctly avoids equating the resulting human/model percentages on different samples or treating speaker identification as validated RP quality scoring.
- [INLG 2025, §4.3 and Table 6](https://aclanthology.org/2025.inlg-main.2.pdf) supports the human study, cross-turn degradation, and the distinction between strong zero-shot pairwise preference and weaker zero-shot construct ratings on generated responses. Few-shot calibration improved overall-quality agreement, but did not make every dimension equally reliable. The document's transfer caveat is appropriate.
- [Persistent Personas?](https://aclanthology.org/2026.eacl-long.246/) supports extended-dialogue fidelity degradation and competition with task following; this pilot does not claim to measure those long-term effects.
- [Rethinking Role-Playing Evaluation](https://aclanthology.org/2026.sigdial-1.15/) supports character-name exposure effects on familiar-character benchmarks. The caveat about transfer to original characters is necessary and present.
- [PHASE-Tree, especially Appendix L.3](https://arxiv.org/html/2608.06975v1) supports multiple timescales of character state and explicitly describes the small PT/NR human subset comparison as descriptive. Its inference/update architecture is not smuggled into the serving actor.
- [Jones and Bergen's 2025 preprint](https://arxiv.org/abs/2503.23674) supports the limited claim about persona prompting and perceived humanness in its Turing-test setting. The cited PNAS publisher page blocked retrieval during this review, so the 2026 publication metadata was not independently confirmed here. The preprint supports the substantive claim without that link.

No runner or serving code was changed by this review. The two P2 findings are recommendations for the next version and limits on current evidence, not requests to invalidate or repeat this pilot.

## Supplemental review: blinded human collection bundle

Reviewed `prepare_review.py`, `blind-review.json`, and `human-review.html` after all three arms completed. Public bundle hash: `99bfe4f063af3e39bb0ca366f454299493b0096a0a046c6a06c5bfc726c34a00`. The supplement used independent Python provenance checks and executed the generated inline JavaScript in Node with an in-memory DOM/storage/download harness. It did not submit labels, open a real rater's storage, run an upload, or call a remote API. The original collection findings below were subsequently fixed and independently retested; their resolution is documented at the end of this review.

### Resolved P1 — Shared browser storage could reattribute one person's labels to another

In the reviewed `prepare_review.py:123–130`, the local-storage key includes the bundle hash but no reviewer identity. The form loads every stored answer immediately, and export rewrites `reviewerId` on every saved record to the currently entered reviewer name. This can contaminate supposedly independent overlapping reviews and fabricate their provenance.

Reproduced offline against the generated HTML: reviewer A selected A, scored it 3, and entered a reason. A fresh app instance sharing the same storage prefilled that choice and reason. Entering reviewer B's identifier and exporting produced the same choice/score/reason with `reviewerId: reviewer-B`. No separate judgment by B was needed.

Namespace storage and saved records by a fixed reviewer identity, prevent silent identity changes from relabeling existing answers, and load only that reviewer's answers. Alternatively, separate reviewer browser profiles can mitigate the current behavior, but the form must make that constraint explicit and still preserve each record's original attribution. No real human labels existed at review time, so there is no evidence that human data has already been corrupted.

### Resolved P2 — Dimension-only judgments were silently omitted from export

Export applies `Object.values(saved).filter(r => r.choice)`. A reviewer can enter valid naturalness scores and a reason while leaving pairwise preference blank; the form saves those values locally, but they disappear from the downloaded label file. The offline harness reproduced this using a score of 2 and a distinct reason on a second pair.

Either export every record with an actual judgment (choice, either score, or reason), retaining `choice: null`, or require a pairwise choice with an explicit validation message before considering the record complete. Preserve the distinction between a missing preference and `UNSURE`. This is especially relevant if dimension scores will later calibrate a judge independently of preference labels.

### Blinding and provenance checks passed

- All 80 pair IDs are unique: 40 baseline/plain comparisons and 40 plain/linguistic comparisons. Every A/B response matches the exact result `text` and `completion.text`, with a request hash matching that arm's frozen messages. All referenced records were successful.
- For every pair, the displayed canonical character/relationship/scene slice is identical between its two arms and matches the frozen source. Displayed non-system messages, including authored assistant history and the current user turn, are also exactly identical. The UI identifies assistant messages as the character and user messages as the partner.
- The HTML's embedded data parses to exactly `blind-review.json`. Its exported bundle hash matches the independently recomputed public hash. All `humanLabels` fields remain null.
- The public pair schema exposes no arm mapping, result/request metadata, automatic scores, or variable `SPOKEN_KOREAN` directive. The string `baseline` appears only inside unchanged persona habit identifiers such as `sera_expr_baseline`; those occurrences do not disclose experiment assignment. Character names are intentionally available for contextual quality assessment, so this is not the separate anonymous-character-identification test described in the research plan.
- Rendering uses `textContent`, and embedded JSON escapes `<`; the supplied content is not inserted as executable markup. The generated JavaScript executes in the offline harness, renders both responses, navigates, and produces parseable JSON downloads with the matching bundle hash. No network operation occurs in the form. This was a functional script check, not a browser layout or accessibility audit.
- A/B orientation is randomized but not exactly counterbalanced: baseline is A in 22/40 first-comparison pairs; linguistic is A in 24/40 second-comparison pairs. Record this modest imbalance when assessing order bias. For later datasets, explicit balanced orientation is preferable.
- The same plain-arm response participates in both comparisons, so 80 pairs are not 80 independent cases. Repeated recognizable answers can also reveal the shared condition to a rater familiar with the comparison design. Distribute only the public file/bundle to raters, keep `private-unblinding.json` and the study's arm mapping separate, and account for repeated contexts/responses in analysis.

The extraction intentionally omits shared generation instructions after `[TIME_AUTHORITY]`. It retains identical canonical facts and dialogue for preference review, but the form alone is not a complete instruction-compliance audit. Its scores are pairwise preference and a simplified naturalness dimension, not all six rubric dimensions or semantic failure checks.

## Human-form fix verification

Both collection findings are **resolved in the revised `prepare_review.py` and generated `human-review.html`**. The active reviewer now requires explicit activation, storage is namespaced by bundle and reviewer, loaded rows must match that reviewer and a known pair, and exports preserve recorded attribution. Records with scores or a reason are exported even when preference is null. The old shared storage key is not read.

Preserved repeatable verification: `node outputs/rp-research-cycle-20260907/verify_human_review.cjs`. This command passed on the revised HTML with eight functional checks:

1. Scoring fields/export are disabled before activation; no saved answers load beforehand.
2. A seeded legacy shared answer is ignored when reviewer A activates.
3. Changing only the reviewer input to B and exporting still attributes all rows to active reviewer A.
4. Score-only and reason-only rows export with `choice: null`; no preference is invented.
5. Switching A → B → A in one app isolates B's answers and restores A's own choice, score, and reason.
6. A new app instance sharing the same storage loads only the explicitly activated reviewer's answers.
7. Stored rows attributed to another reviewer or an unknown pair are rejected.
8. A simulated browser-storage failure produces a warning while keeping in-memory answers exportable.

The harness also rechecked all 80 pairs against frozen actor inputs/results and private mappings, including exact response bytes, completion text, request hashes, shared canonical context, and conversation history. The HTML's embedded data and public bundle hash remain unchanged at `99bfe4f063af3e39bb0ca366f454299493b0096a0a046c6a06c5bfc726c34a00`. It created only synthetic labels inside process memory; no human label files, browser-profile data, provider calls, or remote writes were produced.

The reviewer-isolation and partial-export blockers are closed. The earlier sampling, blinding, uncalibrated-scoring, and provider/SSE evidence limits still apply. Verification covered JavaScript behavior with a mock DOM/storage/download surface, not visual browser layout or real download permissions.
