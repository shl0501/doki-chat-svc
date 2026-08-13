import { createContext, useContext } from "react";
import type { ChapterId, ChapterOutcome, ChapterUiStatus } from "../types/api";
import type { ProgressState, ServerProgress } from "./progress";

export type ProgressContextValue = {
  progress: ProgressState;
  statusOf: (id: ChapterId) => ChapterUiStatus;
  rememberRun: (
    id: ChapterId,
    runId: string,
    server: ServerProgress,
  ) => void;
  completeRun: (
    id: ChapterId,
    outcome: ChapterOutcome,
    server: ServerProgress,
  ) => void;
  forgetActiveRun: (id: ChapterId) => void;
};

export const ProgressContext = createContext<ProgressContextValue | null>(null);

export function useProgress() {
  const context = useContext(ProgressContext);
  if (!context) throw new Error("ProgressProvider missing");
  return context;
}
