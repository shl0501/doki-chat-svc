import type {
  CharacterJourneyDto,
  ChapterId,
  ChapterUiStatus,
  JourneyChapterDto,
} from "../types/api";

export function chapterProgress(
  journey: CharacterJourneyDto | null,
  chapterId: ChapterId,
): JourneyChapterDto | null {
  return journey?.chapters.find((chapter) => chapter.chapterId === chapterId) ?? null;
}

export function visibleChapterStatus(
  journey: CharacterJourneyDto | null,
  chapterId: ChapterId,
  devUnlockAll = false,
): ChapterUiStatus {
  const status = chapterProgress(journey, chapterId)?.status ?? "LOCKED";
  return devUnlockAll && status === "LOCKED" ? "AVAILABLE" : status;
}

export function chapterActionLabel(status: ChapterUiStatus): string {
  switch (status) {
    case "IN_PROGRESS":
      return "이어하기";
    case "FAILED":
      return "다시 도전";
    case "PASSED":
      return "완료";
    case "LOCKED":
      return "잠김";
    default:
      return "시작";
  }
}

export function isFreeChatUnlocked(journey: CharacterJourneyDto | null): boolean {
  return journey?.capabilities.freeChat.unlocked === true;
}
