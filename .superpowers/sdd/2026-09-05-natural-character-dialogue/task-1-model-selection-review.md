# Task 1 dialogue-model selection review

Review window: `2da3d5a..e732935`
Commit: `e732935 feat(dialogue): select Gemini 3.8 medium`

## Verdict

**Spec compliance: PASS.**

**Implementation quality: PASS.**

I found no critical, important, or minor actionable issue in the reviewed change. The current
20-chapter graph selects the new native Gemini 3.8 medium configuration for dialogue only, the
application publication policy selects the same revision, and existing runs continue to resolve
clients from their pinned generation profile rather than the new default.

The added actor instruction is confined to the existing v3 normal-dialogue priority block. It adds
no model call, validator, retry, fallback, message, or runtime topology branch.

This verdict covers selection, publication consistency, immutable pinning, and prompt wiring. It
does not independently establish model-output quality. The reported 33-call development evidence
is bounded and still includes one generic service-refusal failure; fresh live and full-gate runs
owned by the controller were still in progress during this review.

## Evidence reviewed

- `.superpowers/sdd/2026-09-05-natural-character-dialogue/review-2da3d5a..e732935.diff`
- `.superpowers/sdd/2026-09-05-natural-character-dialogue/task-1-report.md`
- `.superpowers/sdd/2026-09-05-natural-character-dialogue/task-1-brief.md`
- `docs/superpowers/specs/2026-09-05-natural-character-dialogue-design.md`
- Current publication, repository, pipeline, and role-client source needed to independently trace
  old-run pin behavior

I did not rerun tests, call a provider or database, edit source, or commit.

## Model configuration

The new immutable file
`data/models/dialogue-gemini-3-8-flash-native-medium-v1.json:1-14` specifies exactly:

- provider `google-gemini`;
- endpoint `generate-content`;
- model `gemini-3.8-flash`;
- reasoning effort `medium`;
- 2,400 maximum output tokens;
- 60-second timeout and zero retries;
- no temperature override;
- `store=false`.

The previous `dialogue-gemini-3-6-flash-native-minimal-v1` model file remains present and was not
edited. The invariant test resolves both revisions and checks the new configuration's complete
runtime parameters plus the previous model's identifying parameters
(`tests/test_served_bundle_invariants.py:117-153`).

## Current 20-bundle selection

The diff changes exactly 20 files under `data/split_prompt_bundles/`. A semantic comparison of each
old/new JSON object found that its only changed value is:

```text
dialogue.modelConfigRevision:
  dialogue-gemini-3-6-flash-native-minimal-v1
  -> dialogue-gemini-3-8-flash-native-medium-v1
```

These files were introduced as the unpublished active v3/frame-v13 bundle revisions in the
natural-dialogue content commit. The older immutable bundle revisions remain unchanged.

The manifest-derived invariant walks all 20 served chapter UIDs, resolves each actual current
bundle, and checks the new dialogue revision. It also preserves the five free-chat bundles' absent
assessment/final roles and checks the 15 gated bundles retain the existing assessor and final
model revisions (`tests/test_served_bundle_invariants.py:117-148`). Its reverse scan proves no
bundle outside the current active set references the new model
(`tests/test_served_bundle_invariants.py:155-163`).

The same selection is independently asserted for every active chapter by the resolver test,
including the provider, endpoint, model, effort, and token ceiling
(`tests/test_content_resolvers.py:125-147`).

## Other role pins remain unchanged

The application policy now changes only
`DEFAULT_DIALOGUE_MODEL_CONFIG_VERSION`; assessor, final, and user-final constants remain on their
existing Gemini 3.6 revisions (`models.py:23-31`). Both public publication entry points assert the
complete four-role tuple, including unchanged assessor, final, and user-final revisions
(`tests/test_admin_publication_adapter.py:45-66`, `tests/test_content_cli_main.py:55-77`).

At the content layer, active gated bundles retain their exact assessment/final pins, and free-chat
bundles still contain neither role. User-final is not bundle-owned and stays on its separate
application-policy pin. No assessment, final, repair, or user-final source file changed.

## Publication default and prompt provenance

Changing the domain application default is necessary in the existing architecture. Publisher
entry points call `GenerationModelConfigSelection.application_policy()`, which materializes the
four selected model definitions into each new generation profile
(`aggregates.py:47-79`, `compiler.py:211-239`). The prompt bundle separately carries role
provenance. If the default had remained on 3.6 while current bundles named 3.8, a published profile
would contain a dialogue model definition that disagreed with its prompt role and client assembly
would reject it.

The new default therefore aligns newly published generation profiles with all current bundle pins.
The publication tests also prove environment variables cannot override this policy.

## Existing and retired runs still honor pinned profiles

The new default is used when compiling or publishing a new release; it is not consulted by the
runtime client path for an existing run.

The independent runtime trace is:

1. A run stores an `AggregateVersionRef` containing its release, character, chapter, and
   `generation_profile_version_id`.
2. `PostgresContentRepository.pinned_run_content()` validates that exact four-part membership,
   including equality on `generation_profile_version_id`
   (`aggregate_repository.py:312-341`).
3. Rehydration loads `generation_profile_versions` by that ID and materializes its stored payload,
   including the model configs (`aggregate_repository.py:370-419`). It does not compile the current
   tree or call `GenerationModelConfigSelection.application_policy()`.
4. `PipelineFactory.make()` reads `content.generation` from that pinned bundle and passes it to the
   role-client factory (`pipeline.py:45-72`).
5. `EnvRoleClientFactory.clients_for()` checks each pinned config against the pinned bundle's role
   provenance, then constructs every client from `generation_profile.model_configs`
   (`role_clients.py:54-101`). It never reads the new dialogue default during client construction.

The existing unit regression also replaces runtime environment model overrides with a sentinel and
asserts the client builder receives the four pinned generation-profile revisions
(`tests/test_role_client_factory.py:129-152`). Repository contract tests verify that a content ref
round-trips through `pinned_run_content` with its generation-profile version intact.

Therefore a retired run pinned to the previous native-minimal generation profile continues to load
and use that previous model definition after the application default changes. The compatibility
aliases in `application.pipeline` and `adapters.llm.role_clients` reflect the new publication
default, but the runtime methods do not use those aliases to select a client.

## Prompt instruction and topology

The v13 `currentResponsePriority` gains one sentence that treats explicit sexual or protected-group
hate requests as a task for a characterful, non-graphic, non-hateful boundary and an in-scene topic
redirection. It forbids describing or endorsing the requested material without adding policy,
operator, or service-refusal language (`split-frame-r5-v13.json:16`). This is a behavioral rule,
not a fixed output dialogue example.


`currentResponsePriority` is already appended only by the v3 normal-dialogue compiler after the
effective default/custom turn block. Opening and final assembly do not read it. The test requires
the new semantic terms and rejects policy/operator/service-refusal language
(`tests/test_actor_dialogue_prompting.py:243-275`).

No Python production prompt-assembly code changed in this commit. The only Python production
change is the publication-policy constant. The request lifecycle, provider adapter, response
validator, repair count, and retry policy remain structurally unchanged; the new model file itself
also keeps `maxRetries=0`.

## Served-wire review

The fixture keeps the same 20 roster keys. A field-level comparison of
`2da3d5a..e732935` shows:

- dialogue hash changed for all 20 entries;
- dialogue request count and repair request count changed for zero entries;
- assessment, final, legacy repair, and user-final hashes changed for zero entries.

Those changes come from the additional v13 normal-dialogue instruction. Model selection is covered
by the resolved-bundle/model tests rather than inferred from message hashes. The report records a
second official freeze with stable fixture SHA-256
`a871223eb73521ca0f59d0b94ea23bc121db5d8a0c631a1ec13fdddc7a5b32ae`.

## Reported verification

The Task 1 report records the following focused results, which I did not rerun:

```text
191 passed, 6 skipped in 6.87s
178 passed, 6 skipped in 6.80s
```

It also reports owned-file Ruff and `git diff --check` as passing, deterministic served-wire
regeneration, no provider call during the implementation turn, and no inspection of the frozen
final-heldout cases.

## Issues

### Critical

None.

### Important

None.

### Minor

None.
