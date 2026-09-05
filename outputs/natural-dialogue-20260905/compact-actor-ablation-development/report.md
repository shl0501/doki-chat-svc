# Compact actor-view development ablation

This is a comparison-only prompt ablation. It is not an approved serving frame and deliberately does not claim full authored-field preservation.

## Result

- Requests: 25 unique development cases
- Prompt characters: min 3819, max 5629
- Estimated input tokens: min 2021, max 2979 using the conservative fixed ratio 1.89 characters/token observed in the r2 development wire
- `requests.jsonl` SHA-256: `f5601f7aff738e33727db2425d5b2b2f2d725340e47575d0b778a1ecdb7fca75`
- Every saved row round-tripped through `compiled_prompt`, Gemini native serialization, prompt hashing, and native wire hashing
- No provider, database, tracing, TTS, summarization model, or serving compiler mutation was used

## Retained projection

- Every stable canon fact, timeline item, competency, and limitation, verbatim
- The first authored self-story, three persona-specific voice lines, and the first interest plus first conversation-material choice, verbatim
- Current stage, literal speech level, addressee stance, disclosure ceiling, affection ceiling, initiative policy, and the first current expression delta
- Every enabled reaction loop as exact first-sentence `trigger → default → flip`
- Meeting context, all selected current-scene facts, and the first two scene boundaries
- Exact history roles and in-band boundaries: `user` is the partner and `assistant` is the actor
- A dynamic EMPTY/PRESENT history state and an explicit `current user visual/vocal evidence = not provided` rule, with direct user disclosure as the only exception
- One actor SYSTEM message, real history messages, and the current USER message; no synthetic acceptance or fixed serving dialogue example
- The normal-turn settlement guard and the authority of an explicit `requiredCharacterAct` in a final request

## Deliberate omissions

- Needs, fears, values, blind spots, non-negotiables, appraisals, impulses, gains, and costs are omitted because the ablation tests whether repeated psychiatric explanation was crowding out the spoken reply. The first self-story and enabled trigger/default/flip paths retain a compact causal flaw signal.
- Expression-pattern records, the generic voice preface, and voice lines after the three-line idiolect slice are omitted because their repeated behavioral paraphrases materially increase prompt size.
- Full routines, responsibilities, and social-tie inventories are omitted. A bounded set of exact interests and conversation material gives the actor ordinary choices without loading every life field.
- Loop repairs, forbidden-shortcut prose, later sentences, and stage-adjustment lines are omitted. Global boundary rules and the short flip path remain; this is the largest intentional behavior-detail ablation.
- Full entry-posture prose is omitted where it repeats current-scene or relationship facts. Its operative register and disclosure/affection/initiative limits remain explicit.
- Relationship-canon repeats and activity-candidate inventories are omitted from the actor view; exact current-scene facts and boundaries remain nearest the current user input.
- Scene boundaries after the first two are omitted to keep the comparison below its input budget; every positive current-scene fact remains verbatim.
- Serving frame prose, assessor instructions, output repair, and user-final-message authoring are not copied. Their exact source files and hashes remain attached to every row for comparison provenance.

## Reproduce

From the repository worktree:

```text
.venv/bin/python outputs/natural-dialogue-20260905/generate_compact_actor_ablation.py --output-dir /tmp/compact-actor-ablation-development
```

The command refuses an existing output directory, writes 25 harness-compatible request rows, verifies both hashes from the serialized messages, and exits without provider access.
