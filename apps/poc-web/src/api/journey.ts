import { env } from "../config/env";
import type {
  CharacterId,
  CharacterJourneyDto,
  ChapterId,
  CreateRunResponse,
  OpenChapterSessionRequest,
} from "../types/api";
import { apiFetch } from "./client";
import * as mock from "./mock/handlers";

export async function fetchCharacterJourney(
  characterId: CharacterId,
): Promise<CharacterJourneyDto> {
  if (env.apiMode === "mock") return mock.fetchCharacterJourney(characterId);
  return apiFetch<CharacterJourneyDto>(
    `/v1/me/characters/${encodeURIComponent(characterId)}/journey`,
  );
}

export async function openChapterSession(
  characterId: CharacterId,
  chapterId: ChapterId,
  body: OpenChapterSessionRequest,
  idempotencyKey: string,
): Promise<CreateRunResponse> {
  if (env.apiMode === "mock") {
    return mock.openChapterSession(characterId, chapterId, body);
  }
  return apiFetch<CreateRunResponse>(
    `/v1/me/characters/${encodeURIComponent(characterId)}/chapters/${encodeURIComponent(chapterId)}/session`,
    {
      method: "POST",
      headers: { "Idempotency-Key": idempotencyKey },
      body: JSON.stringify(body),
    },
  );
}
