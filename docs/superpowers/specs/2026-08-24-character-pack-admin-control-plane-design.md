# Character Pack Admin Control Plane Design

- Superseded (index audit 2026-09-07): partially → `2026-08-30-admin-control-plane-extraction-design.md` — deployment layout (separate repository) declared superseded there, but not executed as of 2026-09-07; code and `deploy/roles.yaml` still follow this document (see README open). Body kept unchanged as historical record; see `README.md`.
- Date: 2026-08-24
- Status: proposed for implementation
- Track: B — backend Admin control plane
- Baseline: `8a5f71f` (`main` after Character Pack P0)
- Prerequisite: `2026-08-24-character-pack-release-contract-design.md`

## 1. Goal

Add a private backend control plane that takes an immutable, already-authored Character Pack
artifact through deterministic validation, human approval, environment-scoped publication, and
post-publish verification.

The control plane must provide durable Draft, review, promotion, idempotency, RBAC, and audit
records. Production publication must fail closed, require a distinct reviewer and publisher, and
use optimistic `expectedReleaseId` concurrency at the same serialization point as the existing
PostgreSQL publisher.

The existing Character Pack closure, content-tree validator, publisher, verifier, immutable
definitions, release snapshots, pointer projection, and run pins remain authoritative. Admin adds
workflow and authorization around them; it does not create a second content system.

## 2. Scope

Track B owns:

- the private Admin HTTP entrypoint and content-control-plane routes;
- application services for Drafts, reviews, RBAC, and promotions;
- mutable Admin persistence and migration;
- production publication authorization and separation of duties;
- environment-local promotion records and recovery;
- request idempotency;
- optimistic `expectedReleaseId` concurrency;
- audit records for every state-changing Admin operation;
- adapters that call P0 validation, `resolve_character_pack`, `publish`, and `verify`.

Track B does not own:

- an Admin UI or frontend;
- the earlier operational Admin proposal's run/job queries, assessment requeue, or run close;
- safety adapters or policy;
- runtime middleware;
- API or worker health, metrics, alerts, restore/PITR evidence, or provider/load canaries;
- authoring, semantic quality evaluation, or a new LLM call;
- a runtime manifest or a duplicate pack validator;
- direct mutation of published definitions, release snapshots, or existing run pins;
- automatic cross-environment orchestration.

## 3. Architectural decisions

### 3.1 Private process boundary

Admin runs from the same package and deployable image as chat-svc but has a separate entrypoint and
port:

```text
relationship-quest-admin-api
  -> relationship_quest_chat.adapters.http.admin_main:main
  -> relationship_quest_chat.adapters.http.admin_app:create_admin_app
```

The public/user application in `adapters/http/app.py` never imports Admin routes, services, ports,
or storage adapters. The platform Admin reaches this process only on a private network.

The package boundaries are:

```text
adapters/http/admin_app.py
  -> application/admin/*
     -> ports/admin_control_plane.py
     -> ports/content_artifact.py
     -> P0 domain/content APIs

adapters/storage/postgres/admin_repository.py
  -> admin schema

adapters/content/artifact_store.py
  -> configured read-only artifact root

application/admin/promotion.py
  -> existing content_cli.publish.publish / verify
```

Application services receive explicit actor, request, and idempotency contexts. They do not read
FastAPI headers or process environment directly.

### 3.2 Artifact reference, not Draft content storage

A Draft references one immutable content artifact. Admin tables never store persona text, prompt
text, chapter scenario text, or a copied pointer manifest.

The first adapter supports logical `artifact://<key>` references. The key resolves beneath a
configured, read-only `RQC_CONTENT_ARTIFACT_ROOT`; absolute paths, traversal, symlinks, hard links,
device files, and network URLs are rejected. The referenced artifact is an immutable archive whose
raw bytes have the supplied SHA-256 digest and whose extracted `data/` directory is a complete P0
content tree, including `pointers/content-pointers-v1.json`.

The archive SHA-256 is control-plane provenance, not a runtime manifest. The P0 release manifest
continues to be the `LoadedTree` manifest hash persisted by the existing publisher.

Draft updates replace the artifact reference or authored metadata, increment `draftVersion`, clear
the current validation closure, and invalidate review eligibility. Historical reviews, promotions,
and audit events retain the exact prior version and digests.

### 3.3 Environment-local publication

Each Admin deployment publishes only to the content database configured for that deployment. It
does not hold credentials for or connect to another environment's database.

`RQC_DEPLOY_ENV` is recorded on every promotion. Only exact `RQC_DEPLOY_ENV=production` is treated
as production. A production request records the prior environment and source release supplied by
the trusted platform caller, but Track B does not query that environment. Cross-environment
sequencing remains the deployment platform's responsibility.

This keeps the publication transaction local to the target database while preserving durable
lineage:

```text
artifact digest + draft version
  -> source environment/release (operator assertion)
  -> target environment expected head
  -> target environment release
  -> verify result
```

## 4. Authentication and RBAC

### 4.1 Request identity

All `/admin/v1/*` routes require:

| Header | Contract |
|---|---|
| `X-RQC-Admin-Token` | Constant-time comparison with `RQC_ADMIN_AUTH_TOKEN` |
| `X-Actor-Id` | Trimmed, 1–128 characters, active principal in the Admin DB |
| `X-Request-Id` | Optional trimmed correlation ID; generated when absent |
| `Idempotency-Key` | Required on every state-changing route |

Authentication failures return the same `401` shape and do not disclose whether the token,
principal, or principal status failed. No browser cookie, session, CORS, or role header is accepted.

The service token authenticates the trusted platform caller. Human authorization is independently
resolved from backend-owned role bindings using `X-Actor-Id`; a caller cannot assert its own roles.

### 4.2 Roles

Roles are deliberately small and have no implicit hierarchy:

| Role | Authority |
|---|---|
| `AUTHOR` | Create, edit, validate, and submit Drafts |
| `REVIEWER` | Approve or reject a submitted Draft |
| `PROMOTER` | Publish an approved Draft when target environment is not production |
| `PRODUCTION_PUBLISHER` | Publish an approved Draft when target is production |
| `OWNER` | Activate/deactivate principals, grant/revoke roles, and read audit history |

`OWNER` does not implicitly grant content or publication roles. The last active `OWNER` binding
cannot be revoked or deactivated.

Any active principal may read Draft and promotion summaries. Content bodies are never returned.

### 4.3 Production separation of duties

Production promotion requires all of:

1. the current Draft version is `APPROVED`;
2. its approval row pins the current artifact and closure digests;
3. the approver still has an active `REVIEWER` role;
4. the caller has an active `PRODUCTION_PUBLISHER` role;
5. the caller is not the approving actor;
6. `RQC_DEPLOY_ENV` is exactly `production`;
7. `expectedReleaseId` is present and matches the target head at publisher serialization time;
8. the production request supplies a non-production `sourceEnvironment` and `sourceReleaseId` for
   lineage.

The non-production path requires `PROMOTER`, the same exact approved Draft fingerprint, and
`expectedReleaseId`. It does not waive review.

### 4.4 Bootstrap and role administration

On first startup only, an empty `admin.principals` table may be bootstrapped from
`RQC_ADMIN_BOOTSTRAP_OWNER_ID`. Principal rows are never physically deleted, so later revocation
does not make the database look uninitialized and cannot trigger a re-bootstrap. The bootstrap
principal, `OWNER` binding, and audit event are written in one transaction.

If no principal exists and no bootstrap owner is configured, Admin startup fails closed. Once a
principal exists, changing the environment variable does not grant another owner.

Owner-only routes grant or revoke explicit roles and activate or deactivate principals. Every
change is audited in the same transaction.

## 5. Draft and review lifecycle

### 5.1 States

```text
DRAFT --validate--> VALIDATED --submit--> SUBMITTED --approve--> APPROVED
   ^                    ^                    |
   |                    |                    +--reject--> REJECTED
   +------ artifact or metadata edit -------+--------------+
```

The editable fields are `artifactUri`, `artifactSha256`, `questRevision`, and bounded release
notes. Every edit increments `draftVersion` and returns the Draft to `DRAFT`.

`validate` is permitted from `DRAFT` or `VALIDATED`. A rejected version must be edited before it can
be validated and submitted again because one terminal review is allowed per `(draftId,
draftVersion)`.

### 5.2 Deterministic validation

Validation performs no write to runtime content and no provider or author call:

```text
resolve and hash artifact archive
-> securely materialize data/
-> load_data_tree
-> validate_tree
-> FileContentSource
-> active_shared_prompt_frame_revision
-> resolve_character_pack(source, questRevision, approvedFrame)
```

The stored validation result contains only identifiers and digests from
`CharacterPackClosure`. The artifact is hashed again during promotion. A digest mismatch returns a
conflict and the publisher is not called.

The existing publisher repeats `load_data_tree` and `validate_tree` immediately before opening its
publication transaction. Admin does not bypass or duplicate those checks.

### 5.3 Reviews

Submission pins the current `draftVersion`, artifact SHA-256, closure digest, and submitter. Review
is allowed only while those values still match the Draft.

Approval and rejection are append-only review rows with actor, reason, and timestamp. There is at
most one terminal review for one Draft version. An approval does not mutate or copy content.

Promotions do not change `APPROVED` back to another Draft state because the same approved artifact
may be promoted to more than one environment. Promotion history is the authority for environment
status.

## 6. HTTP API

All JSON uses camelCase. Unknown response fields must be ignored by clients. Request models reject
unknown fields. List routes use `limit` (default 20, maximum 100) and an opaque `before` cursor.

### 6.1 Draft routes

```text
POST  /admin/v1/drafts
GET   /admin/v1/drafts
GET   /admin/v1/drafts/{draftId}
PATCH /admin/v1/drafts/{draftId}
POST  /admin/v1/drafts/{draftId}/validate
POST  /admin/v1/drafts/{draftId}/submit
POST  /admin/v1/drafts/{draftId}/approve
POST  /admin/v1/drafts/{draftId}/reject
```

Create and patch accept the artifact reference, expected archive digest, quest revision, and
optional release notes. Patch also requires `expectedDraftVersion`; stale Draft updates return
`409 DRAFT_VERSION_CONFLICT`.

Validate returns the bounded Character Pack closure report. Submit, approve, and reject return the
current Draft summary and the new audit ID. Approve/reject require a trimmed 1–500 character reason.

### 6.2 Promotion routes

```text
POST /admin/v1/drafts/{draftId}/promotions
GET  /admin/v1/promotions/{promotionId}
GET  /admin/v1/promotions
```

The POST body contains:

```json
{
  "draftVersion": 3,
  "expectedReleaseId": "release-...",
  "sourceEnvironment": "canary",
  "sourceReleaseId": "release-..."
}
```

`expectedReleaseId` is always required for Admin publication. Source fields are required only for
production and omitted together elsewhere. The target environment comes from process
configuration and cannot be selected by the request.

The synchronous success response contains promotion ID, environment, source and target release
IDs, artifact/closure digests, and verify status. It contains no content body.

### 6.3 RBAC and audit routes

```text
GET    /admin/v1/rbac/principals
POST   /admin/v1/rbac/principals/{actorId}/roles
DELETE /admin/v1/rbac/principals/{actorId}/roles/{role}
POST   /admin/v1/rbac/principals/{actorId}/activate
POST   /admin/v1/rbac/principals/{actorId}/deactivate
GET    /admin/v1/audit
```

These routes require `OWNER`. Grant/revoke and activate/deactivate require a reason. Audit filters
are actor, action, target type, and target ID; results expose allowlisted metadata only.

### 6.4 Error contract

| Status | Code family | Meaning |
|---:|---|---|
| 401 | `ADMIN_AUTHENTICATION_FAILED` | Token or principal authentication failed |
| 403 | `ADMIN_FORBIDDEN` | Missing role or separation-of-duties failure |
| 404 | `*_NOT_FOUND` | Draft, promotion, or principal does not exist |
| 409 | `*_CONFLICT` | State, version, idempotency, artifact digest, or release head conflict |
| 422 | `ADMIN_INPUT_INVALID`, `CHARACTER_PACK_INVALID` | Request or deterministic content validation failed |
| 503 | `ADMIN_DEPENDENCY_UNAVAILABLE` | Artifact or database dependency unavailable |

`CONTENT_RELEASE_HEAD_CONFLICT` may name only expected and current release IDs. Validation failures
identify the violated contract and revision but never include raw content.

## 7. Persistence

Migration `0015_admin_control_plane` creates schema `admin` and the following tables. The
shared-foundation expected-head change has no migration and lands in a separate preceding commit.

### 7.1 `admin.principals`

| Column | Type | Notes |
|---|---|---|
| `actor_id` | text PK | 1–128 characters |
| `status` | text | `ACTIVE` or `INACTIVE` |
| `created_at` | timestamptz | server time |
| `updated_at` | timestamptz | server time |

Principals are never deleted.

### 7.2 `admin.role_bindings`

| Column | Type | Notes |
|---|---|---|
| `id` | text PK | `role_` + UUID |
| `actor_id` | text FK | restricted delete |
| `role` | text | fixed role vocabulary |
| `granted_by` | text FK | actor that granted it |
| `granted_at` | timestamptz | server time |
| `revoked_by` | text FK nullable | actor that revoked it |
| `revoked_at` | timestamptz nullable | null means active |

A partial unique index permits only one active binding for `(actor_id, role)`. Re-grant creates a
new binding after the prior row is revoked.

### 7.3 `admin.content_drafts`

| Column | Type | Notes |
|---|---|---|
| `id` | text PK | `draft_` + UUID |
| `state` | text | lifecycle state |
| `draft_version` | integer | positive monotonic version |
| `artifact_uri` | text | logical allowlisted reference |
| `artifact_sha256` | text | lowercase 64-character SHA-256 |
| `quest_revision` | text | candidate pack root |
| `closure_digest` | text nullable | populated by validation |
| `closure_report` | jsonb nullable | bounded identifiers/digests only |
| `release_notes` | text nullable | maximum 2,000 characters |
| `created_by` | text FK | actor |
| `submitted_by` | text FK nullable | actor for current version |
| `created_at`, `updated_at`, `validated_at`, `submitted_at` | timestamptz | lifecycle times |

`closure_report` is not content authority. It is a cached P0 report tied to the artifact digest and
Draft version.

### 7.4 `admin.draft_reviews`

| Column | Type | Notes |
|---|---|---|
| `id` | text PK | `review_` + UUID |
| `draft_id`, `draft_version` | FK/value | exact reviewed version |
| `decision` | text | `APPROVED` or `REJECTED` |
| `actor_id` | text FK | reviewer |
| `artifact_sha256`, `closure_digest` | text | exact reviewed fingerprint |
| `reason` | text | 1–500 characters |
| `created_at` | timestamptz | server time |

The unique key `(draft_id, draft_version)` makes the review terminal for that version.

### 7.5 `admin.environment_promotions`

| Column | Type | Notes |
|---|---|---|
| `id` | text PK | `promotion_` + UUID |
| `draft_id`, `draft_version` | FK/value | promoted version |
| `environment` | text | exact `RQC_DEPLOY_ENV` |
| `state` | text | `PENDING`, `PUBLISHED`, `CONFLICT`, `FAILED` |
| `actor_id`, `review_id` | text FK | publisher and approval |
| `artifact_sha256`, `closure_digest` | text | promoted fingerprint |
| `expected_release_id` | text | caller precondition |
| `source_environment`, `source_release_id` | text nullable | production lineage |
| `target_release_id` | text nullable | publisher result when available |
| `verify_status` | text nullable | `PASSED` or `FAILED` |
| `error_code` | text nullable | bounded machine code only |
| `created_at`, `completed_at` | timestamptz | lifecycle times |

Promotion rows are never deleted. State updates are monotonic from `PENDING` to one terminal state.

### 7.6 `admin.idempotency_records`

| Column | Type | Notes |
|---|---|---|
| `id` | text PK | `idem_` + UUID |
| `actor_id`, `operation`, `idempotency_key` | text | unique request scope |
| `request_hash` | text | canonical bounded request fingerprint |
| `state` | text | `IN_PROGRESS` or `COMPLETED` |
| `status_code` | integer nullable | stored HTTP outcome |
| `response_body` | jsonb nullable | bounded IDs/digests/error only |
| `resource_type`, `resource_id` | text nullable | durable result reference |
| `created_at`, `completed_at` | timestamptz | lifecycle times |

Reusing a key with a different request hash returns `409 IDEMPOTENCY_KEY_REUSED`. A completed
matching request replays the stored status and response. A matching `PENDING` promotion enters the
reconciliation path below; other in-progress operations return a bounded conflict until completion.

### 7.7 `admin.audit_events`

| Column | Type | Notes |
|---|---|---|
| `id` | text PK | `audit_` + UUID |
| `actor_id`, `action` | text | who and what |
| `target_type`, `target_id` | text | affected resource |
| `request_id`, `idempotency_key` | text nullable | correlation |
| `metadata` | jsonb | action-specific allowlisted IDs/digests/codes |
| `created_at` | timestamptz | server time |

There is no update or delete application method for audit events. Draft/RBAC mutations write their
audit event in the same transaction. Promotion writes an intent event before publication and a
terminal result event after it.

## 8. Request idempotency

Every state-changing route requires `Idempotency-Key`. The application computes a canonical
SHA-256 over operation name, actor ID, path target, and normalized validated request fields. It
never hashes headers containing secrets or raw artifact content.

For normal Admin mutations, idempotency claim, state mutation, response snapshot, and audit event
share one Admin DB transaction.

Publication spans the Admin DB and the content publisher transaction:

1. claim the idempotency key and insert `PENDING` promotion plus intent audit;
2. re-open and re-hash the approved artifact;
3. call the P0 publisher with the original required expected release ID;
4. call P0 `verify` against the same materialized tree and target engine;
5. finalize the promotion, idempotency response, and terminal audit.

Strict expected-head semantics mean a retry must not blindly call the publisher after a crash: if
the first call committed, the original expected ID is now stale and must conflict even for the same
manifest. A matching `PENDING` retry therefore performs read-only reconciliation first:

1. if the target head still equals the original expected ID, no publication committed and the
   service may call the publisher with that original ID;
2. otherwise, find the single release whose `previous_release_id` is the original expected ID and
   compare its immutable release-definition and release-pointer snapshot with the materialized
   `LoadedTree`;
3. if that exact successor is the current head, run existing `verify` and finalize the stored
   promotion using that release ID;
4. if that exact successor has already been superseded, record its release ID but finalize the
   promotion as `FAILED` with `VERIFY_SUPERSEDED_BEFORE_RECOVERY`; publication is not repeated;
5. if the successor snapshot differs or no safe successor is identifiable, finalize `CONFLICT` and
   do not call the publisher.

The snapshot comparison is only recovery correlation over P0's immutable release snapshot. It does
not parse content, validate a pack, move pointers, or create another manifest. Normal and
recoverable-current publication still use existing `verify`. No process-memory idempotency is
allowed.

A stored terminal conflict or failure is replayed for the same key. A caller must use a new key and
an updated request when changing `expectedReleaseId` or any other input.

## 9. Shared-foundation expected-head seam

Track B's first implementation commit is a separately reviewable shared-foundation commit with
this exact additive contract:

```python
def publish(
    *,
    data_dir: Path,
    engine: sa.Engine,
    expected_release_id: str | None = None,
) -> PublishReport: ...


class ContentReleaseHeadConflict(ContentPublishError): ...
```

`None` means no precondition and preserves all existing CLI, publish, and verify behavior. Admin
always supplies a non-null expected release ID.

Inside the existing `engine.begin()` transaction, publication must:

1. acquire the existing transaction-scoped advisory lock;
2. read `content_release_head` and its manifest hash;
3. compare the actual head ID with `expected_release_id`;
4. raise `ContentReleaseHeadConflict` immediately on mismatch;
5. only after a match, inspect or insert any definition, release, or pointer row.

The precondition check occurs before same-manifest idempotency. A stale request cannot be converted
to success merely because its artifact matches the current manifest. The conflict exposes only
expected and current release IDs.

The seam does not add a CLI flag, migration, headless-first-publish sentinel, manifest, or permanent
ban on unguarded CLI publication. Its guarantee is that an Admin request's expected head matched at
the publisher's linearization point.

## 10. Promotion and failure semantics

The existing publisher remains the only writer of content definitions, releases, release
snapshots, pointer projections, and release head. The Admin repository never writes those tables.

Before publication, the application re-checks:

- actor role and active status;
- Draft state/version;
- current review binding and reviewer role;
- production separation of duties;
- artifact digest;
- deterministic pack validation.

The publisher then owns immutable-byte checks, advisory-lock serialization, expected-head compare,
same-manifest idempotency, release creation, pointer projection, and head advance.

`verify` runs immediately after publish. A non-empty finding marks the promotion `FAILED` and
records the target release ID and bounded failure code. It does not mutate the committed content
release. Operational recovery is a new authorized promotion of a previously approved artifact,
which creates a forward release targeting prior revisions.

Existing playthroughs and chapter runs remain pinned to their original release and exact revisions.
Only new catalog/session resolution observes the advanced target head.

## 11. Configuration and deployment

Admin-specific settings are parsed without import-time I/O:

| Variable | Production contract |
|---|---|
| `RQC_ADMIN_DATABASE_URL` | Required; Admin schema credential |
| `RQC_CONTENT_DATABASE_URL` | Required; existing publisher credential |
| `RQC_ADMIN_AUTH_TOKEN` | Required and distinct from `RQC_INTERNAL_AUTH_TOKEN` |
| `RQC_CONTENT_ARTIFACT_ROOT` | Required, absolute, readable directory |
| `RQC_DEPLOY_ENV` | Required; exact `production` enables production policy |
| `RQC_ADMIN_BOOTSTRAP_OWNER_ID` | Required only when principal table is empty |
| `RQC_ADMIN_API_HOST` | Defaults to `0.0.0.0` |
| `RQC_ADMIN_API_PORT` | Defaults to `8081` |

The Admin process does not require model-provider, TTS, VOD, or assessment credentials and never
constructs those clients. The content publisher identity remains deployment-configured; human actor
identity is authoritative in Admin promotion and audit rows. The application must not mutate
process environment per request.

Compose/deployment documentation adds the private Admin service and read-only artifact mount. No
public platform proxy route is added.

## 12. Security and privacy

- Artifact references cannot escape the configured root or trigger network access.
- Archive extraction rejects traversal and non-regular content before writing a staging directory.
- Tokens, DSNs, credentials, raw definitions, prompts, scenarios, and transcripts are absent from
  response bodies, logs, idempotency records, and audit metadata.
- Error messages expose bounded identifiers and machine codes only.
- `X-Actor-Id` is never accepted as authorization without an active backend role binding.
- Production authorization is checked in the application service immediately before publisher
  invocation, not only in the HTTP adapter.
- User API and workers receive neither Admin nor content-publisher credentials.
- Published definitions and historical releases have no update/delete Admin route.

## 13. Test strategy

### 13.1 Shared-foundation PostgreSQL contract

The first implementation commit adds focused PostgreSQL tests proving:

1. matching expected head publishes successfully;
2. stale expected head leaves head, definition count, pointers, and release rows unchanged;
3. stale expected head conflicts even when the manifest is already current;
4. two advisory-lock competitors serialize and the stale writer conflicts;
5. omitted expected head preserves existing publish and CLI behavior.

### 13.2 Pure application tests

- complete RBAC matrix and no implicit `OWNER` hierarchy;
- last-owner protection and one-time bootstrap;
- Draft state transitions and stale `expectedDraftVersion`;
- artifact edits increment version and invalidate validation/review eligibility;
- approval pins exact artifact/closure digests;
- production reviewer/publisher separation and reviewer-role re-check;
- deterministic validation invokes no author/provider/LLM port;
- idempotency same-request replay and different-request conflict;
- promotion recovery from a persisted `PENDING` attempt;
- sanitized error and audit metadata.

### 13.3 HTTP contract tests

- token/actor authentication matrix;
- required idempotency key on every mutation;
- role-specific route access;
- request/response field and status-code contracts;
- list pagination and filters;
- production source-lineage requirements;
- Admin OpenAPI contains only private Admin routes.

### 13.4 PostgreSQL integration tests

- migration upgrade/downgrade and table constraints;
- repository behavior matches application test doubles;
- Draft/RBAC mutation, idempotency, and audit atomicity;
- concurrent idempotency claims create one operation;
- full approved artifact publish plus verify;
- crash-window retry converges to one content release;
- old run release/revision pins remain unchanged;
- immutable definition corruption rolls back publication.

### 13.5 Repository gates

- focused unit and PostgreSQL tests throughout implementation;
- `scripts/gate_serving.sh`;
- `scripts/gate_postgres.sh`;
- `scripts/gate_all.sh`;
- architecture tests proving the user app does not import Admin and Admin constructs no provider
  client.

## 14. Commit and review sequence

Implementation uses independently reviewable commits in this order:

1. shared-foundation expected-head publisher seam and PostgreSQL tests;
2. Admin domain/ports and pure application state machine;
3. Admin schema migration and PostgreSQL repository;
4. artifact validation/promotion adapter and recovery;
5. private HTTP app, authentication, configuration, and route tests;
6. deployment/runbook documentation and full gate evidence.

The first commit must remain separable because P0 and Track A may need to consume it. Track B does
not modify the P0 closure or validation contract unless a new shared-foundation issue is explicitly
reviewed.

## 15. Definition of done

- A complete artifact can be registered, deterministically validated, submitted, reviewed, and
  promoted through private Admin routes.
- Backend-owned RBAC and production separation of duties fail closed.
- Every mutation is durably idempotent and audited without content bodies or credentials.
- Admin publication requires `expectedReleaseId` and checks it at the publisher serialization
  point.
- Same-manifest and crash retries converge without extra releases.
- Existing P0 validation, closure, publish, and verify are reused as the only content semantics and
  projection paths.
- Environment promotion records preserve artifact, review, source, expected-head, target release,
  and verification lineage.
- Published definitions/releases are append-only and existing run pins remain unchanged.
- No frontend, runtime safety behavior, health/metrics work, restore evidence, provider canary, or
  LLM call is introduced.
- Serving, PostgreSQL, and full repository gates pass.
