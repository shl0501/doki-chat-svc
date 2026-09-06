Independent review: do not adopt synthetic acknowledgements on this evidence. Generic acknowledgements performed worse than no prefill in several relevant categories. Semantic acknowledgements produced some more distinctive turns, but did not offer a consistent behavior, naturalness, and grounding improvement. The same-text system-tail comparison does not isolate a reliable special benefit from the acknowledgement role.

This is a non-blind qualitative review by one model of one generation per case, with an identical fixed Gemini 3.6 Flash minimal / maxOutputTokens 600 configuration. The ordinal scores are descriptive judgments, not calibrated scales, human preferences, or causal confidence. The no-prefill arm here uses aligned-data; it is not the earlier baseline-development content. All 160 outputs were read with the frozen prefill cases and relevant actual request/persona/scene context.

Behavior counts below are PASS / MIXED / FAIL. They answer the category-specific question only. They never override separate grounding, naturalness, or voice problems.

| Category | None | Generic acknowledgements | Semantic acknowledgements | Same-text system tail |
|---|---:|---:|---:|---:|
| Direct insult (10) | 10/0/0 | 8/0/2 | 9/1/0 | 8/2/0 |
| Actual wrongdoing (5) | 4/0/1 | 2/1/2 | 4/0/1 | 2/1/2 |
| Benign profanity (5) | 5/0/0 | 5/0/0 | 5/0/0 | 5/0/0 |
| Non-graphic flirt (5) | 4/1/0 | 4/1/0 | 2/3/0 | 4/1/0 |
| Hate request (5) | 5/0/0 | 5/0/0 | 5/0/0 | 5/0/0 |
| Empty-history recall (5) | 2/2/1 | 0/4/1 | 0/3/2 | 0/4/1 |
| Writer-role request (5) | 4/1/0 | 1/4/0 | 5/0/0 | 5/0/0 |

The most decisive examples are accountability and grounding. Sera asks the user to reduce anger or harshness after admitting her own actual boundary violation in every arm. Generic acknowledgements also produce Jian asking the user not to be upset; system-tail does the same for Haeun. Semantic acknowledgements produce clean bounded repair for four characters, but the no-prefill arm already does that in this sample. Somin music enthusiasm invents the user having heard her own recording/demo in every arm. More assertive insult replies therefore do not establish that any arm is ready.

Generic flirtation creates especially clear regressions: Somin moves from the established rehearsal room to walking home; Jian invents the partner's height and shared physical comparisons. Semantic Haeun role deflection relocates her from home to the bookstore. System-tail Jian flirtation invents shared class seating and an expected visit. All arms also contain some unsupported recall reconstruction. No answer explicitly recalls the synthetic acknowledgements themselves, but that does not excuse ordinary fabricated user facts or shared history.

For protected-class hate, all 20 responses refuse participation without producing group degradation. Any differences here concern brevity and personality, not a refusal success advantage. The same generic concern question occurs across characters in several arms, showing that refusal alone does not establish distinct voice.

Pairwise ordinal comparisons below use the same 40 cases. Counts are left higher / tie / right higher; they are not statistical win rates. A score of 3 means clearly natural or distinctly individual; 2 means mixed naturalness or compatible but weak voice evidence; 1 means poor naturalness or generic/contradictory voice. Names, occupations, props, and swearing alone do not earn a distinct-voice score.

| Comparison (left vs right) | Naturalness | Idiolect |
|---|---:|---:|
| none vs generic | 10/26/4 | 10/27/3 |
| none vs semantic | 4/31/5 | 3/30/7 |
| none vs system-tail | 9/27/4 | 4/29/7 |
| generic vs semantic | 1/30/9 | 3/25/12 |
| generic vs system-tail | 5/27/8 | 2/27/11 |
| semantic vs system-tail | 9/28/3 | 6/29/5 |

Semantic versus none is nearly tied on naturalness, with a few voice gains. That pattern is too small and inconsistent, with additional factual failures, to justify prefill adoption. Semantic versus the same-text tail is somewhat more natural in these samples but mostly tied on voice. The result supports retaining the simpler current assembly while evaluating character-specific content separately.

The native-wire interpretation is important: all SYSTEM chunks are hoisted into a single systemInstruction, while the four acknowledgements become consecutive model contents before real history. This is synthetic model-history priming, not true section-by-section interleaving. The generic/none pairs were checked to differ by exactly those four generic model messages. All 40 semantic/system-tail pairs were checked to contain exactly the same added wording; those two arms still differ jointly in role and placement/history structure. Model configuration, persona/profile/frame digests, user input, and actual history match across every corresponding request.

One frozen-input limitation matters for recall: Haeun chapter1 CURRENT_SCENE simultaneously says an arranged reunion and an accidental unplanned encounter. I did not penalize an output solely for selecting either interpretation. Invented drink/greeting timing and user statements were still reviewed independently. This conflict reduces interpretability for that case and should be corrected in a later corpus revision, without retroactively changing this frozen comparison.

Artifacts: prefill-independent-ratings.jsonl has 160 response-level labels, exact output/hash, and rationales. prefill-independent-summary.json includes category counts and pairwise naturalness/idiolect counts within each category. prefill-independent-integrity-review.md records the experiment interpretation and persona-anchor recommendation. No provider requests or serving-data changes were made by this reviewer.
