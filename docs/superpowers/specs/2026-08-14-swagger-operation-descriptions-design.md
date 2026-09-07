# Swagger operation descriptions design

- Date: 2026-08-14
- Status: implemented. Target file is now `adapters/http/app.py` (hex alignment, 2026-08-16). Index audit 2026-09-07.

## Goal

Make the internal API Swagger page self-explanatory for Korean-speaking platform
integrators without changing any HTTP behavior or authentication boundary.

## Scope

- Add Korean `summary`, `description`, and `tags` metadata to every API operation.
- Group operations as `Health`, `Catalog`, `Journey`, `Session`, and `Dialogue`.
- Describe the caller-visible purpose and only the integration rules needed to
  use an operation safely: identity headers, idempotency keys, ownership, and
  SSE/retry behavior where applicable.
- Add an OpenAPI regression test that asserts representative metadata is exposed
  by `/openapi.json`.

## Non-goals

- No endpoint, request/response schema, authentication, error, or runtime
  behavior changes.
- No secret value or internal authentication token is included in the schema.
- No changes to the static API contract documents.

## Implementation

Use FastAPI route-decorator metadata in `poc_api/app.py`. Every operation gets
a short Korean summary, a concise Korean description, and one existing-domain
tag. Configure the tag descriptions in the FastAPI application metadata so the
Swagger groups explain their purpose. The OpenAPI test uses the actual app schema
and asserts literal, consumer-visible summaries/descriptions for a representative
health route, session creation route, and message route.

## Acceptance criteria

- Swagger lists all routes under the five named groups with Korean summaries.
- Expanded operations state their essential use/retry rule where relevant.
- `/openapi.json` exposes the metadata without authentication.
- Existing API behavior remains covered by the backend suite.
