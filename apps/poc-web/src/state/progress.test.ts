import { describe, expect, it } from "vitest";
import type { CharacterJourneyDto } from "../types/api";
import {
  chapterActionLabel,
  chapterProgress,
  isFreeChatUnlocked,
  visibleChapterStatus,
} from "./progress";

const journey: CharacterJourneyDto = {
  characterId: "wang-dagyeong",
  playthroughId: "playthrough-1",
  journeyStatus: "IN_PROGRESS",
  chapters: [
    {
      chapterId: "FIRST_MEETING_CAFE",
      status: "PASSED",
      activeRunId: null,
      latestOutcome: "PASS",
      lastActivityAt: "2026-08-13T10:00:00Z",
    },
    {
      chapterId: "FIRST_DATE_MUSICAL",
      status: "IN_PROGRESS",
      activeRunId: "run-2",
      latestOutcome: null,
      lastActivityAt: "2026-08-13T11:00:00Z",
    },
    {
      chapterId: "SOME_DATE_YAJANG",
      status: "LOCKED",
      activeRunId: null,
      latestOutcome: null,
      lastActivityAt: null,
    },
  ],
  capabilities: { freeChat: { unlocked: false, unlockedAt: null } },
};

describe("server-owned journey presentation", () => {
  it("uses the server's chapter status and active run as-is", () => {
    expect(visibleChapterStatus(journey, "FIRST_DATE_MUSICAL")).toBe("IN_PROGRESS");
    expect(chapterProgress(journey, "FIRST_DATE_MUSICAL")?.activeRunId).toBe(
      "run-2",
    );
  });

  it("allows the explicit development override without mutating server data", () => {
    expect(visibleChapterStatus(journey, "SOME_DATE_YAJANG", true)).toBe(
      "AVAILABLE",
    );
    expect(journey.chapters[2]?.status).toBe("LOCKED");
  });

  it.each([
    ["AVAILABLE", "시작"],
    ["IN_PROGRESS", "이어하기"],
    ["FAILED", "다시 도전"],
    ["PASSED", "완료"],
    ["LOCKED", "잠김"],
  ] as const)("labels %s cards", (status, label) => {
    expect(chapterActionLabel(status)).toBe(label);
  });

  it("derives the free-chat signal only from the server capability", () => {
    expect(isFreeChatUnlocked(journey)).toBe(false);
    expect(
      isFreeChatUnlocked({
        ...journey,
        journeyStatus: "COMPLETED",
        capabilities: {
          freeChat: { unlocked: true, unlockedAt: "2026-08-13T12:00:00Z" },
        },
      }),
    ).toBe(true);
  });
});
