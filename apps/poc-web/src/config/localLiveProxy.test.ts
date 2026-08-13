import { describe, expect, it } from "vitest";
import { resolveLocalLiveProxy } from "./localLiveProxy";

describe("resolveLocalLiveProxy", () => {
  it("enables /api live mode with Vite-only auth headers", () => {
    const proxy = resolveLocalLiveProxy({
      VITE_API_MODE: "live",
      VITE_API_BASE_URL: "/api",
      RQC_INTERNAL_AUTH_TOKEN: "test-token",
      RQC_LOCAL_LIVE_USER_ID: "browser-user",
    });

    expect(proxy).toMatchObject({
      target: "http://127.0.0.1:8010",
      headers: {
        "X-User-Id": "browser-user",
        "X-RQC-Internal-Token": "test-token",
      },
    });
    expect(proxy?.rewrite("/api/v1/characters")).toBe("/v1/characters");
  });

  it.each([
    { VITE_API_MODE: "mock", VITE_API_BASE_URL: "/api" },
    { VITE_API_MODE: "live", VITE_API_BASE_URL: "http://127.0.0.1:8010" },
  ])("does not proxy other profiles", (env) => {
    expect(resolveLocalLiveProxy(env)).toBeUndefined();
  });
});
