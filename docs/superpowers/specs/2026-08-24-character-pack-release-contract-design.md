# Character Pack v1 / Content Release P0 Design

- Superseded (index audit 2026-09-07): partially → `2026-09-03-park-sera-free-video-call-design.md`, `2026-09-04-active-character-r5-reauthoring-design.md` — §12 non-goal 'fourth chapter' lifted (3 gated chapters + FREE_CHAT). Kernel and `pack-validate` remain current. Body kept unchanged as historical record; see `README.md`.
- Date: 2026-08-24
- Status: proposed for implementation
- Scope: shared prerequisite for limited-beta readiness and the Admin control plane

## 1. Goal

Freeze one reusable, deterministic contract for adding a character after deployment without
creating a second content system.

P0 must make a complete character pack easy to author and mechanically verifiable. It must also
prove that the existing content publisher can add that pack to PostgreSQL atomically, expose it to
new sessions, and leave already pinned runs unchanged.

P0 does not build the Admin API, mutable drafts, RBAC, audit tables, safety policy, dashboards, or
provider canaries. Those belong to the two parallel tracks that start after P0 lands.

## 2. Existing authority to reuse

The existing runtime artifacts remain the only sources of truth.

- `PersonaSpecV5`: durable identity, psyche, voice, life material, and behavior-loop catalog.
- Three Relationship Profiles: the current stage delta and enabled loop references.
- Chapter assets: objective scene facts.
- Chapter definitions: scene, gate, terminal action, prompt bundle, and runtime rule revisions.
- Quest v2: character identity, persona revision, ordered three-chapter closure, and profile pins.
- Split prompt bundles and the shared prompt frame: model/prompt contract.
- `content-pointers-v1.json`: active and retired runtime selections.

`LoadedTree` plus its deterministic manifest hash is already the content release manifest. P0 must
not introduce another runtime manifest that duplicates quest or pointer facts.

The existing PostgreSQL publisher already provides:

- immutable `(kind, revision)` inserts;
- one transaction for definitions, release snapshot, pointer projection, and release head;
- transaction-scoped serialization;
- same-manifest idempotency;
- `previous_release_id` history;
- post-publish drift verification;
- exact revision and release pins for existing runs.

P0 exposes and tests this existing contract; it does not replace it.

## 3. Character Pack v1

A Character Pack v1 is the exact closure reachable from one quest-v2 revision:

```text
quest v2
├── persona v5                           x1
└── ordered chapter binding              x3
    ├── relationship profile             x1
    └── chapter definition               x1
        ├── chapter asset                 x1
        ├── split prompt bundle           x1
        ├── shared prompt frame           x1 reference
        ├── model configurations          x3 role references
        └── optional activity definitions as referenced
```

The product remains a fixed three-slot kernel in P0:

| Slot | Entry stage | Terminal action |
|---|---|---|
| `CHAPTER_1` | `STRANGER` | `USER_PROPOSE_ACTIVITY` |
| `CHAPTER_2` | `ACQUAINTANCE` | `USER_CONFIRM_MUTUAL_INTEREST` |
| `CHAPTER_3` | `FLIRTING` | `USER_CONFESS` |

Slot names are authoring vocabulary only and are not added to runtime JSON. Chapter IDs remain
globally unique authored IDs.

## 4. Template package

P0 extends `docs/character-authoring/r5-templates/` into a complete pack template. It contains:

- the existing PersonaSpecV5 template;
- the existing three Relationship Profile templates;
- three chapter-asset templates;
- three chapter-definition templates;
- one quest-v2 template;
- one pointer-manifest patch example;
- a pack README mapping every replacement marker to its authoritative owner.

Prompt frames and model configurations are not copied into a character pack. Chapter definitions
and bundles reference the currently approved shared revisions. A character-specific prompt frame is
a validation failure, not a customization mechanism.

Templates use exact runtime fields. Authoring-only metadata stays in filenames and documentation,
never as extra JSON keys. Completed packs must contain none of:

```text
[교체 필수]
replace_
authoring-template
```

## 5. Deterministic pack closure

P0 adds a small content-domain operation that resolves one quest revision into a
`CharacterPackClosure` report. The report contains identifiers and digests only; it never contains
persona text, prompt text, raw scenario text, credentials, or user data.

Required report fields:

```text
schemaVersion = character-pack-closure-v1
characterId
questRevision
personaRevision
chapterIds[3]
relationshipProfileRevisions[3]
chapterDefinitionRevisions[3]
chapterAssetRevisions[3]
splitPromptBundleRevisions[3]
promptFrameRevision
modelConfigRevisions
activityRevisions
definitionDigests
closureDigest
```

The closure is derived from existing definitions. It is not persisted as another source of truth.
`closureDigest` is a canonical SHA-256 over sorted `(kind, revision, content_digest)` tuples.

The operation must depend on `ContentDefinitionSource`, not filesystem paths or PostgreSQL. Both
the authoring CLI and future Admin service can therefore call the same implementation.

## 6. Validation contract

Pack validation is deterministic and makes no LLM call. It must reject:

1. a non-v2 quest or non-v5 persona;
2. a quest that does not contain exactly three ordered chapters;
3. a profile whose persona, chapter, or entry stage differs;
4. unresolved need, fear, expression, or behavior-loop references;
5. a chapter definition whose asset, activity, prompt bundle, model, or frame reference is absent;
6. duplicate chapter IDs across active packs;
7. a prompt frame differing from the approved active shared frame;
8. placeholder markers in any candidate pack definition;
9. filename/revision, encoding, or immutable-byte violations already owned by `validate_tree`;
10. a pointer target outside the validated definition tree.

Semantic quality, appeal, stereotype risk, repair quality, and promotion approval remain human and
offline-evaluation responsibilities. P0 must not pretend deterministic validation can decide them.

## 7. CLI seam

The existing `relationship-quest-content` command gains a read-only pack inspection operation:

```text
relationship-quest-content pack-validate \
  --data-dir data \
  --quest <quest-revision>
```

Success prints the bounded closure report as JSON and exits zero. Failure prints no content body,
returns non-zero, and identifies the violated contract. It does not write files, move pointers,
publish, evaluate, or call a model.

The existing commands keep their authority:

```text
pack-validate  -> validate one pack closure, no writes
publish        -> insert immutable definitions and atomically project pointers
verify         -> compare repository tree with one environment's DB projection
bump           -> reissue prompt bundle/chapter/quest revisions for shared prompt changes
```

Rollback remains “publish a new release whose pointer manifest targets the prior approved
revisions.” No historical release row, definition, or current run pin is edited in place. The Admin
track will provide the operator workflow and authorization around that existing rule.

## 8. Post-deployment character addition

The production flow P0 must support is:

```text
author complete pack from templates
-> pack-validate
-> offline scenarios and human approval (outside P0)
-> merge immutable definitions plus pointer manifest
-> build or select the approved content artifact
-> environment-scoped publish
-> verify
-> catalog/readiness smoke
```

Publishing a new character:

1. inserts only definitions not already present;
2. records a new content release snapshot;
3. adds or changes the quest pointer in the same transaction;
4. advances `content_release_head` last;
5. makes the character visible to new catalog/session reads;
6. leaves open runs and playthroughs on their exact prior release and revisions.

No API or worker restart is required when the deployed publisher already contains parsers for the
pack's schema versions and vocabulary. New schema versions, relationship stages, terminal actions,
or chapter counts remain code deployments.

## 9. Concurrency and idempotency boundary

P0 preserves the publisher's PostgreSQL advisory lock and manifest-hash idempotency. Two identical
publishes converge to the same head without creating another release. Different publishes are
serialized and each validates against the complete pointer manifest.

Admin request idempotency, optimistic `expectedReleaseId`, approval identities, and environment
promotion records require mutable control-plane state. They are intentionally Track B concerns and
must not be faked in P0 with process memory or extra fields on runtime definitions.

## 10. Test strategy

P0 is complete only when the following tests pass:

### Pure/content tests

- the template persona and three profiles load and resolve all references;
- template chapter assets, definitions, and quest form one valid pack after marker substitution;
- closure resolution returns exactly one persona and three ordered chapter chains;
- closure digest is deterministic across filesystem ordering;
- every validation failure above has a focused negative test;
- pack validation performs zero author/provider calls.

### PostgreSQL contract test

Using a disposable database:

1. publish the current tree and create a run pinned to the current release;
2. add a synthetic complete character and its active quest pointer to a copied tree;
3. run `pack-validate`, `publish`, and `verify`;
4. assert the new catalog character resolves from the new head;
5. assert the original run still resolves its old release and exact revisions;
6. republish the same tree and assert no second release and no pointer changes;
7. corrupt one immutable revision and assert the complete transaction rolls back.

### Repository gates

- `scripts/gate_all.sh`
- `scripts/gate_postgres.sh`
- exact CLI help/JSON contract tests

## 11. File ownership for parallel tracks

After P0 merges, the tracks fork from the same commit.

### Track A: limited-beta readiness

Owns safety adapters/policy, runtime middleware, API/worker health and metrics, alerts, restore/PITR
evidence, and provider/load canaries. It does not modify character-pack or publishing semantics.

### Track B: Admin control plane

Owns Admin routes/application services, Draft/approval/audit persistence, production publishing
authorization, environment promotion, request idempotency, expected-head concurrency, and all new
DB migrations. It calls the P0 pack closure and validation APIs rather than duplicating them.

If either track needs to change the P0 contract, that change lands as a reviewed shared-foundation
commit before both tracks consume it.

## 12. Explicit non-goals

- variable chapter counts or a fourth chapter;
- new relationship stages, terminal actions, or activity code vocabulary;
- runtime LLM summarizers, judges, or additional calls;
- persona quality scoring by deterministic code;
- Admin UI or public Admin routes;
- Draft/RBAC/audit database tables;
- automatic production promotion;
- direct UPDATE of published definitions or historical release rows.

## 13. P0 definition of done

- complete Character Pack v1 templates exist and contain exact runtime fields;
- one reusable, storage-neutral closure resolver and validator exists;
- `pack-validate` emits a bounded deterministic report;
- existing publish/verify remains the only DB projection path;
- a PostgreSQL test proves new-character visibility and old-run immutability;
- no migration, Admin endpoint, safety behavior, or LLM call is introduced;
- serving, evaluation, and PostgreSQL gates pass;
- the implementation is merged before Track A and Track B worktrees are created.
