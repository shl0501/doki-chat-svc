import {
  createContext,
  useCallback,
  useContext,
  useMemo,
  useState,
  type ReactNode,
} from "react";
import { env } from "../config/env";
import type { CharacterId, ChapterId, ChapterUiStatus } from "../types/api";

const KEY = "rq-poc-progress-v1";

type CharacterProgressState = {
  clearedChapterIds: ChapterId[];
  activeRunByChapter: Partial<Record<ChapterId, string>>;
};

type ProgressState = {
  byCharacter: Partial<Record<CharacterId, CharacterProgressState>>;
};

type Ctx = {
  progress: ProgressState;
  statusOf: (
    characterId: CharacterId,
    id: ChapterId,
    chapterOrder: readonly ChapterId[],
  ) => ChapterUiStatus;
  markCleared: (
    characterId: CharacterId,
    id: ChapterId,
    unlocked?: ChapterId | null,
  ) => void;
  setActiveRun: (
    characterId: CharacterId,
    id: ChapterId,
    runId: string | null,
  ) => void;
};

const ProgressContext = createContext<Ctx | null>(null);

const EMPTY_CHARACTER_PROGRESS: CharacterProgressState = {
  clearedChapterIds: [],
  activeRunByChapter: {},
};

function scopedProgress(
  progress: ProgressState,
  characterId: CharacterId,
): CharacterProgressState {
  return progress.byCharacter[characterId] ?? EMPTY_CHARACTER_PROGRESS;
}

function load(): ProgressState {
  try {
    const raw = localStorage.getItem(KEY);
    if (!raw) return { byCharacter: {} };
    const parsed = JSON.parse(raw) as ProgressState | CharacterProgressState;
    if ("byCharacter" in parsed) return parsed;

    // Preserve existing single-character POC progress under 한서윤 when the
    // browser first loads the character-scoped shape.
    return { byCharacter: { "han-seoyun": parsed } };
  } catch {
    return { byCharacter: {} };
  }
}

export function ProgressProvider({ children }: { children: ReactNode }) {
  const [progress, setProgress] = useState<ProgressState>(load);

  const statusOf = useCallback(
    (
      characterId: CharacterId,
      id: ChapterId,
      // 잠금 판정의 "직전 챕터"는 이 캐릭터의 quest 배열 순서다 — 전역 상수가 아니다.
      // 캐릭터마다 챕터 시퀀스가 다를 수 있으므로 호출자가 카탈로그에서 넘긴다.
      chapterOrder: readonly ChapterId[],
    ): ChapterUiStatus => {
      const characterProgress = scopedProgress(progress, characterId);
      if (characterProgress.activeRunByChapter[id]) return "IN_PROGRESS";
      if (characterProgress.clearedChapterIds.includes(id)) return "CLEARED";
      const idx = chapterOrder.indexOf(id);
      // idx <= 0 은 "첫 챕터" 와 "이 시퀀스에 없는 챕터(-1)" 를 함께 덮는다 — 종전과 같다.
      if (
        idx <= 0 ||
        characterProgress.clearedChapterIds.includes(chapterOrder[idx - 1]!)
      ) {
        return "AVAILABLE";
      }
      return env.devUnlockAll ? "AVAILABLE" : "LOCKED";
    },
    [progress],
  );

  // Functional updates so callbacks stay stable — avoids ChatPage remount boot loop.
  const markCleared = useCallback(
    (
      characterId: CharacterId,
      id: ChapterId,
      _unlocked?: ChapterId | null,
    ) => {
      setProgress((prev) => {
        const current = scopedProgress(prev, characterId);
        const cleared = current.clearedChapterIds.includes(id)
          ? current.clearedChapterIds
          : [...current.clearedChapterIds, id];
        const active = { ...current.activeRunByChapter };
        delete active[id];
        const next = {
          byCharacter: {
            ...prev.byCharacter,
            [characterId]: {
              clearedChapterIds: cleared,
              activeRunByChapter: active,
            },
          },
        };
        localStorage.setItem(KEY, JSON.stringify(next));
        return next;
      });
      void _unlocked;
    },
    [],
  );

  const setActiveRun = useCallback(
    (characterId: CharacterId, id: ChapterId, runId: string | null) => {
      setProgress((prev) => {
        const current = scopedProgress(prev, characterId);
        const active = { ...current.activeRunByChapter };
        if (runId) active[id] = runId;
        else delete active[id];
        const next = {
          byCharacter: {
            ...prev.byCharacter,
            [characterId]: {
              ...current,
              activeRunByChapter: active,
            },
          },
        };
        localStorage.setItem(KEY, JSON.stringify(next));
        return next;
      });
    },
    [],
  );

  const value = useMemo(
    () => ({ progress, statusOf, markCleared, setActiveRun }),
    [progress, statusOf, markCleared, setActiveRun],
  );

  return (
    <ProgressContext.Provider value={value}>{children}</ProgressContext.Provider>
  );
}

export function useProgress() {
  const ctx = useContext(ProgressContext);
  if (!ctx) throw new Error("ProgressProvider missing");
  return ctx;
}
