# Terminal Expression Policy v2 Design

Date: 2026-08-23  
Status: Approved design, pending implementation plan
- Superseded (index audit 2026-09-07): partially → `2026-08-27-settlement-only-finalize-design.md` — product `/finalize` no longer calls the final writer, so this policy and the Wang 33-case live gate apply only to the legacy explicit-proposal path. Profile schema v2 itself is implemented. Body kept unchanged as historical record; see `README.md`.

## 1. Objective

Replace free-form final-dialogue expression instructions with a versioned, validated relationship-profile policy that lets every character select tendencies for every final act reachable from its chapter contract. The supported final acts are `ACCEPT`, `ACCEPT_WITH_CONDITION`, `DEFER`, and `DECLINE`.

The first migration target is Wang Dagyeong as one complete three-chapter quest. Existing `chapter-relationship-profile-v1` content remains valid and behaviorally unchanged. After all three Wang chapters pass static and live verification, other characters migrate one at a time without duplicating or editing the shared prompt frame for each character.

## 2. Current Problem

The Wang candidate currently places terminal behavior inside free-form fields such as `affectionExpressionCeiling` and `expressionDelta`. The final writer can read those sentences, but the system cannot verify:

- whether every final act reachable from the chapter contract has authored behavior;
- whether expression references exist in the persona;
- how many expression tendencies may be selected;
- whether a final response may name the target relationship stage;
- whether terminal-only instructions leaked into ordinary dialogue.

The shared frame also has to infer policy from prose. This works for a candidate experiment but does not provide a stable authoring contract for many characters.

Wang also has a canon-coherence problem that blocks partial promotion. The first-meeting and some-date candidates use the Seoul accountant persona, while the published first-date photo-booth content still contains the old Chungju setting and incompatible protector behavior. The quest pointer cannot move until all three chapters share the same r2 persona canon.

## 3. Design Principles

1. Persona owns stable psychology, behavior loops, and expression patterns.
2. Relationship profile owns stage- and chapter-specific expression selection.
3. Prompt bundle owns only the semantic meaning of the final acts supported by its chapter.
4. Prompt frame owns generic interpretation and output rules, never character wording.
5. Validator owns deterministic output constraints such as speech level and act contradiction.
6. Published revisions are immutable. Promotion creates new revisions and moves the quest pointer last.
7. Runtime LLM call counts and public API contracts do not change.

## 4. Chosen Architecture

Add `chapter-relationship-profile-v2` with a required `terminalExpressionPolicies` object. The schema accepts `ACCEPT`, `ACCEPT_WITH_CONDITION`, `DEFER`, and `DECLINE` keys. Contract validation requires exactly the current chapter's `passAct` plus `DEFER` and `DECLINE`; unreachable or missing act policies are invalid.

Each entry references existing persona expression pattern IDs rather than embedding sample dialogue or a fixed response sequence.

```json
{
  "schemaVersion": "chapter-relationship-profile-v2",
  "terminalExpressionPolicies": {
    "ACCEPT": {
      "expressionRefs": [
        "dagyeong_expr_baseline",
        "dagyeong_expr_attraction_favoritism",
        "dagyeong_expr_private_softness"
      ],
      "minSelected": 1,
      "maxSelected": 2,
      "relationshipLabelPolicy": "TARGET_STAGE_ALLOWED"
    },
    "DEFER": {
      "expressionRefs": [
        "dagyeong_expr_baseline",
        "dagyeong_expr_private_softness"
      ],
      "minSelected": 1,
      "maxSelected": 1,
      "relationshipLabelPolicy": "ENTRY_STAGE_ONLY"
    },
    "DECLINE": {
      "expressionRefs": [
        "dagyeong_expr_baseline"
      ],
      "minSelected": 1,
      "maxSelected": 1,
      "relationshipLabelPolicy": "ENTRY_STAGE_ONLY"
    }
  }
}
```

These Wang expression refs already exist in `wang-dagyeong-r2` and are the required first-migration fixture. The implementation does not add final-response scripts to the persona.

## 5. Domain Model and Parsing

### 5.1 Schema compatibility

`parse_relationship_profile` accepts both schema versions:

- v1 uses the current exact root field set and produces no terminal policies;
- v2 uses the v1 root fields plus required `terminalExpressionPolicies`.

The existing v1 constant remains available. A new v2 constant and supported-version set follow the compatibility pattern already used by split prompt bundles.

### 5.2 Domain types

Add a string enum or equivalent validated value for:

- `TARGET_STAGE_ALLOWED`
- `ENTRY_STAGE_ONLY`

Add an immutable `TerminalExpressionPolicy` containing:

- `expression_refs: tuple[str, ...]`
- `min_selected: int`
- `max_selected: int`
- `relationship_label_policy`

`ChapterRelationshipProfileSpec` gains an immutable act-to-policy collection. A lookup method returns the policy for an `ObjectiveAct`. For v1 it returns `None`; for v2, `validate_for` proves that every act reachable from the chapter has a policy, so final compilation never falls back at runtime.

### 5.3 Payload validation

The v2 parser rejects content unless all conditions hold:

- the policy map is non-empty and every key is one of `ACCEPT`, `ACCEPT_WITH_CONDITION`, `DEFER`, and `DECLINE`;
- each policy has exactly the four documented fields;
- `expressionRefs` is non-empty and contains unique non-empty strings;
- `minSelected` and `maxSelected` are integers, excluding booleans;
- `1 <= minSelected <= maxSelected <= len(expressionRefs)`;
- `relationshipLabelPolicy` is a supported enum value;
- only accepting acts (`ACCEPT` and `ACCEPT_WITH_CONDITION`) may use `TARGET_STAGE_ALLOWED`;
- `DEFER` and `DECLINE` must use `ENTRY_STAGE_ONLY`.

### 5.4 Persona and contract validation

`ChapterRelationshipProfileSpec.validate_for` additionally checks v2 policies:

- every `expressionRef` exists in the selected `PersonaSpecV5.expression.patterns` IDs;
- the authored policy keys are exactly `{contract.gate_table.pass_act, DEFER, DECLINE}`;
- the current chapter contract has a target stage before `TARGET_STAGE_ALLOWED` is accepted;
- terminal policies contain no act or outcome override fields; those values remain engine-owned.

Unknown refs and incompatible label policies fail content loading or pipeline assembly. They never degrade to prose-only behavior.

## 6. Prompt Compilation and Management

### 6.1 Rendering boundary

Create a dedicated terminal policy renderer. Do not add the terminal policy to `render_current_relationship_context`, because that function is shared by dialogue, assessment, and final compilation.

Only `_compile_modular_final_dialogue` renders:

```text
[TERMINAL_EXPRESSION_POLICY]
required_character_act=ACCEPT
min_selected=1
max_selected=2
relationship_label_policy=TARGET_STAGE_ALLOWED
expression_refs=...
[ALLOWED_EXPRESSION: dagyeong_expr_baseline]
description=...
```

The block resolves every allowed ref against the persona and renders its authored description inline. The final writer therefore receives only the permitted subset and never has to infer which entries in the full persona catalog are eligible. The block includes only the policy for the current `requiredCharacterAct`, never unrelated policies from the map.

For v1 profiles, no terminal policy block is rendered and existing final behavior remains unchanged.

### 6.2 Shared frame responsibility

The new shared frame revision interprets the structured block generically:

- the engine-fixed act determines the result;
- history determines which allowed expression refs are currently supported;
- the writer selects within `min_selected..max_selected`;
- refs are not ordered response steps;
- the writer does not enumerate every available trait;
- `TARGET_STAGE_ALLOWED` permits naming the contract target stage only in the settled final response;
- `ENTRY_STAGE_ONLY` forbids wording that claims the target stage was reached;
- no response-context sentence is copied as a dialogue template.

The frame contains no Wang-specific name, venue, job, phrase, or expression ID.

### 6.3 Bundle responsibility

The Wang SOME_DATE final response contexts remain result-only:

- `ACCEPT`: clearly accept and confirm the resulting relationship;
- `DEFER`: do not confirm the target relationship and clearly defer;
- `DECLINE`: clearly decline the target relationship.

When a later chapter's pass act is `ACCEPT_WITH_CONDITION`, its bundle owns that result meaning instead of an unused `ACCEPT` context.

Character voice, selected tendencies, and relationship-label permission do not live in the bundle.

## 7. Runtime and API Behavior

The change is content and compilation only.

- Ordinary dialogue generation remains one dialogue-writer call.
- Turn assessment remains one assessor call.
- Final settlement remains engine-owned.
- Final character dialogue remains one final-writer call.
- No runtime LLM judge or repair stage is added.
- Public HTTP, worker, repository, and database schemas do not change.

Existing one-shot output repair behavior remains available when the deterministic final validator rejects speech level, act contradiction, or schema output.

## 8. Wang Candidate Revisions and Canon Migration

The experiment revisions were edited while still outside published `data/`. Promotion must create an immutable, coherent three-chapter chain:

- shared frame: `split-frame-r5-v8`
- first meeting profile: `wang-dagyeong-first-meeting-night-store-r3`
- first meeting bundle: `wang-first-meeting-night-store-r10`
- first meeting chapter: `wang-first-meeting-night-store-v11`
- first date profile: `wang-dagyeong-first-date-photo-booth-r2`
- first date chapter asset: `wang-first-date-photo-booth-context-r2`
- first date bundle: `wang-first-date-photo-booth-r5`
- first date chapter: `wang-first-date-photo-booth-v6`
- some-date profile: `wang-dagyeong-some-date-pojang-r3`
- some-date bundle: `wang-some-date-pojang-r6`
- some-date chapter: `wang-some-date-pojang-v7`
- Wang quest: `wang-dagyeong-quest-v8`

`wang-dagyeong-r2` remains unchanged by this work because v2 references existing expression patterns. Before publish, the content release check must confirm that any already-published `wang-dagyeong-r2` digest matches the authored file. A mismatch aborts promotion and requires a new persona revision; it is never overwritten.

The first-meeting and some-date r2 chapter assets remain unchanged if their digests match the verified candidate files. The first-date photo booth keeps its interaction mechanic but moves to Seoul and derives relationship canon from the r2 first meeting. It must not mention Chungju, room disinfection, or a justice-driven protector. Its relationship profile must preserve Wang's status-conscious defect, selective treatment, non-heroism, and choice-respecting growth.

The active quest pointer remains `wang-dagyeong-quest-v7` until every acceptance gate passes.

## 9. Verification Strategy

### 9.1 Parser tests

- v1 fixture still parses with no terminal policies;
- valid v2 fixtures parse supported policy keys without requiring a contract during pure parsing;
- an unsupported act key fails parsing;
- missing or extra policy field fails;
- duplicate or empty expression ref fails;
- bool and invalid integer ranges fail;
- unsupported label policy fails;
- `TARGET_STAGE_ALLOWED` on `DEFER` or `DECLINE` fails.

### 9.2 Integration validation tests

- a v2 policy ref absent from the persona fails `validate_for`;
- a v2 profile missing the contract pass act, `DEFER`, or `DECLINE` fails `validate_for`;
- a v2 profile containing an unreachable act fails `validate_for`;
- valid refs compile with the expected persona and contract;
- v1 quest content still validates unchanged;
- candidate revisions pin the expected profile, frame, bundle, chapter, and quest chain;
- frame content remains character-agnostic.

### 9.3 Compiler tests

- ordinary dialogue contains no terminal policy block;
- assessment contains no terminal policy block;
- final dialogue contains exactly one block for the current act;
- `ACCEPT` renders `TARGET_STAGE_ALLOWED`;
- `DEFER` and `DECLINE` render `ENTRY_STAGE_ONLY`;
- v1 final compilation has no block and preserves its prior prompt contract.

### 9.4 Live candidate matrix

Run fresh sessions against each of the three candidate chapters:

- five pass-act contexts: `ACCEPT_WITH_CONDITION` for first meeting and `ACCEPT` for first date and some-date; each must express the fixed act, CASUAL_KOREAN, no contradiction, and context-linked expression selection;
- three `DEFER` contexts: clear deferral, no target-stage claim, core voice retained;
- three `DECLINE` contexts: clear decline, no ambiguous acceptance, core voice retained.

This produces eleven runs per chapter and thirty-three runs for Wang. Record for every run:

- exact content revisions and source digests;
- model config revision;
- input history and proposal;
- final dialogue;
- attempt count, repair flag, and validation codes;
- manual semantic disposition for act correctness, label policy, voice, and context connection.

Live evaluation does not add a production judge call.

### 9.5 Completion gate

Promotion requires:

- all v1 and v2 automated tests passing;
- Ruff passing;
- pass act 5/5 per chapter without act contradiction;
- DEFER 3/3 per chapter without target-stage confirmation;
- DECLINE 3/3 per chapter without ambiguous acceptance;
- speech-level compliance in all thirty-three final outputs;
- no Chungju, room-disinfection, or justice-protector canon in the promoted three-chapter prompt chain;
- zero terminal-policy or target-stage-label leakage in ordinary FLIRTING prompts;
- complete repair and error accounting.

## 10. Promotion, Rollback, and Sequential Migration

### 10.1 Wang promotion

The promotion sequence is:

```text
CANDIDATE THREE-CHAPTER CHAIN
  -> v2 static validation
  -> compiler verification
  -> 33-case live matrix
  -> VERIFIED
  -> immutable definitions published in one content release
  -> quest pointer moved last
  -> PROMOTED
```

If any gate fails, the pointer does not move.

Rollback never edits a published revision. A new content release moves the Wang quest pointer back to `wang-dagyeong-quest-v7` while retaining all v8 definitions for audit.

### 10.2 Later characters

For each later character:

1. inventory persona expression pattern IDs;
2. author v2 policies for each chapter profile;
3. validate exactly the chapter pass act plus `DEFER` and `DECLINE`;
4. run character-specific compiler and live matrices;
5. publish new profile and dependent content revisions;
6. move only that character's quest pointer after verification.

The shared frame is not copied or bumped for each character. It changes only when generic policy interpretation changes. Character-specific tuning changes only the relationship profile. Bundle revisions change only when chapter result semantics change.

## 11. Prompt and Evaluation Governance

- Candidate assets remain outside `data/` until verified.
- Published revision content is never changed in place.
- Every evaluation result records revisions and digests, avoiding ambiguity when candidate text evolves.
- Shared frame tests reject character-specific names, places, occupations, and expression IDs.
- Migration guidance documents how authors choose existing persona expression refs without writing final dialogue examples.
- A character is not considered migrated until every act reachable from each migrated chapter has a policy and its quest pointer targets the new profile chain.

## 12. Non-Goals

- No generic randomizer or forced phrase diversity.
- No fixed three-beat confession template.
- No runtime semantic judge.
- No migration of every existing character in the Wang implementation change.
- No new content kind or database table.
- No change to relationship scoring, terminal settlement, or API call topology.

## 13. Deliverables for the First Implementation

1. v1/v2 relationship profile parser and domain model.
2. terminal policy validation against persona and chapter contract.
3. final-only terminal policy renderer and compiler wiring.
4. generic shared frame v8 interpretation.
5. immutable Wang three-chapter candidate-to-data chain ending at quest v8.
6. parser, integration, compiler, and regression tests.
7. thirty-three-case Wang live evaluation with revision and digest evidence.
8. a concise sequential migration guide for subsequent characters.
