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

export async function apiFetch<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${env.apiBaseUrl}${path}`, {
    ...init,
    headers: {
      "Content-Type": "application/json",
      ...(init?.headers ?? {}),
    },
  });
  const data = (await res.json().catch(() => ({}))) as ApiErrorBody & T;
  if (!res.ok) {
    const err = data.error ?? data.detail?.error;
    throw new ApiError(
      err?.code ?? "HTTP_ERROR",
      err?.message ?? res.statusText,
      err?.retryable ?? res.status >= 500,
      data,
    );
  }
  return data as T;
}
