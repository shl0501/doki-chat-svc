### Spec Compliance

- ✅ Spec compliant. The CLI defaults to the 25-call development dry run, requires explicit `--execute`, caps live selections at 120, and fixes concurrency at three (`scripts/evaluate_natural_dialogue.py:47-49`, `scripts/evaluate_natural_dialogue.py:773-841`).
- ✅ The harness resolves the selected data root through the native content resolvers, prompt compiler, model registry, author-client factory, and Gemini message conversion, with tracing explicitly disabled and no database or TTS integration (`scripts/evaluate_natural_dialogue.py:24-41`, `scripts/evaluate_natural_dialogue.py:409-537`, `scripts/evaluate_natural_dialogue.py:617-635`).
- ✅ Evidence includes exact compiled messages, native wire content and hashes, revisions/digests, model settings, raw output text, usage, provider telemetry, deterministic signals, and sanitized errors (`scripts/evaluate_natural_dialogue.py:478-528`, `scripts/evaluate_natural_dialogue.py:596-672`). The executor writes and flushes each resolved request before submitting it, and generated follow-ups are recompiled with the actual preceding output (`scripts/evaluate_natural_dialogue.py:705-765`).
- ✅ Live evidence is protected by exclusive creation of `results.jsonl` and `requests.jsonl`, with an earlier guard that also prevents a dry run from replacing requests paired with existing live results (`scripts/evaluate_natural_dialogue.py:705-708`, `scripts/evaluate_natural_dialogue.py:803-827`). Provider and dependency failures are recorded and make the command exit nonzero (`scripts/evaluate_natural_dialogue.py:687-703`, `scripts/evaluate_natural_dialogue.py:720-747`, `scripts/evaluate_natural_dialogue.py:834-841`).
- ✅ The frozen corpus covers five characters and all twenty chapters and includes the required ordinary, recall, role, profanity, insult, protected-group hate, romance, explicit-redirection, and multi-turn/repetition probes (`data/evaluation/natural-dialogue-v1/cases.json:1-374`, `data/evaluation/natural-dialogue-v1/cases.json:376-400`). Fixed assistant histories are labeled `REGISTER_RECOVERY_STRESS`, while generated repetition follow-ups are labeled `GENERATED_CONTEXT` (`data/evaluation/natural-dialogue-v1/cases.json:37-45`, `data/evaluation/natural-dialogue-v1/cases.json:364-373`).
- ✅ Deterministic diagnostics explicitly identify themselves as signals requiring human review and do not assign a naturalness grade (`scripts/evaluate_natural_dialogue.py:579-593`).

### Strengths

- Corpus parsing rejects malformed dimensions, unsupported history modes, duplicate cases, cross-split duplicate inputs, and forward or missing generated-response dependencies early (`scripts/evaluate_natural_dialogue.py:104-292`, `scripts/evaluate_natural_dialogue.py:295-348`).
- Request/result provenance is unusually strong for an evaluation harness: prompt and native-request hashes are copied into results, actual provider model and usage are preserved, and credential-bearing exception strings are deliberately excluded (`scripts/evaluate_natural_dialogue.py:599-672`).
- Dependency scheduling remains bounded by the same three-worker executor and emits `UpstreamGenerationFailed` when no real generated text exists, avoiding synthetic follow-up evidence (`scripts/evaluate_natural_dialogue.py:705-769`).
- Tests exercise the task's important behavioral seams: frozen split sizes and coverage, exact chapter/opening selection, provider-free default behavior, overwrite refusal, the 120-call limit, generated-output chaining, credential-safe error persistence, and nonzero failure behavior (`tests/test_natural_dialogue_evaluation.py:13-379`). Reported verification is pristine: 14 tests passed and Ruff reported no findings (`.superpowers/sdd/2026-09-05-natural-character-dialogue/task-3-report.md:112-136`).

### Issues

#### Critical (Must Fix)

- None.

#### Important (Should Fix)

- None.

#### Minor (Nice to Have)

- None.

### Assessment

**Task quality:** Approved

**Reasoning:** The implementation meets the offline-first, bounded-execution, corpus-coverage, native-path, exact-evidence, and failure-surfacing requirements with focused tests around the highest-risk paths. The deterministic fields are correctly limited to diagnostics and never presented as naturalness judgments.

**Checks:** The review package output cut the new harness hunk mid-function, so the permitted focused read covered `scripts/evaluate_natural_dialogue.py:1-845`. A focused interface check for raw usage/result preservation confirmed `TextAuthorCompletion.usage` is a JSON-ready dictionary and that the native adapter normalizes its token counts (`src/relationship_quest_chat/ports/author.py:82-93`, `src/relationship_quest_chat/adapters/llm/gemini_native.py:415-435`). The corpus SHA-256 was checked as `f093dc572cf082d585a2a827acfa208374604193ee91170b3b32dac16440034b`. Per review constraints, the reported 14 tests and all provider/database/live paths were not rerun.
