### Finding Verdicts

- **Frame interpolates `character_name` into Korean particles yielding `박세라은(는)`/`박세라이`/`박세라으로`; neutral actor phrasing needed.** — ADDRESSED. The v13 frame now places the dynamic name on independent label lines such as `캐릭터 이름: {character_name}` and `발화자: {character_name}`, and rewrites the actor/register instructions with neutral phrases (`data/prompt_frames/split-frame-r5-v13.json:5`, `data/prompt_frames/split-frame-r5-v13.json:15`, `data/prompt_frames/split-frame-r5-v13.json:16`, `data/prompt_frames/split-frame-r5-v13.json:56`, `data/prompt_frames/split-frame-r5-v13.json:57`, `data/prompt_frames/split-frame-r5-v13.json:58`). The focused rendering test covers 박세라 and asserts the malformed rendered forms are absent (`tests/test_actor_dialogue_prompting.py:95`, `tests/test_actor_dialogue_prompting.py:114`).

### New Breakage in the Fix Diff

None. The added current-history status blocks are optional for v2 frames (`src/relationship_quest_chat/domain/prompting/frame.py:46`, `src/relationship_quest_chat/domain/prompting/frame.py:447`) and validated exactly when present (`src/relationship_quest_chat/domain/prompting/frame.py:454`). The v3 compiler passes actual dialogue history into the actor contract for normal/final turns and an empty tuple for openings (`src/relationship_quest_chat/domain/prompting/split_dialogue.py:79`, `src/relationship_quest_chat/domain/prompting/split_final.py:86`, `src/relationship_quest_chat/domain/prompting/split_opening.py:82`), and the shared actor assembler renders exactly one `EMPTY`/`PRESENT` status plus the active register reassertion after the turn block (`src/relationship_quest_chat/domain/prompting/actor_dialogue.py:63`, `src/relationship_quest_chat/domain/prompting/actor_dialogue.py:73`). The added tests verify those placements for dialogue and final prompts (`tests/test_actor_dialogue_prompting.py:187`, `tests/test_actor_dialogue_prompting.py:219`, `tests/test_actor_dialogue_prompting.py:349`).

### Out-of-Scope Observations

None.

### Verdict

**Fix round:** All findings addressed, no new Critical/Important breakage. I did not re-run the reported suite; the appended report names the focused and broader compiler suites as `45 passed` and `156 passed`, with Ruff and `git diff --check` also reported green (`.superpowers/sdd/2026-09-05-natural-character-dialogue/task-1-report.md:102`, `.superpowers/sdd/2026-09-05-natural-character-dialogue/task-1-report.md:108`, `.superpowers/sdd/2026-09-05-natural-character-dialogue/task-1-report.md:110`).
