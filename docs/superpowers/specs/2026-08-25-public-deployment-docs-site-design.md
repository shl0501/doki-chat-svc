# Public Deployment Documentation Site Design

**Date:** 2026-08-25  
**Status:** Approved

## 1. Goal

Publish a public, static documentation site that explains the repository's limited-beta deployment
readiness, implemented controls, operating procedures, verification evidence, and remaining
production blockers.

The site must stay synchronized with the repository's existing Markdown. It must not create a
second editable copy of runbooks or release evidence.

## 2. Scope

The site includes:

- current repository-readiness and production-release status;
- implemented safety and operational controls;
- deployment and rollback procedures;
- database backup, restore, and PITR evidence requirements;
- alert thresholds and incident-response links;
- allowlisted release evidence.

The site does not include:

- product chat UI or frontend behavior;
- authentication, accounts, or an admin interface;
- a database, mutable content, uploads, analytics, or runtime API calls;
- user messages, generated dialogue, prompts, credentials, tokens, DSNs, or raw provider output;
- arbitrary files from `outputs/`;
- changes to backend runtime, provider calls, LLM topology, or deployment gates.

## 3. Architecture

Create an independent static site in `apps/deploy-docs`.

The documentation site is isolated from `apps/poc-web` and from the chat backend. It builds and
deploys independently, so documentation changes do not require a product-frontend release and the
site cannot affect chat runtime behavior.

The site has no server-owned state. A build-time content pipeline reads an explicit allowlist of
repository Markdown files and produces static route content.

## 4. Source-of-Truth Contract

Existing repository Markdown remains authoritative.

An allowlist manifest defines:

- source file path;
- public route;
- navigation title;
- navigation order;
- document category.

The initial source set is limited to selected files under:

- `docs/runbooks/`;
- `docs/deployment/`;
- `outputs/track-a-limited-beta-readiness-20260824.md`.

No source document is copied into a second editable content directory. Build output may contain
derived HTML or generated data, but contributors edit only the original Markdown.

The build fails when:

- an allowlisted file is missing;
- a required local document link is broken;
- two documents claim the same route;
- a source falls outside the permitted roots;
- a forbidden secret-like or private-content pattern appears in public content.

## 5. Information Architecture

### `/` — Readiness overview

- repository implementation status;
- production deployment status;
- latest verification counts;
- concise list of outstanding external evidence;
- direct links to deployment, recovery, operations, and evidence pages.

Repository implementation and production approval are separate states. Until every required
external artifact is present, the production status remains `BLOCKED`.

### `/controls` — Implemented controls

- input, generated-output, and finalization safety;
- production text-only mode;
- worker checks and heartbeat behavior;
- internal bounded operations snapshot;
- provider canary and deterministic load-smoke limits.

### `/deploy` — Deployment and rollback

- pre-deploy gates;
- ordered rollout;
- first output-safety rollout fence;
- safe rollback constraints;
- abort criteria.

### `/recovery` — Backup, restore, and PITR

- local logical restore evidence;
- migration, content-head, and run-pin verification;
- managed-PITR evidence requirements;
- recovery transition conditions.

### `/operations` — Alerts and incident response

- threshold;
- bounded observation source;
- confirmation procedure;
- immediate containment;
- rollback or recovery criterion.

### `/evidence` — Release evidence

Render the allowlisted Track A evidence document while preserving its distinction between
repository-verified facts and absent operator evidence.

## 6. User Experience

The site uses a documentation-portal layout:

- desktop: persistent left navigation and readable main content column;
- mobile: compact navigation followed by a single content column;
- strong status treatment for `PASS` and `BLOCKED`;
- accessible headings, landmarks, links, tables, and code blocks;
- no search, login, editing, or administrative controls.

The overview must make the current state unambiguous: repository implementation is verified, but
production deployment is blocked until external evidence is supplied.

## 7. Content Transformation

At build time, the pipeline:

1. reads the allowlist;
2. verifies paths and unique routes;
3. reads the original Markdown;
4. validates public-content policy;
5. parses headings, paragraphs, lists, tables, links, and code blocks;
6. resolves allowlisted internal document links to site routes;
7. emits static route data;
8. fails on missing or unresolved required links.

Runtime requests never read repository files and never call the backend.

## 8. Public-Content Safety

The site is intentionally public and has no authentication.

Public-content validation rejects:

- credential and private-key markers;
- embedded token values;
- concrete database connection strings;
- raw provider responses;
- user or generated conversation payloads;
- non-allowlisted output artifacts.

Examples and commands must use placeholders or environment-variable names instead of live values.

## 9. Testing and Validation

Required validation includes:

- manifest and route uniqueness tests;
- missing-source failure tests;
- broken-local-link tests;
- forbidden-content tests;
- Markdown rendering tests for headings, tables, links, and code blocks;
- overview-state tests that keep repository status separate from production status;
- production build;
- responsive and keyboard-accessible browser verification;
- deployed-route smoke checks.

The documentation site's checks remain separate from backend provider and PostgreSQL gates.

## 10. Deployment

Deploy the site as a public static site with no authentication add-on, persistence, or runtime
secrets.

The published site rebuilds from `main` so changes to the allowlisted source documents are
reflected without manually copying content. Publication must not weaken or reinterpret the source
documents' release status.

## 11. Sustainability Decisions

- Separate documentation app instead of extending `apps/poc-web`.
- Existing Markdown is the only editable source.
- Explicit allowlist instead of publishing whole directories.
- Build-time validation instead of runtime content loading.
- Static hosting instead of a documentation backend.
- No speculative search, CMS, analytics, authentication, or admin features.
