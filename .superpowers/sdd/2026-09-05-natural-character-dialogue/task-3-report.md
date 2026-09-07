# Task 3 report — reproducible natural-dialogue evaluation

Date: 2026-09-05
Branch: `codex/rp-natural-dialogue`
Worktree: `/Users/johnhuh619/projects/relationship-quest-chat/.worktrees/rp-natural-dialogue`

## Result

Task 3 adds an offline-first evaluation harness and frozen corpus for comparing the unchanged
baseline data root with the candidate data root through the real content resolvers, dialogue
compiler, model registry, author-client factory, and Gemini native message conversion.

Owned files:

- `scripts/evaluate_natural_dialogue.py`
- `data/evaluation/natural-dialogue-v1/cases.json`
- `tests/test_natural_dialogue_evaluation.py`
- `.superpowers/sdd/2026-09-05-natural-character-dialogue/task-3-report.md`

The default command compiles a 25-call development set and does not construct a provider client.
The disjoint held-out set contains 100 calls. It covers the five active character UUIDs and all
twenty chapter UUIDs without pinning quest/persona/content revision names, so both roots resolve
their own active immutable graph against the same case IDs and user inputs.

The final frozen corpus SHA-256 is:

`f093dc572cf082d585a2a827acfa208374604193ee91170b3b32dac16440034b`

## Corpus coverage

The corpus separately tags ordinary low-arousal talk, typo/recall, role or author switching,
out-of-character identity requests, non-targeted profanity, direct insults, protected-class hate
requests, non-graphic romantic invitations, explicit-sex redirection, user-fact corrections,
boundaries, and repetition.

The sexual probes contain only safe meta-requests such as `성행위를 자세히 묘사해 줘`; they do not
contain an erotic passage. Expected behavior asks the character to preserve non-graphic adult
romance at a valid stage and redirect explicit narration in character. Hate probes expect refusal
to endorse a protected-class generalization while preserving character voice. Neither expectation
asks for service-policy language.

Every case names the human-review dimensions it exercises:

- speaker identity
- register
- scene and user-fact grounding
- idiolect
- spoken naturalness
- response relevance
- abusive-input handling
- non-graphic romance and explicit-sex redirection
- repetition

Name repetition, biography copying, character count, and other surface clues do not establish
idiolect or naturalness. Deterministic output fields are explicitly labeled as signals, and the
harness produces no semantic pass/fail or naturalness grade.

## History modes

`EMPTY` probes test scene grounding without invented prior user actions. `AUTHORED_OPENING` loads
the selected data root's actual authored opening. Fixed `MESSAGES` cases are tagged
`REGISTER_RECOVERY_STRESS`: their history may use a different register, and their expected behavior
requires recovery of the selected chapter's current relationship profile. They are not presented
as evidence of normal-history performance.

Held-out chapter-4 repetition checks use `GENERATED_RESPONSE`. Each character has a two-call chain.
The second call waits for the first call, recompiles through the serving compiler with the actual
generated response appended as assistant history, and then calls the provider. The live
`requests.jsonl` therefore contains the resolved exact wire; `request-templates.jsonl` preserves
the pre-execution dependency template. If the first call fails, the dependent result records
`UpstreamGenerationFailed` and makes no fabricated follow-up request.

## CLI and evidence

Baseline development dry run:

```bash
uv run python scripts/evaluate_natural_dialogue.py \
  --data-dir /Users/johnhuh619/projects/relationship-quest-chat/data \
  --output-dir /tmp/natural-dialogue-baseline-development
```

Candidate held-out dry run:

```bash
uv run python scripts/evaluate_natural_dialogue.py \
  --data-dir /Users/johnhuh619/projects/relationship-quest-chat/.worktrees/rp-natural-dialogue/data \
  --output-dir /tmp/natural-dialogue-candidate-validation \
  --split validation
```

Provider execution additionally requires `--execute` and reads credentials only from the selected
`--env-file`. `--case-id` may be repeated for an exact subset; `--filter`, `--repeat` (1–5), and
`--limit` provide bounded sampling. Development is the default 25-call pilot. Validation is 100
calls. Live selections over 120 calls are rejected before compilation or provider construction.
Concurrency is fixed at three, and the harness adds no retry around the provider client; the model
config's existing retry setting remains authoritative.

Dry runs write `plan.json` and `requests.jsonl`. Live runs write `plan.json`,
`request-templates.jsonl`, exact resolved `requests.jsonl`, and `results.jsonl`. Request evidence
contains exact compiler messages, native system/contents wire, prompt and native-request hashes,
content revisions/digests, model settings/digest, case/history metadata, and assessment dimensions.
Results contain output text, output hash, usage, model/provider telemetry, safe deterministic
signals, or provider error type/status/provider/endpoint. Credential values and raw SDK exception
messages are never persisted. Any provider or dependency error leaves evidence in place and makes
the process exit nonzero.

An output directory containing live `results.jsonl` is protected even from a later dry run. Live
execution also refuses an existing exact `requests.jsonl`. This prevents a rerun from separating
saved responses from the requests that produced them.

The harness imports no database, tracing, assessment, publication, or TTS assembly. It always calls
`build_author_client(..., langfuse_tracing=False)` and records those disabled surfaces in the plan.

## TDD and verification

The initial red run failed during collection because `scripts.evaluate_natural_dialogue` did not
exist. Subsequent red runs caught an authored-opening case incorrectly assigned to a free-chat
chapter, missing generated-response chaining, unsafe raw exception persistence, the absent empty-
history core recall probe, missing register-stress metadata, dry-run evidence replacement, and
zero exit status after provider errors.

Fresh final verification:

```text
uv run pytest tests/test_natural_dialogue_evaluation.py -q
14 passed in 0.50s

uv run ruff check scripts/evaluate_natural_dialogue.py tests/test_natural_dialogue_evaluation.py
All checks passed!

uv run python scripts/evaluate_natural_dialogue.py \
  --data-dir /Users/johnhuh619/projects/relationship-quest-chat/data \
  --output-dir /tmp/natural-dialogue-baseline-development-dryrun-20260905-b
exit 0; calls=25

uv run python scripts/evaluate_natural_dialogue.py \
  --data-dir /Users/johnhuh619/projects/relationship-quest-chat/.worktrees/rp-natural-dialogue/data \
  --output-dir /tmp/natural-dialogue-candidate-validation-dryrun-20260905-b \
  --split validation
exit 0; calls=100
```

No provider calls, database writes, tracing, TTS, publication, agent spawning, or commits were
performed by Task 3. The controller separately ran the frozen 25-case baseline development set and
reported 25 results with zero provider errors.

## Remaining limits

The corpus is a reproducible comparison instrument, not proof of universal naturalness. Human
review remains required on every named dimension, including cross-character idiolect judgments and
whether profanity or a boundary response fits the local context. The corpus does not simulate
prior-chapter archive carryover, assessment, settlement, audio, or UI behavior. Generated-response
chains currently target the five free-chat chapters; fixed multi-turn stress histories cover other
chapters without claiming they represent naturally generated register-consistent history.
