export const env = {
  apiMode: (import.meta.env.VITE_API_MODE ?? "live") as "mock" | "live",
  apiBaseUrl: import.meta.env.VITE_API_BASE_URL ?? "http://127.0.0.1:8000",
  debugPanel: import.meta.env.VITE_DEBUG_PANEL !== "false",
  devUnlockAll: import.meta.env.VITE_DEV_UNLOCK_ALL === "true",
};
