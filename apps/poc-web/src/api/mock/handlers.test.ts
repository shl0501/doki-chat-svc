import { describe, expect, it } from "vitest";
import {
  fetchCharacterJourney,
  finalizeRun,
  openChapterSession,
  sendMessage,
} from "./handlers";

describe("mock journey/session API", () => {
  it("returns the same open run with its transcript when the chapter is re-entered", async () => {
    const characterId = "resume-test-character";
    const created = await openChapterSession(
      characterId,
      "FIRST_MEETING_CAFE",
      { meetingContext: "CHANCE_ENCOUNTER" },
    );
    await sendMessage(created.runId, { userMessage: "안녕하세요" });

    const resumed = await openChapterSession(
      characterId,
      "FIRST_MEETING_CAFE",
      { meetingContext: "CHANCE_ENCOUNTER" },
    );

    expect(resumed.runId).toBe(created.runId);
    expect(resumed.messages).toHaveLength(2);
    const journey = await fetchCharacterJourney(characterId);
    expect(journey.chapters[0]).toMatchObject({
      status: "IN_PROGRESS",
      activeRunId: created.runId,
    });
  });

  it("marks PASS, unlocks the next card, and exposes free chat after all passes", async () => {
    const characterId = "completion-test-character";

    for (const chapterId of [
      "FIRST_MEETING_CAFE",
      "FIRST_DATE_MUSICAL",
      "SOME_DATE_YAJANG",
    ] as const) {
      const session = await openChapterSession(characterId, chapterId, {});
      await finalizeRun(session.runId, { clientActionId: `finish-${chapterId}` });
    }

    const journey = await fetchCharacterJourney(characterId);
    expect(journey.journeyStatus).toBe("COMPLETED");
    expect(journey.chapters.map((chapter) => chapter.status)).toEqual([
      "PASSED",
      "PASSED",
      "PASSED",
    ]);
    expect(journey.capabilities.freeChat.unlocked).toBe(true);
    expect(journey.capabilities.freeChat.unlockedAt).not.toBeNull();
  });
});
