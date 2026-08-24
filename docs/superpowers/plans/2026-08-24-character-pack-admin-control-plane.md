# Character Pack Admin Control Plane Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build a private, durable Admin backend that validates immutable Character Pack artifacts, records review and environment promotion workflow, enforces backend-owned RBAC and production separation of duties, and publishes through the existing P0 content path with strict expected-head concurrency.

**Architecture:** A separate FastAPI Admin process delegates to focused application services over Admin persistence, artifact, and publication ports. PostgreSQL stores only control-plane metadata and audit history; immutable artifacts remain outside the database, P0 remains the only content validator/publisher/verifier, and every production publish is authorized against an approved artifact fingerprint before the publisher checks `expectedReleaseId` under its existing advisory lock.

**Tech Stack:** Python 3.12, dataclasses/`StrEnum`, FastAPI/Pydantic, SQLAlchemy 2, PostgreSQL/Alembic, SHA-256, pytest, immutable JSON content registry

**Spec:** `docs/superpowers/specs/2026-08-24-character-pack-admin-control-plane-design.md`

## Global Constraints

- Start implementation from the approved spec commit `c040479`; the worktree must be clean.
- Use `superpowers:using-git-worktrees` at execution start to verify this existing dedicated worktree; do not copy changes from the dirty main checkout.
- The first implementation commit must contain only the shared-foundation expected-head publisher seam and its PostgreSQL tests.
- `publish(..., expected_release_id=None)` must preserve existing CLI/publish/verify behavior; no CLI flag or migration belongs in the shared-foundation commit.
- Admin publication always requires and passes a non-null `expectedReleaseId`.
- P0 `load_data_tree`, `validate_tree`, `resolve_character_pack`, `publish`, and `verify` remain the only content semantics and projection paths.
- Do not persist definition bodies, introduce a second manifest/validator, or update published definitions/releases in place.
- The public chat app must never import Admin routes, services, ports, or storage adapters.
- Admin must not construct an LLM, author, TTS, VOD, assessment, or safety-policy client.
- No Admin UI/frontend, operational run/job actions, runtime middleware, health/metrics/alerts, restore evidence, or provider/load canary work belongs in this plan.
- All state-changing Admin routes require `Idempotency-Key`; production approval and publication actors must differ.
- Error, log, idempotency, and audit payloads may contain bounded IDs/digests/codes but no raw content, prompt, transcript, credential, token, or DSN.
- Use TDD for every behavior: focused RED, minimal GREEN, focused regression, then commit.

---

## File structure

Create small units with these responsibilities:

```text
src/relationship_quest_chat/domain/admin_control_plane.py
  Pure enums and immutable records for roles, Drafts, reviews, promotions, and audit.

src/relationship_quest_chat/ports/admin_control_plane.py
  Admin transaction/repository protocols; no SQLAlchemy or application imports.

src/relationship_quest_chat/ports/content_artifact.py
  Artifact materialization protocol and immutable materialized-artifact descriptor.

src/relationship_quest_chat/ports/content_publication.py
  Environment publication/reconciliation protocol with bounded results.

src/relationship_quest_chat/application/admin/
  errors.py            Stable application exceptions and safe metadata.
  idempotency.py       Canonical request hashing and replay checks.
  authorization.py     Explicit role and separation-of-duties policy.
  drafts.py            Create/update/validate/submit use cases.
  reviews.py           Approve/reject use cases.
  rbac.py              Principal and role administration.
  queries.py           Paginated Draft, promotion, principal, and audit reads.
  promotions.py        Promotion, verify, and PENDING reconciliation orchestration.
  assembly.py          Dependency bundle only; no environment reads.

src/relationship_quest_chat/adapters/storage/postgres/admin_schema.py
  SQLAlchemy metadata for the `admin` schema.

src/relationship_quest_chat/adapters/storage/postgres/admin_repository.py
  Admin transaction and repository implementation.

src/relationship_quest_chat/adapters/content/artifact_store.py
  Read-only `artifact://` archive resolver, digest check, and safe materialization.

src/relationship_quest_chat/adapters/content/admin_publication.py
  Thin adapter over existing publish/verify plus read-only release-snapshot reconciliation.

src/relationship_quest_chat/adapters/http/admin_auth.py
  Token/actor/request/idempotency context extraction.

src/relationship_quest_chat/adapters/http/admin_app.py
  Private route and DTO adapter; app factory accepts assembled dependencies.

src/relationship_quest_chat/adapters/http/admin_main.py
  Admin-only configuration, engines, startup bootstrap, and uvicorn entrypoint.
```

Do not create a generic `service.py` or catch-all repository. If a file exceeds one responsibility
during implementation, split it along the boundaries above before continuing.

---

### Task 1: Shared-foundation expected release head seam

**Files:**
- Modify: `src/relationship_quest_chat/content_cli/publish.py`
- Create: `tests/test_content_publish_expected_head.py`
- Reuse: `tests/support/character_pack_template.py`

**Interfaces:**
- Consumes: existing `publish(*, data_dir: Path, engine: sa.Engine) -> PublishReport`
- Produces: `publish(*, data_dir: Path, engine: sa.Engine, expected_release_id: str | None = None) -> PublishReport`
- Produces: `ContentReleaseHeadConflict(ContentPublishError)` with `expected_release_id` and `current_release_id` attributes and a safe message

- [ ] **Step 1: Add focused matching and stale precondition tests**

Create a PostgreSQL-marked test module that publishes the baseline tree, materializes a synthetic
expanded tree, and captures full mutable content state:

```python
@pytest.mark.pg
def test_matching_expected_head_publishes(pg_content_clean, tmp_path: Path) -> None:
    first = publish(data_dir=DATA, engine=pg_content_clean)
    expanded = materialize_character_pack_template(tmp_path, ids=THIRD_CHARACTER_IDS)

    second = publish(
        data_dir=expanded,
        engine=pg_content_clean,
        expected_release_id=first.release_id,
    )

    assert second.release_id != first.release_id


@pytest.mark.pg
def test_stale_expected_head_changes_nothing(pg_content_clean, tmp_path: Path) -> None:
    first = publish(data_dir=DATA, engine=pg_content_clean)
    expanded = materialize_character_pack_template(tmp_path, ids=THIRD_CHARACTER_IDS)
    publish(data_dir=expanded, engine=pg_content_clean, expected_release_id=first.release_id)
    before = content_state(pg_content_clean)

    with pytest.raises(ContentReleaseHeadConflict) as raised:
        publish(
            data_dir=DATA,
            engine=pg_content_clean,
            expected_release_id=first.release_id,
        )

    assert raised.value.expected_release_id == first.release_id
    assert raised.value.current_release_id == before.head
    assert content_state(pg_content_clean) == before
```

`content_state()` must return head ID, definition count, release count, ordered pointer rows, and
ordered release-pointer rows so the test proves complete no-write behavior.

- [ ] **Step 2: Add same-manifest stale and omitted-precondition regression tests**

```python
def test_same_manifest_does_not_clean_stale_expected_head(...):
    first = publish(data_dir=DATA, engine=engine)
    second = publish(data_dir=expanded, engine=engine, expected_release_id=first.release_id)
    with pytest.raises(ContentReleaseHeadConflict):
        publish(data_dir=expanded, engine=engine, expected_release_id=first.release_id)
    assert current_head(engine) == second.release_id


def test_none_keeps_existing_same_manifest_idempotency(...):
    first = publish(data_dir=DATA, engine=engine)
    repeat = publish(data_dir=DATA, engine=engine)
    assert repeat == PublishReport(
        created=0,
        unchanged=first.created,
        pointers_updated=0,
        release_id=first.release_id,
    )
```

- [ ] **Step 3: Run the focused tests and verify RED**

Run:

```bash
uv run pytest -q tests/test_content_publish_expected_head.py
```

Expected: import/signature failures because `ContentReleaseHeadConflict` and
`expected_release_id` do not exist.

- [ ] **Step 4: Implement the additive exception and precondition**

Add the exception before `publish`:

```python
class ContentReleaseHeadConflict(ContentPublishError):
    def __init__(self, *, expected_release_id: str, current_release_id: str | None) -> None:
        self.expected_release_id = expected_release_id
        self.current_release_id = current_release_id
        super().__init__(
            "content release head conflict: "
            f"expected={expected_release_id!r}, current={current_release_id!r}"
        )
```

Extend the function signature. Immediately after the existing advisory lock and head query, before
the definition loop, compare IDs:

```python
current_release_id = head.release_id if head is not None else None
if expected_release_id is not None and current_release_id != expected_release_id:
    raise ContentReleaseHeadConflict(
        expected_release_id=expected_release_id,
        current_release_id=current_release_id,
    )
```

Export the exception in `__all__`. Do not change CLI parsing, report JSON, manifest hashing, or
`verify`.

- [ ] **Step 5: Run focused and existing publisher tests**

Run:

```bash
uv run pytest -q tests/test_content_publish_expected_head.py tests/test_character_pack_publish.py
```

Expected: all pass against PostgreSQL; without `RQC_DATABASE_URL`, both modules skip cleanly.

- [ ] **Step 6: Add the advisory-lock concurrency proof**

Use two threads, two different complete trees, one initial expected head, and a barrier. Assert one
writer returns a new release and one raises `ContentReleaseHeadConflict`; assert the final head is
the winner and release history gained exactly one row:

```python
with ThreadPoolExecutor(max_workers=2) as pool:
    results = list(pool.map(run_publish, (tree_a, tree_b)))

assert sum(isinstance(result, PublishReport) for result in results) == 1
assert sum(isinstance(result, ContentReleaseHeadConflict) for result in results) == 1
assert release_count(engine) == before_release_count + 1
```

Each thread must obtain its own SQLAlchemy connection through the shared engine; do not share a
connection object across threads.

- [ ] **Step 7: Run shared-foundation gates and commit separately**

Run:

```bash
uv run pytest -q tests/test_content_publish_expected_head.py tests/test_content_publish.py tests/test_character_pack_publish.py
uv run ruff check src/relationship_quest_chat/content_cli/publish.py tests/test_content_publish_expected_head.py
git diff --check
```

Expected: pass/clean.

Commit only the two Task 1 files:

```bash
git add src/relationship_quest_chat/content_cli/publish.py tests/test_content_publish_expected_head.py
git commit -m "feat(content): guard publish with expected release head"
```

---

### Task 2: Pure Admin control-plane types and authorization policy

**Files:**
- Create: `src/relationship_quest_chat/domain/admin_control_plane.py`
- Create: `src/relationship_quest_chat/application/admin/__init__.py`
- Create: `src/relationship_quest_chat/application/admin/errors.py`
- Create: `src/relationship_quest_chat/application/admin/authorization.py`
- Create: `src/relationship_quest_chat/ports/admin_control_plane.py`
- Create: `src/relationship_quest_chat/ports/content_artifact.py`
- Create: `src/relationship_quest_chat/ports/content_publication.py`
- Create: `tests/test_admin_authorization.py`
- Modify: `tests/test_hexagonal_boundaries.py`

**Interfaces:**
- Produces: `AdminRole`, `PrincipalStatus`, `DraftState`, `ReviewDecision`, `PromotionState`, `VerifyStatus`
- Produces: frozen records `ActorContext`, `Principal`, `RoleBinding`, `DraftRecord`, `ReviewRecord`, `PromotionRecord`, `AuditEvent`, `AuditFilters`, `IdempotencyRecord`
- Produces: `AdminRepository.begin() -> ContextManager[AdminTransaction]`
- Produces: `ContentArtifactStore.materialize(reference, expected_sha256) -> ContextManager[MaterializedArtifact]`
- Produces: `ContentPublicationGateway` with `current_head`, `publish`, `verify`, and `reconcile_successor`

- [ ] **Step 1: Write RED tests for role vocabulary and policy**

```python
def test_owner_has_no_implicit_content_authority() -> None:
    with pytest.raises(AdminForbidden):
        require_role(frozenset({AdminRole.OWNER}), AdminRole.AUTHOR)


def test_production_requires_distinct_reviewer_and_publisher() -> None:
    with pytest.raises(AdminForbidden, match="separation"):
        authorize_promotion(
            roles=frozenset({AdminRole.PRODUCTION_PUBLISHER}),
            environment="production",
            actor_id="actor-a",
            review_actor_id="actor-a",
        )
```

Add tests for every role and for non-production `PROMOTER` versus production
`PRODUCTION_PUBLISHER`.

- [ ] **Step 2: Run RED**

Run:

```bash
uv run pytest -q tests/test_admin_authorization.py
```

Expected: module import failures.

- [ ] **Step 3: Implement enums, immutable records, and safe exceptions**

Use `StrEnum` and frozen/slotted dataclasses. Required values are exact:

```python
class AdminRole(StrEnum):
    AUTHOR = "AUTHOR"
    REVIEWER = "REVIEWER"
    PROMOTER = "PROMOTER"
    PRODUCTION_PUBLISHER = "PRODUCTION_PUBLISHER"
    OWNER = "OWNER"


class DraftState(StrEnum):
    DRAFT = "DRAFT"
    VALIDATED = "VALIDATED"
    SUBMITTED = "SUBMITTED"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"
```

Define `AdminError` subclasses with `code` and bounded metadata: `AdminAuthenticationFailed`,
`AdminForbidden`, `AdminNotFound`, `AdminConflict`, `AdminInputInvalid`,
`CharacterPackInvalid`, and `AdminDependencyUnavailable`.

- [ ] **Step 4: Define the ports without outer-layer imports**

`AdminTransaction` must expose explicit methods for principal/role reads and writes, Draft CAS,
review insert, promotion state, idempotency claim/complete, and audit append. Its core signatures:

```python
class AdminTransaction(Protocol):
    def principal(self, actor_id: str, *, for_update: bool = False) -> Principal | None: ...
    def active_roles(self, actor_id: str) -> frozenset[AdminRole]: ...
    def draft(self, draft_id: str, *, for_update: bool = False) -> DraftRecord | None: ...
    def insert_draft(self, draft: DraftRecord) -> None: ...
    def update_draft(self, draft: DraftRecord, *, expected_version: int) -> None: ...
    def review(self, draft_id: str, draft_version: int) -> ReviewRecord | None: ...
    def insert_review(self, review: ReviewRecord) -> None: ...
    def promotion(self, promotion_id: str, *, for_update: bool = False) -> PromotionRecord | None: ...
    def insert_promotion(self, promotion: PromotionRecord) -> None: ...
    def complete_promotion(self, promotion: PromotionRecord) -> None: ...
    def list_drafts(self, *, limit: int, before: str | None) -> tuple[DraftRecord, ...]: ...
    def list_promotions(self, *, limit: int, before: str | None) -> tuple[PromotionRecord, ...]: ...
    def list_principals(self, *, limit: int, before: str | None) -> tuple[Principal, ...]: ...
    def list_audit(self, filters: AuditFilters, *, limit: int, before: str | None) -> tuple[AuditEvent, ...]: ...
    def claim_idempotency(self, record: IdempotencyRecord) -> IdempotencyRecord | None: ...
    def complete_idempotency(self, record: IdempotencyRecord) -> None: ...
    def append_audit(self, event: AuditEvent) -> None: ...
```

The artifact descriptor carries `data_dir: Path`, `artifact_sha256: str`, and an optional
`source_commit`. Define the outer ports exactly as:

```python
class ContentArtifactStore(Protocol):
    def materialize(
        self, reference: str, *, expected_sha256: str
    ) -> AbstractContextManager[MaterializedArtifact]: ...


class ContentPublicationGateway(Protocol):
    def current_head(self) -> str | None: ...
    def publish(self, *, data_dir: Path, expected_release_id: str) -> PublicationResult: ...
    def verify(self, *, data_dir: Path) -> tuple[VerificationFinding, ...]: ...
    def reconcile_successor(
        self, *, data_dir: Path, expected_release_id: str
    ) -> ReconciledRelease | None: ...
```

`PublicationResult(release_id: str)`, `VerificationFinding(kind, key, reason)`, and
`ReconciledRelease(release_id, is_current)` are frozen port records. The publication port must not
import `content_cli.publish` types.

- [ ] **Step 5: Implement explicit authorization functions**

```python
def require_role(roles: frozenset[AdminRole], required: AdminRole) -> None:
    if required not in roles:
        raise AdminForbidden(code="ADMIN_FORBIDDEN")


def authorize_promotion(*, roles, environment, actor_id, review_actor_id) -> None:
    required = (
        AdminRole.PRODUCTION_PUBLISHER
        if environment == "production"
        else AdminRole.PROMOTER
    )
    require_role(roles, required)
    if environment == "production" and actor_id == review_actor_id:
        raise AdminForbidden(
            code="ADMIN_FORBIDDEN",
            detail="production reviewer and publisher must differ",
        )
```

- [ ] **Step 6: Add architecture tests and run GREEN**

Extend the boundary test so ports import only domain/stdlib and the user app has no module name
starting with `relationship_quest_chat.application.admin`,
`relationship_quest_chat.ports.admin_control_plane`, or
`relationship_quest_chat.adapters.http.admin`.

Run:

```bash
uv run pytest -q tests/test_admin_authorization.py tests/test_hexagonal_boundaries.py
uv run ruff check src/relationship_quest_chat/domain/admin_control_plane.py src/relationship_quest_chat/application/admin src/relationship_quest_chat/ports
```

Expected: pass.

- [ ] **Step 7: Commit**

```bash
git add src/relationship_quest_chat/domain/admin_control_plane.py \
  src/relationship_quest_chat/application/admin \
  src/relationship_quest_chat/ports/admin_control_plane.py \
  src/relationship_quest_chat/ports/content_artifact.py \
  src/relationship_quest_chat/ports/content_publication.py \
  tests/test_admin_authorization.py tests/test_hexagonal_boundaries.py
git commit -m "feat(admin): define control plane boundaries"
```

---

### Task 3: Draft, review, RBAC, and idempotency application services

**Files:**
- Create: `src/relationship_quest_chat/application/admin/idempotency.py`
- Create: `src/relationship_quest_chat/application/admin/drafts.py`
- Create: `src/relationship_quest_chat/application/admin/reviews.py`
- Create: `src/relationship_quest_chat/application/admin/rbac.py`
- Create: `src/relationship_quest_chat/application/admin/queries.py`
- Create: `tests/support/admin_fakes.py`
- Create: `tests/test_admin_application.py`

**Interfaces:**
- Consumes: Task 2 records, errors, authorization, and `AdminRepository`
- Produces: `DraftService`, `ReviewService`, `RbacService`, `AdminQueryService`
- Produces: `request_fingerprint(operation, actor_id, target, payload) -> str`
- Produces: command dataclasses `CreateDraft`, `UpdateDraft`, `SubmitDraft`, `ReviewDraft`, `ChangeRole`, `ChangePrincipalStatus`

- [ ] **Step 1: Write RED state-machine and idempotency tests**

Cover create, stale update, update invalidation, submit, approve, reject, replay, and key mismatch:

```python
def test_artifact_edit_increments_version_and_invalidates_validation() -> None:
    draft = seeded_validated_draft(version=2)
    result = service.update(
        actor=AUTHOR,
        command=UpdateDraft(
            draft_id=draft.id,
            expected_draft_version=2,
            artifact_uri="artifact://pack-b.tar",
            artifact_sha256="b" * 64,
            quest_revision="character-b-quest-r1",
            release_notes="replacement",
        ),
    )
    assert result.draft_version == 3
    assert result.state is DraftState.DRAFT
    assert result.closure_digest is None


def test_idempotency_key_replay_returns_same_draft() -> None:
    first = service.create(actor=AUTHOR, command=COMMAND)
    second = service.create(actor=AUTHOR, command=COMMAND)
    assert second == first
    assert repository.audit_count("DRAFT_CREATED") == 1
```

- [ ] **Step 2: Run RED**

```bash
uv run pytest -q tests/test_admin_application.py
```

Expected: missing service modules.

- [ ] **Step 3: Implement canonical request fingerprints and replay**

Canonicalize only validated bounded fields:

```python
encoded = json.dumps(
    {"operation": operation, "actorId": actor_id, "target": target, "payload": payload},
    ensure_ascii=False,
    sort_keys=True,
    separators=(",", ":"),
).encode("utf-8")
return hashlib.sha256(encoded).hexdigest()
```

On a stored matching completed record, return its bounded response. On a different request hash,
raise `AdminConflict(code="IDEMPOTENCY_KEY_REUSED")`.

- [ ] **Step 4: Implement Draft and review transitions in transactions**

Use one `repository.begin()` block per state change. Validate current state and version before any
write. Update/submit/review must append audit and complete idempotency before commit.

Exact legal transitions:

```python
VALIDATE_FROM = {DraftState.DRAFT, DraftState.VALIDATED}
SUBMIT_FROM = {DraftState.VALIDATED}
REVIEW_FROM = {DraftState.SUBMITTED}
```

Approve writes an `APPROVED` review and Draft state; reject writes `REJECTED`. Review records pin
version, artifact SHA-256, and closure digest.

- [ ] **Step 5: Implement RBAC mutation rules**

Require `OWNER` for every role/principal mutation. Create a new principal as `ACTIVE` on first role
grant. Reject duplicate active grants, revoking absent roles, deactivating the last active owner,
and revoking the last active owner binding. `OWNER` does not grant any other role.

- [ ] **Step 6: Implement bounded query services**

`AdminQueryService` validates `limit` in `1..100`, decodes opaque cursors, and delegates ordered
reads to the repository. Any active principal may read Draft/promotion summaries; principal and
audit reads require `OWNER`. Returned records contain identifiers, states, digests, release IDs,
actors, and timestamps only. Add tests for ordering, cursor continuation, filters, and owner-only
audit access.

- [ ] **Step 7: Run the pure application suite**

```bash
uv run pytest -q tests/test_admin_authorization.py tests/test_admin_application.py
uv run ruff check src/relationship_quest_chat/application/admin tests/support/admin_fakes.py tests/test_admin_application.py
```

Expected: pass with no database or provider environment.

- [ ] **Step 8: Commit**

```bash
git add src/relationship_quest_chat/application/admin tests/support/admin_fakes.py tests/test_admin_application.py
git commit -m "feat(admin): add draft review and rbac services"
```

---

### Task 4: Admin PostgreSQL schema and repository

**Files:**
- Create: `src/relationship_quest_chat/adapters/storage/postgres/admin_schema.py`
- Create: `src/relationship_quest_chat/adapters/storage/postgres/admin_repository.py`
- Create: `migrations/versions/0015_admin_control_plane.py`
- Modify: `migrations/env.py`
- Modify: `tests/conftest.py`
- Create: `tests/test_admin_schema_migration.py`
- Create: `tests/test_admin_postgres_repository.py`

**Interfaces:**
- Consumes: Task 2 `AdminRepository`/`AdminTransaction` protocol and domain records
- Produces: `PostgresAdminRepository(engine: sa.Engine)`
- Produces: `admin_metadata` and table objects for seven spec tables

- [ ] **Step 1: Write RED migration shape tests**

Assert Alembic head creates schema/tables/checks/indexes and downgrade removes only `admin`:

```python
EXPECTED = {
    "principals",
    "role_bindings",
    "content_drafts",
    "draft_reviews",
    "environment_promotions",
    "idempotency_records",
    "audit_events",
}

assert set(inspector.get_table_names(schema="admin")) == EXPECTED
```

Also assert the active-role partial unique index and `(draft_id, draft_version)` review uniqueness.

- [ ] **Step 2: Run RED**

```bash
uv run pytest -q tests/test_admin_schema_migration.py
```

Expected: `admin` schema/tables absent.

- [ ] **Step 3: Define SQLAlchemy metadata and migration**

Implement exact enums/check constraints from spec, 64-lowercase-hex checks for digests, positive
Draft versions, bounded text checks, restricted FKs, and monotonic promotion state vocabulary.
Add `admin_metadata` to `migrations/env.py` target metadata.

The migration revision must be:

```python
revision = "0015_admin_control_plane"
down_revision = "0014_assessment_lease_fencing"
```

- [ ] **Step 4: Extend PostgreSQL cleanup safely**

Add `truncate_admin_tables(engine)` and `pg_admin_clean` to `tests/conftest.py`. Keep content/runtime
cleanup separate so tests request only the state they own.

- [ ] **Step 5: Write RED repository contract tests**

Run the same behavioral cases against `PostgresAdminRepository` as the in-memory fake: role
activation/revocation, Draft CAS, unique review, idempotency claim, audit atomicity, and concurrent
same-key claim.

Use a rollback probe:

```python
with pytest.raises(RuntimeError):
    with repository.begin() as tx:
        tx.insert_draft(draft)
        tx.append_audit(event)
        raise RuntimeError("rollback")
assert load_draft(draft.id) is None
assert audit_count() == 0
```

- [ ] **Step 6: Implement repository row mapping and locking**

Use `SELECT ... FOR UPDATE` for mutable Draft, principal, promotion, and idempotency rows. Use a
unique insert for idempotency claim and read the winner after `IntegrityError` in a new transaction.
Do not add update/delete methods for reviews, promotion history deletion, or audit events.

- [ ] **Step 7: Run PostgreSQL repository tests**

```bash
uv run pytest -q tests/test_admin_schema_migration.py tests/test_admin_postgres_repository.py
uv run ruff check src/relationship_quest_chat/adapters/storage/postgres/admin_schema.py \
  src/relationship_quest_chat/adapters/storage/postgres/admin_repository.py \
  migrations/versions/0015_admin_control_plane.py
```

Expected: pass with PostgreSQL; clean skips without it.

- [ ] **Step 8: Commit**

```bash
git add src/relationship_quest_chat/adapters/storage/postgres/admin_schema.py \
  src/relationship_quest_chat/adapters/storage/postgres/admin_repository.py \
  migrations/versions/0015_admin_control_plane.py migrations/env.py \
  tests/conftest.py tests/test_admin_schema_migration.py tests/test_admin_postgres_repository.py
git commit -m "feat(admin): persist control plane workflow"
```

---

### Task 5: Immutable artifact store and P0 validation service

**Files:**
- Create: `src/relationship_quest_chat/adapters/content/artifact_store.py`
- Modify: `src/relationship_quest_chat/application/admin/drafts.py`
- Create: `tests/support/content_artifacts.py`
- Create: `tests/test_admin_artifact_store.py`
- Create: `tests/test_admin_draft_validation.py`

**Interfaces:**
- Consumes: `ContentArtifactStore`, `load_data_tree`, `validate_tree`, `FileContentSource`, `active_shared_prompt_frame_revision`, `resolve_character_pack`
- Produces: `FileContentArtifactStore(root: Path)`
- Produces: `DraftService.validate(actor, command) -> DraftRecord`
- Produces: `ValidateDraft(draft_id, expected_draft_version)`

- [ ] **Step 1: Write RED artifact security tests**

Create test archives and assert:

- `artifact://pack.tar` under the configured root materializes and hashes successfully;
- wrong SHA-256 raises `ARTIFACT_DIGEST_CONFLICT`;
- `artifact://../secret`, absolute paths, `https://`, symlink members, hard links, device files, and
  `../` archive members are rejected before extraction;
- the returned directory disappears after the context manager exits.

```python
with store.materialize("artifact://valid.tar", expected_sha256=digest) as artifact:
    assert artifact.data_dir.name == "data"
    assert artifact.artifact_sha256 == digest
assert not artifact.data_dir.parent.exists()
```

- [ ] **Step 2: Run artifact RED**

```bash
uv run pytest -q tests/test_admin_artifact_store.py
```

Expected: missing adapter.

- [ ] **Step 3: Implement bounded safe archive materialization**

Resolve the logical key beneath `root.resolve()`, hash raw archive bytes in chunks, inspect every
tar member before extraction, accept only regular files/directories, and require exactly one
top-level `data/` tree. Use `TemporaryDirectory` and never fetch a network resource.

- [ ] **Step 4: Write RED P0 validation service tests**

Use a real archive built from `data/` and a synthetic complete character tree. Assert validation
stores exactly the P0 closure report and changes state to `VALIDATED`. Add negative tests for a
placeholder, bad quest revision, wrong artifact digest, and a fake provider/author that fails if
called.

- [ ] **Step 5: Implement validation through P0 only**

Inside the artifact context:

```python
tree = load_data_tree(artifact.data_dir)
validate_tree(tree)
source = FileContentSource(artifact.data_dir)
frame = active_shared_prompt_frame_revision(source)
closure = resolve_character_pack(source, draft.quest_revision, frame)
```

Translate `ContentLoadError`, `ContentSourceError`, and `CharacterPackValidationError` to
`CharacterPackInvalid` with revision/contract detail only. Save `closure.as_dict()` and
`closure.closure_digest` using Draft CAS, idempotency, and audit in one Admin transaction.

- [ ] **Step 6: Run focused tests and commit**

```bash
uv run pytest -q tests/test_admin_artifact_store.py tests/test_admin_draft_validation.py tests/test_character_pack.py
uv run ruff check src/relationship_quest_chat/adapters/content/artifact_store.py \
  src/relationship_quest_chat/application/admin/drafts.py tests/support/content_artifacts.py
git diff --check
```

Expected: pass.

```bash
git add src/relationship_quest_chat/adapters/content/artifact_store.py \
  src/relationship_quest_chat/application/admin/drafts.py \
  tests/support/content_artifacts.py tests/test_admin_artifact_store.py \
  tests/test_admin_draft_validation.py
git commit -m "feat(admin): validate immutable content artifacts"
```

---

### Task 6: Authorized publication, verify, and crash reconciliation

**Files:**
- Create: `src/relationship_quest_chat/adapters/content/admin_publication.py`
- Create: `src/relationship_quest_chat/application/admin/promotions.py`
- Create: `tests/test_admin_promotions.py`
- Create: `tests/test_admin_publication_adapter.py`

**Interfaces:**
- Consumes: Task 1 expected-head publisher, existing `verify`, Task 2 publication port, Task 5 artifact store
- Produces: `PostgresContentPublicationGateway(engine: sa.Engine)`
- Produces: `PromotionService.promote(actor, command) -> PromotionRecord`
- Produces: `PromoteDraft(draft_id, draft_version, expected_release_id, source_environment, source_release_id)`

- [ ] **Step 1: Write RED authorization and state tests**

Cover missing role, non-approved Draft, stale Draft version, revoked reviewer role, changed artifact
digest, production same-actor rejection, production source-lineage requirement, and non-production
`PROMOTER` success.

```python
def test_production_rechecks_reviewer_role_before_publish() -> None:
    repository.revoke(review.actor_id, AdminRole.REVIEWER)
    with pytest.raises(AdminForbidden):
        service.promote(actor=PRODUCTION_PUBLISHER, command=COMMAND)
    assert publisher.calls == []
```

- [ ] **Step 2: Write RED expected-head and outcome tests**

Assert the service passes the request's exact `expected_release_id`, maps
`ContentReleaseHeadConflict` to `CONTENT_RELEASE_HEAD_CONFLICT`, stores target release ID on
success, and marks `FAILED` with the target ID when verify returns findings.

- [ ] **Step 3: Implement the thin publication adapter**

`publish` delegates directly:

```python
report = publish(
    data_dir=data_dir,
    engine=self._engine,
    expected_release_id=expected_release_id,
)
return PublicationResult(release_id=require_release_id(report))
```

`verify` delegates to the existing verifier and converts findings to bounded reason tuples. Do not
copy publisher or verifier logic.

- [ ] **Step 4: Implement promotion orchestration**

The application sequence is exact:

1. authenticate active actor and authorize environment role;
2. lock current Draft and review, verify approved fingerprint and distinct production actors;
3. claim idempotency and insert `PENDING` promotion plus intent audit;
4. materialize and revalidate the exact artifact through Task 5;
5. call gateway publish with the original expected release ID;
6. call gateway verify;
7. finalize promotion/idempotency/result audit.

No application path writes a content table directly.

- [ ] **Step 5: Write RED PENDING reconciliation tests**

Model all branches:

```python
@pytest.mark.parametrize(
    ("head", "reconciled", "expected_state", "publish_calls"),
    [
        ("release-old", None, PromotionState.PUBLISHED, 1),
        ("release-new", exact_current_successor(), PromotionState.PUBLISHED, 0),
        ("release-later", exact_superseded_successor(), PromotionState.FAILED, 0),
        ("release-other", None, PromotionState.CONFLICT, 0),
    ],
)
def test_pending_reconciliation(...): ...
```

The superseded branch stores `VERIFY_SUPERSEDED_BEFORE_RECOVERY` and the reconciled target release.

- [ ] **Step 6: Implement read-only successor reconciliation**

The adapter may read `content_releases`, `content_release_definitions`, and
`content_release_pointers`. It must find the single direct successor where
`previous_release_id=expected_release_id` and compare sorted snapshot tuples with the already
validated `LoadedTree`. It does not parse definitions, move pointers, calculate a second manifest,
or write content.

If the exact successor is current, the service calls existing `verify`. If it is superseded, the
service records failed verification without republishing. If no exact successor exists, return no
reconciliation and let the service mark conflict.

- [ ] **Step 7: Run focused promotion tests and commit**

```bash
uv run pytest -q tests/test_admin_promotions.py tests/test_admin_publication_adapter.py \
  tests/test_content_publish_expected_head.py
uv run ruff check src/relationship_quest_chat/application/admin/promotions.py \
  src/relationship_quest_chat/adapters/content/admin_publication.py
git diff --check
```

Expected: pass/clean.

```bash
git add src/relationship_quest_chat/application/admin/promotions.py \
  src/relationship_quest_chat/adapters/content/admin_publication.py \
  tests/test_admin_promotions.py tests/test_admin_publication_adapter.py
git commit -m "feat(admin): authorize and reconcile content promotion"
```

---

### Task 7: Admin configuration, engines, bootstrap, and assembly

**Files:**
- Modify: `src/relationship_quest_chat/config.py`
- Modify: `src/relationship_quest_chat/adapters/storage/postgres/engine.py`
- Create: `src/relationship_quest_chat/application/admin/assembly.py`
- Create: `src/relationship_quest_chat/adapters/http/admin_main.py`
- Modify: `pyproject.toml`
- Modify: `tests/test_runtime_config.py`
- Create: `tests/test_admin_main.py`

**Interfaces:**
- Produces: `AdminSettings.from_env()` and `validate_admin()` without database I/O
- Produces: database role `admin`
- Produces: `assemble_admin_application(...) -> AdminApplication`
- Produces: script `relationship-quest-admin-api`

`AdminApplication` is a frozen assembly record with fields `drafts: DraftService`,
`reviews: ReviewService`, `rbac: RbacService`, `queries: AdminQueryService`, and
`promotions: PromotionService`. It contains no engine or environment lookup.

- [ ] **Step 1: Write RED production configuration tests**

Assert production requires Admin/content DSNs, Admin token, absolute artifact root, and a nonblank
deploy environment; reject equal Admin/internal tokens. Assert exact `RQC_DEPLOY_ENV=production`
selects production authorization while `canary` remains a valid non-production deployment label.

```python
with pytest.raises(SettingsError, match="must differ"):
    AdminSettings.from_env(env_with_equal_tokens()).validate_admin()
```

Also assert Admin settings do not require provider, TTS, VOD, or assessment variables.

- [ ] **Step 2: Implement side-effect-free settings and engine role**

Add `RQC_ADMIN_DATABASE_URL`, `RQC_ADMIN_AUTH_TOKEN`, `RQC_CONTENT_ARTIFACT_ROOT`,
`RQC_DEPLOY_ENV`, `RQC_ADMIN_BOOTSTRAP_OWNER_ID`, host, and port parsing. Extend `DatabaseRole` and
`build_postgres_engine` for the Admin DSN with application name
`relationship-quest-chat-admin`.

Keep existing `RuntimeSettings.from_env()` and current production API/worker/job validation
behavior unchanged.

- [ ] **Step 3: Write RED bootstrap tests**

With a fake or PostgreSQL repository, assert empty principals plus configured owner inserts one
principal, one `OWNER` binding, and one audit event; restart does nothing; empty without owner fails;
revoked historical principals prevent re-bootstrap.

- [ ] **Step 4: Implement assembly and one-time bootstrap**

`assemble_admin_application` wires repository, artifact store, publication gateway, and the four
application services. `admin_main.main()` parses args before settings, builds two engines, checks
connections, bootstraps once, then starts uvicorn. Imports and `--help` must not connect to a DB.

- [ ] **Step 5: Add script and run tests**

Add:

```toml
relationship-quest-admin-api = "relationship_quest_chat.adapters.http.admin_main:main"
```

Run:

```bash
uv run pytest -q tests/test_runtime_config.py tests/test_admin_main.py
uv run ruff check src/relationship_quest_chat/config.py \
  src/relationship_quest_chat/adapters/storage/postgres/engine.py \
  src/relationship_quest_chat/application/admin/assembly.py \
  src/relationship_quest_chat/adapters/http/admin_main.py
```

Expected: pass.

- [ ] **Step 6: Commit**

```bash
git add src/relationship_quest_chat/config.py \
  src/relationship_quest_chat/adapters/storage/postgres/engine.py \
  src/relationship_quest_chat/application/admin/assembly.py \
  src/relationship_quest_chat/adapters/http/admin_main.py \
  pyproject.toml tests/test_runtime_config.py tests/test_admin_main.py
git commit -m "feat(admin): assemble private control plane process"
```

---

### Task 8: Private Admin HTTP API and authentication

**Files:**
- Create: `src/relationship_quest_chat/adapters/http/admin_auth.py`
- Create: `src/relationship_quest_chat/adapters/http/admin_app.py`
- Create: `tests/test_admin_api_auth.py`
- Create: `tests/test_admin_api_drafts.py`
- Create: `tests/test_admin_api_promotions.py`
- Create: `tests/test_admin_api_rbac_audit.py`
- Modify: `tests/test_hexagonal_boundaries.py`

**Interfaces:**
- Consumes: Task 7 `AdminApplication`, settings, and service methods
- Produces: `create_admin_app(application, auth_token) -> FastAPI`
- Produces: exact `/admin/v1` route contract from the approved spec

- [ ] **Step 1: Write RED authentication matrix tests**

Use FastAPI `TestClient` and assert missing/wrong token, missing/blank actor, inactive/unknown actor,
and missing mutation idempotency key. All authentication failures use the same body:

```json
{"error":{"code":"ADMIN_AUTHENTICATION_FAILED","message":"admin authentication failed"}}
```

Assert token comparison uses a dependency that can be tested without logging the supplied value.

- [ ] **Step 2: Implement request context extraction**

Use `hmac.compare_digest`, trim bounded headers, generate `request_id` when absent, and ask the
application/repository for active principal identity. Do not accept `X-Actor-Roles` or query
parameters for identity.

- [ ] **Step 3: Write RED Draft/review route tests**

Cover exact paths, camelCase fields, unknown request-field rejection, pagination, stale Draft
version, closure report shape, approve/reject reason bounds, idempotent replay, and sanitized
validation errors.

- [ ] **Step 4: Implement Draft/review DTOs and routes**

Keep handlers as one-call adapters:

```python
@router.post("/drafts/{draft_id}/submit")
def submit_draft(draft_id: str, body: SubmitBody, context: ActorContext = Depends(...)):
    return draft_response(
        application.drafts.submit(
            actor=context.actor,
            command=SubmitDraft(draft_id=draft_id, draft_version=body.draft_version),
        )
    )
```

Map application errors centrally to 401/403/404/409/422/503. Never put exception repr/trace in a
response.

- [ ] **Step 5: Write RED promotion, RBAC, and audit route tests**

Assert target environment is absent from the request, `expectedReleaseId` is required, production
source fields are paired/required, owner routes reject non-owner actors, last-owner conflicts map to
409, and audit response contains allowlisted metadata only.

- [ ] **Step 6: Implement remaining routes and OpenAPI separation**

Add the exact route list from spec §§6.1–6.3. Build a standalone `FastAPI` instance; never include
its router in public `app.py`. Assert its OpenAPI contains `/admin/v1/*` and no `/v1/chat/*` route.

- [ ] **Step 7: Run HTTP and architecture tests**

```bash
uv run pytest -q tests/test_admin_api_auth.py tests/test_admin_api_drafts.py \
  tests/test_admin_api_promotions.py tests/test_admin_api_rbac_audit.py \
  tests/test_hexagonal_boundaries.py
uv run ruff check src/relationship_quest_chat/adapters/http/admin_auth.py \
  src/relationship_quest_chat/adapters/http/admin_app.py tests/test_admin_api_*.py
```

Expected: pass.

- [ ] **Step 8: Commit**

```bash
git add src/relationship_quest_chat/adapters/http/admin_auth.py \
  src/relationship_quest_chat/adapters/http/admin_app.py \
  tests/test_admin_api_auth.py tests/test_admin_api_drafts.py \
  tests/test_admin_api_promotions.py tests/test_admin_api_rbac_audit.py \
  tests/test_hexagonal_boundaries.py
git commit -m "feat(admin): expose private content control plane api"
```

---

### Task 9: Deployment and operator contract

**Files:**
- Modify: `compose.yaml`
- Create: `docs/deployment/chat-svc-admin-content-api.md`
- Modify: `docs/deployment/chat-svc-docker.md`
- Modify: `docs/runbooks/chat-svc-deploy-rollback.md`
- Modify: `CLAUDE.md`
- Modify: `tests/test_chat_svc_contract_docs.py`
- Create: `tests/test_admin_deployment_contract.py`

**Interfaces:**
- Consumes: Task 7 entrypoint/config and Task 8 API contract
- Produces: private `chat-admin-api` compose service and operator documentation

- [ ] **Step 1: Write RED compose and documentation contract tests**

Assert compose adds `chat-admin-api`, command `relationship-quest-admin-api`, private port 8081,
read-only artifact mount, Admin/content DSNs, deploy environment, and no platform public proxy
dependency. Assert docs name expected-head conflict, two-person production rule, forward rollback,
and no in-place release mutation.

- [ ] **Step 2: Add the private compose service**

Use the same image/hardening anchors, separate Admin/content credentials, read-only artifact volume,
and private network. Depend on `chat-migrate`; do not depend on provider workers or expose Admin
through `platform-chat` HTTP proxy configuration.

- [ ] **Step 3: Write the API and operator docs**

Document headers, role matrix, Draft lifecycle, route summaries, promotion body/response/error
examples, bootstrap, artifact packaging/mounting, expected-head retry rules, audit privacy, and
rollback as a new approved promotion of a prior artifact.

Update deployment docs with migration → artifact mount → Admin startup ordering and credential
ownership. Add one concise Admin control-plane entry to `CLAUDE.md`.

- [ ] **Step 4: Run documentation tests and commit**

```bash
uv run pytest -q tests/test_chat_svc_contract_docs.py tests/test_admin_deployment_contract.py
git diff --check
```

Expected: pass/clean.

```bash
git add compose.yaml docs/deployment/chat-svc-admin-content-api.md \
  docs/deployment/chat-svc-docker.md docs/runbooks/chat-svc-deploy-rollback.md \
  CLAUDE.md tests/test_chat_svc_contract_docs.py tests/test_admin_deployment_contract.py
git commit -m "docs(admin): document content promotion operations"
```

---

### Task 10: PostgreSQL end-to-end promotion proof and final gates

**Files:**
- Create: `tests/test_admin_character_pack_promotion.py`
- Modify only if a proven gap requires it: focused Task 2–9 implementation/test files
- Create: `docs/evaluations/admin-control-plane-verification-20260824.md`

**Interfaces:**
- Consumes: complete Admin application, PostgreSQL repository, artifact store, expected-head publisher, and existing runtime repository
- Produces: end-to-end proof and final verification evidence

- [ ] **Step 1: Write the full PostgreSQL workflow test**

The test must:

1. publish current `data/` and create a run pinned to its release;
2. build an immutable archive containing a synthetic complete character and full pointer manifest;
3. bootstrap owner and grant distinct author, reviewer, and production publisher roles;
4. create, validate, submit, and approve the Draft;
5. production-promote with the current `expectedReleaseId` and source lineage;
6. assert promotion `PUBLISHED`, verify `PASSED`, audit identities, and one new content release;
7. assert the new catalog character resolves from the new head;
8. assert the old run retains its old release and exact revision pins;
9. replay the promotion key and assert no second release or audit intent;
10. issue a new stale-key request and assert conflict plus complete content-state immutability.

- [ ] **Step 2: Run the full PostgreSQL Admin suite**

```bash
uv run pytest -q -m pg tests/test_content_publish_expected_head.py \
  tests/test_admin_schema_migration.py tests/test_admin_postgres_repository.py \
  tests/test_admin_publication_adapter.py tests/test_admin_character_pack_promotion.py
```

Expected: all pass against the disposable PostgreSQL database.

- [ ] **Step 3: Run serving and repository gates**

```bash
scripts/gate_serving.sh
scripts/gate_postgres.sh
scripts/gate_all.sh
git diff --check
git status --short
```

Expected: every gate exits zero; status contains only the new verification document before commit.

- [ ] **Step 4: Write bounded verification evidence**

Record baseline/HEAD commits, exact commands, exit codes, test counts/skips, PostgreSQL version,
shared-foundation commit ID, and confirmation of no LLM/provider calls. Do not paste tokens, DSNs,
artifact bodies, or prompt content.

- [ ] **Step 5: Commit final evidence**

```bash
git add docs/evaluations/admin-control-plane-verification-20260824.md
git commit -m "docs(admin): record control plane verification"
```

- [ ] **Step 6: Review branch integrity**

Run:

```bash
git log --oneline --decorate 8a5f71f..HEAD
git status --short
```

Expected: the design and plan commits are followed by the separately identifiable shared-foundation
commit and focused Track B commits; the worktree is clean.
