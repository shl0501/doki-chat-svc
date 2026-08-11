export type CharacterId = "han-seoyun" | "wang-dagyeong";
export type ChapterId =
  | "FIRST_MEETING_CAFE"
  | "FIRST_DATE_MUSICAL"
  | "SOME_DATE_YAJANG";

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
  | "CLEARED";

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
