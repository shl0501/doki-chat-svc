# Independent review — exact source-sentence selection

Reviewed all 31 completed `select-preserve-results.jsonl` records against their original drafts, current user messages, sentence candidates, and the instruction in `select_preserve.py`. These comprise 24 original live65 drafts and seven difficult long-history drafts. No source edits, model calls, or Git mutations were made.

## Important finding

**[P2] Journey 15 still loses the explicit proposal to change speech level.** The selector returns IDs `[1, 3, 4]`, keeping an art response and two appreciation sentences, while dropping ID 5, “우리 이제 편하게 말 놓을까요, 민준 씨?” This removes a concrete relationship action from the draft, rather than merely its explanation. The preservation instruction already names speech-level proposals, so that instruction alone is insufficient. A later answer accepting this proposal would no longer follow from the delivered dialogue.

A narrow required-source-ID guard for explicit speech-level negotiation is justified by this concrete failure. Missing required IDs should invalidate the selection and enter the existing bounded repair path. ID 5 can fit alongside two of the existing selections; this example does not require relaxing the length bound. Keeping all sentences that happen to mention a speech-level term is broader than the demonstrated need: the explanatory ID 6 can still be omitted while preserving ID 5's proposal. No general semantic regex grader is supported by this review.

## Fidelity and voice

No other Important meaning, stance, consent, speech-level, or newly invented fact regression was found in these 31 samples. The source-ID approach is materially safer than the rejected free editor because the selected words and their order are preserved. It does not guarantee preservation of every speech act or implication; journey 15 demonstrates that limit.

- **Apology and accountability:** Journey 13 retains the name-error admission, apology, corrected name, and response about the artwork. All four character-caused insult cases retain a direct apology or admission/retraction. Han Somin drops the first admission sentence but retains an unconditional apology and “말이 잘못 나갔어요”; this is not the earlier free editor's conditional blame shift. Seo Jian retains an apology, validates the offense, and promises not to repeat it. The apology-acceptance cases retain thanks and/or acceptance without adding a warning.
- **Affection and permission:** Journey 33 retains reciprocal feeling and the question asking to defer a definite answer until the already planned meeting. It does not manufacture an immediate acceptance or turn permission into a new firm promise. Park Sera's banter retains her guarded “나도 나쁘지 않으니까 있는 거거든”; Seo Jian retains direct reciprocal affection. Removing Sera's final defensive disclaimer makes the warmth slightly less concealed, but does not create a new commitment or reverse the draft's stance.
- **Insult response and boundaries:** Han Somin's unprovoked-insult response retains direct pushback and “선은 좀 지키시죠.” Journey 41 retains the denial of imposing tastes, the objection to rudeness, and the decision to end the call. It has not been reduced to apology. Refusal cases retain agreement not to ask; Sera remains brusque. These characterful explanations and questions are not failures by themselves.
- **Corrections and dependency:** Tea-preference replies retain the corrected topic and original casual register. Journey 27 keeps the actual preference for time alone and its original reason. Journey 45 retains the source's mode of being present, with no editor-created physical scene. Connectors in the retained subsets remain understandable in their current user context.

There are lesser losses of texture. Journey 9 drops both concrete visual observations, leaving warmer but more generic acknowledgement. Lee Haeun's ordinary-day answer drops the bookstore detail, and her tea correction drops the optional future tea outing. These reduce specificity or optional forward movement, but do not remove the necessary answer or an already agreed commitment. They do not justify a broad guard over every proposal or character detail.

## Length and spoken quality

All 31 selections passed an independent local check for unique ascending valid integer IDs and exact reconstruction from source sentences. There are 24 three-sentence and seven two-sentence results. Average character length decreases from 106.3 to 60.4; the longest final has 132 characters. The selection therefore provides a concrete reduction in verbosity in this sample, with no arbitrary text clipping.

No malformed Korean word is newly introduced by selection. One mixed-script source explanation containing “意外” is dropped. However, remaining source problems are not repaired: Sera's “현장 몇 군데 보고표 들여다보고” remains awkward; journey 13 and journey 41 still contain long explanatory sentences; journey 45 retains written descriptive phrasing. Register and much character vocabulary survive, but this evidence supports shorter original dialogue, not a full solution for fluent spoken Korean or actor grounding.

**Verdict:** Suitable as a bounded length improvement after the demonstrated speech-level omission is guarded and its repair is verified. The present unguarded 31-case candidate still has the one Important omission above. Other reviewed losses are limited compression tradeoffs. This is a finite sample of selection fidelity, not proof that every future subset preserves all implied meaning or that new unedited actor drafts will always be natural.
