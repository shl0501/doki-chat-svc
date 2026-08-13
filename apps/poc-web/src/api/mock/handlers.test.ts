import { describe, expect, it } from "vitest";
import { createRun, getRun, sendMessage } from "./handlers";

describe("mock quest-session API", () => {
  it("unlocks without auto-creating the next chapter and accepts explicit create", async () => {
    const ch1 = await createRun({
      characterId: "han-seoyun",
      chapterId: "FIRST_MEETING_CAFE",
    });
    expect(ch1.activeRunId).toBe(ch1.runId);
    expect(ch1.unlockedChapterIds).toEqual(["FIRST_MEETING_CAFE"]);

    const passed = await sendMessage(ch1.runId, { userMessage: "/pass" });
    expect(passed.evaluation.outcome).toBe("PASS");
    expect(passed.activeRunId).toBeNull();
    expect(passed.unlockedChapterIds).toEqual([
      "FIRST_MEETING_CAFE",
      "FIRST_DATE_MUSICAL",
    ]);

    const completed = await getRun(ch1.runId);
    expect(completed.chapter.status).toBe("COMPLETED");
    expect(completed.activeRunId).toBeNull();

    await expect(
      createRun({
        characterId: "han-seoyun",
        chapterId: "FIRST_DATE_MUSICAL",
      }),
    ).rejects.toThrow("QUEST_SESSION_REQUIRED");

    const ch2 = await createRun({
      characterId: "han-seoyun",
      chapterId: "FIRST_DATE_MUSICAL",
      questSessionId: ch1.questSessionId,
    });
    expect(ch2.activeRunId).toBe(ch2.runId);
    expect(ch2.questSessionId).toBe(ch1.questSessionId);
  });

  it("retries a non-PASS Ch1 in the same quest session", async () => {
    const ch1 = await createRun({
      characterId: "han-seoyun",
      chapterId: "FIRST_MEETING_CAFE",
    });
    const held = await sendMessage(ch1.runId, { userMessage: "/hold" });

    expect(held.unlockedChapterIds).toEqual(["FIRST_MEETING_CAFE"]);
    expect(held.activeRunId).toBeNull();

    const retry = await createRun({
      characterId: "han-seoyun",
      chapterId: "FIRST_MEETING_CAFE",
      questSessionId: held.questSessionId,
    });
    expect(retry.questSessionId).toBe(held.questSessionId);
  });
});
