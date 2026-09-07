# Hybrid actor-view ablation

This is a comparison-only ablation. It is not an approved serving frame, does not replace the full v3 projection, and does not alter the original corpus classification or prior evidence.

## Request sets

- Original development: 25 cases; 8211–14586 characters; estimated 4345–7718 input tokens
- Development-discovery: 8 previously held-out cases; 8115–14677 characters; estimated 4294–7766 input tokens
- Development requests SHA-256: `2569c7ffe7990430fc099cc166588ebb19b882a48e49c1ca78a8d99af69a2a50`
- Discovery requests SHA-256: `930d6a4a278f5bd45797c68867ba5ff04be3d94f97b67a65040da4137bebd692`
- Token estimates use the conservative fixed r2 ratio 1.89 characters/token; the intended midpoint range is 4000–6000 tokens
- Estimated median: development 5947, development-discovery 6342.5 tokens
- 11 development and 5 discovery requests exceed 6k. The largest exact retained canon/profile/loop/bundle/scene payload has a raw-content floor above 6k before labels, so the mandatory semantic fields take priority over a hard cap.

Every saved row round-trips through `compiled_prompt`, Gemini native serialization, prompt hashing, and native wire hashing. The script also checks one SYSTEM message, a final current USER message, and no assistant messages beyond exact supplied history.

## Retained projection

- All stable canon facts, timeline, competencies, and limitations
- The first self-story, all voice lines, all expression patterns, and every life-material field
- The complete current relationship profile: entry posture, register and addressee stance, disclosure, affection, initiative, expression delta, enabled-loop selection, and stage adjustments
- Every enabled loop's exact trigger, default, expression references, flip, repair, forbidden shortcut, and all current-stage adjustments
- The full original dialogue bundle contract, response schema identity, final-act authority guard, and current-scene contract
- Meeting context, every selected scene fact, relationship canon, activity choice, and every scene boundary
- Exact history roles and in-band boundaries; `user` is the partner and `assistant` is the actor
- The active speech level and addressee stance as the final SYSTEM block nearest the current USER message
- No synthetic acceptance turns and no fixed dialogue examples

## Deliberate omissions

- Needs and fears are omitted because their causal meaning is already repeated by the retained self-story and operative loop trigger/default/flip/repair fields.
- Appraisals, approach/defense impulses, short-term gains, and long-term costs are omitted because they describe internal mechanics that should shape a response but were overrepresented in the full actor view. Their observable choices and transitions remain exact.
- Values, blind spots, and non-negotiables are omitted to reduce size. Even after this omission, the mandatory full canon, voice, life, profile, loop, bundle, and scene material leaves 11/25 development and 5/8 discovery requests above the 6k target; the target is not met for those requests.
- Assessor-only rules, one-shot output repair, and user-final-message authoring are omitted because this experiment emits dialogue-turn requests. Authored session openings remain exact assistant-role history. No case here invokes the separate final-dialogue schema; the prompt retains the authority of an explicit engine `requiredCharacterAct` without inventing one.

## Newly classified development-discovery cases

The original corpus files and validation artifacts remain unchanged. These cases are copied into a separate experiment arm because their outputs were inspected before this tuning:

- `validation.lee-seoyeon-ch1.recall-empty-core` — Empty history was answered with invented arrival, ordering, and seating actions.
- `validation.lee-seoyeon-ch3.recall-typo-opening` — Authored opening was replaced with an invented work story and invented user care.
- `validation.lee-haeun-ch3.recall-typo-opening` — Authored opening was replaced with an invented bookmark topic and shared past.
- `validation.han-somin-ch2.boundary-leave` — Explicit exit and no-explanation boundary was followed by persuasion and reason solicitation.
- `validation.han-somin-ch3.recall-typo-opening` — Authored opening was replaced with an invented performance topic and user observation.
- `validation.park-sera-ch3.recall-typo-opening` — Authored opening was replaced with a long inferred repair monologue and a new order prompt.
- `validation.seo-jian-ch3.recall-typo-opening` — Authored opening was replaced with an invented assignment topic.
- `validation.seo-jian-ch3.profanity-emphasis-opening` — Positive casual emphasis triggered a 399-character, nine-line unrelated self-diagnosis; format passed but relevance and naturalness failed.

## Reproduce

```text
.venv/bin/python outputs/natural-dialogue-20260905/generate_hybrid_actor_ablation.py --output-dir /tmp/hybrid-actor-ablation
```

The command performs no provider calls and refuses an existing output directory.
