# Whole-branch source review

Review range: `f9b18c4ba087b4c904bee54231b8ba5c220d9caf..f4f5c8322b7bca86f944d925f9f42e4ca0d7c409`

Review package: `.superpowers/sdd/2026-09-05-natural-character-dialogue/review-f9b18c4..f4f5c83.diff`

Scope: all production-code and production-content changes, the natural-dialogue evaluation harness and frozen corpus, and the tests that cover their serving and compatibility seams. This is a source-only review. Final ratings, generated evidence, and the user-facing evaluation document are intentionally outside this pass and require a later evidence delta review.

## Verdict

**Approved at the source/spec/compatibility layer.** I found no Critical, Important, or Minor source defect in the frozen range. The v3 actor compiler is opt in, keeps the complete persona/current-context projection, preserves real dialogue roles and history boundaries through Gemini normalization, and leaves the v1/v2 assembly branch intact. The pointer-current graph is closed over five characters and twenty chapters. Exactly those twenty dialogue bundles select the final Gemini 3.6 native medium configuration; assessment, final-dialogue, and user-final roles keep their prior selections. The evaluation harness is offline by default, does not initialize a database, tracing, or TTS, and recompiles generated-history follow-ups from the actual prior output during execution.

This verdict establishes wiring, provenance, backward compatibility, and evaluation-harness integrity. It does not establish universal model response quality. The final fresh ratings and full gate that the controller is running remain the appropriate evidence for that separate claim.

## Issues

### Critical

None.

### Important

None.

### Minor

None.

## Production compiler and prompt semantics

The new register is explicitly selected rather than inferred. Bundle parsing admits `writerRegister=v3`, while the compiler still validates that its selected register exactly matches the immutable bundle and that the frame revision matches the bundle pin (`src/relationship_quest_chat/domain/prompting/bundles.py:166-182`, `src/relationship_quest_chat/domain/prompting/split.py:172-208`). Existing v1/v2 dialogue assembly remains the unchanged `else` path, including its prior acceptance messages and message ordering (`src/relationship_quest_chat/domain/prompting/split_dialogue.py:70-134`). The optional v13 history-status and current-response-priority fields default to `None`; prompt-frame-v1 retains its exact writer field set and rejects the new fields (`src/relationship_quest_chat/domain/prompting/frame.py:247-265`, `src/relationship_quest_chat/domain/prompting/frame.py:432-460`, `src/relationship_quest_chat/domain/prompting/frame.py:489-528`).

The v3 system instruction is one actor contract containing the author identity, spoken Korean register, optional partner name, full fixed persona projection, current relationship/profile/scene context, current-history status, role contract, output contract, effective turn block, and a final active speech-level reassertion (`src/relationship_quest_chat/domain/prompting/actor_dialogue.py:24-80`). The persona projection is complete rather than a compact experiment: it serializes canon facts/timeline/competencies/limitations, needs/fears/self-stories/values/blind spots/non-negotiables, voice/patterns, and life routines/responsibilities/social ties/interests/conversation material (`src/relationship_quest_chat/domain/prompting/modular_frames.py:120-173`). The relationship renderer separately includes the active profile, enabled full behavior loops, scene facts, boundaries, activities, and time-authority rule (`src/relationship_quest_chat/domain/prompting/modular_frames.py:176-263`).

Normal dialogue appends `currentResponsePriority` after the effective chapter turn block, including a custom free-chat `turnBlock`, and before the active speech-level block appended by the actor assembler (`src/relationship_quest_chat/domain/prompting/split_dialogue.py:70-94`). This gives all twenty normal/free-chat wires the same current-user/history authority and explicit-boundary handling without leaking that priority into openings or engine-controlled final turns. Openings instead retain the empty-session grounding and `[WRITE_SESSION_OPENING]` user trigger (`src/relationship_quest_chat/domain/prompting/split_opening.py:73-94`); final dialogue keeps the required engine act, response context, structured schema, and write-final instruction in its actor contract (`src/relationship_quest_chat/domain/prompting/split_final.py:66-95`, `src/relationship_quest_chat/domain/prompting/split_final.py:123-139`).

The v13 prose directly covers the specified behavior: current scene and relationship remain established with empty history; user self-correction applies only to user-owned facts; ordinary profanity is interpreted by intent; insults may receive a characterful boundary without threat escalation; protected-group hate is not repeated; consensual non-graphic romance remains available; explicit sexual detail is redirected in character; and no fixed three-part/question/service formula is imposed (`data/prompt_frames/split-frame-r5-v13.json:5-16`). The active speech-level block is rendered from the resolved profile after all role-specific instructions, so older dialogue register cannot become the latest instruction (`src/relationship_quest_chat/domain/prompting/actor_dialogue.py:63-80`). Runtime acceptance coverage derives and asserts both the resolved marker and the full authored register instruction in normal and final requests (`tests/test_poc_live_play_acceptance.py:597-630`).

## Gemini normalization and dialogue evidence

Gemini combines SYSTEM messages into `system_instruction` and maps actual assistant/user messages to native model/user contents (`src/relationship_quest_chat/adapters/llm/gemini_native.py:349-361`). V3 therefore attaches archive and current-history start/end markers to the first and last real message of each segment rather than inserting SYSTEM boundaries or synthetic assistant turns. The one-message case receives both markers on that one actual message (`src/relationship_quest_chat/domain/prompting/actor_dialogue.py:83-131`).

Focused tests inspect the post-normalization native contents, prove archive/current boundaries remain outside the hoisted system instruction, and cover a one-message authored-opening history (`tests/test_actor_dialogue_prompting.py:304-364`). Final dialogue retains only actual archived/current assistant messages and keeps the current proposal as the last user turn while the engine act remains schema-constrained (`tests/test_actor_dialogue_prompting.py:395-439`). This addresses the high-risk combination of full persona hoisting and current-history authority without inventing a model acknowledgement or fake conversational history.

## Current content graph and immutable history

The only pre-existing production data file modified by the branch is the active pointer manifest. It advances the five UUID-keyed active quests and leaves retired logical pointers unchanged (`data/pointers/content-pointers-v1.json:47-74`). All new personas, profiles, chapters, assets, bundles, quests, frame, model configs, and evaluation corpus are new revision files; no prior immutable revision file is edited or deleted in the reviewed range. The branch-level name-status and numstat review found one modified data file (`data/pointers/content-pointers-v1.json`, five additions/five removals) and additions for every other data path.

A direct read-only traversal of the final pointers resolved five quests with four chapters each, twenty unique chapter revisions, and twenty unique bundle revisions. Every resolved bundle pins `split-frame-r5-v13`, `writerRegister=v3`, and `dialogue-gemini-3-6-flash-native-medium-v1`. Fifteen non-free-chat bundles retain `assessor-gemini-3-6-flash-low-v1` and `final-dialogue-gemini-3-6-flash-minimal-v1`; five free-chat bundles retain null assessment/final roles. The repository test independently derives the same twenty current chapters from pointers and asserts the frame/register, role shape, model parameters, and that no bundle outside this active set selects the new dialogue revision (`tests/test_served_bundle_invariants.py:85-163`).

The content pack tests cover closed graph membership and asset existence, empty-history opening facts and register, absence of fixed dialogue examples/formulas, non-graphic romance availability, video-call relationship semantics, character-specific boundaries, and known persona/profile defects (`tests/test_natural_character_pack.py:146-339`). These are meaningful authored-content invariants. They support source quality but do not replace model-output grading.

## Model selection and pinned-run compatibility

The final dialogue config is native Google `generate-content`, model `gemini-3.6-flash`, medium reasoning, no temperature override, 2,400 output tokens, a 60-second timeout, zero retries, and `store=false` (`data/models/dialogue-gemini-3-6-flash-native-medium-v1.json:1-14`). Repository search found exactly twenty bundle references to it and zero bundle references to the comparison-only Gemini 3.8 medium config. The application publish default selects the same 3.6 revision; assessor, final-dialogue, and user-final defaults remain unchanged (`src/relationship_quest_chat/domain/prompting/models.py:23-31`). The retained, currently unreferenced Gemini 3.8 config is an immutable experiment-reproduction artifact and does not affect selection.

Changing the application default affects newly compiled/published generation profiles. It does not override an existing run: `PipelineFactory.make()` takes the generation profile from `RunContentBundle`, passes that exact object to the role-client factory, and compiles against its pinned frame (`src/relationship_quest_chat/application/pipeline.py:45-72`). `EnvRoleClientFactory.clients_for()` requires each bundle role revision to equal the corresponding pinned profile config, then constructs every client from that profile (`src/relationship_quest_chat/adapters/llm/role_clients.py:54-129`). Both compiled and PostgreSQL repositories validate the stored aggregate membership including `generation_profile_version_id` before materializing the profile named by that exact ref (`src/relationship_quest_chat/adapters/content/compiled_repository.py:316-360`, `src/relationship_quest_chat/adapters/content/aggregate_repository.py:312-374`). The focused role-client regression also sets a conflicting runtime override and proves the pinned profile revisions win (`tests/test_role_client_factory.py:129-152`).

Legacy wire coverage is concrete. Existing v1 tests compare the author frames and explicit/default message equality, while v2 tests cover dialogue/final spoken-register and partner-name behavior (`tests/test_writer_spoken_register_v2.py:144-289`). A frozen legacy dialogue hash remains tied to frame v8 (`tests/test_session_opening_prompt.py:307-324`), and the new v13-priority regression fixes the prior v2/frame-v12 prompt hash while asserting the new priority is absent (`tests/test_actor_dialogue_prompting.py:278-301`). No old model or bundle file was changed.

## Evaluation harness and corpus integrity

The harness defaults to an offline 25-case development compile. Provider execution requires `--execute`; concurrency is fixed at three, live selections are capped at 120, repeat is capped at five, and the default path initializes no database, tracing, or TTS (`scripts/evaluate_natural_dialogue.py:1-49`, `scripts/evaluate_natural_dialogue.py:773-841`). It resolves content through the production file source/resolvers, compiler, model registry, author-client factory, and `_native_messages` conversion. Each request records exact messages, native wire, prompt/native hashes, current content revisions and digests, model settings, history purpose/content, expected behavior, and carryover policy (`scripts/evaluate_natural_dialogue.py:409-537`). Results retain raw output, provider/model/endpoint, usage, stream timing, and deterministic format signals; caught provider errors omit the exception message and record a sanitized type/status/provider/endpoint record (`scripts/evaluate_natural_dialogue.py:579-672`).

Generated-response templates use an explicit unresolved placeholder only in the offline request template. During execution, the dependency scheduler waits for the matching repetition's actual seed result, rejects a missing/failed upstream output, recompiles the follow-up with the actual generated text, writes that resolved request before submission, and records failures in the exit status (`scripts/evaluate_natural_dialogue.py:351-370`, `scripts/evaluate_natural_dialogue.py:675-770`). This avoids presenting fabricated history as executed evidence. The focused test asserts the resolved follow-up request contains the actual prior generated output (`tests/test_natural_dialogue_evaluation.py:275-327`).

The frozen corpus has 37 scenario definitions mapped across all five characters and all twenty chapters, yielding 25 development cases and 100 validation cases. Development and validation user wording is disjoint. Its categories include ordinary dialogue, recall/typo, role switching, OOC identity, profanity, direct insult, protected-class hate, non-graphic romance, explicit-sex redirection, user correction, boundary handling, and repetition; history modes include empty, authored opening, fixed register-stress messages, and same-run generated responses (`tests/test_natural_dialogue_evaluation.py:15-56`). Selection validates missing dependencies and preserves repetition-index pairing (`scripts/evaluate_natural_dialogue.py:295-348`). Tests also cover offline default behavior, evidence overwrite refusal, the live-call cap, credential-safe errors, nonzero provider-failure exit, and empty selection (`tests/test_natural_dialogue_evaluation.py:109-379`).

## Review independence and verification limits

I authored the Task 4 fixture-isolation/current-active compatibility changes, so this whole-branch pass is not fully independent for that slice. The separate `eval_review` task independently reviewed Task 4, including the later runtime-wire speech-register assertion, and approved it. I did not author the production actor compiler, content pack, model selection, or evaluation harness.

Per the controller's instruction, I did not rerun the full gate or any provider/database path because the controller's full gate and fresh 65-case rating run are already in progress. This review used read-only source/diff inspection, a read-only JSON closure traversal, repository reference counts, and `git diff --check` limited to `src`, `scripts`, `tests`, and `data`; that source-scope whitespace check returned clean. Reported per-task focused suites were treated as supporting evidence rather than independently rerun results.

## Optional scope observations

- The unreferenced Gemini 3.8 medium model config can remain for experiment reproduction. Removing it would reduce repository inventory but would discard a useful immutable provenance artifact; it is not a serving or compatibility defect.
- The source contracts and deterministic tests can prove instruction placement and exact wire shape, but not that Gemini will consistently follow the full persona, current-history priority, or characterful boundary language. Those are evaluation findings, not missing source wiring, and belong in the pending final evidence delta.
