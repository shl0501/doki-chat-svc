# Selective Spoken Dialogue Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development to implement this plan task-by-task. Steps use checkbox syntax for tracking.

**Goal:** Deliver shorter spoken character dialogue without flattening character voice.

**Architecture:** Preserve the actor call. A frame-pinned optional selector chooses original sentences from long drafts through native structured output, then validates and releases final text atomically.

**Tech Stack:** Python, Gemini native SDK, immutable JSON content, pytest.

**Spec:** `docs/superpowers/specs/2026-09-07-selective-spoken-dialogue-design.md`

## Global Constraints

- Keep Gemini 3.6 Flash native / minimal / 600 output tokens for both dialogue stages.
- Preserve all real dialogue history and the actor wire; do not add example dialogue or fake acceptance turns.
- Target 2–3 sentences; four is the final maximum, 400 characters is the final character maximum.
- Short drafts (≤3 sentences and ≤120 characters) remain byte-identical and use one provider call.
- Preserve character-specific hostility, affection and resolved speech level.
- No unvalidated draft or editor JSON may reach UI, TTS, transcript or assessment.
- Preserve old frames and use immutable content revisions for opt-in.
- No deployment, production database changes or deletion of prior evidence.

### Task 1: Native structured completion capability

Files: `ports/author.py`, `adapters/llm/gemini_native.py`, native adapter tests.

Produces `AsyncStructuredAuthorClient.complete_structured_async(StructuredAuthorRequest) -> StructuredAuthorCompletion` and native sync `complete_structured`. Extend completion optional endpoint/chunk_count telemetry. Reuse native streaming, timeout, thought filtering, tracing and cancellation. Set application/json and response_json_schema only for structured calls. Plain-text wire stays identical. Parse JSON object, reject malformed/nonobject output with AuthorClientError. No endpoint/model switch.

- [x] Add tests for schema config, sync/async payload, malformed JSON, thought filtering, cancellation and unchanged plain text.
- [x] Run tests and observe missing capability failures.
- [x] Implement native capability with shared text streaming internals and optional schema configuration.
- [x] Run native adapter tests; record commands/results and review scoped diff.

### Task 2: Pinned policy and safe application delivery

Files: `domain/prompting/spoken_dialogue.py` (new), `domain/prompting/frame.py`, `split_inputs.py`, `split_dialogue.py`, `application/spoken_dialogue.py` (new), `application/chapter_generation.py`, focused tests.

Consumes Task 1 capabilities. Produces optional `SplitCompiledPrompt.speech_edit_policy`. Frame `writer.speechEdit` object has exact keys `instruction`, `targetSentenceCount`=3, `targetCharacters`=120, `maxSentenceCount`=4, `maxCharacters`=400. Instruction is the tested select_preserve.INSTRUCTION, pinned in frame v25. Reject bad types, unknown keys, invalid bounds. Optional field absent means legacy behavior. Compiler supplies policy outside messages so actor wire is unchanged.

- [x] Add sentence counting tests for decimals, ellipses, punctuation without spaces, paragraphs, empty strings; add parser tests and policy-enabled sync/async pipeline tests.
- [x] Observe failures, then implement eligibility and schema validation: plain integer IDs, dynamic source bounds, unique ascending order, required IDs, total ≤4 sentences and ≤400 chars. Fail on missing/extra keys.
- [x] Build editor messages from pinned instruction and JSON containing `상대의 말`, numbered `대사 후보` and optional `required_sentence_ids`; no persona profile. Use same client/config; retain completions and attempt hashes. Allow at most one repair for structural validation errors.
- [x] Buffer draft deltas for enabled policy, release only validated final text to text/TTS callbacks and async events; short output is byte-identical. Existing proposal/beat guards still apply to delivered text.
- [x] Test no draft/JSON leaks, invalid ID and missing required-sentence rejection, failed edit no completed event, old frame one-call streaming, and sync/async equivalence. Record covering test results and review diff.

### Task 3: Immutable content and actual-model verification

Files: new prompt frame v25 and bumped dependents, active manifest/snapshots, `outputs/utterance-contract-20260907`, evaluation report.

- [x] Use plan_bump/apply_bump to add tested speechEdit policy and update dependents; preserve v15 and all historic content.
- [x] Prove actor message bytes unchanged for the 65-case corpus; regenerate active content wire fixtures.
- [x] Dry-run then execute actual-model conflict validation with final edited responses as followup history. Budget at most 65 actor +130 editor/repair calls; no repeated runs without a specific unresolved question.
- [x] Verify chapter progression and girlfriend dialogue with actual final dialogue, record length distribution, fidelity review, call frequency and latency.
- [x] Run Ruff, canary and ordinary tests using scripts/gate_serving.sh. Review whole change and document any remaining limits.

## Evidence-driven amendment

Task2's final helper uses source-sentence selection from the amended spec, not free rewriting. Preserve the public helper/result interface and buffering. Dynamic `sentence_ids` enum outputs reconstruct original text; reject invalid/duplicate/out-of-order IDs and missing speech-level negotiation IDs. Task3 authors v25, archives the unpublished rejected v24 candidate, and verifies actual application progression. Full evidence and rulings are in the plan workspace ledger and the final evaluation report.

All tasks complete locally. Final evidence and remaining limits: `docs/evaluations/2026-09-07-short-spoken-dialogue.md`. No commit, push, production publish or deployment was performed.
