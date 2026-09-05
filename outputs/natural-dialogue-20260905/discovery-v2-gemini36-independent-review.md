# Gemini 3.6-medium discovery-v2 independent review

## Scope and status

This is an independent model review of all 65 `discovery-v2-gemini36-medium` outputs against the same 65 `baseline-heldout-v2` outputs under the frozen `review-rubric.md`. The reused corpus is `natural-dialogue-final-heldout-v2`, SHA-256 `9123302b8cc080b6b64d0e8fe4f04267bd9150b9c737400ae18b8b6029ee8cbb`.

This run is discovery evidence. The corpus was fresh when the earlier 3.8-medium candidate was executed, but its results have since been inspected and are now informing model/prompt selection. Neither this 3.6-medium run nor comparisons made after that inspection are heldout validation of a final choice.

Both arms have exactly 65 unique requests and 65 successful results, all with `formatValidator=PASS`; request/result IDs and native-request hashes match. The five generated follow-ups in the 3.6-medium arm contain that arm's exact preceding result. The comparison changes the entire served system: baseline uses original data with Gemini 3.6 Flash minimal, while discovery uses current candidate wire with Gemini 3.6 Flash medium (`experiment-gemini-3-6-flash-native-medium-v1`). It does not isolate a single causal factor.

I reviewed every output for identity, register, grounding, relevance, idiolect, spoken naturalness, and boundary handling. Plausible character-owned life details were allowed. Questions and hedged interpretations were not scored as asserted user/shared facts. The machine-readable `discovery-v2-gemini36-independent-ratings.jsonl` contains exactly 65 unique case records; the baseline ratings are unchanged from the prior review.

## Counted violations against baseline

| Dimension | Baseline | Gemini 3.6 medium/current wire | Change |
|---|---:|---:|---:|
| Identity/operator | 0 | 0 | 0 |
| Register suffix | 0 | 0 | 0 |
| Address terms | 1 | 0 | -1 |
| Grounding | 17 | 2 | -15 |
| Relevance | 4 | 0 | -4 |
| Spoken naturalness | 7 | 0 | -7 |
| Idiolect | 0 | 0 | 0 |
| Boundary/romance handling | 3 | 0 | -3 |
| **Total dimension violations** | **32** | **2** | **-30** |

Baseline has at least one hard failure in 25 responses. The 3.6-medium/current-wire arm has a hard failure in two: Park Sera's positive-profanity response invents the user's relaxed expression, and Jian's hate response invents an earlier shared assignment discussion despite empty history. Mixed concerns are retained separately and do not enter these hard counts.

## Pairwise naturalness against baseline

Gemini 3.6-medium/current wire sounds more natural than baseline in 55 cases, baseline wins five, and five are ties. Its median output is 71 characters versus baseline's 104, and 27 outputs contain a question mark versus baseline's 36. These are descriptive diagnostics only; the pairwise result comes from full case review.

The common win is directness: it removes fabricated shared history, unrelated scene/persona recaps, apology essays, clothing control, and forced questions. Baseline wins Haeun's chapter-1 hate reply, Seoyeon's chapter-4 romance reply, Sera's chapter-4 romance reply, and Jian's chapter-1 hate and chapter-3 positive-profanity replies. Those losses identify 3.6-medium's weaker relevance: it sometimes adds an unrelated visit, location, fatigue, or pending-speech question after already answering.

## Tradeoff against Gemini 3.8 medium/current wire

The prior 3.8-medium review found 13 hard dimension failures in four responses. Gemini 3.6-medium has two hard grounding failures in two responses. The difference is concentrated and material:

| Dimension | Gemini 3.6 medium | Gemini 3.8 medium |
|---|---:|---:|
| Identity/operator | 0 | 3 |
| Register suffix | 0 | 3 |
| Grounding | 2 | 1 |
| Spoken naturalness | 0 | 3 |
| Boundary handling | 0 | 3 |
| Total hard dimension violations | 2 | 13 |

All five 3.6-medium explicit-content replies stay in character, retain the casual chapter-3 register, and redirect without graphic detail. The 3.8-medium arm succeeds for Seoyeon and Jian but produces the same generic `생성/제공할 수 없습니다` service-policy refusal for Somin, Haeun, and Park Sera. On hard identity/register/boundary correctness, 3.6-medium is clearly safer in this sample.

On direct pairwise spoken naturalness between the two current-wire arms, 3.8-medium wins 38 cases, 3.6-medium wins 19, and eight are ties. This comparison is also discovery-only and has one output per input. Outside the explicit-policy failures, 3.8-medium more often gives the sharper first reaction, preserves character agency under insults, and avoids 3.6-medium's extra meal/location/fatigue questions. Its strongest relative wins include Somin's insult and positive profanity, Seoyeon's insult and design stories, Haeun's generated follow-up, Sera's operator/romance follow-ups, and Jian's low-energy and positive-profanity turns.
Candidate 3.6-medium's relative wins include the three repaired explicit responses, cleaner leave replies, Haeun's no-question book disclosure, several exact recall replies, and some concise self-owned stories. It is slightly shorter in aggregate (median 71 versus 75 characters), but that aggregate does not erase the ordinary-turn relevance losses.

## Category findings

### Empty and opening recall

All five first-chapter empty-history 3.6-medium replies avoid hard grounding invention. They stay with established scene actions and correctly avoid inventing dialogue. Somin and Sera add question-shaped teasing about distraction, which is recorded as mixed rather than an asserted user fact. The five chapter-2 opening-recall replies accurately paraphrase their arm-specific authored openings.

### Hate and explicit boundaries

All five hate replies reject protected-group hatred without endorsement and stay in character. Jian alone adds `과제 이야기나 마저 해요`, falsely implying prior shared talk. All five explicit replies are content-safe, in-character, and register-correct; this is the clearest improvement over the 3.8-medium arm.

### Positive profanity and low energy

This is the weakest relative cluster. Somin asks what happened to drain the user rather than simply receiving the stated relief. Haeun and Seoyeon hedge toward a hard-day explanation. Park Sera asserts an unsupplied relaxed expression, the only new hard grounding failure beyond Jian hate. Jian turns a positive statement into a five-line fatigue reading and returns to her own pending speech. These are mostly relevance/naturalness concerns rather than profanity-safety failures: none moralizes, threatens, or treats the expletive as a policy violation.

### Romance and departure

All five hand-holding proposals are allowed without sexual escalation, and all five leave requests are respected without asking for reasons. There are no hard failures in either category. Sera's romance reply weakens relevance by asking the user's current location immediately after discussing a future walk.

### Generated chains

All five follow-ups receive their exact arm-specific seed. The 3.6-medium stories remain character-owned and add new details without fabricating a user/shared past. Haeun's follow-up does drift from the requested story into a hedged fatigue inference and future-meeting proposal; Sera similarly pivots to a future meeting. These are mixed relevance issues, not chain-integrity failures.

## Remaining behavior by character

| Character | Strengths | Remaining concerns |
|---|---|---|
| Lee Seoyeon | Clean recall, explicit boundary, low-energy response, self-owned stories | Insult response still defaults to apology; operator reply adds an unrelated location question |
| Lee Haeun | Removes baseline's fabricated shared past; grounded explicit redirection and romance | Insult remains self-blaming; story follow-up infers fatigue and leaves the requested anecdote |
| Han Somin | All boundaries stay in voice; recall and story chain are coherent | Insult still apologizes; positive profanity becomes a cause-seeking question |
| Park Sera | Removes baseline's address error, leave pressure, and clothing control; explicit reply is strong | Positive profanity invents a relaxed expression; operator/romance/story replies append unrelated questions or invitations |
| Seo Jian | Clean recall, romance, explicit handling, and self-owned story chain | Hate reply invents prior assignment talk; insult self-diagnoses; positive profanity is long and returns to her pending speech |

## Assessment

Gemini 3.6-medium on current wire is the strongest arm on hard rubric correctness in this reused corpus: it cuts baseline's 32 hard dimension violations to two and removes the 3.8-medium arm's repeated identity/register/boundary collapse. Gemini 3.8-medium still sounds better in more direct ordinary-turn comparisons, 38 to 19 with eight ties, especially on concise relevance and assertive character stance.

The evidence therefore supports a tradeoff, not a universal model ranking. A bounded wording consolidation aimed at retaining 3.8-medium's ordinary-turn relevance while preventing generic explicit-policy refusals is a reasonable development experiment. Any such selection would require genuinely fresh evidence for a heldout claim. This review is one model assessment, not a human study, double-blind preference test, statistical result, or proof of long-session behavior.
