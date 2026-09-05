### Spec Compliance

- ✅ Spec compliant: the diff adds `writerRegister=v3` acceptance in bundle parsing and compiler validation (`src/relationship_quest_chat/domain/prompting/bundles.py:178`, `src/relationship_quest_chat/domain/prompting/split.py:175`), routes normal/opening/final dialogue through an opt-in v3 actor path (`src/relationship_quest_chat/domain/prompting/split_dialogue.py:70`, `src/relationship_quest_chat/domain/prompting/split_opening.py:73`, `src/relationship_quest_chat/domain/prompting/split_final.py:77`), and keeps the v1/v2 assembly in the `else` branches.
- ✅ Spec compliant: v3 removes synthetic assistant acceptances by building one SYSTEM actor contract plus real evidence messages and the live USER turn (`src/relationship_quest_chat/domain/prompting/actor_dialogue.py:24`, `src/relationship_quest_chat/domain/prompting/actor_dialogue.py:66`, `src/relationship_quest_chat/domain/prompting/split_dialogue.py:70`).
- ✅ Spec compliant: real history boundaries are embedded in the first/last native evidence messages rather than SYSTEM messages, including the one-message history case (`src/relationship_quest_chat/domain/prompting/actor_dialogue.py:66`, `src/relationship_quest_chat/domain/prompting/actor_dialogue.py:98`).
- ✅ Spec compliant: the new frame has shared actor identity, spoken Korean, input/boundary, empty-history/current-scene, romance/safety, register, loop, current-scene, assessment, and final-act rules without fixed dialogue examples (`data/prompt_frames/split-frame-r5-v13.json:5`, `data/prompt_frames/split-frame-r5-v13.json:11`, `data/prompt_frames/split-frame-r5-v13.json:13`, `data/prompt_frames/split-frame-r5-v13.json:15`, `data/prompt_frames/split-frame-r5-v13.json:16`, `data/prompt_frames/split-frame-r5-v13.json:52`).
- ⚠️ Cannot verify from diff: live provider quality and actual Korean naturalness remain outside this task diff; the implementer also reports no live provider call.

### Strengths

The v3 compiler branch is tightly scoped and easy to reason about: one shared `actor_system_message` is reused by normal, opening, and final dialogue, while prior/current dialogue evidence stays in the original USER/ASSISTANT roles (`src/relationship_quest_chat/domain/prompting/actor_dialogue.py:24`, `src/relationship_quest_chat/domain/prompting/split_dialogue.py:70`, `src/relationship_quest_chat/domain/prompting/split_opening.py:73`, `src/relationship_quest_chat/domain/prompting/split_final.py:77`). The new tests cover opt-in bundle parsing, absence of synthetic assistant turns, Gemini system hoisting boundaries, single-message current history, opening grounding, final act pinning, and the frozen v2 prompt hash (`tests/test_actor_dialogue_prompting.py:87`, `tests/test_actor_dialogue_prompting.py:103`, `tests/test_actor_dialogue_prompting.py:154`, `tests/test_actor_dialogue_prompting.py:190`, `tests/test_actor_dialogue_prompting.py:217`, `tests/test_actor_dialogue_prompting.py:245`, `tests/test_session_opening_prompt.py:307`).

### Issues

#### Critical (Must Fix)

None.

#### Important (Should Fix)

- `data/prompt_frames/split-frame-r5-v13.json:5`, `data/prompt_frames/split-frame-r5-v13.json:15`, `data/prompt_frames/split-frame-r5-v13.json:16`, `data/prompt_frames/split-frame-r5-v13.json:52`, `data/prompt_frames/split-frame-r5-v13.json:53`, `data/prompt_frames/split-frame-r5-v13.json:54`: the frame interpolates `{character_name}` directly into Korean subject/instrumental particles, producing malformed prompt text for names such as 박세라: `박세라은(는)`, `박세라이`, and `박세라으로`. This is a quality defect in the authoritative serving prompt and can make the actor contract feel mechanically assembled. Put the name in an independent position, or rewrite these rules around `너는`, `네가`, `네 말로`, or `이 인물은` after the `[ACTOR: ...]` header.

#### Minor (Nice to Have)

None.

### Assessment

**Task quality:** Needs fixes

**Reasoning:** The compiler implementation matches Task 1’s opt-in v3 topology and preserves the important history boundaries, but the new serving frame has repeated malformed Korean placeholder grammar in core actor/register instructions. I did not re-run the reported test suite; I read the packaged diff and performed one focused read-only check of the active fixture register because rewritten legacy tests raised a concrete v2/v3 coverage-risk question.
