import { describe, expect, it } from "vitest";
import { CHAPTERS } from "../config/catalog";
import {
  chapterStatus,
  decideChapterLaunch,
  initialProgress,
  normalizeProgress,
  recordRunCreated,
  recordRunTerminal,
} from "./progress";

describe("quest progress policy", () => {
  it("starts with only the first chapter card unlocked", () => {
    const progress = initialProgress();

    expect(chapterStatus(progress, "FIRST_MEETING_CAFE")).toBe("AVAILABLE");
    expect(chapterStatus(progress, "FIRST_DATE_MUSICAL")).toBe("LOCKED");
    expect(chapterStatus(progress, "SOME_DATE_YAJANG")).toBe("LOCKED");
  });

  it("migrates cleared-only v1 progress into explicit unlocked cards", () => {
    const progress = normalizeProgress({
      clearedChapterIds: ["FIRST_MEETING_CAFE"],
      activeRunByChapter: {},
    });

    expect(progress.questSessionId).toBeNull();
    expect(progress.unlockedChapterIds).toEqual([
      "FIRST_MEETING_CAFE",
      "FIRST_DATE_MUSICAL",
    ]);
  });

  it("preserves an explicitly empty server unlock list instead of inferring it", () => {
    const progress = normalizeProgress({
      questSessionId: "quest-1",
      unlockedChapterIds: [],
      clearedChapterIds: ["FIRST_MEETING_CAFE"],
      activeRunByChapter: {},
    });

    expect(progress.unlockedChapterIds).toEqual([]);
  });

  it("restores an active run instead of creating another one", () => {
    const progress = recordRunCreated(
      initialProgress(),
      "FIRST_MEETING_CAFE",
      "run-1",
      {
        questSessionId: "quest-1",
        unlockedChapterIds: ["FIRST_MEETING_CAFE"],
        activeRunId: "run-1",
      },
    );

    expect(decideChapterLaunch(progress, "FIRST_MEETING_CAFE", false)).toEqual({
      kind: "RESTORE",
      runId: "run-1",
    });
  });

  it("does not create from a direct chat route without a card selection", () => {
    expect(
      decideChapterLaunch(initialProgress(), "FIRST_MEETING_CAFE", false),
    ).toEqual({ kind: "BLOCKED", reason: "CREATE_NOT_REQUESTED" });
  });

  it("PASS clears the active run and unlocks a card without starting it", () => {
    const active = recordRunCreated(
      initialProgress(),
      "FIRST_MEETING_CAFE",
      "run-1",
      {
        questSessionId: "quest-1",
        unlockedChapterIds: ["FIRST_MEETING_CAFE"],
        activeRunId: "run-1",
      },
    );
    const passed = recordRunTerminal(active, "FIRST_MEETING_CAFE", "PASS", {
      questSessionId: "quest-1",
      unlockedChapterIds: ["FIRST_MEETING_CAFE", "FIRST_DATE_MUSICAL"],
      activeRunId: null,
      unlockedChapterId: "FIRST_DATE_MUSICAL",
    });

    expect(passed.clearedChapterIds).toEqual(["FIRST_MEETING_CAFE"]);
    expect(passed.activeRunByChapter).toEqual({});
    expect(chapterStatus(passed, "FIRST_DATE_MUSICAL")).toBe("AVAILABLE");
    expect(decideChapterLaunch(passed, "FIRST_DATE_MUSICAL", false)).toEqual({
      kind: "BLOCKED",
      reason: "CREATE_NOT_REQUESTED",
    });
    expect(decideChapterLaunch(passed, "FIRST_DATE_MUSICAL", true)).toEqual({
      kind: "CREATE",
      questSessionId: "quest-1",
    });
    expect(passed.activeRunByChapter.FIRST_DATE_MUSICAL).toBeUndefined();
  });

  it("Ch2 PASS unlocks Ch3 but leaves Ch3 without an active run", () => {
    const progress = normalizeProgress({
      questSessionId: "quest-1",
      unlockedChapterIds: ["FIRST_MEETING_CAFE", "FIRST_DATE_MUSICAL"],
      clearedChapterIds: ["FIRST_MEETING_CAFE"],
      activeRunByChapter: { FIRST_DATE_MUSICAL: "run-2" },
    });
    const passed = recordRunTerminal(progress, "FIRST_DATE_MUSICAL", "PASS", {
      questSessionId: "quest-1",
      unlockedChapterIds: [
        "FIRST_MEETING_CAFE",
        "FIRST_DATE_MUSICAL",
        "SOME_DATE_YAJANG",
      ],
      activeRunId: null,
    });

    expect(chapterStatus(passed, "SOME_DATE_YAJANG")).toBe("AVAILABLE");
    expect(passed.activeRunByChapter.SOME_DATE_YAJANG).toBeUndefined();
    expect(decideChapterLaunch(passed, "SOME_DATE_YAJANG", true)).toEqual({
      kind: "CREATE",
      questSessionId: "quest-1",
    });
  });

  it.each(["HOLD", "FAIL"] as const)(
    "%s clears the completed run without clearing or unlocking cards",
    (outcome) => {
      const active = normalizeProgress({
        questSessionId: "quest-1",
        unlockedChapterIds: ["FIRST_MEETING_CAFE"],
        clearedChapterIds: [],
        activeRunByChapter: { FIRST_MEETING_CAFE: "run-1" },
      });
      const completed = recordRunTerminal(
        active,
        "FIRST_MEETING_CAFE",
        outcome,
        {
          questSessionId: "quest-1",
          unlockedChapterIds: ["FIRST_MEETING_CAFE"],
          activeRunId: null,
        },
      );

      expect(completed.clearedChapterIds).toEqual([]);
      expect(completed.unlockedChapterIds).toEqual(["FIRST_MEETING_CAFE"]);
      expect(completed.activeRunByChapter).toEqual({});
      expect(decideChapterLaunch(completed, "FIRST_MEETING_CAFE", true)).toEqual({
        kind: "CREATE",
        questSessionId: "quest-1",
      });
    },
  );

  it("starts a new quest when replaying an already-cleared Ch1 card", () => {
    const cleared = normalizeProgress({
      questSessionId: "quest-1",
      unlockedChapterIds: ["FIRST_MEETING_CAFE", "FIRST_DATE_MUSICAL"],
      clearedChapterIds: ["FIRST_MEETING_CAFE"],
      activeRunByChapter: {},
    });

    expect(decideChapterLaunch(cleared, "FIRST_MEETING_CAFE", true)).toEqual({
      kind: "CREATE",
    });

    const replaced = recordRunCreated(
      cleared,
      "FIRST_MEETING_CAFE",
      "run-new",
      {
        questSessionId: "quest-new",
        unlockedChapterIds: ["FIRST_MEETING_CAFE"],
        activeRunId: "run-new",
      },
    );
    expect(replaced).toEqual({
      questSessionId: "quest-new",
      unlockedChapterIds: ["FIRST_MEETING_CAFE"],
      clearedChapterIds: [],
      activeRunByChapter: { FIRST_MEETING_CAFE: "run-new" },
    });
  });

  it("keeps the singular unlockedChapterId only as a compatibility fallback", () => {
    const progress = normalizeProgress({
      questSessionId: "quest-1",
      unlockedChapterIds: ["FIRST_MEETING_CAFE"],
      clearedChapterIds: [],
      activeRunByChapter: { FIRST_MEETING_CAFE: "run-1" },
    });
    const passed = recordRunTerminal(progress, "FIRST_MEETING_CAFE", "PASS", {
      questSessionId: "quest-1",
      activeRunId: null,
      unlockedChapterId: "FIRST_DATE_MUSICAL",
    });

    expect(passed.unlockedChapterIds).toEqual([
      "FIRST_MEETING_CAFE",
      "FIRST_DATE_MUSICAL",
    ]);
  });
});

describe("chapter catalog", () => {
  it("uses the canonical Ch3 yajang id and theme", () => {
    expect(CHAPTERS[2]).toMatchObject({
      id: "SOME_DATE_YAJANG",
      title: "야장 술자리",
      entryStage: "FLIRTING",
      kernelReady: true,
    });
  });
});
