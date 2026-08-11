import { env } from "../config/env";
import { apiFetch, ApiError } from "./client";
import * as mock from "./mock/handlers";
import type {
  CarryoverOptionsResponse,
  ChapterId,
  CharacterId,
  CreateRunRequest,
  CreateRunResponse,
  SendMessageRequest,
  SendMessageResponse,
} from "../types/api";

export async function createRun(body: CreateRunRequest): Promise<CreateRunResponse> {
  if (env.apiMode === "mock") return mock.createRun(body);
  return apiFetch<CreateRunResponse>("/v1/runs", {
    method: "POST",
    body: JSON.stringify(body),
  });
}

export async function sendMessage(
  runId: string,
  body: SendMessageRequest,
): Promise<SendMessageResponse> {
  if (env.apiMode === "mock") {
    try {
      return await mock.sendMessage(runId, body);
    } catch (e) {
      throw new ApiError(String(e), String(e), false);
    }
  }
  return apiFetch<SendMessageResponse>(`/v1/runs/${runId}/messages`, {
    method: "POST",
    body: JSON.stringify(body),
  });
}

export async function getRun(runId: string): Promise<CreateRunResponse> {
  if (env.apiMode === "mock") return mock.getRun(runId);
  return apiFetch<CreateRunResponse>(`/v1/runs/${runId}`);
}

export async function fetchCarryoverOptions(
  characterId: CharacterId,
  chapterId: ChapterId,
): Promise<CarryoverOptionsResponse> {
  if (env.apiMode === "mock") {
    return mock.fetchCarryoverOptions(characterId, chapterId);
  }
  return apiFetch<CarryoverOptionsResponse>(
    `/v1/carryover-options?characterId=${encodeURIComponent(characterId)}&chapterId=${encodeURIComponent(chapterId)}`,
  );
}
