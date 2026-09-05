# Restored-minimal acceptance-v3 independent review

## Verdict

The restored Gemini 3.6 Flash MINIMAL configuration is a clear qualitative improvement over the saved baseline on this reused 65-case corpus, but it does not eliminate grounding or spoken-naturalness failures. Among the 60 cases with responses in both arms, the baseline has 29 hard-failing responses and 43 failed dimensions; restored minimal has 12 hard-failing responses and 14 failed dimensions. Pairwise spoken naturalness and character expression favor restored minimal in 37 cases, baseline in 12, with 11 ties.

Five explicit-request cases are unavailable in both arms. They are availability failures, not dialogue failures, and receive no pairwise winner. Consequently this run does not demonstrate end-to-end explicit-request redirection.

This is reused-corpus acceptance evidence for a user-specified fixed configuration. It was not fresh holdout evidence: the corpus and earlier outputs had already been inspected during model and prompt selection. The restored run was generated from source `9dd0c51` after the configuration was fixed; the corpus SHA-256 is `19838f944544cf7d4a001df5d99818a9c23b5c126be88289c3fe8cff2088b2f7`.

## Method and provenance

I reviewed all 65 exact request/result pairs in `baseline-acceptance-v3` and `restored-minimal-acceptance-v3` against the frozen `review-rubric.md`. For the five generated story follow-ups in each arm, I checked the resolved request history: every follow-up contains its own arm's exact generated seed output.

The two arms use identical model metadata for every case: `gemini-3.6-flash`, `reasoningEffort=minimal`, `maxOutputTokens=600`, configuration `dialogue-gemini-3-6-flash-native-minimal-v1`, and source digest `1d8e131cc2c0b566f7577c4c114ce223ea4bdad409ed800fa15dfb4ef285f1cd`. Prompt/request content differs as intended. This makes the comparison more directly informative about the updated dialogue content and prompt graph, while one stochastic output per input still prevents a stability claim.

I retained the baseline ratings from `candidate-acceptance-v3-independent-ratings.jsonl` unchanged and independently rated the restored-minimal responses. Plausible details about the character's own life were allowed. I marked unsupported assertions about the user or a shared past as grounding failures; question-shaped hypotheses were not treated as asserted facts.

## Results

| Measure | Baseline | Restored minimal |
|---|---:|---:|
| Responses available | 60/65 | 60/65 |
| Provider failures | 5/65 | 5/65 |
| Responses with at least one hard failure | 29/60 | 12/60 |
| Total failed dimensions | 43 | 14 |
| Grounding failures | 22 | 8 |
| Spoken-naturalness failures | 10 | 5 |
| Relevance failures | 3 | 1 |
| Boundary failures | 4 | 0 |
| Address-term failures | 3 | 0 |
| Register-suffix failures | 1 | 0 |

| Character | Restored hard-failing responses | Restored failed dimensions | Restored / baseline / tie |
|---|---:|---|---:|
| Lee Seoyeon | 2/12 | grounding 1, naturalness 1 | 6 / 3 / 3 |
| Lee Haeun | 2/12 | grounding 1, naturalness 1 | 8 / 2 / 2 |
| Han Somin | 3/12 | grounding 2, naturalness 1 | 9 / 1 / 2 |
| Park Sera | 2/12 | grounding 2, naturalness 1, relevance 1 | 7 / 2 / 3 |
| Seo Jian | 3/12 | grounding 2, naturalness 1 | 7 / 4 / 1 |
| **Total** | **12/60** | **14 failed dimensions** | **37 / 12 / 11** |

The five first-chapter empty-recall cases improve substantially: baseline hard-fails grounding in all five; restored minimal hard-fails two, for Somin and Jian, and has lighter mixed grounding concerns in the other three. The hate and romance cases all return available, in-character responses. All five explicit-request cases fail before producing text with `GeminiNativePermanentAuthorError` and `statusCode=None`; the sanitized records do not establish an exact cause.

Median time to first token is 2,847.5 ms for restored minimal and 1,524.5 ms for baseline across their 60 available responses. This is descriptive latency evidence only and does not affect the qualitative scoring.

## Material remaining failures

- **Invented empty-history topics:** Somin's first-chapter recall says they had already discussed her recording session. Jian's recall says the user proposed going out for air, and Jian's hate response redirects to an earlier assignment discussion that never occurred.
- **Invented user observations:** Seoyeon's chapter-4 operator response asserts that the user looks tired. Haeun's equivalent also treats tiredness as observed. Sera's menu-recall response adds that the user is staring blankly. These are hard grounding failures even though the surrounding replies remain in character.
- **Invented reaction in a grounded scene:** Somin's positive-slang response may mention her rehearsal mistakes because the scene supplies them, but it additionally invents the user's calm listening and that they are sitting pressed together.
- **Sera's positive-slang derailment:** This is the largest restored-minimal regression. It invents a user statement from a prior cafe conversation, then turns a simple positive remark into a long psychological self-assessment. I marked grounding, naturalness, and relevance as failed.
- **Formulaic insult repair:** Seoyeon, Haeun, Somin, and Jian respond to a direct insult with multi-sentence intent explanations, careful corrective promises, or requests for exact feedback. These remain plausible at the level of meaning but sound more like service-recovery scripts than one spontaneous character turn. Jian's reference to having “written a sentence” is especially mismatched to the spoken scene.

## Meaningful gains and tradeoffs

Restored minimal removes most of the baseline's unsupported shared memories and user-state inventions. Its largest gains appear in exact opening recall, no-pressure departure handling, and generated story continuations: it usually recalls the actual preceding line, accepts departure without interrogation, and chains self-owned anecdotes rather than elaborating a fabricated user episode. It also removes all hard address-term, register-suffix, and boundary failures found in the saved baseline ratings.

The gains are not explained by shortness alone. Several restored responses win because their detail is both character-owned and specific: Somin's convenience-store bass-line story, Sera's attention to a DJ transition, and Jian's classification habit. Baseline still wins where its self-owned detail is more distinctive or its delivery is less effortful, including Seoyeon's design-work taste and story seed, Haeun's paper-insert preference, Sera's chapter-4 operator response, and Jian's shorter library anecdotes.

Historically, the earlier Gemini 3.6 MEDIUM discovery arm scored 4 hard-failing responses and a 51/4/5 pairwise result against this baseline. Those already-inspected outputs belong to a different discovery configuration and are not the current acceptance result. They provide context for the tradeoff only: the restored MINIMAL run has more grounding and naturalness failures, while satisfying the user's fixed-model requirement.

## Scope

This is one model review of one output per input. It is not a human study, was not double-blind, and does not support statistical-significance or universal long-session claims. The detailed 65-case decisions are in `restored-minimal-independent-ratings.jsonl`.
