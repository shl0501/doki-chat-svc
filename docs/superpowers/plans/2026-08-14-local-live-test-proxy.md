# Local Live LLM Test Proxy Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Let the browser POC test Docker chat-api, worker, PostgreSQL, and Gemini without exposing the internal token to browser code.

**Architecture:** `dev:live` points browser requests at `/api`; Vite rewrites that local-only path to port 8010 and injects trusted headers from its Node-process environment. Docker API and worker retain trusted-header/enqueue behavior.

**Tech Stack:** Vite 8, React 19, TypeScript 6, Vitest, Docker Compose, FastAPI, PostgreSQL.

## Global Constraints

- Never expose `RQC_INTERNAL_AUTH_TOKEN` through a `VITE_` variable, browser module, or Debug panel.
- Enable proxy only for `VITE_API_MODE=live` and `VITE_API_BASE_URL=/api`.
- Defaults: user `local-live-user`, token `local-chat-token`, target `http://127.0.0.1:8010`.
- Do not change production Compose/auth or mock behavior.

---

### Task 1: Create a pure, tested local proxy policy

**Files:**

- Create: `apps/poc-web/src/config/localLiveProxy.ts`
- Create: `apps/poc-web/src/config/localLiveProxy.test.ts`

**Interfaces:**

- Produce `resolveLocalLiveProxy(env: Record<string, string | undefined>): LocalLiveProxy | undefined`.
- `LocalLiveProxy` contains `target`, `rewrite(path)`, and trusted headers.

- [ ] **Step 1: Write the failing test**

```ts
import { describe, expect, it } from "vitest";
import { resolveLocalLiveProxy } from "./localLiveProxy";

describe("resolveLocalLiveProxy", () => {
  it("enables /api live mode with Vite-only auth headers", () => {
    const proxy = resolveLocalLiveProxy({
      VITE_API_MODE: "live", VITE_API_BASE_URL: "/api",
      RQC_INTERNAL_AUTH_TOKEN: "test-token", RQC_LOCAL_LIVE_USER_ID: "browser-user",
    });
    expect(proxy).toMatchObject({ target: "http://127.0.0.1:8010",
      headers: { "X-User-Id": "browser-user", "X-RQC-Internal-Token": "test-token" } });
    expect(proxy?.rewrite("/api/v1/characters")).toBe("/v1/characters");
  });
  it.each([{ VITE_API_MODE: "mock", VITE_API_BASE_URL: "/api" },
    { VITE_API_MODE: "live", VITE_API_BASE_URL: "http://127.0.0.1:8010" }])
    ("does not proxy other profiles", (env) => expect(resolveLocalLiveProxy(env)).toBeUndefined());
});
```

- [ ] **Step 2: Verify RED**

Run: `cd apps/poc-web && npm exec vitest run src/config/localLiveProxy.test.ts`

Expected: FAIL because module `localLiveProxy` does not exist.

- [ ] **Step 3: Implement the minimal resolver**

```ts
export type LocalLiveProxy = { target: string; rewrite: (path: string) => string;
  headers: Record<"X-User-Id" | "X-RQC-Internal-Token", string> };
export function resolveLocalLiveProxy(env: Record<string, string | undefined>): LocalLiveProxy | undefined {
  if (env.VITE_API_MODE !== "live" || env.VITE_API_BASE_URL !== "/api") return undefined;
  return { target: env.RQC_LOCAL_API_PROXY_TARGET ?? "http://127.0.0.1:8010",
    rewrite: (path) => path.replace(/^\/api/, ""), headers: {
      "X-User-Id": env.RQC_LOCAL_LIVE_USER_ID ?? "local-live-user",
      "X-RQC-Internal-Token": env.RQC_INTERNAL_AUTH_TOKEN ?? "local-chat-token" } };
}
```

- [ ] **Step 4: Verify GREEN and commit**

Run: `cd apps/poc-web && npm exec vitest run src/config/localLiveProxy.test.ts`

Expected: PASS.

Commit: `git add apps/poc-web/src/config/localLiveProxy.ts apps/poc-web/src/config/localLiveProxy.test.ts && git commit -m "feat(poc-web): define local live proxy policy"`

### Task 2: Wire Vite and add live/test commands

**Files:**

- Modify: `apps/poc-web/vite.config.ts`
- Modify: `apps/poc-web/package.json`
- Modify: `apps/poc-web/package-lock.json`
- Modify: `apps/poc-web/src/config/localLiveProxy.test.ts`

**Interfaces:**

- Consume Task 1 resolver.
- Produce `npm run dev:live` and `npm test`.

- [ ] **Step 1: Add a target-override regression test**

```ts
it("uses the caller target", () => {
  expect(resolveLocalLiveProxy({ VITE_API_MODE: "live", VITE_API_BASE_URL: "/api",
    RQC_LOCAL_API_PROXY_TARGET: "http://127.0.0.1:18010" })?.target).toBe("http://127.0.0.1:18010");
});
```

- [ ] **Step 2: Verify the existing policy remains GREEN**

Run: `cd apps/poc-web && npm exec vitest run src/config/localLiveProxy.test.ts`

Expected: PASS. Task 1 already owns target-override behavior, so this test guards that
established policy while Task 2 wires the resolver into Vite.

- [ ] **Step 3: Implement Vite wiring and scripts**

```ts
import { defineConfig, loadEnv } from "vite";
import react from "@vitejs/plugin-react";
import { resolveLocalLiveProxy } from "./src/config/localLiveProxy";
export default defineConfig(({ mode }) => {
  const proxy = resolveLocalLiveProxy(loadEnv(mode, process.cwd(), ""));
  return { plugins: [react()], server: proxy ? { proxy: { "/api": {
    target: proxy.target, changeOrigin: true, rewrite: proxy.rewrite, headers: proxy.headers } } } : undefined };
});
```

Add `"dev:live": "VITE_API_MODE=live VITE_API_BASE_URL=/api vite"`, `"test": "vitest run"`, then run `npm install -D vitest`.

- [ ] **Step 4: Verify GREEN and commit**

Run: `cd apps/poc-web && npm test && npm run build && npm run lint`

Expected: tests and build pass; lint has no errors.

Commit: `git add apps/poc-web/vite.config.ts apps/poc-web/package.json apps/poc-web/package-lock.json apps/poc-web/src/config/localLiveProxy.test.ts && git commit -m "feat(poc-web): proxy local live API requests"`

### Task 3: Document and prove the local live flow

**Files:**

- Modify: `apps/poc-web/.env.example`
- Modify: `apps/poc-web/README.md`

**Interfaces:**

- Consume Task 2 script and existing Compose environment contract.
- Produce a repeatable E2E checklist.

- [ ] **Step 1: Add public environment documentation**

```dotenv
VITE_API_MODE=live
VITE_API_BASE_URL=/api
RQC_LOCAL_API_PROXY_TARGET=http://127.0.0.1:8010
RQC_LOCAL_LIVE_USER_ID=local-live-user
```

State that `GEMINI_API_KEY` and `RQC_INTERNAL_AUTH_TOKEN` are exported in the shell, never copied into `.env`.

- [ ] **Step 2: Add exact startup and acceptance commands**

```bash
export GEMINI_API_KEY='set-in-your-shell'
export RQC_INTERNAL_AUTH_TOKEN=local-chat-token
docker compose -f compose.yaml -f compose.local.yaml up -d --force-recreate chat-api chat-worker
cd apps/poc-web && npm run dev:live
curl --fail http://127.0.0.1:5173/api/v1/characters
```

Document acceptance: all three containers are healthy; catalog returns through Vite; one real message has a worker job reach DONE; finalize returns terminal outcome; browser module does not contain `local-chat-token`.

- [ ] **Step 3: Verify, perform real-provider acceptance, and commit**

Run: `cd apps/poc-web && npm test && npm run build && npm run lint`; run Compose health; inspect Vite public env output for token absence; then submit one benign real-provider message and finalize, recording only run id/job status/outcome.

Expected: all static gates pass, secret stays server-side, and a real journey completes.

Commit: `git add apps/poc-web/.env.example apps/poc-web/README.md && git commit -m "docs: add local live LLM test workflow"`

## Plan Self-Review

- Tasks 1–2 cover the isolated proxy and its non-live exclusions; Task 3 covers commands, secret boundary, and live verification.
- The plan does not alter production API auth, Docker production settings, or mock behavior.
- User, token, target, `/api` rewrite, and 8010 port match the approved specification.
