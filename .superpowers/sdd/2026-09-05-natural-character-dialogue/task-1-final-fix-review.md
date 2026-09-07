# Task 1 final-fix review

Review window: `e4ff075..555881e`
Commits: `a6a523d`, `555881e`
Scope: final normal-dialogue response-priority fix and custom-turn coverage correction

## Verdict

**Spec compliance: PASS.**

**Implementation quality: PASS.**

I found no critical, important, or minor actionable issue in the reviewed change. The code places
one frame-authored priority block on every v3 normal dialogue path, including custom free-chat
turn blocks, without changing opening, final, or v1/v2 assembly. The tests and wire fixture provide
appropriate deterministic evidence for wiring and compatibility.

This verdict covers prompt assembly and compatibility. It does not claim that the new prose will
reliably improve every model response; the design correctly requires separate frozen provider
evaluation for semantic quality.

## Evidence reviewed

- `.superpowers/sdd/2026-09-05-natural-character-dialogue/task-1-brief.md`
- `docs/superpowers/specs/2026-09-05-natural-character-dialogue-design.md`
- `.superpowers/sdd/2026-09-05-natural-character-dialogue/task-1-report.md`
- `.superpowers/sdd/2026-09-05-natural-character-dialogue/review-e4ff075..555881e.diff`
- Current source lines needed to verify the concrete parser/compiler paths

I did not rerun the reported tests and made no provider, database, or network call.

## Findings

### Optional frame field and legacy default

`currentResponsePriority` is optional only for `prompt-frame-v2`; the required writer field set is
unchanged (`frame.py:34-48`, `frame.py:440-447`). `WriterFrame.current_response_priority` defaults
to `None` (`frame.py:248-265`), and the parser assigns `None` when the field is absent
(`frame.py:493-528`). Prompt-frame-v1 still uses the exact v1 field set and therefore rejects this
new field rather than changing the old schema.

The parser applies the existing non-empty-text and brace validation to the new field. Because the
field has no declared placeholders, accidental template placeholders or stray braces are rejected
(`frame.py:656-669`). The parser tests cover both legacy absence and v2 presence
(`tests/test_prompt_frame.py:24-38`, `tests/test_prompt_frame.py:182-198`).

### Correct v3 normal-dialogue placement

The compiler first resolves the effective dialogue turn block through
`dialogue_turn_block(frame, bundle, persona)`. This preserves the existing selection between the
frame default and a bundle override. It then appends `current_response_priority` when present and
passes the combined block into the v3 actor SYSTEM contract
(`split_dialogue.py:69-94`).

`actor_system_message` appends the active speech-level marker after all role blocks, so the final
order is:

```text
effective default/custom turn block
[CURRENT_RESPONSE_PRIORITY]
[ACTIVE_SPEECH_LEVEL: ...]
```

The standard chapter test verifies the priority follows `[CURRENT_TURN]` and precedes the active
register (`tests/test_actor_dialogue_prompting.py:243-273`). The free-chat test verifies the same
ordering from `[FREE_CHAT_TURN]`, while also proving that the custom block remains selected and its
loop ladder remains present (`tests/test_free_chat_prompt.py:70-102`).

The correction preserves the bytes of the 15 standard v3 dialogue prompts: the prior commit's
combined `normalTurnBlock` is byte-identical to the final `normalTurnBlock + "\n" +
currentResponsePriority`. The separate field therefore expands coverage to custom blocks without
altering the already-frozen standard path.

### Normal-dialogue scope only

The new field is referenced by production assembly only in `split_dialogue.py:72-73`, inside the
`writer_register == "v3"` branch. Opening and final compilers do not read it. The final test
explicitly rejects the marker from the final actor contract while retaining the engine-pinned
`requiredCharacterAct` assertions (`tests/test_actor_dialogue_prompting.py:393-436`). The
free-chat opening test still selects its bundle opening block (`tests/test_free_chat_prompt.py:105-128`).

The change adds no message, history record, model request, router, or runtime branch. It only joins
authored text into the existing v3 SYSTEM message before the existing evidence messages and live
user message (`split_dialogue.py:70-94`). The no-fake-history and no-additional-model-call
requirements therefore remain intact.

### Legacy wire compatibility

The v1/v2 compiler path is the unchanged `else` branch beginning at `split_dialogue.py:95`; it
never reads `current_response_priority`. Old frames omit the optional field and parse it as
`None`. The focused v2 regression asserts both absence of `[CURRENT_RESPONSE_PRIORITY]` and the
fixed pre-change prompt hash
`2b4b298526f9ee86439d14fb7e9b94ff925551f234d021ec826b198751ff1201`
(`tests/test_actor_dialogue_prompting.py:276-299`). This is strong evidence for exact legacy
dialogue-wire preservation rather than only structural similarity.

### Twenty active dialogue wires

The reviewed fixture keeps the same 20 roster keys. Comparing the two commits' fixture deltas
shows:

- `e4ff075..a6a523d`: exactly 15 dialogue hashes changed;
- `a6a523d..555881e`: exactly five dialogue hashes changed;
- `e4ff075..555881e`: all 20 dialogue hashes changed;
- assessment, final, legacy repair, user-final, and request-count fields did not change.

The split matches the active roster: 15 standard gated chapters use the default normal turn block,
and five free-chat chapters use custom bundle turn blocks. The second freeze being reported as
byte-stable further supports deterministic fixture generation. These hashes prove complete
serving-wire coverage and path isolation; they do not grade response quality.

## Prompt-contract assessment

The new prose addresses the three stated development failures without fixed output dialogue:

- explicit leave, no-more-explanation, and no-contact choices become boundaries rather than
  persuasion opportunities;
- neutral or positive input receives a direct response before conditional reaction-loop use,
  reducing unsolicited diagnosis, flaw confession, or multi-loop recital;
- immediate recall is restricted to actual user/assistant messages and topics in
  `CURRENT_DIALOGUE_HISTORY`, and persona/life/scene material cannot be rewritten as shared history.

The block remains subordinate to the live turn instruction and is followed by the active register,
which preserves the design's separation of response relevance, persona expression, and chapter
honorific policy. Its semantics are plausible and well scoped, but deterministic parser/compiler
tests cannot establish how consistently an LLM follows them. The Task 1 report accurately states
that limitation rather than treating green tests as model-quality proof.

## Reported verification

The Task 1 report records:

```text
.venv/bin/pytest -q <focused compiler/parser/opening/final/free-chat/wire modules>
186 passed in 0.77s
```

It also reports a 38-case parser-focused verification as green in the controller brief, stable
official fixture regeneration, and no provider call. I did not rerun these commands per review
instruction.

## Issues

### Critical

None.

### Important

None.

### Minor

None.
