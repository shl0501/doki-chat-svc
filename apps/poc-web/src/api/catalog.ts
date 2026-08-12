import { env } from "../config/env";
import { apiFetch } from "./client";
import * as mock from "./mock/handlers";
import { isChapterId, type ChapterId } from "../types/api";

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

// 서버는 콘텐츠가 소유한 문자열을 준다. 캐릭터는 동적이라 그대로 통과시키고,
// 챕터는 이 빌드가 아는 리터럴 유니온으로 좁힌다(설계 §10.2).
type RawChapter = Omit<CatalogChapter, "chapterId"> & { chapterId: string };
type RawCharacter = Omit<CatalogCharacter, "chapters"> & { chapters: RawChapter[] };

function narrow(raw: RawCharacter[]): CatalogCharacter[] {
  return raw.map((character) => ({
    characterId: character.characterId,
    name: character.name,
    tagline: character.tagline,
    // 모르는 chapterId는 목록에서 무시한다 — 서버가 이 빌드보다 새 챕터 모듈을
    // 알고 있어도 화면이 깨지지 않는다.
    chapters: character.chapters.filter(
      (chapter): chapter is RawChapter & { chapterId: ChapterId } =>
        isChapterId(chapter.chapterId),
    ),
  }));
}

export async function fetchCatalog(): Promise<CatalogCharacter[]> {
  if (env.apiMode === "mock") return narrow(await mock.fetchCatalog());
  return narrow(await apiFetch<RawCharacter[]>("/v1/characters"));
}
