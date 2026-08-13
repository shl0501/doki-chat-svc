// 캐릭터는 콘텐츠(quest JSON)가 소유하므로 동적이다 — publish로 늘어난다.
export type CharacterId = string;

// 챕터 모듈은 코드가 소유하고 신규 챕터 저작은 이번 범위 밖이라 집합이 정적이다(§10.2).
// **이 배열은 "아는 id 집합"일 뿐 진행 순서가 아니다** — 순서와 번호는 언제나
// `GET /v1/characters`가 준 quest 배열이 정본이다. 순서 판단에 이 배열을 쓰지 말 것.
export const CHAPTER_IDS = [
  "FIRST_MEETING_CAFE",
  "FIRST_DATE_MUSICAL",
  "SOME_DATE_YAJANG",
] as const;

export type ChapterId = (typeof CHAPTER_IDS)[number];

export function isChapterId(value: unknown): value is ChapterId {
  return (
    typeof value === "string" && (CHAPTER_IDS as readonly string[]).includes(value)
  );
}

export type ChapterRuntimeStatus =
  | "ACTIVE"
  | "RESOLVING"
  | "COMPLETED"
  | "ABANDONED";
export type ChapterOutcome = "PASS" | "HOLD" | "FAIL";
export type ChapterUiStatus =
  | "LOCKED"
  | "AVAILABLE"
  | "IN_PROGRESS"
  | "PASSED"
  | "FAILED";
export type JourneyStatus = "NOT_STARTED" | "IN_PROGRESS" | "COMPLETED";

export interface JourneyChapterDto {
  chapterId: ChapterId;
  status: ChapterUiStatus;
  activeRunId: string | null;
  latestOutcome: ChapterOutcome | null;
  lastActivityAt: string | null;
}

export interface CharacterJourneyDto {
  characterId: CharacterId;
  playthroughId: string | null;
  journeyStatus: JourneyStatus;
  chapters: JourneyChapterDto[];
  capabilities: {
    freeChat: {
      unlocked: boolean;
      unlockedAt: string | null;
    };
  };
}

export interface TurnState {
  used: number;
  remaining: number;
  maximum: number;
}

export interface RelationshipAxes {
  familiarity: number;
  trust: number;
  comfort: number;
  attraction: number;
}

export interface RelationshipDto {
  stage: string;
  axes: RelationshipAxes;
  deltas: RelationshipAxes;
  blockers: string[];
}

export interface EvaluationDto {
  phase: "IN_PROGRESS" | "TERMINAL";
  outcome: ChapterOutcome | null;
  completionAction: string | null;
  summary: string | null;
}

export interface SettlementDto {
  outcome: ChapterOutcome;
  requiredCharacterAct: string | null;
  reasonCodes: string[];
  targetStage: string | null;
  nextChapterId: string | null;
  metrics: {
    positiveMeaningfulTurns: number;
    distinctPositiveReasons: string[];
    prerequisiteSatisfied: boolean;
    terminalBlockers: string[];
  };
  digest?: string;
}

export interface ChatMessageDto {
  turnNo?: number;
  role: "user" | "character";
  text: string;
}

export interface CreateRunRequest {
  characterId: CharacterId;
  chapterId: ChapterId;
  meetingContext?: string;
  carryoverFromRunId?: string;
}

export interface OpenChapterSessionRequest {
  meetingContext?: string;
  carryoverFromRunId?: string;
}

export interface CreateRunResponse {
  runId: string;
  characterId: CharacterId;
  chapterId: ChapterId;
  chapter: {
    status: ChapterRuntimeStatus;
    title: string;
    goalSummary: string;
    entryStage: string;
    turnLimit: number;
  };
  turn: TurnState;
  relationship: RelationshipDto;
  messages: ChatMessageDto[];
  evaluation: EvaluationDto;
  settlement: SettlementDto | null;
  unlockedChapterId: ChapterId | null;
  debug?: Record<string, unknown>;
}

export interface SendMessageRequest {
  userMessage: string;
  clientMessageId?: string;
}

export interface FinalizeRunRequest {
  clientActionId: string;
}

export interface SendMessageResponse {
  runId: string;
  characterDialogue: string;
  turn: TurnState;
  relationship: RelationshipDto;
  chapter: { status: ChapterRuntimeStatus };
  // Full transcript so far, in the same shape `_dto` always returns it —
  // lets the caller reconcile local state instead of only appending, so an
  // ASSESSMENT-stage failure's resend can't double-commit or hide the turn
  // that was already committed server-side before the failure.
  messages: ChatMessageDto[];
  evaluation: EvaluationDto;
  settlement: SettlementDto | null;
  unlockedChapterId: ChapterId | null;
  userFinalMessage?: string;
  reaction?: {
    polarity: string;
    label: string;
    reasonCodes: string[];
  };
  debug?: Record<string, unknown>;
}

export interface ApiErrorBody {
  error?: {
    code: string;
    message: string;
    retryable?: boolean;
    runId?: string;
    turnUnchanged?: boolean;
    stage?: string;
  };
  detail?: {
    error?: {
      code: string;
      message: string;
      retryable?: boolean;
      turnUnchanged?: boolean;
      stage?: string;
    };
  };
}

export interface CarryoverOption {
  runId: string;
  questSessionId: string;
  chapterId: ChapterId;
  resultingStage: string;
  turnCount: number;
  eligible: true;
}

export interface IneligibleCarryoverOption {
  runId: string;
  reason: string;
}

export interface CarryoverOptionsResponse {
  chapterId: ChapterId;
  options: CarryoverOption[];
  ineligible: IneligibleCarryoverOption[];
}
