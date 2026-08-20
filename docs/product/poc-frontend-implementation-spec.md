# Frontend Pipeline POC — 구현 명세

- 기준: `docs/product/poc-frontend-pipeline-prd.md` Draft v0.1  
- 기준일: 2026-08-07  
- 개정: 2026-08-16 — hex 패키지 정렬 반영, 식별자·경로만 현행화(`adapters/http/`, `ChapterRuntime`, `ChapterSnapshot`, `application/chapter_runtime.py`)  
- 스택: React · TypeScript · Vite · React Router · Tailwind(권장) 또는 기본 CSS · fetch  
- 전역 상태 라이브러리 없음 (React state + Context 최소)  
- 우선순위: 파이프라인 검증 속도 · 디버깅 · 커널 DTO 정합  

---

## 1. 권장 레포 배치

커널 모노레포 안에 프론트를 둘 경우:

```text
relationship-quest-chat/
  src/relationship_quest_chat/   # 기존 Python 커널
  apps/
    poc-web/                     # 이 명세의 Vite 앱
  # 또는
  poc-frontend/
```

thin API는 단기적으로:

```text
src/relationship_quest_chat/adapters/http/   # FastAPI 등
```

또는 `apps/poc-api/`.  
프론트 명세는 **`apps/poc-web`** 기준으로 서술한다.

---

## 2. 폴더 구조

```text
apps/poc-web/
  index.html
  package.json
  vite.config.ts
  tsconfig.json
  .env.example
  public/
    characters/han-seoyun.png
  src/
    main.tsx
    App.tsx
    vite-env.d.ts
    styles/
      index.css
    config/
      env.ts
      chapters.ts          # 챕터 메타 배열
      characters.ts
    types/
      api.ts               # 요청/응답 DTO (PRD §10)
      ui.ts                # ChapterUiStatus 등
    api/
      client.ts            # fetch wrapper
      runs.ts              # createRun, sendMessage, getRun
      mock/
        handlers.ts
        fixtures.ts
    state/
      ProgressContext.tsx  # 해금 상태 localStorage
      ChatSessionContext.tsx  # 선택: 채팅 페이지만
    pages/
      CharacterSelectPage.tsx
      ChapterSelectPage.tsx
      ChatPage.tsx
    components/
      layout/
        AppShell.tsx
      character/
        CharacterCard.tsx
      chapter/
        ChapterCard.tsx
        ChapterStatusBadge.tsx
      chat/
        ChatHeader.tsx
        MessageList.tsx
        MessageBubble.tsx
        Composer.tsx
        TypingIndicator.tsx
      result/
        ResultOverlay.tsx   # PASS | FAIL (act별 카피)
      debug/
        DebugPanel.tsx
      ui/
        Button.tsx
        ErrorBanner.tsx
    hooks/
      useRunSession.ts
      useSendMessage.ts
    utils/
      storage.ts
      formatAxes.ts
```

---

## 3. 페이지 · 라우트

| path | 페이지 | 역할 |
|------|--------|------|
| `/` | CharacterSelectPage | 캐릭터 1장 선택 |
| `/characters/:characterId/chapters` | ChapterSelectPage | 챕터 3장 · 해금 |
| `/characters/:characterId/chapters/:chapterId/chat` | ChatPage | 채팅 + 결과 |

```tsx
// App.tsx (스케치)
<Routes>
  <Route path="/" element={<CharacterSelectPage />} />
  <Route path="/characters/:characterId/chapters" element={<ChapterSelectPage />} />
  <Route
    path="/characters/:characterId/chapters/:chapterId/chat"
    element={<ChatPage />}
  />
  <Route path="*" element={<Navigate to="/" replace />} />
</Routes>
```

잘못된 `characterId` / `chapterId` → 목록으로 redirect.

---

## 4. 컴포넌트 구조

```text
ChatPage
  ChatHeader          (이름, 챕터, remaining, stage)
  MessageList
    MessageBubble[]   (role: user | character)
    TypingIndicator
  ErrorBanner
  Composer            (input, send, reset chapter)
  ResultOverlay       (outcome별)
  DebugPanel          (접이식)
```

ChapterSelectPage:

```text
ChapterSelectPage
  ChapterCard × 3
    ChapterStatusBadge
    start / continue / retry button
```

---

## 5. TypeScript 타입 (커널 정합)

`src/types/api.ts` — PRD §10과 동일 의미. 프론트 **임의 SUCCESS/FAILURE 금지**.

```ts
/** UI catalog ids — server maps to persona / contract */
export type CharacterId = "han-seoyun";

export type ChapterId =
  | "FIRST_MEETING_CAFE"
  | "FIRST_DATE_MUSICAL"
  | "SOME_DATE_EVENING_WALK";

export type MeetingContext = "ARRANGED_INTRODUCTION" | "CHANCE_ENCOUNTER";

export type ChapterRuntimeStatus =
  | "ACTIVE"
  | "RESOLVING"
  | "COMPLETED"
  | "ABANDONED";

export type ChapterOutcome = "PASS" | "FAIL";

export type CompletionAction =
  | "ADVANCE_TO_NEXT_CHAPTER"
  | "RETRY_CHAPTER";

export type ProposalRoute = "NORMAL_CHAT" | "FINAL_PROPOSAL";

export type RelationshipStage =
  | "STRANGER"
  | "ACQUAINTANCE"
  | "FLIRTING"
  | "DATING" // ch3 product; may appear as string from API
  | string;

export type ObjectiveAct =
  | "PROPOSE"
  | "ACCEPT"
  | "ACCEPT_WITH_CONDITION"
  | "DEFER"
  | "DECLINE"
  | "NO_ACT";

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
  stage: RelationshipStage;
  axes: RelationshipAxes;
  deltas: RelationshipAxes;
  blockers: string[];
}

export interface EvaluationDto {
  phase: "IN_PROGRESS" | "TERMINAL";
  outcome: ChapterOutcome | null;
  completionAction: CompletionAction | null;
  summary: string | null;
}

export interface SettlementMetricsDto {
  positiveMeaningfulTurns: number;
  distinctPositiveReasons: string[];
  prerequisiteSatisfied: boolean;
  terminalBlockers: string[];
}

export interface SettlementDto {
  outcome: ChapterOutcome;
  requiredCharacterAct: ObjectiveAct | null;
  reasonCodes: string[];
  targetStage: RelationshipStage | null;
  nextChapterId: ChapterId | null;
  metrics: SettlementMetricsDto;
  digest?: string;
}

export interface ReactionDto {
  polarity: "POSITIVE" | "NEGATIVE" | "NEUTRAL";
  label: string;
  reasonCodes: string[];
}

export interface DebugDto {
  route?: ProposalRoute;
  assessedThroughTurn?: number;
  pendingAssessmentTurns?: number[];
  settlementCutoffTurn?: number;
  appliedImpacts?: unknown[];
  topicEvents?: unknown[];
  provider?: {
    dialogueLatencyMs?: number;
    assessmentLatencyMs?: number;
    finalLatencyMs?: number;
    repaired?: boolean;
    modelConfigVersions?: Record<string, string>;
  };
  [key: string]: unknown;
}

export interface ChatMessageDto {
  turnNo?: number;
  role: "user" | "character";
  text: string;
  at?: string;
}

export interface CreateRunRequest {
  characterId: CharacterId;
  chapterId: ChapterId;
  meetingContext?: MeetingContext;
}

export interface CreateRunResponse {
  runId: string;
  characterId: CharacterId;
  chapterId: ChapterId;
  chapter: {
    status: ChapterRuntimeStatus;
    title: string;
    goalSummary: string;
    entryStage: RelationshipStage;
    turnLimit: number;
  };
  turn: TurnState;
  relationship: RelationshipDto;
  messages: ChatMessageDto[];
  evaluation: EvaluationDto;
  settlement: SettlementDto | null;
  unlockedChapterId: ChapterId | null;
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
  evaluation: EvaluationDto;
  settlement: SettlementDto | null;
  unlockedChapterId: ChapterId | null;
  reaction?: ReactionDto;
  debug?: DebugDto;
}

export interface ApiErrorBody {
  error: {
    code: string;
    message: string;
    retryable: boolean;
    runId?: string;
    turnUnchanged?: boolean;
  };
}

/** Client-only unlock progress */
export type ChapterUiStatus =
  | "LOCKED"
  | "AVAILABLE"
  | "IN_PROGRESS"
  | "CLEARED";
```

---

## 6. API 클라이언트

### 6.1 env

```bash
# apps/poc-web/.env.example
VITE_API_MODE=mock          # mock | live
VITE_API_BASE_URL=http://127.0.0.1:8000
VITE_DEBUG_PANEL=true
VITE_DEV_UNLOCK_ALL=false
```

```ts
// config/env.ts
export const env = {
  apiMode: (import.meta.env.VITE_API_MODE ?? "mock") as "mock" | "live",
  apiBaseUrl: import.meta.env.VITE_API_BASE_URL ?? "http://127.0.0.1:8000",
  debugPanel: import.meta.env.VITE_DEBUG_PANEL !== "false",
  devUnlockAll: import.meta.env.VITE_DEV_UNLOCK_ALL === "true",
};
```

### 6.2 client

```ts
// api/client.ts
export class ApiError extends Error {
  constructor(
    public code: string,
    message: string,
    public retryable: boolean,
    public body?: unknown,
  ) {
    super(message);
  }
}

export async function apiFetch<T>(
  path: string,
  init?: RequestInit,
): Promise<T> {
  const res = await fetch(`${env.apiBaseUrl}${path}`, {
    ...init,
    headers: {
      "Content-Type": "application/json",
      ...(init?.headers ?? {}),
    },
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    const err = (data as ApiErrorBody).error;
    throw new ApiError(
      err?.code ?? "HTTP_ERROR",
      err?.message ?? res.statusText,
      err?.retryable ?? res.status >= 500,
      data,
    );
  }
  return data as T;
}
```

### 6.3 runs API + mock 분기

```ts
// api/runs.ts
import { env } from "../config/env";
import * as mock from "./mock/handlers";
import { apiFetch } from "./client";
import type {
  CreateRunRequest,
  CreateRunResponse,
  SendMessageRequest,
  SendMessageResponse,
} from "../types/api";

export async function createRun(
  body: CreateRunRequest,
): Promise<CreateRunResponse> {
  if (env.apiMode === "mock") return mock.createRun(body);
  return apiFetch<CreateRunResponse>("/v1/runs", {
    method: "POST",
    body: JSON.stringify(body),
  });
}

export async function sendMessage(
  runId: string,
  body: SendMessageRequest,
): Promise<SendMessageResponse> {
  if (env.apiMode === "mock") return mock.sendMessage(runId, body);
  return apiFetch<SendMessageResponse>(`/v1/runs/${runId}/messages`, {
    method: "POST",
    body: JSON.stringify(body),
  });
}

export async function getRun(runId: string): Promise<CreateRunResponse> {
  if (env.apiMode === "mock") return mock.getRun(runId);
  return apiFetch<CreateRunResponse>(`/v1/runs/${runId}`);
}
```

### 6.4 실제 API 연결 지점 (서버)

| 프론트 호출 | 서버 책임 (커널) |
|-------------|------------------|
| `POST /v1/runs` | `ChapterRuntime.start(run_id, contract=…)` + 초기 state |
| `POST /v1/runs/{id}/messages` | router → dialogue/assess 또는 settle+final → snapshot DTO |
| `GET /v1/runs/{id}` | in-memory snapshot → 동일 DTO |

서버 구현은 이 명세 범위 밖이나, **DTO는 PRD §10을 깨지 말 것**.

---

## 7. 상태 관리

### 7.1 ProgressContext (해금)

```ts
// localStorage key: rq-poc-progress-v1
type ProgressState = {
  clearedChapterIds: ChapterId[];
  activeRunByChapter: Partial<Record<ChapterId, string>>;
};

function chapterUiStatus(
  id: ChapterId,
  order: ChapterId[],
  progress: ProgressState,
  unlockAll: boolean,
): ChapterUiStatus {
  if (progress.activeRunByChapter[id]) return "IN_PROGRESS";
  if (progress.clearedChapterIds.includes(id)) return "CLEARED";
  const idx = order.indexOf(id);
  if (idx === 0 || progress.clearedChapterIds.includes(order[idx - 1]!)) {
    return "AVAILABLE";
  }
  return unlockAll ? "AVAILABLE" : "LOCKED";
}
```

PASS 응답 시:

```ts
markCleared(chapterId);
if (unlockedChapterId) ensureAvailable(unlockedChapterId);
clearActiveRun(chapterId);
```

재도전:

```ts
clearActiveRun(chapterId);
// CLEARED 유지 가능 — 재클리어 허용
createRun(...)
```

### 7.2 ChatPage 로컬 state

```ts
const [runId, setRunId] = useState<string | null>(null);
const [messages, setMessages] = useState<ChatMessageDto[]>([]);
const [turn, setTurn] = useState<TurnState | null>(null);
const [relationship, setRelationship] = useState<RelationshipDto | null>(null);
const [evaluation, setEvaluation] = useState<EvaluationDto | null>(null);
const [settlement, setSettlement] = useState<SettlementDto | null>(null);
const [chapterStatus, setChapterStatus] = useState<ChapterRuntimeStatus>("ACTIVE");
const [sending, setSending] = useState(false);
const [error, setError] = useState<string | null>(null);
const [lastRequest, setLastRequest] = useState<unknown>(null);
const [lastResponse, setLastResponse] = useState<unknown>(null);
const [latencyMs, setLatencyMs] = useState<number | null>(null);
```

전역 store 불필요. 페이지 언마운트 시 소멸; IN_PROGRESS runId만 Progress에 저장.

### 7.3 전송 시퀀스 (`useSendMessage`)

```text
1. if sending || chapterStatus !== ACTIVE → return
2. optimistic: append user message
3. sending=true, error=null
4. t0 = performance.now()
5. lastRequest = body
6. try sendMessage(runId, { userMessage, clientMessageId })
7. lastResponse = res; latencyMs = now - t0
8. append character message from res.characterDialogue
9. patch turn, relationship, evaluation, settlement, chapter.status
10. if outcome != null → open ResultOverlay; update progress
11. catch ApiError → remove or flag optimistic user msg; show error; do not change turn
12. finally sending=false
```

---

## 8. Mock Data

목적: UI·해금·오버레이를 provider 없이 검증.

```ts
// mock/fixtures.ts
export const MOCK_PASS_TRIGGER = "/pass";
export const MOCK_DEFER_TRIGGER = "/defer";
export const MOCK_FAIL_TRIGGER = "/fail";

// 일반 메시지: used++, axes 소폭 상승, outcome null
// userMessage includes /pass → terminal PASS + ACCEPT_WITH_CONDITION
// /defer → FAIL + DEFER
// /fail → FAIL + DECLINE + blocker
```

ch1 mock PASS 시 `unlockedChapterId: "FIRST_DATE_MUSICAL"`.

Mock run store: `Map<runId, Snapshot>` in module scope.

---

## 9. 디버그 패널

```tsx
// components/debug/DebugPanel.tsx
// props: runId, chapterId, turn, relationship, evaluation, settlement,
//        lastRequest, lastResponse, latencyMs, error
```

- 접기/펼치기  
- `JSON.stringify(lastResponse, null, 2)`  
- outcome 색: PASS 녹 / FAIL + DEFER 황 / FAIL + DECLINE 적  
- 4축 숫자 나열  

`env.debugPanel === false`면 미마운트.

---

## 10. 성공 · 실패 오버레이 (보류 · 거절 카피 구분)

```tsx
// ResultOverlay.tsx
type Props = {
  outcome: ChapterOutcome;
  characterLastMessage: string;
  settlement: SettlementDto | null;
  summary: string | null;
  onNextChapter?: () => void;  // PASS only
  onRetry: () => void;
  onBackToChapters: () => void;
};
```

| outcome + act | 제목 예 | 버튼 |
|---------------|---------|------|
| PASS + `ACCEPT`/`ACCEPT_WITH_CONDITION` | 챕터 클리어 | 다음 챕터 · 목록 · 다시 하기 |
| FAIL + `DEFER` | 조금 더 필요할 것 같아요 | 재도전 · 목록 |
| FAIL + `DECLINE` | 관계가 어긋났어요 | 재도전 · 목록 |
| FAIL + 무응답 | 이번엔 약속을 잡지 못했어요 | 재도전 · 목록 |

오버레이 카피는 outcome이 아니라 `requiredCharacterAct`와 `FAIL_*` reason code로
고른다 — 모든 실패는 `RETRY_CHAPTER`이므로 버튼 구성 자체는 같다.

act 표시 예:

- `ACCEPT_WITH_CONDITION` → “조건부 수락”  
- `DEFER` → “보류”  
- `DECLINE` → “거절”  

---

## 11. Catalog 데이터

```ts
// config/chapters.ts
export const CHAPTER_ORDER: ChapterId[] = [
  "FIRST_MEETING_CAFE",
  "FIRST_DATE_MUSICAL",
  "SOME_DATE_EVENING_WALK",
];

export const CHAPTERS = [
  {
    id: "FIRST_MEETING_CAFE",
    number: 1,
    title: "카페 첫 만남",
    goal: "뮤지컬 애프터 제안 성사",
    turnLimit: 15,
    entryStage: "STRANGER",
    kernelReady: true,
  },
  {
    id: "FIRST_DATE_MUSICAL",
    number: 2,
    title: "뮤지컬 첫 데이트",
    goal: "상호 호감 확인",
    turnLimit: 15,
    entryStage: "ACQUAINTANCE",
    kernelReady: true, // API 미연결 시 false → 배지
  },
  {
    id: "SOME_DATE_EVENING_WALK",
    number: 3,
    title: "저녁 산책",
    goal: "고백으로 연인 관계 확정",
    turnLimit: 15,
    entryStage: "FLIRTING",
    kernelReady: false,
  },
] as const;
```

```ts
// config/characters.ts
export const CHARACTERS = [
  {
    id: "han-seoyun",
    name: "한서윤",
    tagline: "뮤지컬을 좋아하는 북 디자이너",
    imageUrl: "/characters/han-seoyun.png",
  },
] as const;
```

---

## 12. 스타일

- Tailwind 권장: 빠른 메신저 레이아웃  
- 모바일 완벽 대응 불필요; `max-w-3xl` 중앙 컬럼  
- 챕터 카드 floating: CSS `@keyframes float` 2–3s ease-in-out Optional  

---

## 13. 최소 개발 순서 · 완료 조건

| Step | 작업 | 완료 조건 |
|------|------|-----------|
| 0 | Vite+TS+Router 스캐폴드, env | `npm run dev` 기동 |
| 1 | types + catalog + 캐릭터/챕터 페이지 | 라우팅 클릭 가능, 해금 로직 mock |
| 2 | mock API + ChatPage 전송 루프 | `/pass` 등으로 세 결과 오버레이 |
| 3 | DebugPanel | JSON·턴·4축 표시 |
| 4 | Progress localStorage | PASS 후 ch2 AVAILABLE, 새로고침 유지 |
| 5 | thin Python API + ch1 live | `VITE_API_MODE=live`로 실제 대사 1턴 |
| 6 | live PASS / FAIL+DEFER / FAIL+DECLINE 각 1회 | PRD AC1–AC8 |
| 7 | (Optional) ch2 live smoke | contract 전환 확인 |
| 8 | 연속 3회 재도전 | run 비혼선 |

### Step 5 서버 최소 스켈레톤 (참고)

```text
POST /v1/runs
POST /v1/runs/{run_id}/messages
GET  /v1/runs/{run_id}
CORS for Vite origin
in-memory dict[run_id, ChapterSnapshot + side state]
```

---

## 14. 테스트 (POC 수준)

| 종류 | 내용 |
|------|------|
| 수동 | mock 전체 플로우 체크리스트 (PRD §13) |
| 수동 | live ch1 최소 3턴 + terminal 1회 |
| 자동 Optional | `chapterUiStatus` 순수 함수 unit test |

E2E Playwright는 Optional.

---

## 15. 하지 말 것

- 프론트에서 meaningful/reasons로 PASS 재판정  
- 단일 `relationship.score` UI를 커널 없이 가짜 생성  
- `FAIL` + `DEFER`를 `FAIL` + `DECLINE`과 동일 카피로 처리  
- terminal 문장을 프론트 regex로 이중 분류 (서버와 불일치 위험)  
- Redux/Zustand 등 과한 상태 계층  

---

## 16. 구현 체크리스트 (복사 사용)

- [ ] Character select  
- [ ] Chapter select + LOCKED/AVAILABLE/IN_PROGRESS/CLEARED  
- [ ] Dev unlock flag  
- [ ] createRun → chat  
- [ ] sendMessage loop + turn gate  
- [ ] Error: no turn burn  
- [ ] ResultOverlay PASS / FAIL(act별 카피)  
- [ ] Unlock next on PASS  
- [ ] Retry new runId  
- [ ] Debug panel JSON  
- [ ] mock mode  
- [ ] live mode ch1  

---

## 관련

- PRD: `docs/product/poc-frontend-pipeline-prd.md`  
- 커널: `src/relationship_quest_chat/application/chapter_runtime.py`  
- 계약: `src/relationship_quest_chat/domain/chapter/contract.py`  
