# Public Deployment Documentation Site Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build and publicly deploy a static documentation site that renders allowlisted deployment Markdown from the repository without duplicating editable content.

**Architecture:** Create an independent Sites application at `apps/deploy-docs`. A build-time Node pipeline reads an explicit manifest, validates paths, links, and public-content rules, then writes generated JSON consumed by static React routes. The site has no authentication, persistence, runtime API, analytics, backend coupling, or LLM calls.

**Tech Stack:** OpenAI Sites scaffold `@openai/create-sites@0.2.0`, TypeScript, React, Vinext/Vite, `react-markdown`, `remark-gfm`, Node test runner, Sites hosting.

**Spec:** `docs/superpowers/specs/2026-08-25-public-deployment-docs-site-design.md`

## Global Constraints

- Existing Markdown under `docs/runbooks`, `docs/deployment`, and the single allowlisted Track A evidence file remains the only editable content source.
- Never publish arbitrary `outputs/` files.
- The public site must contain no user/generated conversation text, prompts, credential values, tokens, concrete DSNs, private keys, or raw provider output.
- Repository implementation status and production deployment status are separate; production remains `BLOCKED` while external evidence is absent.
- Do not change `apps/poc-web`, backend runtime, provider calls, prompt/persona content, database schema, deployment gates, or product frontend behavior.
- Do not add authentication, persistence, uploads, search, analytics, CMS, admin UI, or runtime APIs.
- Use no Sites add-ons.
- Follow the existing dirty-main policy: preserve unrelated untracked user files and stage only task-owned paths.

---

## File Map

### Site scaffold and hosting

- Create: `apps/deploy-docs/.openai/hosting.json` — Sites hosting declaration with no add-ons.
- Create: `apps/deploy-docs/package.json` — generated package plus content/test/build scripts.
- Create: `apps/deploy-docs/package-lock.json` — pinned dependencies.
- Create: `apps/deploy-docs/tsconfig.json` and scaffold configuration files — generated build configuration.
- Create: `apps/deploy-docs/public/og.png` — site-wide social preview produced after the first meaningful preview.

### Build-time content boundary

- Create: `apps/deploy-docs/content/manifest.json` — public source allowlist, routes, labels, order, and optional section selection.
- Create: `apps/deploy-docs/scripts/build-content.mjs` — manifest loading, root confinement, Markdown validation, section extraction, link rewriting, and JSON generation.
- Create: `apps/deploy-docs/scripts/build-content.test.mjs` — Node tests for missing files, routes, links, extraction, and forbidden content.
- Create: `apps/deploy-docs/src/generated/.gitignore` — ignore generated JSON while preserving the directory.
- Generate: `apps/deploy-docs/src/generated/content.json` — build artifact, never edited or committed.
- Create: `apps/deploy-docs/src/lib/content.ts` — typed accessors for generated documents and readiness status.

### Site UI

- Modify: `apps/deploy-docs/app/layout.tsx` — metadata, global shell, social preview metadata.
- Modify: `apps/deploy-docs/app/globals.css` — responsive documentation visual system.
- Modify: `apps/deploy-docs/app/page.tsx` — readiness overview.
- Create: `apps/deploy-docs/app/_components/DocsShell.tsx` — navigation and responsive page shell.
- Create: `apps/deploy-docs/app/_components/StatusSummary.tsx` — separate repository and production status.
- Create: `apps/deploy-docs/app/_components/MarkdownDocument.tsx` — accessible GFM rendering.
- Create: `apps/deploy-docs/app/controls/page.tsx` — extracted repository controls.
- Create: `apps/deploy-docs/app/deploy/page.tsx` — deployment and rollback runbook.
- Create: `apps/deploy-docs/app/recovery/page.tsx` — backup and restore runbook.
- Create: `apps/deploy-docs/app/recovery/pitr/page.tsx` — managed-PITR evidence template.
- Create: `apps/deploy-docs/app/operations/page.tsx` — alert response matrix.
- Create: `apps/deploy-docs/app/operations/incidents/page.tsx` — incident runbook.
- Create: `apps/deploy-docs/app/deployment/page.tsx` — Docker deployment reference.
- Create: `apps/deploy-docs/app/evidence/page.tsx` — full Track A evidence.
- Create: `apps/deploy-docs/src/lib/content.test.ts` — status and route-accessor tests.

---

### Task 1: Scaffold the isolated public Sites application and content boundary

**Files:**
- Create: `apps/deploy-docs/.openai/hosting.json`
- Create: `apps/deploy-docs/package.json`
- Create: `apps/deploy-docs/package-lock.json`
- Create: `apps/deploy-docs/content/manifest.json`
- Create: `apps/deploy-docs/scripts/build-content.mjs`
- Create: `apps/deploy-docs/scripts/build-content.test.mjs`
- Create: `apps/deploy-docs/src/generated/.gitignore`

**Interfaces:**
- Produces: `buildContent({ repoRoot, manifestPath }): GeneratedContent`.
- Produces generated schema:

```ts
type GeneratedDocument = {
  id: string;
  route: string;
  title: string;
  category: "overview" | "controls" | "deploy" | "recovery" | "operations" | "evidence";
  order: number;
  sourcePath: string;
  markdown: string;
};

type GeneratedContent = {
  generatedAt: string;
  documents: GeneratedDocument[];
};
```

- Writes: `src/generated/content.json`.
- Consumes only files named in `content/manifest.json`.

- [ ] **Step 1: Create the empty application directory and scaffold Sites**

Run:

```bash
mkdir -p apps/deploy-docs
cd apps/deploy-docs
npm create --yes @openai/sites@0.2.0 . -- --yes --install
```

Expected: a Sites project with `.openai/hosting.json`, application source, lockfile, and no auth/D1/R2 add-ons.

- [ ] **Step 2: Inspect the generated package scripts and hosting declaration**

Run:

```bash
cd apps/deploy-docs
npm run
sed -n '1,220p' package.json
sed -n '1,220p' .openai/hosting.json
```

Expected: a working dev/build lifecycle and no capability declarations for auth, D1, or R2.

- [ ] **Step 3: Add the exact public manifest**

Create `content/manifest.json` with these entries:

```json
[
  {
    "id": "controls",
    "route": "/controls",
    "title": "Implemented controls",
    "category": "controls",
    "order": 10,
    "source": "outputs/track-a-limited-beta-readiness-20260824.md",
    "sections": ["Repository-verified evidence"]
  },
  {
    "id": "deploy",
    "route": "/deploy",
    "title": "Deploy and rollback",
    "category": "deploy",
    "order": 20,
    "source": "docs/runbooks/chat-svc-deploy-rollback.md"
  },
  {
    "id": "recovery",
    "route": "/recovery",
    "title": "Backup and restore",
    "category": "recovery",
    "order": 30,
    "source": "docs/runbooks/chat-db-backup-restore.md"
  },
  {
    "id": "pitr",
    "route": "/recovery/pitr",
    "title": "Managed PITR evidence",
    "category": "recovery",
    "order": 31,
    "source": "docs/runbooks/chat-svc-pitr-evidence.md"
  },
  {
    "id": "operations",
    "route": "/operations",
    "title": "Alert response",
    "category": "operations",
    "order": 40,
    "source": "docs/runbooks/chat-svc-alerts.md"
  },
  {
    "id": "incidents",
    "route": "/operations/incidents",
    "title": "Incident response",
    "category": "operations",
    "order": 41,
    "source": "docs/runbooks/chat-svc-incidents.md"
  },
  {
    "id": "deployment",
    "route": "/deployment",
    "title": "Docker deployment",
    "category": "deploy",
    "order": 50,
    "source": "docs/deployment/chat-svc-docker.md"
  },
  {
    "id": "evidence",
    "route": "/evidence",
    "title": "Release evidence",
    "category": "evidence",
    "order": 60,
    "source": "outputs/track-a-limited-beta-readiness-20260824.md"
  }
]
```

- [ ] **Step 4: Write failing content-pipeline tests**

In `scripts/build-content.test.mjs`, use `node:test`, temporary directories, and exported helpers. Pin these behaviors:

```js
test("rejects a source outside approved roots", async () => {
  await assert.rejects(
    () => buildFixture([{ source: "README.md", route: "/bad" }]),
    /SOURCE_NOT_ALLOWED/,
  );
});

test("rejects duplicate routes", async () => {
  await assert.rejects(
    () => buildFixture([
      { source: "docs/runbooks/a.md", route: "/same" },
      { source: "docs/runbooks/b.md", route: "/same" },
    ]),
    /DUPLICATE_ROUTE/,
  );
});

test("rejects concrete credentials and conversation payload markers", async () => {
  await assert.rejects(
    () => buildMarkdown("postgresql://user:secret@example/db"),
    /FORBIDDEN_PUBLIC_CONTENT/,
  );
  await assert.rejects(
    () => buildMarkdown("userMessage: 실제 대화 원문"),
    /FORBIDDEN_PUBLIC_CONTENT/,
  );
});

test("rewrites an allowlisted local markdown link to its public route", async () => {
  const output = await buildLinkedFixture();
  assert.match(output.documents[0].markdown, /\]\(\/deploy#애플리케이션-rollback\)/);
});
```

Also pin missing files, duplicate IDs, malformed routes, broken local links, missing requested sections, PEM private keys, Bearer token values, and output files other than the one allowlisted evidence path.

- [ ] **Step 5: Run tests and observe the missing module failure**

Run:

```bash
cd apps/deploy-docs
node --test scripts/build-content.test.mjs
```

Expected: FAIL because `build-content.mjs` does not yet export the required functions.

- [ ] **Step 6: Implement the minimal generator**

Implement:

```js
export async function buildContent({ repoRoot, manifestPath }) {
  const manifest = JSON.parse(await readFile(manifestPath, "utf8"));
  validateManifest(manifest);
  const routeBySource = new Map(manifest.map(entry => [
    resolve(repoRoot, entry.source),
    entry.route,
  ]));
  const documents = [];

  for (const entry of manifest) {
    const sourcePath = confinedSourcePath(repoRoot, entry.source);
    const raw = await readFile(sourcePath, "utf8");
    validatePublicContent(raw, entry.source);
    const markdown = rewriteLocalLinks(
      extractSections(raw, entry.sections),
      sourcePath,
      routeBySource,
    );
    documents.push({
      id: entry.id,
      route: entry.route,
      title: entry.title,
      category: entry.category,
      order: entry.order,
      sourcePath: entry.source,
      markdown,
    });
  }

  return {
    generatedAt: new Date().toISOString(),
    documents: documents.sort((a, b) => a.order - b.order),
  };
}
```

Keep the permitted roots fixed in code:

```js
const PERMITTED_SOURCE_ROOTS = [
  "docs/runbooks/",
  "docs/deployment/",
];
const ONLY_PUBLIC_OUTPUT =
  "outputs/track-a-limited-beta-readiness-20260824.md";
```

Reject secret-bearing values without rejecting safe words such as `token`, `DSN`, or environment-variable names in explanatory prose.

- [ ] **Step 7: Add package lifecycle scripts**

Add:

```json
{
  "scripts": {
    "content:build": "node scripts/build-content.mjs",
    "content:test": "node --test scripts/build-content.test.mjs",
    "predev": "npm run content:build",
    "prebuild": "npm run content:build",
    "test": "npm run content:test"
  }
}
```

Preserve generated scaffold scripts and compose these commands rather than removing its normal `dev` or `build` entry points.

- [ ] **Step 8: Run content tests and generation**

Run:

```bash
cd apps/deploy-docs
npm test
npm run content:build
test -s src/generated/content.json
```

Expected: all tests PASS and generated JSON contains exactly eight documents.

- [ ] **Step 9: Commit Task 1**

```bash
git add apps/deploy-docs
git commit -m "feat(docs-site): add allowlisted content pipeline"
```

---

### Task 2: Build the documentation shell and truthful readiness overview

**Files:**
- Modify: `apps/deploy-docs/app/layout.tsx`
- Modify: `apps/deploy-docs/app/globals.css`
- Modify: `apps/deploy-docs/app/page.tsx`
- Create: `apps/deploy-docs/app/_components/DocsShell.tsx`
- Create: `apps/deploy-docs/app/_components/StatusSummary.tsx`
- Create: `apps/deploy-docs/src/lib/content.ts`
- Create: `apps/deploy-docs/src/lib/content.test.ts`

**Interfaces:**
- Produces:

```ts
export type ReleaseStatus = {
  repository: "PASS";
  production: "BLOCKED";
  repositoryEvidence: string[];
  externalBlockers: string[];
};

export function getDocument(id: string): GeneratedDocument;
export function getNavigation(): GeneratedDocument[];
export function getReleaseStatus(): ReleaseStatus;
```

- Consumes generated `src/generated/content.json`.

- [ ] **Step 1: Add the site dependencies**

Run:

```bash
cd apps/deploy-docs
npm install react-markdown remark-gfm
npm install --save-dev vitest
```

Expected: package and lockfile update without auth, persistence, analytics, or CMS packages.

- [ ] **Step 2: Write failing release-status tests**

Create `src/lib/content.test.ts`:

```ts
import { describe, expect, it } from "vitest";
import { getDocument, getNavigation, getReleaseStatus } from "./content";

describe("generated documentation contract", () => {
  it("keeps repository and production status separate", () => {
    expect(getReleaseStatus()).toMatchObject({
      repository: "PASS",
      production: "BLOCKED",
    });
  });

  it("derives external blockers from release evidence", () => {
    expect(getReleaseStatus().externalBlockers).toContain(
      "managed PostgreSQL PITR drill",
    );
  });

  it("returns navigation in manifest order", () => {
    expect(getNavigation().map(item => item.id)).toEqual([
      "controls", "deploy", "recovery", "pitr",
      "operations", "incidents", "deployment", "evidence",
    ]);
  });

  it("fails closed for an unknown document", () => {
    expect(() => getDocument("unknown")).toThrow("DOCUMENT_NOT_FOUND");
  });
});
```

- [ ] **Step 3: Run the focused test and observe failure**

Run:

```bash
cd apps/deploy-docs
npx vitest run src/lib/content.test.ts
```

Expected: FAIL because `src/lib/content.ts` does not exist.

- [ ] **Step 4: Implement typed generated-content access**

Implement `getDocument`, `getNavigation`, and `getReleaseStatus`. Derive status from the allowlisted evidence headings:

- `Decision` must contain repository implementation `PASS`;
- production decision must contain `BLOCKED`;
- repository bullets come from `Repository-verified evidence`;
- blocker bullets come from `External/operator evidence gaps`.

Throw `EVIDENCE_STATUS_INVALID` if either status cannot be proven from the source.

- [ ] **Step 5: Run tests to green**

Run:

```bash
cd apps/deploy-docs
npx vitest run src/lib/content.test.ts
```

Expected: PASS.

- [ ] **Step 6: Build the first meaningful preview slice**

Implement:

- a compact header with site title and current production state;
- left navigation from `getNavigation()`;
- main overview containing separate Repository `PASS` and Production `BLOCKED` status treatment;
- verified-evidence and external-blocker lists from generated content;
- direct links to `/deploy`, `/recovery`, `/operations`, and `/evidence`.

Do not add charts, search, login, generic dashboard cards, or invented readiness percentages.

- [ ] **Step 7: Start and validate the first meaningful local preview**

Run the retained development server:

```bash
cd apps/deploy-docs
npm run dev
```

Use the exact Local URL printed by the server for one non-browser request. Expected: successful response and no compile error. Then open that same URL once with the Sites preview handoff and preserve its browser tab for later HMR.

- [ ] **Step 8: Commit Task 2**

```bash
git add apps/deploy-docs
git commit -m "feat(docs-site): add readiness overview"
```

---

### Task 3: Render all allowlisted runbook and evidence routes

**Files:**
- Create: `apps/deploy-docs/app/_components/MarkdownDocument.tsx`
- Create: `apps/deploy-docs/app/controls/page.tsx`
- Create: `apps/deploy-docs/app/deploy/page.tsx`
- Create: `apps/deploy-docs/app/recovery/page.tsx`
- Create: `apps/deploy-docs/app/recovery/pitr/page.tsx`
- Create: `apps/deploy-docs/app/operations/page.tsx`
- Create: `apps/deploy-docs/app/operations/incidents/page.tsx`
- Create: `apps/deploy-docs/app/deployment/page.tsx`
- Create: `apps/deploy-docs/app/evidence/page.tsx`
- Modify: `apps/deploy-docs/app/globals.css`
- Test: `apps/deploy-docs/src/lib/content.test.ts`

**Interfaces:**
- Consumes: `getDocument(id: string): GeneratedDocument`.
- Produces: one static page for every route in `content/manifest.json`.
- `MarkdownDocument({ document }: { document: GeneratedDocument })` renders GFM without raw HTML execution.

- [ ] **Step 1: Add failing route/source assertions**

Extend `content.test.ts`:

```ts
it.each([
  ["controls", "/controls"],
  ["deploy", "/deploy"],
  ["recovery", "/recovery"],
  ["pitr", "/recovery/pitr"],
  ["operations", "/operations"],
  ["incidents", "/operations/incidents"],
  ["deployment", "/deployment"],
  ["evidence", "/evidence"],
])("maps %s to %s", (id, route) => {
  expect(getDocument(id).route).toBe(route);
});

it("rewrites runbook links to public routes", () => {
  expect(getDocument("operations").markdown).toContain(
    "](/deploy#애플리케이션-rollback)",
  );
});
```

- [ ] **Step 2: Run focused tests**

Run:

```bash
cd apps/deploy-docs
npx vitest run src/lib/content.test.ts
```

Expected: FAIL until all manifest mapping and rewrite behavior is correct.

- [ ] **Step 3: Implement the Markdown renderer**

Use `react-markdown` with `remark-gfm`. Provide semantic renderers for:

- heading levels with stable slug IDs;
- responsive tables;
- code/pre blocks;
- internal and external links;
- lists, paragraphs, and blockquotes.

Do not enable raw HTML. External links receive `rel="noreferrer"`. Internal links remain same-site routes.

- [ ] **Step 4: Implement the eight static pages**

Each page uses exactly this pattern with its own ID:

```tsx
import { DocsShell } from "../_components/DocsShell";
import { MarkdownDocument } from "../_components/MarkdownDocument";
import { getDocument } from "../../src/lib/content";

export default function DeployPage() {
  const document = getDocument("deploy");
  return (
    <DocsShell currentRoute={document.route}>
      <MarkdownDocument document={document} />
    </DocsShell>
  );
}
```

Adjust relative imports for nested routes. Do not duplicate source text inside page files.

- [ ] **Step 5: Complete responsive document styling**

In `app/globals.css`, cover:

- readable maximum text width;
- fixed desktop navigation and stacked mobile navigation;
- focus-visible links;
- overflow-safe tables and code blocks;
- `PASS` and `BLOCKED` status contrast;
- heading anchors that remain visible below the header;
- no horizontal page overflow at 320px.

- [ ] **Step 6: Run unit and production build**

Run:

```bash
cd apps/deploy-docs
npm test
npm run build
```

Expected: PASS; every route compiles from generated content.

- [ ] **Step 7: Verify the retained preview routes**

Using the retained dev server and browser tab, visit:

- `/`;
- `/deploy`;
- `/operations`;
- `/evidence`.

Check heading hierarchy, internal links, alert table readability, code blocks, keyboard focus, and mobile reflow. Do not alter backend or product frontend.

- [ ] **Step 8: Commit Task 3**

```bash
git add apps/deploy-docs
git commit -m "feat(docs-site): render deployment runbooks"
```

---

### Task 4: Harden publication checks and metadata

**Files:**
- Modify: `apps/deploy-docs/scripts/build-content.mjs`
- Modify: `apps/deploy-docs/scripts/build-content.test.mjs`
- Modify: `apps/deploy-docs/app/layout.tsx`
- Create: `apps/deploy-docs/public/og.png`
- Modify: `apps/deploy-docs/package.json`

**Interfaces:**
- Produces one `npm run verify` command that runs content tests, content generation, unit tests, and production build.
- Produces site-wide title, description, Open Graph, and X metadata.

- [ ] **Step 1: Add publication regression tests**

Add exact tests for:

- a deleted allowlisted source;
- a link to a non-allowlisted local Markdown file;
- a missing heading anchor;
- a route missing its leading slash;
- duplicate IDs;
- `outputs/another-report.md`;
- `Authorization: Bearer actual-secret-value`;
- `RQC_DATABASE_URL=postgresql://user:password@host/db`;
- a PEM private key;
- a safe placeholder such as `RQC_DATABASE_URL='<managed-runtime-dsn>'`;
- safe mentions of `token`, `DSN`, and environment-variable names.

- [ ] **Step 2: Run tests red then green**

Run:

```bash
cd apps/deploy-docs
node --test scripts/build-content.test.mjs
```

Expected before fixes: at least one new regression fails. Implement only the missing validators and rerun until all pass.

- [ ] **Step 3: Add the aggregate verification command**

Add:

```json
{
  "scripts": {
    "verify": "npm run content:test && npm run content:build && vitest run && npm run build"
  }
}
```

- [ ] **Step 4: Generate and integrate one social-preview image**

After the site's title and visual direction are stable, dispatch exactly one image-generation subagent with no Sites ownership. Request one landscape card:

- title: `Relationship Quest Deployment Readiness`;
- supporting copy: `Repository PASS · Production BLOCKED`;
- typography and status treatment matching the site;
- no credentials, URLs, or user data.

Inspect the returned image for exact text, save it as `public/og.png`, and do not generate per-document images.

- [ ] **Step 5: Set exact metadata**

In `app/layout.tsx`, set:

```ts
export const metadata = {
  title: "Relationship Quest Deployment Readiness",
  description:
    "Public runbooks, verification evidence, and remaining production blockers for the Relationship Quest limited beta.",
  openGraph: {
    title: "Relationship Quest Deployment Readiness",
    description:
      "Repository PASS · Production BLOCKED pending external evidence.",
    images: ["/og.png"],
  },
  twitter: {
    card: "summary_large_image",
    title: "Relationship Quest Deployment Readiness",
    description:
      "Repository PASS · Production BLOCKED pending external evidence.",
    images: ["/og.png"],
  },
};
```

- [ ] **Step 6: Run final local verification**

Run:

```bash
cd apps/deploy-docs
npm run verify
git diff --check
```

Expected: zero failures, zero unresolved local links, and successful production build.

- [ ] **Step 7: Commit Task 4**

```bash
git add apps/deploy-docs
git commit -m "test(docs-site): gate public documentation"
```

---

### Task 5: Publish and verify the public site

**Files:**
- Modify only if required by hosting validation: `apps/deploy-docs/.openai/hosting.json`
- No backend, product frontend, or source-document changes.

**Interfaces:**
- Produces: one public Sites URL.
- Consumes: validated build from Task 4.

- [ ] **Step 1: Read and apply the Sites hosting skill**

Read `sites-hosting/SKILL.md` completely. Confirm the hosting declaration contains no auth, D1, or R2 capabilities.

- [ ] **Step 2: Build the exact commit to publish**

Run:

```bash
cd apps/deploy-docs
npm run verify
git status --short
```

Expected: verification passes; only unrelated pre-existing user files may remain outside `apps/deploy-docs`.

- [ ] **Step 3: Publish with Sites hosting**

Use the Sites hosting workflow against `apps/deploy-docs`. Save the resulting version and deploy it publicly without authentication.

- [ ] **Step 4: Run deployed-route smoke checks**

Check the published URL and these routes:

- `/`;
- `/controls`;
- `/deploy`;
- `/recovery`;
- `/operations`;
- `/evidence`;
- `/og.png`.

Expected: HTTP success, no authentication prompt, correct repository `PASS` and production `BLOCKED` copy, and no raw source-file path exposure beyond the intentional source labels.

- [ ] **Step 5: Commit any hosting-only correction**

If hosting required a configuration correction:

```bash
git add apps/deploy-docs/.openai/hosting.json
git commit -m "chore(docs-site): finalize public hosting"
```

If no correction was required, do not create an empty commit.

- [ ] **Step 6: Final handoff**

Report:

- public URL;
- source manifest path;
- verification command;
- current repository `PASS` / production `BLOCKED` status;
- the fact that future source updates require only a rebuild/deploy, not copied Markdown edits.
