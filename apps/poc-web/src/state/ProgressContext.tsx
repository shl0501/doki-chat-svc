import {
  createContext,
  useCallback,
  useContext,
  useMemo,
  useState,
  type ReactNode,
} from "react";
import { CHAPTER_ORDER } from "../config/catalog";
import { env } from "../config/env";
import type { ChapterId, ChapterUiStatus } from "../types/api";

const KEY = "rq-poc-progress-v1";

type ProgressState = {
  clearedChapterIds: ChapterId[];
  activeRunByChapter: Partial<Record<ChapterId, string>>;
};

type Ctx = {
  progress: ProgressState;
  statusOf: (id: ChapterId) => ChapterUiStatus;
  markCleared: (id: ChapterId, unlocked?: ChapterId | null) => void;
  setActiveRun: (id: ChapterId, runId: string | null) => void;
};

const ProgressContext = createContext<Ctx | null>(null);

function load(): ProgressState {
  try {
    const raw = localStorage.getItem(KEY);
    if (!raw) return { clearedChapterIds: [], activeRunByChapter: {} };
    return JSON.parse(raw) as ProgressState;
  } catch {
    return { clearedChapterIds: [], activeRunByChapter: {} };
  }
}

export function ProgressProvider({ children }: { children: ReactNode }) {
  const [progress, setProgress] = useState<ProgressState>(load);

  const statusOf = useCallback(
    (id: ChapterId): ChapterUiStatus => {
      if (progress.activeRunByChapter[id]) return "IN_PROGRESS";
      if (progress.clearedChapterIds.includes(id)) return "CLEARED";
      const idx = CHAPTER_ORDER.indexOf(id);
      if (idx <= 0 || progress.clearedChapterIds.includes(CHAPTER_ORDER[idx - 1]!)) {
        return "AVAILABLE";
      }
      return env.devUnlockAll ? "AVAILABLE" : "LOCKED";
    },
    [progress],
  );

  // Functional updates so callbacks stay stable — avoids ChatPage remount boot loop.
  const markCleared = useCallback(
    (id: ChapterId, _unlocked?: ChapterId | null) => {
      setProgress((prev) => {
        const cleared = prev.clearedChapterIds.includes(id)
          ? prev.clearedChapterIds
          : [...prev.clearedChapterIds, id];
        const active = { ...prev.activeRunByChapter };
        delete active[id];
        const next = { clearedChapterIds: cleared, activeRunByChapter: active };
        localStorage.setItem(KEY, JSON.stringify(next));
        return next;
      });
      void _unlocked;
    },
    [],
  );

  const setActiveRun = useCallback((id: ChapterId, runId: string | null) => {
    setProgress((prev) => {
      const active = { ...prev.activeRunByChapter };
      if (runId) active[id] = runId;
      else delete active[id];
      const next = { ...prev, activeRunByChapter: active };
      localStorage.setItem(KEY, JSON.stringify(next));
      return next;
    });
  }, []);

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
