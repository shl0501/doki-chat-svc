import type {
  ChapterId,
  ChapterOutcome,
  ChapterUiStatus,
} from "../types/api";

export const PROGRESS_STORAGE_KEY = "rq-poc-progress-v2";
export const LEGACY_PROGRESS_STORAGE_KEY = "rq-poc-progress-v1";

export type ProgressState = {
  questSessionId: string | null;
  unlockedChapterIds: ChapterId[];
  clearedChapterIds: ChapterId[];
  activeRunByChapter: Partial<Record<ChapterId, string>>;
};

export type ServerProgress = {
  questSessionId?: string | null;
  unlockedChapterIds?: ChapterId[];
  activeRunId?: string | null;
  unlockedChapterId?: ChapterId | null;
};

export type ChapterLaunchDecision =
  | { kind: "RESTORE"; runId: string }
  | { kind: "CREATE"; questSessionId?: string }
  | { kind: "BLOCKED"; reason: "LOCKED" | "CREATE_NOT_REQUESTED" | "MISSING_QUEST_SESSION" };

export function initialProgress(): ProgressState {
  return {
    questSessionId: null,
    unlockedChapterIds: ["FIRST_MEETING_CAFE"],
    clearedChapterIds: [],
    activeRunByChapter: {},
  };
}

export function normalizeProgress(
  value: unknown,
  // 레거시 v1(“cleared만 있고 unlocked가 없는”) 진행도를 해석할 때만 필요한 순서다.
  // 정본은 이 캐릭터의 quest 배열이므로 호출자가 카탈로그에서 넘긴다.
  chapterOrder: readonly ChapterId[],
): ProgressState {
  const initial = initialProgress();
  if (!isRecord(value)) return initial;

  const clearedChapterIds = chapterIds(value.clearedChapterIds);
  const hasExplicitUnlocked = Array.isArray(value.unlockedChapterIds);
  const unlockedChapterIds = hasExplicitUnlocked
    ? chapterIds(value.unlockedChapterIds)
    : inferredLegacyUnlocks(clearedChapterIds, chapterOrder);

  return {
    questSessionId:
      typeof value.questSessionId === "string" && value.questSessionId.trim()
        ? value.questSessionId
        : null,
    unlockedChapterIds,
    clearedChapterIds,
    activeRunByChapter: activeRuns(value.activeRunByChapter),
  };
}

export function chapterStatus(
  progress: ProgressState,
  chapterId: ChapterId,
  devUnlockAll = false,
): ChapterUiStatus {
  if (progress.activeRunByChapter[chapterId]) return "IN_PROGRESS";
  if (progress.clearedChapterIds.includes(chapterId)) return "CLEARED";
  if (progress.unlockedChapterIds.includes(chapterId) || devUnlockAll) {
    return "AVAILABLE";
  }
  return "LOCKED";
}

export function recordRunCreated(
  progress: ProgressState,
  chapterId: ChapterId,
  runId: string,
  server: ServerProgress,
): ProgressState {
  const questSessionId = server.questSessionId ?? progress.questSessionId;
  const switchedQuest =
    progress.questSessionId !== null &&
    questSessionId !== null &&
    progress.questSessionId !== questSessionId;
  const base = switchedQuest ? initialProgress() : progress;
  const activeRunByChapter = { ...base.activeRunByChapter };
  const activeRunId = server.activeRunId === undefined ? runId : server.activeRunId;
  if (activeRunId) activeRunByChapter[chapterId] = activeRunId;
  else delete activeRunByChapter[chapterId];

  return {
    ...base,
    questSessionId,
    unlockedChapterIds: authoritativeUnlocks(base, server),
    activeRunByChapter,
  };
}

export function recordRunTerminal(
  progress: ProgressState,
  chapterId: ChapterId,
  outcome: ChapterOutcome,
  server: ServerProgress,
): ProgressState {
  const activeRunByChapter = { ...progress.activeRunByChapter };
  delete activeRunByChapter[chapterId];
  const clearedChapterIds =
    outcome === "PASS" && !progress.clearedChapterIds.includes(chapterId)
      ? [...progress.clearedChapterIds, chapterId]
      : progress.clearedChapterIds;

  return {
    ...progress,
    questSessionId: server.questSessionId ?? progress.questSessionId,
    unlockedChapterIds: authoritativeUnlocks(progress, server),
    clearedChapterIds,
    activeRunByChapter,
  };
}

export function removeActiveRun(
  progress: ProgressState,
  chapterId: ChapterId,
): ProgressState {
  const activeRunByChapter = { ...progress.activeRunByChapter };
  delete activeRunByChapter[chapterId];
  return { ...progress, activeRunByChapter };
}

export function decideChapterLaunch(
  progress: ProgressState,
  chapterId: ChapterId,
  createRequested: boolean,
  devUnlockAll = false,
): ChapterLaunchDecision {
  const activeRunId = progress.activeRunByChapter[chapterId];
  if (activeRunId) return { kind: "RESTORE", runId: activeRunId };
  if (!createRequested) return { kind: "BLOCKED", reason: "CREATE_NOT_REQUESTED" };
  if (chapterStatus(progress, chapterId, devUnlockAll) === "LOCKED") {
    return { kind: "BLOCKED", reason: "LOCKED" };
  }
  if (chapterId !== "FIRST_MEETING_CAFE" && !progress.questSessionId) {
    return { kind: "BLOCKED", reason: "MISSING_QUEST_SESSION" };
  }
  return {
    kind: "CREATE",
    ...(chapterId === "FIRST_MEETING_CAFE" &&
    progress.clearedChapterIds.includes(chapterId)
      ? {}
      : { questSessionId: progress.questSessionId ?? undefined }),
  };
}

function authoritativeUnlocks(
  progress: ProgressState,
  server: ServerProgress,
): ChapterId[] {
  if (server.unlockedChapterIds !== undefined) {
    return orderedUnique(server.unlockedChapterIds);
  }
  if (server.unlockedChapterId) {
    return orderedUnique([
      ...progress.unlockedChapterIds,
      server.unlockedChapterId,
    ]);
  }
  return progress.unlockedChapterIds;
}

function inferredLegacyUnlocks(
  clearedChapterIds: ChapterId[],
  chapterOrder: readonly ChapterId[],
): ChapterId[] {
  const unlocked = new Set<ChapterId>(["FIRST_MEETING_CAFE"]);
  for (const cleared of clearedChapterIds) {
    const index = chapterOrder.indexOf(cleared);
    if (index >= 0 && index + 1 < chapterOrder.length) {
      unlocked.add(chapterOrder[index + 1]!);
    }
  }
  return orderedUnique([...unlocked]);
}

function chapterIds(value: unknown): ChapterId[] {
  if (!Array.isArray(value)) return [];
  return orderedUnique(value.filter(isStoredChapterId));
}

function activeRuns(value: unknown): Partial<Record<ChapterId, string>> {
  if (!isRecord(value)) return {};
  const result: Partial<Record<ChapterId, string>> = {};
  // localStorage에 남아 있는 모르는 키는 그냥 지나간다 — 챕터 목록이 서버 소유가
  // 된 이상 클라이언트가 "아는 키"만 훑는 방식은 조용한 유실을 만든다.
  for (const [chapterId, runId] of Object.entries(value)) {
    if (typeof runId === "string" && runId.trim()) {
      result[chapterId as ChapterId] = runId;
    }
  }
  return result;
}

// 정렬이 아니라 **최초 등장 순서 유지 중복 제거**다. 표준 순서는 서버가 준
// 배열이고, 여기 들어오는 배열들은 이미 그 순서를 갖고 있다.
function orderedUnique(ids: ChapterId[]): ChapterId[] {
  return [...new Set(ids)];
}

function isStoredChapterId(value: unknown): value is ChapterId {
  return typeof value === "string" && value.trim().length > 0;
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}
