import { env } from "../config/env";
import { apiErrorFromBody, apiFetch, ApiError } from "./client";
import * as mock from "./mock/handlers";
import type {
  CarryoverOptionsResponse,
  ChapterId,
  CharacterId,
  CreateRunRequest,
  CreateRunResponse,
  FinalizeRunRequest,
  ApiErrorBody,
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

export async function sendMessageStream(
  runId: string,
  body: SendMessageRequest,
  onSentence: (text: string, index: number) => void,
): Promise<SendMessageResponse> {
  if (env.apiMode === "mock") {
    const result = await sendMessage(runId, body);
    onSentence(result.characterDialogue, 1);
    return result;
  }

  const res = await fetch(`${env.apiBaseUrl}/v1/runs/${runId}/messages`, {
    method: "POST",
    credentials: "include",
    headers: {
      Accept: "text/event-stream",
      "Content-Type": "application/json",
    },
    body: JSON.stringify(body),
  });
  if (!res.ok) {
    const data = (await res.json().catch(() => ({}))) as ApiErrorBody;
    throw apiErrorFromBody(data, res.statusText, res.status >= 500);
  }
  if (!res.body) throw new ApiError("STREAM_UNAVAILABLE", "응답 스트림이 없어요.", true);

  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  let result: SendMessageResponse | null = null;

  const consumeFrame = (frame: string) => {
    const lines = frame.split("\n");
    const event = lines.find((line) => line.startsWith("event:"))?.slice(6).trim();
    const dataText = lines
      .filter((line) => line.startsWith("data:"))
      .map((line) => line.slice(5).trimStart())
      .join("\n");
    if (!event || !dataText) return;
    const data = JSON.parse(dataText) as unknown;
    if (event === "sentence") {
      const sentence = data as { text: string; index: number };
      onSentence(sentence.text, sentence.index);
    } else if (event === "turn_result") {
      result = data as SendMessageResponse;
    } else if (event === "error") {
      throw apiErrorFromBody(data as ApiErrorBody, "스트리밍 생성에 실패했어요.");
    }
  };

  while (true) {
    const { value, done } = await reader.read();
    buffer += decoder.decode(value, { stream: !done }).replaceAll("\r\n", "\n");
    let boundary = buffer.indexOf("\n\n");
    while (boundary >= 0) {
      consumeFrame(buffer.slice(0, boundary));
      buffer = buffer.slice(boundary + 2);
      boundary = buffer.indexOf("\n\n");
    }
    if (done) break;
  }
  if (buffer.trim()) consumeFrame(buffer);
  if (result === null) {
    throw new ApiError("STREAM_INCOMPLETE", "최종 응답 없이 스트림이 종료됐어요.", true);
  }
  return result;
}

export async function finalizeRun(
  runId: string,
  body: FinalizeRunRequest,
): Promise<SendMessageResponse> {
  if (env.apiMode === "mock") return mock.finalizeRun(runId, body);
  return apiFetch<SendMessageResponse>(`/v1/runs/${runId}/finalize`, {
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
