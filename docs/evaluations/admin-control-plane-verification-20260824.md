# Admin control plane verification — 2026-08-25

## Verified revision and scope

- Character Pack P0 baseline: `8a5f71f1892ec1ffa6b8ac1f949067966b80703d`
- Shared expected-head publication seam: `c072c57aa2ef5eb3b8c160b96c6bb518c025d619`
- Verified Track B code HEAD: `3934bd6661b8da983cf489227fbad527524fcda3`
- PostgreSQL server: `17.6`
- Worktree state during verification: detached HEAD in the supplied linked worktree.

The new proof is `tests/test_admin_character_pack_promotion.py`. It uses the private Admin HTTP
application over the real PostgreSQL Admin repository, immutable artifact adapter, shared P0
validator, expected-head publisher/verifier, PostgreSQL content source, and runtime repository.
It introduces no migration or production-code change.

## Executable promotion proof

The disposable-PostgreSQL E2E proves all ten required outcomes in one workflow:

1. current `data/` is published and an existing run is pinned to that release and its exact
   revision set;
2. a read-only synthetic complete Character Pack archive contains a full pointer manifest;
3. one owner bootstraps distinct author, reviewer, and production-publisher principals and roles;
4. the Draft is created, deterministically validated through P0, submitted, and approved;
5. production promotion carries the exact current expected head and non-production source lineage;
6. the promotion is `PUBLISHED`, verification is `PASSED`, actor/request/idempotency audit identity
   is preserved, and exactly one content release is added;
7. the new character and its three chapters resolve from the new head through the PostgreSQL
   catalog path;
8. the pre-promotion run retains its old release and every exact revision pin;
9. same-key replay returns the same result with no second release or promotion intent; and
10. a new stale key returns `CONTENT_RELEASE_HEAD_CONFLICT` while head, definition count, release
    count, ordered pointers, and ordered release-pointer snapshots remain unchanged.

The first real-gate run passed because Tasks 1–9 already implemented the behavior, so no production
gap or fix commit was needed. Test efficacy was checked by temporarily omitting expected-head
forwarding in the publication adapter: the E2E failed at outcome 10 because stale promotion returned
`200` instead of `409`. The adapter was restored byte-for-byte and the gate returned green. The
temporary mutation was not committed.

## Command evidence

Secret-bearing values are deliberately redacted. Every PostgreSQL test command used the approved
local Admin identity on `localhost:54329`, created a unique `rqc_test_*` database, bound all child
DSNs to that exact identity, stripped ambient `PG*` variables, and removed the database afterward.
No PostgreSQL test was run directly.

| Gate | Exact command shape | Exit | Result |
|---|---|---:|---|
| Focused E2E | `PYTEST_ADDOPTS=tests/test_admin_character_pack_promotion.py RQC_PG_TEST_ADMIN_URL=<approved-local-admin-url> scripts/gate_postgres.sh` | 0 | 1 passed, 0 skipped, 1 approved warning |
| Focused Admin/P0 PG | `PYTEST_ADDOPTS='tests/test_content_publish_expected_head.py tests/test_admin_schema_migration.py tests/test_admin_postgres_repository.py tests/test_admin_publication_adapter.py tests/test_admin_character_pack_promotion.py' RQC_PG_TEST_ADMIN_URL=<approved-local-admin-url> scripts/gate_postgres.sh` | 0 | 76 passed, 7 deselected, 0 skipped, 1 approved warning |
| Serving | `scripts/gate_serving.sh` | 0 | Ruff passed; 1646 passed, 253 skipped, 1 approved warning |
| PostgreSQL | `RQC_PG_TEST_ADMIN_URL=<approved-local-admin-url> scripts/gate_postgres.sh` | 0 | 258 passed, 1641 deselected, 0 skipped, 1 approved warning |
| All | `scripts/gate_all.sh` | 0 | serving 1646 passed / 253 skipped; evaluation 904 passed |
| Evaluation | `scripts/gate_evaluation.sh` | 0 | 904 passed; both network-free dataset validations passed |
| Static | `uv run ruff check .` | 0 | all checks passed |
| Format | `uv run ruff format --check tests/test_admin_character_pack_promotion.py` | 0 | 1 file already formatted |
| Diff | `git diff --check` | 0 | no output |
| Branch | `git log --oneline --decorate 8a5f71f..HEAD` | 0 | design/plan, shared seam, focused Track B commits, then E2E commit |
| Status | `git status --short --branch` | 0 | `## HEAD (no branch)` before evidence authoring |

The sole warning in serving and PostgreSQL lanes is the pre-existing FastAPI TestClient
`StarletteDeprecationWarning` recorded by Ruling 1. No warning category or count was added.

## Boundedness and external-call statement

- No LLM, model provider, author, TTS, VOD, assessment, safety-policy, or external network client was
  constructed or called. The established scripted runtime pipeline is used only to create the old
  run whose release and revision pins are inspected; it performs no provider call.
- Admin validation and promotion reuse `CharacterPackArtifactValidator`, P0 `load_data_tree`,
  `validate_tree`, `resolve_character_pack`, `publish`, and `verify`. There is no duplicate manifest,
  validator, or content projection path.
- No published definition, release, pointer snapshot, or existing run pin is updated in place.
- This record contains no token, credential, DSN, archive body, definition body, prompt, scenario,
  transcript, or raw request body.
