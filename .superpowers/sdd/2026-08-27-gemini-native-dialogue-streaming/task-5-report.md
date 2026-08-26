# Task 5 Report: Versioned Content Activation and Rollback Chain

## Status

Verified for commit in the dedicated `codex/gemini-native-dialogue-streaming` worktree.
No database or environment was published, no provider was called, and no production code was changed.
The previous revisions remain in `data/` for pinned runs and rollback.

## Exact revisions

Dialogue bundle activation:

| Source | Target |
| --- | --- |
| `first-meeting-generic-r5-v8` | `first-meeting-generic-r5-v9` |
| `first-date-musical-r5-v7` | `first-date-musical-r5-v8` |
| `some-date-yajang-r5-v7` | `some-date-yajang-r5-v8` |
| `wang-first-meeting-night-store-r10` | `wang-first-meeting-night-store-r11` |
| `wang-first-date-photo-booth-r9` | `wang-first-date-photo-booth-r10` |
| `wang-some-date-pojang-r7` | `wang-some-date-pojang-r8` |
| `moon-first-meeting-cafe-r2` | `moon-first-meeting-cafe-r3` |
| `moon-first-date-musical-r2` | `moon-first-date-musical-r3` |
| `moon-some-date-yajang-r2` | `moon-some-date-yajang-r3` |

Every target dialogue role pins `dialogue-gemini-3-6-flash-native-minimal-v1`.
The resolved native config is `google-gemini` / `generate-content` / `gemini-3.6-flash`,
reasoning effort `minimal`, max output tokens `600`.

Cascade revisions:

- Chapters: `first-meeting-cafe-han-musical-v8`, `first-date-musical-v8`, `some-date-yajang-v8`, `wang-first-meeting-night-store-v12`, `wang-first-date-photo-booth-v11`, `wang-some-date-pojang-v9`, `moon-first-meeting-cafe-v3`, `moon-first-date-musical-v3`, `moon-some-date-yajang-v3`.
- Quests: `han-seoyun-quest-v10`, `wang-dagyeong-quest-v11`, `moon-haewon-quest-v3`.
- Active quest pointers now end at those three quest revisions.

## Files

Created:

- Nine `data/split_prompt_bundles/*.json` target revisions listed above.
- Nine `data/chapter_definitions/*.json` target revisions listed above.
- Three `data/quests/*.json` target revisions listed above.

Modified:

- `data/pointers/content-pointers-v1.json`
- `tests/test_content_resolvers.py`
- `tests/test_content_bump.py`
- This report.

`data/models` and all production source files are unchanged. Assessor, final-dialogue, and
user-final compatibility configuration remain unchanged.

## TDD evidence

RED command:

```text
uv run pytest tests/test_content_resolvers.py -k 'every_active_plain_text_dialogue' -v
```

Output: `9 failed, 16 deselected in 0.08s`. All nine cases failed because the active bundles
still resolved to `dialogue-gemini-3-6-flash-minimal-v1`.

GREEN command:

```text
uv run pytest tests/test_content_resolvers.py -k 'every_active_plain_text_dialogue' -v
```

Output: `9 passed, 16 deselected in 0.04s`.

## Cascade and validation evidence

The exact brief `bump --keep-prompt-versions` command produced the expected nine chapter
revisions, three quest revisions, and three pointer updates, followed by:
`wrote 12 file(s), 3 pointer update(s)`.

The requested content suite passed:

```text
uv run pytest tests/test_content_resolvers.py tests/test_content_registry_contract.py tests/test_content_bump.py -v
42 passed, 24 skipped in 0.55s
```

The three requested pack validations all exited 0:

```text
uv run relationship-quest-content pack-validate --data-dir data --quest han-seoyun-quest-v10
uv run relationship-quest-content pack-validate --data-dir data --quest wang-dagyeong-quest-v11
uv run relationship-quest-content pack-validate --data-dir data --quest moon-haewon-quest-v3
```

Repository gates:

```text
uv run ruff check .
All checks passed!

uv run pytest -q
2093 passed, 259 skipped, 1 warning in 26.24s
```

## Commit(s)

```text
content: activate Gemini native dialogue streaming
```

## Self-review

- Each of the nine source/target bundle comparisons differs by exactly four lines: the
  `splitPromptBundleRevision` identity and the dialogue `modelConfigRevision` replacement.
- Dialogue prompts, response schemas, contracts, assessment pins, final-dialogue pins, frame
  revisions, and compiler options were preserved by structural comparison.
- Each generated chapter is equal to its prior active chapter after only chapter revision and
  bundle binding replacement; each generated quest is equal to its prior active quest after only
  quest revision and chapter binding replacement.
- The pointer diff changes only the three active quest revisions. Old source, chapter, and quest
  revisions remain present.
- The active resolver audit covered exactly nine plain-text dialogue cases and confirmed the
  native endpoint/config values above.
- `tests/test_content_bump.py` now derives authored test targets from the active bundle revision;
  this preserves its intended no-overwrite and authored-bundle behaviors after `...r5-v9` became
  the active head.

## Concerns

No task-specific concerns. The full suite has 259 environment-gated skips and one existing
Starlette/httpx deprecation warning; neither is related to this content-only change.
