export type LocalLiveProxy = {
  target: string;
  rewrite: (path: string) => string;
  headers: Record<"X-User-Id" | "X-RQC-Internal-Token", string>;
};

export function resolveLocalLiveProxy(
  env: Record<string, string | undefined>,
): LocalLiveProxy | undefined {
  if (env.VITE_API_MODE !== "live" || env.VITE_API_BASE_URL !== "/api") {
    return undefined;
  }

  return {
    target: env.RQC_LOCAL_API_PROXY_TARGET ?? "http://127.0.0.1:8010",
    rewrite: (path) => path.replace(/^\/api/, ""),
    headers: {
      "X-User-Id": env.RQC_LOCAL_LIVE_USER_ID ?? "local-live-user",
      "X-RQC-Internal-Token": env.RQC_INTERNAL_AUTH_TOKEN ?? "local-chat-token",
    },
  };
}
