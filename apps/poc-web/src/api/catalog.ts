import { env } from "../config/env";
import { apiFetch } from "./client";
import * as mock from "./mock/handlers";
import type { ChapterId } from "../types/api";

export type CatalogChapter = {
  chapterId: ChapterId;
  number: number;
  title: string;
  goal: string;
  turnLimit: number;
  entryStage: string;
  kernelReady: boolean;
};

export type CatalogCharacter = {
  characterId: string;
  name: string;
  tagline: string;
  chapters: CatalogChapter[];
};

export async function fetchCatalog(): Promise<CatalogCharacter[]> {
  if (env.apiMode === "mock") return mock.fetchCatalog();
  return apiFetch<CatalogCharacter[]>("/v1/characters");
}

export async function fetchCharacter(characterId: string): Promise<CatalogCharacter> {
  if (env.apiMode === "mock") {
    const all = await mock.fetchCatalog();
    const found = all.find((row) => row.characterId === characterId);
    if (!found) throw new Error("CHARACTER_NOT_FOUND");
    return found;
  }
  return apiFetch<CatalogCharacter>(
    `/v1/characters/${encodeURIComponent(characterId)}`,
  );
}
