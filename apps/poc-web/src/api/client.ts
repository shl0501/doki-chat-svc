import { env } from "../config/env";
import type { ApiErrorBody } from "../types/api";

export class ApiError extends Error {
  code: string;
  retryable: boolean;
  body?: unknown;

  constructor(code: string, message: string, retryable: boolean, body?: unknown) {
    super(message);
    this.code = code;
    this.retryable = retryable;
    this.body = body;
  }
}

export function apiErrorFromBody(
  data: ApiErrorBody,
  fallbackMessage: string,
  fallbackRetryable = true,
): ApiError {
  const err = data.error ?? data.detail?.error;
  return new ApiError(
    err?.code ?? "HTTP_ERROR",
    err?.message ?? fallbackMessage,
    err?.retryable ?? fallbackRetryable,
    data,
  );
}

export async function apiFetch<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${env.apiBaseUrl}${path}`, {
    credentials: "include",
    ...init,
    headers: {
      "Content-Type": "application/json",
      ...(init?.headers ?? {}),
    },
  });
  const data = (await res.json().catch(() => ({}))) as ApiErrorBody & T;
  if (!res.ok) {
    throw apiErrorFromBody(data, res.statusText, res.status >= 500);
  }
  return data as T;
}
