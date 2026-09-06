# Short spoken dialogue evidence (2026-09-07)

> Superseded by the user’s single-call SSE requirement. Serving/evaluation no longer call the selector. See `../single-call-sse-20260907/README.md`; retain this document and artifacts as historical experiment evidence.

Final implementation: select original sentences from long drafts, with required relational boundaries and validation before delivery. Local frame v25 and its 45 dependent revisions are active in this worktree. No production deployment, database publish, migration or pinned-run update has occurred.

Actor and selector remain Gemini 3.6 Flash native / minimal / 600 output tokens. All real history remains. No example dialogue or fabricated acceptance turns were added. `actor-wire-proof-final.json` confirms all 65 actor requests are byte-identical to the pre-change wire.

## Final live evidence

`final65/` records 65 actual actor/shared-helper cases with generated-response followups. All completed: 65 actor calls and 25 selector calls, zero repairs or errors. Forty short drafts passed byte-for-byte.

| Corpus | Mean sentences | Mean characters | Sentence distribution |
|---|---:|---:|---|
| Same 65 actor drafts | 3.277 | 71.37 | 16×2, 24×3, 16×4, 9×5 |
| Original live65 delivery | 2.600 | 56.40 | 26×2, 39×3 |
| With two targeted boundary reruns | 2.631 | 57.32 | 24×2, 41×3 |

Independent review found one meaningful omission: Sera's request to keep public affection discreet. The final narrow negative-imperative guard affects exactly two frozen selections: that banter case and Sera's refusal `신경 쓰지 마`. Both were rerun through the production helper with the original frozen draft. `consolidated65.json` keeps the original and replacement texts with provenance; it is not a second fresh 65-case generation. All consolidated outputs pass the final validator and source reconstruction check; the maximum is 95 characters.

`final-helper-plan.json` and `final-helper-results.jsonl` record four actual provider calls: both Sera reruns, speech negotiation with actual required IDs [5,6], and a real repair after an explicitly seeded invalid first response. Normal negotiation retained four sentences, the permitted final ceiling; repair retained three. The fixture is not reported as an actual provider failure. Earlier three `select-required` probes only protected ID5 and are exploratory evidence, not proof of the production validator.

For the original live65, mean selector provider latency was 1,293 ms on selected turns. Mean actor-plus-selection elapsed time across all 65 was 2,421 ms. Enabled turns buffer the actor output until validation, so prior streaming TTFT does not carry over unchanged. These measurements exclude TTS and client/network delivery.

The actual journey completed three PASS settlements and six DATING turns, then verified hangup, RunStore reload, a new call and recall of the prior call’s insult/apology. Its 24 normal replies changed from mean 3.667→2.875 sentences and 122.46→94.58 characters; 23 had 2–3 sentences and one had 4. All 24 reconstruct/pass the final guard, with no required-ID differences from recorded requests. All 18 assessor requests contain the final delivered text. There were 59 provider calls (24 actor + 17 selector + 18 assessor), no errors or repairs.

The application journey and its before/after pairs are in `journey/summary.json`, `journey/paired-dialogues.json`, and `journey/transcript.md`. It uses real providers, application services and assessments with an in-memory store, not HTTP, production DB or TTS. Its final summary records any difference between the running process's required IDs and the final guard.

## What is and is not established

Selection cannot add or rewrite words: final text consists of ascending original source sentences. Review found the final selected conflict cases retain apologies for actual wrongdoing, pushback, reciprocal non-graphic affection and resolved speech level after the two fixes. Questions and defensive explanations are not failures by themselves.

This establishes shorter delivery with bounded source fidelity, not universal human-like Korean. Awkward actor wording can remain; selection is not a fluency rewrite or general semantic equivalence checker. Some necessary dependencies can be semantic rather than detectable by the narrow protected-ID rules. Continued invalid selection raises instead of delivering a long or unvalidated draft. Authored openings and terminal settlement writers retain their existing independent contracts.

## Rejected experiments preserved

| Candidate | New provider calls | Result |
|---|---:|---|
| Structured sentence-array actor | 43 | Length bounded, malformed Korean stems increased; rejected. |
| Short post-editor stress | 14 | Corrected sampled malformed stems; wider test required. |
| Always edit with voice/profile tail | 43 | Reverted agreed casual speech; rejected. |
| Selective rewriting with longer instruction | 30 | Verbosity, stance mutation and invalid sentence arrays; rejected. |
| Early source selection | 30 | Incoherent omissions and written phrasing; rejected. |
| Selective rewriting with short instruction | 30 | Promising fixed drafts; subsequently rejected by live65. |

The initial controlled probes total 190 calls. `live65/` is the rejected rewriting candidate: 64 completed cases plus one 503; `live65-retry/` preserves the targeted successful retry. Independent review exposed three register reversions, conditional apologies, lost reciprocal affection and changed scene details. Its results are not the final improvement claim.

`select-preserve-*` records the improved source-selection probe on 24 edited corpus drafts and seven difficult older journey drafts (31 calls). `select-required-*` adds three exploratory required-ID calls. The previously created, unpublished v24 frame and complete dependent payloads remain in `rejected-frame-v24.json` and `rejected-content-bump-v24.json`; existing committed content was never removed.

The earlier 393-call prompt-only investigation is separately preserved in `../brief-spoken-20260906/`. None of its rejected variants is silently included in the final actor prompt.

## Reproduce without provider calls

Exact JSON and logs are committed as lossless xz files. Extract them first when using a fresh checkout (the original files remain locally):

```sh
find outputs/utterance-contract-20260907 -name '*.xz' -exec xz --decompress --keep '{}' \;
```

```sh
PYTHONPATH=. uv run python outputs/utterance-contract-20260907/summarize_final.py
PYTHONPATH=. uv run python outputs/utterance-contract-20260907/journey/summarize.py
```

Live scripts require a frozen dry-run plan and refuse to overwrite their result files. `verify_final_helper.py` used at most seven planned new calls and made four. `promote_content.py` uses the existing immutable content bump API and does not publish database releases.

Final implementation verification: full suite 2,938 passed / 254 skipped; focused policy, pipeline, evaluator and active-content checks 69 passed. Final serving gate passed 43 canaries plus 2,895 ordinary tests (exit 0). Ruff, formatting and diff checks pass. Independent final code/fidelity review approved after the two scoped findings were resolved.
