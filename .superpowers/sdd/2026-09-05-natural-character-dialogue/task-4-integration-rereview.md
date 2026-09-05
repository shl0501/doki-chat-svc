# Task 4 integration scoped re-review

Review window: `555881e..2da3d5a`

Scope: the prior Important finding about missing real-pipeline speech-register assertions, plus regressions introduced by its fix. I read the supplied diff once and reviewed the appended fixture-report evidence. I did not rerun tests or make provider, database, or network calls.

### Prior Finding

**Addressed.** The test now resolves the current quest chapter, persona, and relationship profile, derives the exact `[ACTIVE_SPEECH_LEVEL: <resolved level>]` marker, and renders the full authored speech-level instruction with the resolved character name and `addresseeStance` (`tests/test_poc_live_play_acceptance.py:601-613`). It requires both values in the captured normal dialogue request (`tests/test_poc_live_play_acceptance.py:614-620`) and final dialogue request (`tests/test_poc_live_play_acceptance.py:622-630`).

This closes the original gap: selecting `writerRegister=v3` and correct prompt-version metadata is no longer sufficient for the test to pass when the compiler omits the relationship profile's actual speech-level contract. The actor-identity, partner-name, and prompt-version assertions remain intact.

### New Breakage

None found in the scoped patch. The expected instruction is derived from the same current local content closure used by the default `RunStore`, rather than hardcoding a particular honorific policy. Asserting the full rendered block also covers the profile's addressing stance, while the separate marker assertion detects loss of the explicit active-register boundary.

### Verification Evidence

The appended report records `5 passed in 0.36s` for `tests/test_poc_live_play_acceptance.py` and Ruff success for that file (`.superpowers/sdd/2026-09-05-natural-character-dialogue/task-4-fixture-report.md:223-233`). I treated these as reported evidence and did not rerun them.

### Verdict

**Prior finding:** Addressed

**Scoped quality verdict:** Approved

**Reasoning:** The patch adds the exact assertions requested by the prior review for both runtime writer paths without weakening existing checks or changing production behavior.
