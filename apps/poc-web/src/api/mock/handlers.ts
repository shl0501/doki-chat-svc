import type {
  CarryoverOptionsResponse,
  ChapterId,
  CharacterId,
  CharacterJourneyDto,
  CreateRunRequest,
  CreateRunResponse,
  FinalizeRunRequest,
  OpenChapterSessionRequest,
  SendMessageRequest,
  SendMessageResponse,
} from "../../types/api";
import type { CatalogCharacter, CatalogChapter } from "../catalog";

// mock 모드 전용 하드코딩. 실서버 카탈로그(`src/config/catalog.ts`)와 달리 이건
// 의도된 가짜다 — mock은 네트워크를 타지 않으므로 자기 자료를 스스로 소유한다.
const MOCK_CHAPTERS: CatalogChapter[] = [
  {
    chapterId: "FIRST_MEETING_CAFE",
    number: 1,
    title: "카페 첫 만남",
    goal: "사용자가 뮤지컬 애프터를 신청하고 수락받는다",
    turnLimit: 15,
    entryStage: "STRANGER",
    kernelReady: true,
  },
  {
    chapterId: "FIRST_DATE_MUSICAL",
    number: 2,
    title: "뮤지컬 첫 데이트",
    goal: "상호 호감을 확인하고 썸 단계로 진입한다",
    turnLimit: 15,
    entryStage: "ACQUAINTANCE",
    kernelReady: true,
  },
  {
    chapterId: "SOME_DATE_YAJANG",
    number: 3,
    title: "야장 술자리",
    goal: "고백으로 연인 관계를 확정한다",
    turnLimit: 15,
    entryStage: "FLIRTING",
    kernelReady: true,
  },
];

const MOCK_CHARACTERS: CatalogCharacter[] = [
  {
    characterId: "han-seoyun",
    name: "한서윤",
    tagline: "뮤지컬을 좋아하는 북 디자이너",
    chapters: MOCK_CHAPTERS,
  },
  {
    characterId: "wang-dagyeong",
    name: "왕다경",
    tagline: "겁 없고 직설적인 객실 방역원",
    chapters: MOCK_CHAPTERS,
  },
];

export async function fetchCatalog(): Promise<CatalogCharacter[]> {
  return MOCK_CHARACTERS;
}

type Snap = CreateRunResponse & { _seed: number };

const runs = new Map<string, Snap>();
const journeys = new Map<CharacterId, CharacterJourneyDto>();

function newJourney(characterId: CharacterId): CharacterJourneyDto {
  return {
    characterId,
    playthroughId: null,
    journeyStatus: "NOT_STARTED",
    chapters: MOCK_CHAPTERS.map((chapter, index) => ({
      chapterId: chapter.chapterId,
      status: index === 0 ? "AVAILABLE" : "LOCKED",
      activeRunId: null,
      latestOutcome: null,
      lastActivityAt: null,
    })),
    capabilities: { freeChat: { unlocked: false, unlockedAt: null } },
  };
}

function journeyFor(characterId: CharacterId): CharacterJourneyDto {
  const existing = journeys.get(characterId);
  if (existing) return existing;
  const created = newJourney(characterId);
  journeys.set(characterId, created);
  return created;
}

export async function fetchCharacterJourney(
  characterId: CharacterId,
): Promise<CharacterJourneyDto> {
  return structuredClone(journeyFor(characterId));
}

export async function openChapterSession(
  characterId: CharacterId,
  chapterId: ChapterId,
  body: OpenChapterSessionRequest,
): Promise<CreateRunResponse> {
  const journey = journeyFor(characterId);
  const chapter = journey.chapters.find((candidate) => candidate.chapterId === chapterId);
  if (!chapter || chapter.status === "LOCKED" || chapter.status === "PASSED") {
    throw new Error("CHAPTER_NOT_AVAILABLE");
  }
  if (chapter.status === "IN_PROGRESS" && chapter.activeRunId) {
    return getRun(chapter.activeRunId);
  }

  const run = await createRun({ characterId, chapterId, ...body });
  const now = new Date().toISOString();
  journey.playthroughId ??= `mock_playthrough_${characterId}`;
  journey.journeyStatus = "IN_PROGRESS";
  chapter.status = "IN_PROGRESS";
  chapter.activeRunId = run.runId;
  chapter.lastActivityAt = now;
  return run;
}

function axes(n: number) {
  return {
    familiarity: 10 + n * 2,
    trust: 10 + n,
    comfort: 10 + n,
    attraction: 5 + Math.floor(n / 2),
  };
}

export async function createRun(body: CreateRunRequest): Promise<CreateRunResponse> {
  const meta = MOCK_CHAPTERS.find((c) => c.chapterId === body.chapterId);
  if (!meta?.kernelReady) throw new Error("chapter not ready in mock");
  const runId = `mock_${Math.random().toString(36).slice(2, 10)}`;
  const snap: Snap = {
    runId,
    characterId: body.characterId,
    chapterId: body.chapterId,
    chapter: {
      status: "ACTIVE",
      title: meta.title,
      goalSummary: meta.goal,
      entryStage: meta.entryStage,
      turnLimit: meta.turnLimit,
    },
    turn: { used: 0, remaining: meta.turnLimit, maximum: meta.turnLimit },
    relationship: {
      stage: meta.entryStage,
      axes: axes(0),
      deltas: { familiarity: 0, trust: 0, comfort: 0, attraction: 0 },
      blockers: [],
    },
    messages: [],
    evaluation: {
      phase: "IN_PROGRESS",
      outcome: null,
      completionAction: null,
      summary: null,
    },
    settlement: null,
    unlockedChapterId: null,
    debug: { route: null, carryoverFromRunId: body.carryoverFromRunId ?? null },
    _seed: 0,
  };
  runs.set(runId, snap);
  return snap;
}

export async function getRun(runId: string): Promise<CreateRunResponse> {
  const s = runs.get(runId);
  if (!s) throw new Error("RUN_NOT_FOUND");
  return s;
}

export async function sendMessage(
  runId: string,
  body: SendMessageRequest,
): Promise<SendMessageResponse> {
  const s = runs.get(runId);
  if (!s) throw new Error("RUN_NOT_FOUND");
  if (s.chapter.status !== "ACTIVE") throw new Error("CHAPTER_NOT_ACTIVE");

  const msg = body.userMessage.trim();
  s.messages.push({ role: "user", text: msg });
  s._seed += 1;
  const used = s._seed;
  const a = axes(used);
  const prev = axes(used - 1);

  const dialogue = `그랬군요. (${used}턴) 조금 더 이야기해 볼래요?`;

  s.messages.push({ role: "character", text: dialogue });
  s.turn = {
    used,
    remaining: Math.max(0, s.turn.maximum - used),
    maximum: s.turn.maximum,
  };
  s.relationship = {
    stage: s.relationship.stage,
    axes: a,
    deltas: {
      familiarity: a.familiarity - prev.familiarity,
      trust: a.trust - prev.trust,
      comfort: a.comfort - prev.comfort,
      attraction: a.attraction - prev.attraction,
    },
    blockers: [],
  };

  return {
    runId,
    characterDialogue: dialogue,
    turn: s.turn,
    relationship: s.relationship,
    chapter: { status: s.chapter.status },
    // `s.messages` already accumulates every pushed turn for this run (mirrors
    // the real API's always-full `messages` array) — reuse it rather than
    // re-deriving, so mock mode reconciles via the same `setMessages(res.messages)`
    // path the real backend exercises.
    messages: s.messages,
    evaluation: s.evaluation,
    settlement: s.settlement,
    unlockedChapterId: s.unlockedChapterId,
    reaction: {
      polarity: "POSITIVE",
      label: "mock",
      reasonCodes: [],
    },
    debug: { route: "NORMAL_CHAT" },
  };
}

export async function finalizeRun(
  runId: string,
  _body: FinalizeRunRequest,
): Promise<SendMessageResponse> {
  const s = runs.get(runId);
  if (!s) throw new Error("RUN_NOT_FOUND");
  if (s.chapter.status !== "ACTIVE") throw new Error("CHAPTER_NOT_ACTIVE");

  const userFinalMessage =
    s.chapterId === "FIRST_MEETING_CAFE"
      ? "혹시 다음에 저랑 뮤지컬 같이 보러 가실래요?"
      : s.chapterId === "FIRST_DATE_MUSICAL"
        ? "저는 앞으로도 계속 만나고 싶은데, 당신도 같은 마음인가요?"
        : "좋아해요. 우리 연인으로 만나 볼래요?";
  const characterDialogue = "좋아요. 우리 천천히 다음 이야기를 만들어 봐요.";
  const unlocked: ChapterId | null =
    s.chapterId === "FIRST_MEETING_CAFE"
      ? "FIRST_DATE_MUSICAL"
      : s.chapterId === "FIRST_DATE_MUSICAL"
        ? "SOME_DATE_YAJANG"
        : null;
  s.messages.push({ role: "user", text: userFinalMessage });
  s.messages.push({ role: "character", text: characterDialogue });
  s.chapter.status = "COMPLETED";
  s.relationship = { ...s.relationship, stage: unlocked ? "ACQUAINTANCE" : "COUPLE" };
  s.evaluation = {
    phase: "TERMINAL",
    outcome: "PASS",
    completionAction: unlocked ? "ADVANCE_TO_NEXT_CHAPTER" : "END_RUN",
    summary: "PASS",
  };
  s.settlement = {
    outcome: "PASS",
    requiredCharacterAct: "ACCEPT",
    reasonCodes: ["PASS_ONE_CLICK_FINAL"],
    targetStage: s.relationship.stage,
    nextChapterId: unlocked,
    metrics: {
      positiveMeaningfulTurns: s.turn.used,
      distinctPositiveReasons: ["RESPECTFUL_CURIOSITY", "PLAYFUL_BANTER"],
      prerequisiteSatisfied: true,
      terminalBlockers: [],
    },
  };
  s.unlockedChapterId = unlocked;
  const journey = journeyFor(s.characterId);
  const chapter = journey.chapters.find(
    (candidate) => candidate.chapterId === s.chapterId,
  );
  if (chapter) {
    const now = new Date().toISOString();
    chapter.status = "PASSED";
    chapter.activeRunId = null;
    chapter.latestOutcome = "PASS";
    chapter.lastActivityAt = now;
    const next = journey.chapters.find(
      (candidate) => candidate.chapterId === unlocked,
    );
    if (next?.status === "LOCKED") next.status = "AVAILABLE";
    const completed = journey.chapters.every(
      (candidate) => candidate.status === "PASSED",
    );
    journey.journeyStatus = completed ? "COMPLETED" : "IN_PROGRESS";
    journey.capabilities.freeChat = {
      unlocked: completed,
      unlockedAt: completed ? now : null,
    };
  }
  return {
    runId,
    characterDialogue,
    userFinalMessage,
    turn: s.turn,
    relationship: s.relationship,
    chapter: { status: s.chapter.status },
    messages: s.messages,
    evaluation: s.evaluation,
    settlement: s.settlement,
    unlockedChapterId: unlocked,
    reaction: { polarity: "POSITIVE", label: "mock", reasonCodes: [] },
    debug: { route: "FINAL_PROPOSAL" },
  };
}

// Chapter → the predecessor chapter a carried-over run would have come from.
// Mirrors the backend's required-predecessor chain (transcript.py) closely enough
// for a fixed illustrative example — real eligibility is computed server-side.
const CARRYOVER_SOURCE_BY_CHAPTER: Partial<
  Record<ChapterId, { chapterId: ChapterId; resultingStage: string }>
> = {
  FIRST_DATE_MUSICAL: { chapterId: "FIRST_MEETING_CAFE", resultingStage: "ACQUAINTANCE" },
  SOME_DATE_YAJANG: { chapterId: "FIRST_DATE_MUSICAL", resultingStage: "FLIRTING" },
};

export async function fetchCarryoverOptions(
  characterId: CharacterId,
  chapterId: ChapterId,
): Promise<CarryoverOptionsResponse> {
  const source = CARRYOVER_SOURCE_BY_CHAPTER[chapterId];
  if (!source) {
    return { chapterId, options: [], ineligible: [] };
  }
  const runPrefix = `mock_${characterId}_${source.chapterId.toLowerCase()}`;
  return {
    chapterId,
    options: [
      {
        runId: `${runPrefix}_pass`,
        questSessionId: `quest_${characterId}_mock0001`,
        chapterId: source.chapterId,
        resultingStage: source.resultingStage,
        turnCount: 9,
        eligible: true,
      },
    ],
    ineligible: [
      {
        runId: `${runPrefix}_hold`,
        reason: "carryover run has no lineage archive",
      },
    ],
  };
}
