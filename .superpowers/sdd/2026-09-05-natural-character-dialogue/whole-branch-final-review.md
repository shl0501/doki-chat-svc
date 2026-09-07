# Whole-branch final review

Review range: `f9b18c4ba087b4c904bee54231b8ba5c220d9caf..8a496f60749134b8cc76fb6931045adbacef5336`

Evidence delta: `.superpowers/sdd/2026-09-05-natural-character-dialogue/review-f4f5c83..8a496f6.diff`

Source review carried forward from: `.superpowers/sdd/2026-09-05-natural-character-dialogue/whole-branch-source-review.md`

## Verdict

**Approved.** I found no Critical, Important, or Minor defect in the final documentation or evidence delta. The final comparison claims reconcile to the raw result and independent-rating rows, the selected model configuration and frozen corpus hashes agree across plans and artifacts, the prompt-wire and terminal-log archives round-trip losslessly, and the latest selected-model gate log supports the stated test totals. The final delta changes no production source, tests, scripts, or production content, so the source/spec/compatibility approval at `f4f5c8322b7bca86f944d925f9f42e4ca0d7c409` carries forward to `8a496f60749134b8cc76fb6931045adbacef5336`.

The evidence supports this bounded repository and model-review conclusion. The final document accurately limits it to one model reviewer and the frozen corpus, records the provider-unavailable cases, and does not claim a human study, universal quality, deployment, runtime publication, or full PostgreSQL validation.

## Issues

### Critical

None.

### Important

None.

### Minor

None.

## Final comparison reconciliation

I parsed both final `results.jsonl` files and all 65 independent-rating records. Each arm has 65 attempts, 60 available outputs, and five provider errors. The five unavailable cases are the same explicit-request case for each of the five characters in both arms. The error records identify `GeminiNativePermanentAuthorError` with no HTTP status; the document correctly says that this aggregate error class does not establish whether refusal, truncation, or empty output caused an individual failure. It makes no unsupported `SAFETY` attribution.

On the 60 common available responses, the independent reviewer prefers the candidate for naturalness 51 times, the baseline four times, and records five ties. Baseline hard failures total 43 dimensions across 29 responses: 22 grounding, 10 naturalness, four boundary handling, three address terms, three relevance, and one register suffix. Candidate hard failures total four grounding dimensions across four responses. Those totals, the per-dimension breakdown, and the response counts match `docs/evaluations/natural-dialogue-20260905.md`.

The raw timing evidence also matches the document: candidate median TTFT is 5,653 ms and baseline median TTFT is 1,524.5 ms. The document presents that latency regression directly rather than hiding it. Across all recorded live arms, `run-metrics.json` contains 26 arms totaling 930 attempts, 919 successful results, and 11 errors. I independently recomputed attempts, unique run IDs, successes, format passes, median TTFT, and median response length for every arm without finding a discrepancy.

The development-selection account also reconciles. The final source selected Gemini 3.6 native medium after the recorded 3.8 comparison and rejected boundary-consolidation probe. The document labels results used for iteration as discovery evidence, distinguishes the final new-wording corpus, and states the methodological limits of a single model reviewer and topic distribution. It does not turn the earlier evidence into an independent holdout claim.

## Model, corpus, and request provenance

The final candidate plan selects `dialogue-gemini-3-6-flash-native-medium-v1`, Gemini 3.6 Flash, medium reasoning, 2,400 output tokens, zero retries, and `store=false`. Its recorded model-config digest, `cefbdca...`, matches the repository file. The baseline plan records the original-root data source and its pinned minimal model; the candidate plan records the worktree data source and selected medium model. Both plans disable database, tracing, and TTS initialization and cap execution at 65 attempts with concurrency three.

The final corpus digest, `19838f944544cf...`, matches the corpus file and both execution plans. It contains 13 scenarios, 20 chapter targets, five characters, 65 cases, and five generated-response chains. Every final request run ID has a corresponding result run ID. Request and result native-wire hashes agree by run ID in both arms. For every generated follow-up, the last assistant history entry equals the exact prior output from the same arm and repetition, and the request records `generatedHistoryResolved=true`.

This evidence is consistent with the earlier source review: exactly the 20 current dialogue bundles and the application default select the 3.6 native medium profile, while legacy pinned runs and other model roles retain their own revisions. No source, test, script, or production-data path changes in `f4f5c83..8a496f6`; the 216-file delta consists only of reports, documentation, planning records, and local evaluation outputs.

## Archive, integrity, and credential review

`prompt-wire-archive-manifest.json` lists 46 prompt-wire archives. I verified every recorded XZ SHA-256, compressed size, decompression, raw SHA-256, raw size, and on-disk raw round trip where the raw file remains present. The two whitespace-containing failure logs are represented separately in `terminal-log-archives.json`; both also pass compressed-hash, raw-hash, size, and byte-for-byte decompression checks. There are 48 XZ files on disk: 46 prompt-wire archives and two terminal-log archives.

All 59 JSON files, 77 JSONL files, and 46 XZ-compressed JSONL files under `outputs/natural-dialogue-20260905` parse successfully. A content scan over all 253 output files, including decompressed archives, found no Google API-key prefix, OpenAI secret-key prefix, populated `GEMINI_API_KEY`, long bearer token, or query-string API key. Expected schema fields such as `apiKeyEnv` contain variable names rather than credential values.

All seven local links in `docs/evaluations/natural-dialogue-20260905.md` resolve. The output README accurately describes the artifacts as local experiments, identifies explicit provider execution, and disclaims application-message/content publication, session persistence, TTS, tracing, and deployment.

## Gate and operational boundaries

The latest selected-model gate artifact is `outputs/natural-dialogue-20260905/final-serving-gate-model36.log`. It records 43 offline canaries followed by `2852 passed, 293 skipped, 2 warnings`, then a successful Ruff check. This is the precise log supporting the final document's gate claim. The document also states that the full PostgreSQL lane was skipped and does not claim live database coverage.

The evaluation and archive helpers write only to caller-selected local output paths. Provider execution remains behind explicit `--execute`; no evidence-generation path initializes application database, tracing, or TTS services. I made no provider, database, deployment, or runtime write during this review.

## Review independence and limits

I authored the Task 4 integration-fixture and current-wire compatibility changes, so my whole-branch source pass was not fully independent for that slice. The separate `eval_review` task independently reviewed and approved Task 4, including the runtime speech-register assertion. I did not author the production actor compiler, content pack, model selection, evaluation harness, final ratings, or final evidence document.

This final pass reused the approved source review and inspected only the evidence delta, as requested. I did not rerun the full gate or make provider/database calls. My checks were read-only except for writing this review report: JSON/JSONL parsing, result/rating aggregation, request-result provenance joins, generated-history equality, model/corpus hashing, archive decompression and hash verification, credential-pattern scanning, document-link resolution, final-delta path classification, and direct inspection of the latest gate tail.
