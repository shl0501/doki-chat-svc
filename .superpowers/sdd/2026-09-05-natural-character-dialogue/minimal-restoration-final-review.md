# Fixed-minimal restoration final evidence review

Review range: `9dd0c51d093e197e72cf5c3229bb4151a21dfebb..3fb3241d7c9826dbcbad44c1b181f547898df46c`

Review package: `.superpowers/sdd/2026-09-05-natural-character-dialogue/review-9dd0c51..3fb3241.diff`

Source approval carried forward from: `.superpowers/sdd/2026-09-05-natural-character-dialogue/minimal-restoration-source-review.md`

## Verdict

**Approved.** I found no Critical, Important, or Minor defect in the bounded documentation and evidence correction. The current report attributes the serving configuration to the user-fixed Gemini 3.6 Flash native minimal profile with a 600-token output cap. Its matched-configuration results reconcile to the saved baseline, restored requests/results, and 65 ratings. The previous medium result is clearly retained as historical cross-configuration evidence and explicitly withdrawn as a claim about the current minimal configuration.

The delta contains no source, production-content, test, or evaluation-script change, so the approved source restoration at `9dd0c51d093e197e72cf5c3229bb4151a21dfebb` carries forward.

## Issues

### Critical

None.

### Important

None.

### Minor

None.

## Configuration and execution provenance

The saved baseline and restored run each contain the same 65 case IDs. All 65 request records have identical complete model metadata across arms: `dialogue-gemini-3-6-flash-native-minimal-v1`, provider `google-gemini`, native `generate-content`, model `gemini-3.6-flash`, minimal reasoning, 600 output tokens, no temperature override, 60-second timeout, zero retries, `store=false`, and source digest `1d8e131cc2c0b566f7577c4c114ce223ea4bdad409ed800fa15dfb4ef285f1cd`.

Both arms have 60 successful responses and five provider errors. The five error case IDs are identical and correspond to the explicit-request case for each character. Each sanitized error is `GeminiNativePermanentAuthorError` with no status code. The documents correctly give these cases no pairwise winner and do not claim a provider-internal cause or successful role-play redirection.

Request and result inventories join exactly by run ID in both arms. Every prompt and native-request hash agrees between its request and result record. Each arm has five generated-history follow-ups; every restored follow-up records `generatedHistoryResolved=true` and contains that arm's exact generated seed response.

The recorded execution metrics reconcile to the raw success rows: baseline median TTFT 1,524.5 ms and median length 118 characters; restored minimal median TTFT 2,847.5 ms and median length 91.5 characters. The current report explicitly avoids a causal latency claim because the executions occurred at different times.

## Rating reconciliation and claim boundaries

All 65 rating case IDs are unique. Availability is 60 available and five unavailable for each arm. On the 60 common outputs, the ordering is 37 restored-minimal wins, 12 baseline wins, and 11 ties. The five shared unavailable cases have empty winner orderings.

The saved baseline rating objects are byte-equivalent as parsed JSON to the baseline side of the new ratings. Their totals remain 29 hard-failing responses and 43 failed dimensions: grounding 22, naturalness 10, relevance three, boundary four, address terms three, and register suffix one. Restored minimal has 12 hard-failing responses and 14 failed dimensions: grounding eight, naturalness five, and relevance one. The five empty-history recall cases also match the narrative: baseline has five hard grounding failures; restored minimal has two hard and three mixed grounding findings.

`docs/evaluations/natural-dialogue-minimal-fixed-20260905.md`, the prior evaluation report, and the output README state that this is a reused same-corpus comparison rather than a fresh holdout. They identify one agent/model review rather than a human preference study, retain stochastic and execution-time limitations, and avoid universal quality or individual-change causality claims. The historical medium result of 51 candidate wins from 60 common outputs and its 29-to-four hard-response reduction are labeled as a different configuration and not the current result.

## Archives, cumulative inventory, and credentials

The prompt-wire manifest changes only by adding the restored run's `request-templates.jsonl.xz` and `requests.jsonl.xz`; all 46 preceding entries are unchanged. Both new archives decompress successfully, and their compressed hashes/sizes and decompressed hashes/sizes exactly match the manifest:

- `request-templates.jsonl.xz`: raw SHA-256 `3984c6684da779eb8ab807408e04ce12729e69170b0e78de12e0e670e51f0452`, archive SHA-256 `a3d3d958fa5c413a1d459febd656f0fe2c8ee7665539629ea3b24f21faea70d9`;
- `requests.jsonl.xz`: raw SHA-256 `b7f0657a4f34ee32f81eeef082e696d2a365d1a3d8047861123d252280cfccbb`, archive SHA-256 `a12887b27674d77faba92aef5d3fd4b1b05b179f1d269c334b1026253aa72938`.

The updated `run-metrics.json` has 27 arms totaling 995 attempts, 979 provider successes, and 16 errors. Its restored-minimal entry independently matches 65 attempts, 60 successes, five errors, 60 format passes, and the raw latency/length medians.

A credential-pattern scan of all 17 changed evidence/document files, including the two decompressed archives, found no Google API key, OpenAI secret key, populated `GEMINI_API_KEY`, bearer token, or query-string API key. Both current evaluation documents have no missing local links.

## Gate and review scope

`restored-minimal-gate.log` records Ruff success, 43 canaries passed, and the remaining suite at `2852 passed, 293 skipped, 2 warnings`. The documents state that the isolated PostgreSQL lane was not run and make no publication or deployment claim.

Per the review request, I did not rerun the full gate, tests, provider evaluation, or database paths. I used read-only parsing, aggregation, provenance joins, archive decompression/hash checks, credential-pattern scanning, link resolution, source-delta classification, and direct gate-log inspection. The reviewed docs/manifest/metrics delta passes `git diff --check`. I changed only this review report.
