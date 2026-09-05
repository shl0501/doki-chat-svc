# Task 4 integration review

Review window: `d78e75b..e4ff075`

The supplied diff package was read once. Its rendered output ended in the middle of later hunks, so the additional source reads were limited to the concrete integration risks named in the task: synthetic-fixture isolation, current active-content canary wiring, active frame/register handling, chapter inventory coverage, and served-wire semantics. I did not rerun the reported tests or make provider, database, or network calls.

### Spec Compliance

- ❌ **The real-pipeline integration assertion no longer proves chapter-specific register propagation.** See the Important issue below. This leaves Task 4's integration evidence incomplete for the design requirement that persona idiolect remain separate from the active chapter honorific register.
- ✅ The historical repository fixture is isolated from the shipping ACTIVE graph: it removes copied ACTIVE quest pointers before adding exactly two synthetic canonical-UID quests (`tests/support/content_artifacts.py:173-179`, `tests/support/content_artifacts.py:181-229`), and a consumer asserts the resulting pointer set exactly (`tests/test_split_run_repository_contract.py:114-129`). Its copied prompt bundles remain pinned to frame v12 (`tests/support/content_artifacts.py:96`, `tests/support/content_artifacts.py:202-205`).
- ✅ The offline provider canary now compiles the real worktree `data/` graph and injects that `CompiledContentRepository` into `_new_run`, so it no longer opens a current UID against the synthetic historical fixture (`tests/test_chat_canaries.py:510-522`; `tests/test_split_run_repository_contract.py:176-202`).
- ✅ Synthetic character-pack bundles use unique test-only revisions and derive both frame and writer register from current active shipping content (`tests/support/character_pack_template.py:44-46`, `tests/support/character_pack_template.py:98-113`, `tests/support/character_pack_template.py:160-182`). The shipping ACTIVE pointers remain in this fixture by design, and compiler validation remains the one-frame invariant rather than a production relaxation.
- ✅ The chapter inventory now represents immutable duplicate revisions explicitly and checks all 69 files, including ambiguity rejection for both historical duplicate revisions and free-chat background assets (`tests/test_chapter_template_assets.py:14-17`, `tests/test_chapter_template_assets.py:239-273`).
- ✅ The refreshed served-wire fixture still has exactly 20 entries, one active dialogue call and zero repair calls per entry, with 15 gated role triples and five free-chat null role triples. The unchanged snapshot contract compares complete per-chapter records and separately fixes the roster and field set (`tests/test_served_wire_snapshot.py:22-53`, `tests/test_served_wire_snapshot.py:103-108`). This is consistent with the report's field-level account; it does not by itself claim to grade model output quality.
- ✅ No production source, authored content, or old immutable revision file appears in the integration diff. The legacy reconstruction remains based on explicit old quest revisions and removes newer generations only inside a copied test tree (`tests/test_content_bump.py:41-78`, `tests/test_content_bump.py:110-143`).
- ✅ The report provides credible, scoped evidence: 43 reported canaries and 2,848 reported tests passed with 293 skipped, with PostgreSQL explicitly excluded (`.superpowers/sdd/2026-09-05-natural-character-dialogue/task-4-fixture-report.md:182-194`). These results were not rerun for this review.

### Strengths

- The two fixture purposes are cleanly separated. Historical repository compatibility stays on v12, while current canary coverage uses the active v13 graph.
- The test-only character-pack bundle cloning preserves source prompt-role payloads while changing only revision identity, frame, and register. This avoids modifying immutable shipping artifacts.
- The chapter inventory is stronger than a flat chapter-ID uniqueness assertion: it records every immutable revision and exercises the intended ambiguity failure path.
- The served-wire report distinguishes semantic topology from changed prompt hashes and discloses the limits of deterministic wire checks.

### Issues

#### Critical

None.

#### Important

1. **The POC acceptance test can pass when the compiled dialogue and final requests omit the active speech-level block.** `test_poc_dialogue_and_final_prompts_use_writer_register_v3_with_poc_display_name` says it proves writer-register v3 through the real `PipelineFactory`/`SplitPromptCompiler` path, but its wire assertions only require `"차성우"` and `[ACTOR_IDENTITY]` (`tests/test_poc_live_play_acceptance.py:575-611`). The separate `content.prompt_bundle.writer_register == "v3"` assertion and prompt-version metadata checks (`tests/test_poc_live_play_acceptance.py:598-615`) prove configuration selection, not that the relationship profile's register was compiled into either provider request. In the reviewed change, this replaced the prior spoken-register assertion with an unrelated identity assertion. A regression that drops `[ACTIVE_SPEECH_LEVEL: <profile speech level>]` from dialogue or final wiring would therefore remain green, contrary to the task's no-weakened-assertions constraint and the spec's idiolect/register separation requirement. Keep the actor-identity checks, but also assert the exact active speech-level marker derived from the resolved profile in both `dialogue_wire` and `final_wire`.

#### Minor

None.

### Assessment

**Spec verdict:** Not fully compliant. The fixture integration itself preserves pinned content and the production one-frame invariant, but the changed end-to-end test no longer establishes register propagation through the real pipeline.

**Task quality:** Needs fixes

**Reasoning:** The implementation is otherwise focused and credible, and the reported gate is comprehensive within the instructed offline scope. The missing register assertion is material because it weakens the precise integration behavior the test name, comment, and design contract say is covered. Restoring an exact active speech-level assertion for dialogue and final requests should resolve the finding without changing production behavior.
