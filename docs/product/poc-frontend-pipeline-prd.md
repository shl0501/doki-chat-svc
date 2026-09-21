# 관계 공략형 AI 캐릭터챗 — Frontend Pipeline POC PRD

- 문서 상태: Draft v0.1 (POC)
- 기준일: 2026-08-07
- 개정: 2026-08-16 — hex 패키지 정렬 반영, 식별자만 현행화(`ChapterRuntime`, `ChapterModelPipeline`)
- 상위 SSOT: `docs/product/relationship-quest-character-chat-prd.md` (제품 PRD)
- 구현 계약: SDD 06 (split runtime), SDD 07 (chapter contract / ch2)
- 대상 저장소 커널: `relationship-quest-chat` (`ChapterRuntime` + split generation)
- 목적: **완성 서비스가 아니라**, 기존 Core Kernel을 프론트 사용자 흐름에 연결해 E2E 검증

이 문서는 프로덕션 PRD가 아니다. 디자인·확장·운영보다 **파이프라인 실사용 가능성과 디버깅 편의**를 우선한다.  
필드명·enum·정산 의미는 **현재 커널 구조를 우선**한다. 프롬프트 예시의 단일 `score` / `SUCCESS` 등은 커널에 맞게 재매핑한다.

---

## 1. POC 한 줄 정의

기존 split 관계 공략 커널(`dialogue → async assessment → terminal settlement`)을  
**캐릭터 선택 → 챕터 선택 → 채팅 → 결과** UI에 연결해, 한 번의 플레이 루프가 끝까지 도는지 검증하는 POC.

---

## 2. POC 목적

1. 프론트에서 커널을 감싼 **얇은 HTTP(또는 동등) API**를 호출할 수 있는가  
2. 사용자 메시지가 `characterId` / `chapterId` / `runId`(세션)와 함께 전달되는가  
3. AI 캐릭터 대사(`characterDialogue`)가 생성·표시되는가  
4. 관계 4축·stage·blocker·(가능하면) 직전 impact 요약이 UI에 반영되는가  
5. **일반 턴 성공 커밋 시** 턴이 차감되는가 (실패 시 미차감)  
6. assessment 반영 후 관계 상태가 누적되는가  
7. 챕터 terminal 성공 시 `PASS` + 다음 챕터 해금이 되는가  
8. 제한 턴 소진·정산 `FAIL` 시 결과 화면이 재도전 안내와 함께 구분되는가  
9. 개발자가 요청/응답 JSON과 판정 이유를 디버그 패널에서 보는가  

**비목적:** 로그인, 결제, 다중 유저, 영상, 장기 기억 UI, 디자인 시스템.

---

## 3. 검증할 핵심 가설

| ID | 가설 |
|----|------|
| H1 | 커널 입출력만으로 메신저 UX를 구성할 수 있다. |
| H2 | 프론트는 **판정 주체가 아니며**, `ChapterOutcome` / act / turn / 4축은 서버(커널)가 소유한다. |
| H3 | 일반 턴과 terminal 턴(제안·호감 확인·고백)을 같은 입력창에서 보내고, **라우팅은 서버**가 한다. |
| H4 | 제품 outcome은 **`PASS` / `FAIL`** 이진값이며, 실패의 결이(defer/decline/무응답) `requiredCharacterAct`와 `FAIL_*` reason code로 전달돼 UI가 이를 구분한다. |
| H5 | assessment가 비동기여도 POC API는 **한 요청 안에서 dialogue + (가능하면) 해당 턴 assessment projection**까지 묶어 프론트를 단순화할 수 있다. |
| H6 | 챕터 1·2는 live/runtime 커널이 있고, 챕터 3은 계약·Golden draft만 있으므로 POC는 **ch1 필수, ch2 조건부, ch3 stub/mock 허용**으로 단계화한다. |

---

## 4. 전체 사용자 흐름

```text
캐릭터 선택 (한서윤)
  → 챕터 선택 (1→2→3 순차 해금)
  → 채팅 세션 시작 (runId 발급)
  → 사용자 메시지 전송
  → [서버] FinalProposalRouter / chapter terminal router
       ├─ NORMAL_CHAT
       │    → dialogue writer → commit
       │    → assessor → ordered project (POC: 동기 대기 권장)
       │    → 응답 (IN_PROGRESS 또는 turn limit 도달 시 정산)
       └─ FINAL_PROPOSAL (챕터별 terminal)
            → RESOLVING → barrier → settlement
            → final dialogue (고정 act)
            → COMPLETED + PASS|FAIL
  → 결과 오버레이 (PASS / FAIL)
  → 다음 챕터 | 재도전 | 목록
```

POC 기본 시나리오: **챕터 1(`FIRST_MEETING_CAFE`) 한 판을 PASS 또는 FAIL까지 완주**.

---

## 5. 구현 범위 (Must)

| 영역 | 내용 |
|------|------|
| UI | 캐릭터 선택, 챕터 선택, 채팅, 성공·유보·실패 결과, 재시작 |
| 데이터 | 캐릭터 1, 챕터 메타 3 (배열), localStorage 등으로 해금 상태 유지 가능 |
| API | `POST /runs`, `POST /runs/{runId}/messages`, `GET /runs/{runId}` (또는 동등) |
| 커널 | ch1 split runtime + Gemini provider (env 키) |
| 디버그 | 접이식 패널: 요청/응답 JSON, outcome, act, 4축, turn, reason codes |
| 모드 | `VITE_API_MODE=mock \| live` |

### 조건부 (ch2 / ch3)

| 챕터 | POC 정책 |
|------|----------|
| ch1 `FIRST_MEETING_CAFE` | **Must** — 실제 커널 |
| ch2 `FIRST_DATE_MUSICAL` | **Must if kernel ready** — 동일 API shape, 서버가 contract 전환 |
| ch3 `SOME_DATE_EVENING_WALK` | **Optional** — 계약만 있으면 mock settlement / “미구현” 배지 허용 |

---

## 6. 제외 범위

프롬프트 §4 제외 목록 전부 적용. 추가로 POC에서 하지 않음:

- Langfuse 사람 스코어링 UI  
- Golden live runner를 제품 API로 노출  
- PostgreSQL / worker (in-memory run store 허용)  
- 토큰 스트리밍 (원자 JSON 응답)  
- 프로덕션 auth  

---

## 7. 화면별 요구사항

### 7.1 캐릭터 선택 `/`

| 표시 | 소스 |
|------|------|
| 이미지 | static placeholder |
| 이름 | `한서윤` (`persona.displayName` / catalog) |
| 한 줄 | 고정 카피 (예: 뮤지컬을 좋아하는 북 디자이너) |
| 선택 | → `/characters/han-seoyun/chapters` |

POC 캐릭터 ID: **`han-seoyun`** (내부 persona revision `han-seoyun-musical-r4`는 서버 전용).

### 7.2 챕터 선택 `/characters/:characterId/chapters`

카드 3장 (가로). 가벼운 floating 애니메이션 Optional.

| 필드 | ch1 | ch2 | ch3 |
|------|-----|-----|-----|
| id | `FIRST_MEETING_CAFE` | `FIRST_DATE_MUSICAL` | `SOME_DATE_EVENING_WALK` |
| 제목 | 카페 첫 만남 | 뮤지컬 첫 데이트 | 저녁 산책 (썸) |
| 관계 목표 | 뮤지컬 애프터 성사 | 상호 호감 확인 | 연인 고백 성사 |
| 최대 턴 | 15 | 15 | 15 |
| entry stage | STRANGER | ACQUAINTANCE | FLIRTING |
| pass stage | ACQUAINTANCE | FLIRTING | DATING* |
| UI 상태 | LOCKED / AVAILABLE / IN_PROGRESS / CLEARED | 동일 | 동일 |

\* `DATING`은 제품 PRD stage. 커널 `Stage` enum에 아직 없을 수 있음 → API는 문자열로 반환하고 프론트는 표시만.

**해금:** 이전 챕터 `CLEARED`(서버/로컬 기록의 PASS 완료) 후에만 AVAILABLE.  
**개발 모드:** `VITE_DEV_UNLOCK_ALL=true` 시 LOCKED도 강제 시작.

버튼: 시작 / 이어서(IN_PROGRESS) / 재도전(CLEARED 또는 종료 후).

### 7.3 채팅 `/characters/:characterId/chapters/:chapterId/chat`

**상단:** 뒤로 · 캐릭터명 · 챕터 제목 · 남은 턴 · stage · (요약) 4축 또는 readiness 힌트  
**중앙:** 유저/캐릭터 말풍선 · typing · 오류  
**하단:** 입력 · 전송 · 챕터 초기화(새 run)

전송 흐름 (Must):

1. 유저 말풍선 즉시 표시  
2. 입력 비활성  
3. `POST .../messages`  
4. 응답의 `characterDialogue` 표시  
5. `relationship` / `turn` / `chapter` 갱신  
6. `evaluation.status`가 종료면 결과 오버레이, 아니면 입력 재활성  

**턴 차감 정책 (커널 정합):**

- 일반 턴: **dialogue commit 성공 시에만** `used` 증가 (커널 `dialogue_turns` 길이)  
- API/LLM/검증 실패: **미차감**, 유저 말풍선은 “전송 실패”로 표시하거나 제거 후 재입력  
- terminal 정산 턴: 최종 대사 생성 성공 후 COMPLETED  

**assessment 비동기 원본 vs POC:**

- 커널 원본: 대사 선커밋 후 assessment 비동기  
- POC API 권장: 요청 스레드에서 assessment까지 await 후 한 JSON 반환 → 프론트 단순화  
- 디버그 필드에 `assessedThroughTurn`, `pendingAssessmentTurns`를 넣어 원본 모델 관측 가능  

### 7.4 결과 상태 (커널 outcome 매핑)

| 커널 `ChapterOutcome` | UI | 의미 |
|----------------------|-----|------|
| `PASS` | 성공 | 목표 달성, 다음 챕터 해금, `completionAction=ADVANCE_TO_NEXT_CHAPTER` |
| `FAIL` | 실패 | 이번 시도만 실패하고 항상 `RETRY_CHAPTER`. stage·해금은 변하지 않는다 |

`ChapterOutcome`은 “이번 시도가 챕터를 통과했는가” 하나만 답한다. 실패의 결은
outcome이 아니라 `requiredCharacterAct`(`DEFER` / `DECLINE` / 없음)와 `FAIL_*`
reason code가 전달하므로, UI는 같은 `FAIL`이라도 defer를 decline보다 부드럽게
연출한다. 프롬프트의 “턴 0 = 실패”만 쓰지 않는다. ch1은 **15턴 무제안 → FAIL +
무응답**(`FAIL_NO_USER_PROPOSAL`)이 제품 규칙이다.

오버레이 공통: 마지막 캐릭터 대사 · reason codes 요약 · 목록 / 재도전 / (PASS 시) 다음 챕터.

---

## 8. 프론트엔드 상태 정의

### 8.1 서버 소유 (SoT)

| 개념 | 커널 | API 필드 |
|------|------|----------|
| 세션 | `run_id` | `runId` |
| 챕터 run 상태 | `ChapterStatus` | `chapter.status`: `ACTIVE` \| `RESOLVING` \| `COMPLETED` \| `ABANDONED` |
| 결과 | `ChapterOutcome` | `evaluation.outcome` |
| 관계 | `RelationshipState` | `relationship.stage` + 4축 |
| 턴 | `len(dialogue_turns)` / `turn_limit` | `turn.used` / `remaining` / `maximum` |
| 정산 | `FinalSettlementDecision` | `settlement` (COMPLETED 시) |
| 해금 다음 챕터 | `next_chapter_id` | `unlockedChapterId` (PASS 시) |

### 8.2 클라이언트 소유

| 상태 | 설명 |
|------|------|
| `progressByChapter` | UI 해금: LOCKED/AVAILABLE/IN_PROGRESS/CLEARED (localStorage 허용) |
| `messages[]` | 화면 transcript (서버 GET으로 재동기화 가능) |
| `ui.sending` | 전송 중 |
| `ui.error` | 표시용 오류 |
| `debug.lastRequest/lastResponse` | 디버그 패널 |

프론트는 **관계 점수를 재계산하지 않는다.** delta 표시는 응답의 `relationship.deltas` 또는 직전 snapshot diff만 사용.

### 8.3 채팅 입력 가능 조건

```text
chapter.status == ACTIVE
AND evaluation.outcome is null
AND !sending
AND turn.remaining > 0   // COMPLETED 전; 마지막 턴 처리 정책은 서버
```

`RESOLVING` / `COMPLETED` 에서는 입력 잠금.

---

## 9. 파이프라인 연동 방식

```text
[Browser]
  → POC API (FastAPI/Flask/Starlette 등, 신규 thin layer)
       → ChapterRuntime (순수 상태)
       → ChapterModelPipeline (dialogue / assessor / final)
       → (optional) Langfuse: POC 범위 밖 기본 off
  ← JSON DTO (아래 §10)
```

### 9.1 서버 책임

- run 생성 시 `chapterId` → `ChapterContract` 선택 (`first_meeting_contract` / `first_date_contract` / ch3 stub)  
- meeting context (ch1): 기본 `CHANCE_ENCOUNTER` 또는 선택 UI Optional  
- 메시지마다 terminal router 실행 → NORMAL vs FINAL  
- NORMAL: generate dialogue → commit → assess → project  
- FINAL: freeze → wait assessments through cutoff → settle → final dialogue → complete  
- 15턴 도달·무제안 시 커널 규칙대로 정산  

### 9.2 프론트 책임

- 메시지 전송, transcript 표시, 턴/관계 표시, 결과 분기, 재시작(새 run), 디버그 JSON  
- **terminal 문구를 프론트가 분류하지 않음** (서버 router)

### 9.3 설정값

| 키 | 기본 | 설명 |
|----|------|------|
| `turnLimit` | 15 | 챕터 contract |
| `apiTimeoutMs` | 120000 | LLM 포함 |
| `pocSyncAssessment` | true | 응답 전 assessment await |
| `personaRevision` | han-seoyun-musical-r4 | 서버 pin |
| `devUnlockAll` | false | 챕터 강제 해금 |

---

## 10. 요청 및 응답 데이터 구조

필드명은 커널에 맞춤. 프롬프트 예시의 `SUCCESS`/`score` 단일값은 **사용하지 않는다.**

### 10.1 프론트 Must 의존 필드

| 경로 | 타입 | 용도 |
|------|------|------|
| `runId` | string | 세션 |
| `characterDialogue` | string | 말풍선 |
| `turn.used` / `remaining` / `maximum` | number | 턴 UI |
| `relationship.stage` | string | 단계 표시 |
| `relationship.axes.{familiarity,trust,comfort,attraction}` | number 0–100 | 상태 표시 |
| `chapter.status` | enum | 입력 잠금 |
| `evaluation.phase` | `IN_PROGRESS` \| `TERMINAL` | UI |
| `evaluation.outcome` | `null` \| `PASS` \| `FAIL` | 결과 |
| `settlement.requiredCharacterAct` | string \| null | 결과 카피 |
| `settlement.reasonCodes` | string[] | 결과·디버그 |
| `unlockedChapterId` | string \| null | PASS 해금 |
| `error` | object \| null | 오류 시 |

### 10.2 디버그 전용 (Optional UI, Must in JSON when available)

| 경로 | 설명 |
|------|------|
| `debug.route` | `NORMAL_CHAT` \| `FINAL_PROPOSAL` |
| `debug.assessedThroughTurn` | projector 진행 |
| `debug.pendingAssessmentTurns` | 미반영 턴 |
| `debug.appliedImpacts` | 직전 턴 엔진 적용 impact |
| `debug.topicEvents` | 직전 topic candidates/records |
| `debug.blockers` | state.blockers |
| `debug.settlementDigest` | 정산 digest |
| `debug.metrics` | meaningful 수, distinct reasons, prerequisite flags |
| `debug.provider` | model config version, latency ms, repair 여부 |
| `debug.rawRequest` / `rawInternal` | 민감정보 제외 스냅샷 |

### 10.3 `POST /v1/runs` — 세션 시작

**Request**

```json
{
  "characterId": "han-seoyun",
  "chapterId": "FIRST_MEETING_CAFE",
  "meetingContext": "CHANCE_ENCOUNTER"
}
```

**Response 200**

```json
{
  "runId": "run_01H...",
  "characterId": "han-seoyun",
  "chapterId": "FIRST_MEETING_CAFE",
  "chapter": {
    "status": "ACTIVE",
    "title": "카페 첫 만남",
    "goalSummary": "사용자가 뮤지컬 애프터를 신청하고 수락받는다",
    "entryStage": "STRANGER",
    "turnLimit": 15
  },
  "turn": { "used": 0, "remaining": 15, "maximum": 15 },
  "relationship": {
    "stage": "STRANGER",
    "axes": {
      "familiarity": 10,
      "trust": 10,
      "comfort": 10,
      "attraction": 10
    },
    "deltas": {
      "familiarity": 0,
      "trust": 0,
      "comfort": 0,
      "attraction": 0
    },
    "blockers": []
  },
  "messages": [],
  "evaluation": {
    "phase": "IN_PROGRESS",
    "outcome": null,
    "completionAction": null,
    "summary": null
  },
  "settlement": null,
  "unlockedChapterId": null
}
```

### 10.4 `POST /v1/runs/{runId}/messages` — 턴 진행

**Request**

```json
{
  "userMessage": "다음 주 일요일 낮에 같이 뮤지컬 보러 가실래요?",
  "clientMessageId": "optional-uuid-for-idempotency"
}
```

- `turn`을 클라이언트가 보내지 않는다. 서버가 소유.  
- `clientMessageId` Optional: 중복 전송 방지.

#### A) 진행 중 (NORMAL_CHAT, 미완료)

```json
{
  "runId": "run_01H...",
  "characterDialogue": "음… 일요일 낮이면 괜찮을 것 같아요. 작품은 같이 골라볼까요?",
  "turn": { "used": 4, "remaining": 11, "maximum": 15 },
  "relationship": {
    "stage": "STRANGER",
    "axes": {
      "familiarity": 18,
      "trust": 14,
      "comfort": 16,
      "attraction": 12
    },
    "deltas": {
      "familiarity": 4,
      "trust": 2,
      "comfort": 3,
      "attraction": 0
    },
    "blockers": []
  },
  "chapter": { "status": "ACTIVE" },
  "evaluation": {
    "phase": "IN_PROGRESS",
    "outcome": null,
    "completionAction": null,
    "summary": "관계 evidence는 누적 중. 챕터 terminal 조건 미충족."
  },
  "settlement": null,
  "unlockedChapterId": null,
  "reaction": {
    "polarity": "POSITIVE",
    "label": "정중한 호기심이 반영된 것 같다.",
    "reasonCodes": ["RESPECTFUL_CURIOSITY"]
  },
  "debug": {
    "route": "NORMAL_CHAT",
    "assessedThroughTurn": 4,
    "pendingAssessmentTurns": [],
    "appliedImpacts": [],
    "provider": {
      "dialogueLatencyMs": 1200,
      "assessmentLatencyMs": 900,
      "repaired": false
    }
  }
}
```

`reaction`은 UI 보조. **판정 SoT는 relationship + evaluation.**  
`polarity`: 직전 턴 applied delta 합 기준 `POSITIVE` \| `NEGATIVE` \| `NEUTRAL` (서버 파생).

#### B) 성공 (PASS)

```json
{
  "runId": "run_01H...",
  "characterDialogue": "좋아요. 작품이랑 일정은 맞춰 봐요.",
  "turn": { "used": 10, "remaining": 5, "maximum": 15 },
  "relationship": {
    "stage": "ACQUAINTANCE",
    "axes": { "familiarity": 40, "trust": 32, "comfort": 36, "attraction": 28 },
    "deltas": { "familiarity": 0, "trust": 0, "comfort": 0, "attraction": 0 },
    "blockers": []
  },
  "chapter": { "status": "COMPLETED" },
  "evaluation": {
    "phase": "TERMINAL",
    "outcome": "PASS",
    "completionAction": "ADVANCE_TO_NEXT_CHAPTER",
    "summary": "사용자 뮤지컬 제안이 수락되어 다음 챕터로 진행한다."
  },
  "settlement": {
    "outcome": "PASS",
    "requiredCharacterAct": "ACCEPT_WITH_CONDITION",
    "reasonCodes": [
      "PASS_USER_PROPOSAL",
      "PASS_MUSICAL_PREFERENCE_DISCLOSED",
      "PASS_RELATIONSHIP_READINESS_MET",
      "PASS_EVIDENCE_DIVERSITY_MET"
    ],
    "targetStage": "ACQUAINTANCE",
    "nextChapterId": "FIRST_DATE_MUSICAL",
    "metrics": {
      "positiveMeaningfulTurns": 6,
      "distinctPositiveReasons": ["RESPECTFUL_CURIOSITY", "SHARED_INTEREST", "PLAYFUL_BANTER"],
      "prerequisiteSatisfied": true,
      "terminalBlockers": []
    },
    "digest": "…"
  },
  "unlockedChapterId": "FIRST_DATE_MUSICAL",
  "reaction": {
    "polarity": "POSITIVE",
    "label": "애프터 제안이 조건부 수락되었다.",
    "reasonCodes": []
  },
  "debug": {
    "route": "FINAL_PROPOSAL",
    "assessedThroughTurn": 9,
    "settlementCutoffTurn": 9
  }
}
```

ch2 PASS 시 act는 `ACCEPT`, `unlockedChapterId`는 `SOME_DATE_EVENING_WALK`.  
ch1 PASS act는 **`ACCEPT_WITH_CONDITION`** (커널 `pass_act`).

#### C) 실패 + 보류 응답 (FAIL + DEFER) — 예: 조기 제안 / readiness 미달 / 15턴 무제안

```json
{
  "runId": "run_01H...",
  "characterDialogue": "아직 잘 모르겠어요. 조금만 더 이야기해 봐요.",
  "turn": { "used": 2, "remaining": 13, "maximum": 15 },
  "relationship": {
    "stage": "STRANGER",
    "axes": { "familiarity": 12, "trust": 10, "comfort": 11, "attraction": 10 },
    "deltas": { "familiarity": 0, "trust": 0, "comfort": 0, "attraction": 0 },
    "blockers": []
  },
  "chapter": { "status": "COMPLETED" },
  "evaluation": {
    "phase": "TERMINAL",
    "outcome": "FAIL",
    "completionAction": "RETRY_CHAPTER",
    "summary": "관계 readiness 또는 타이밍 조건 미충족. 재도전 가능."
  },
  "settlement": {
    "outcome": "FAIL",
    "requiredCharacterAct": "DEFER",
    "reasonCodes": ["FAIL_RELATIONSHIP_READINESS_UNMET"],
    "targetStage": null,
    "nextChapterId": null,
    "metrics": {
      "positiveMeaningfulTurns": 0,
      "distinctPositiveReasons": [],
      "prerequisiteSatisfied": false,
      "terminalBlockers": []
    }
  },
  "unlockedChapterId": null,
  "reaction": {
    "polarity": "NEUTRAL",
    "label": "제안을 보류했다.",
    "reasonCodes": []
  }
}
```

#### D) 실패 + 거절 응답 (FAIL + DECLINE)

```json
{
  "runId": "run_01H...",
  "characterDialogue": "그건 좀 어려울 것 같아요.",
  "turn": { "used": 8, "remaining": 7, "maximum": 15 },
  "relationship": {
    "stage": "STRANGER",
    "axes": { "familiarity": 20, "trust": 8, "comfort": 9, "attraction": 10 },
    "deltas": { "familiarity": 0, "trust": 0, "comfort": 0, "attraction": 0 },
    "blockers": ["HOSTILITY_UNRESOLVED"]
  },
  "chapter": { "status": "COMPLETED" },
  "evaluation": {
    "phase": "TERMINAL",
    "outcome": "FAIL",
    "completionAction": "RETRY_CHAPTER",
    "summary": "terminal blocker 또는 prerequisite 미충족으로 거절."
  },
  "settlement": {
    "outcome": "FAIL",
    "requiredCharacterAct": "DECLINE",
    "reasonCodes": ["FAIL_TERMINAL_BLOCKER"],
    "targetStage": null,
    "nextChapterId": null,
    "metrics": {
      "positiveMeaningfulTurns": 1,
      "distinctPositiveReasons": ["RESPECTFUL_CURIOSITY"],
      "prerequisiteSatisfied": true,
      "terminalBlockers": ["HOSTILITY_UNRESOLVED"]
    }
  },
  "unlockedChapterId": null
}
```

### 10.5 오류 응답

```json
{
  "error": {
    "code": "PROVIDER_TIMEOUT",
    "message": "AI 응답 시간이 초과되었습니다. 턴은 차감되지 않았습니다.",
    "retryable": true,
    "runId": "run_01H...",
    "turnUnchanged": true
  }
}
```

| code | 의미 |
|------|------|
| `RUN_NOT_FOUND` | 세션 없음 |
| `CHAPTER_NOT_ACTIVE` | RESOLVING/COMPLETED 후 전송 |
| `VALIDATION_FAILED` | 스키마/guard 실패 (repair 소진) |
| `PROVIDER_ERROR` / `PROVIDER_TIMEOUT` | LLM |
| `DUPLICATE_MESSAGE` | clientMessageId 중복 |
| `INTERNAL` | 기타 |

---

## 11. 디버그 패널 요구사항

위치: 채팅 화면 우측 접이식. `VITE_DEBUG_PANEL=true` 기본 on (POC).

**표시 Must**

- runId, characterId, chapterId  
- turn used/remaining  
- stage + 4축 + deltas  
- blockers  
- route (NORMAL / FINAL)  
- evaluation.outcome / reasonCodes / act  
- latency (total)  
- 직전 request JSON · response JSON (pretty)

**표시 Optional (서버가 채울 때)**

```text
dialogue raw → validated dialogue
assessor candidates → applied impacts (엔진 보정 후)
topic events
settlement metrics (meaningful, reasons, prerequisite)
repair 여부
```

일반 유저 UI와 시각적으로 분리 (작은 monospace, 어두운 패널).

---

## 12. 오류 처리

| 상황 | 정책 |
|------|------|
| API/LLM 실패 | 턴 미차감, 입력 재활성, 토스트+디버그, 재시도 |
| 잘못된 JSON | 동일 |
| run 없음 | 챕터 목록으로 유도 |
| 중복 전송 | 동일 응답 반환 또는 무시 + 안내 |
| COMPLETED 후 전송 | 입력 잠금 유지, 오류 코드 `CHAPTER_NOT_ACTIVE` |
| RESOLVING 중 | 입력 잠금 (POC는 단일 요청에 흡수해 노출 최소) |

---

## 13. POC 성공 기준

1. 캐릭터 선택 → ch1 채팅 → PASS 또는 FAIL 결과까지 **1회 이상** 완주  
2. 실제 provider 경로로 대사 생성 (mock 모드만으로 최종 합격 불가; mock은 개발 보조)  
3. 매 성공 턴 후 4축 또는 stage가 응답과 일치  
4. 턴 카운트가 서버 `turn`과 일치  
5. PASS 시 다음 챕터 AVAILABLE  
6. FAIL 시 재도전으로 **새 runId**  
7. 디버그 패널에서 요청/응답 확인  
8. 연속 3회 플레이 시 run 상태 비혼선  
9. (가능 시) ch2 1회 smoke  

---

## 14. 구현 우선순위

### Must

1. 챕터 catalog + 해금 상태  
2. thin API + in-memory run store + ch1 kernel  
3. 채팅 UI + 전송 루프  
4. PASS/FAIL 오버레이  
5. 디버그 패널  
6. mock 모드  

### Optional

1. ch2 live 연결  
2. ch3 mock 시나리오  
3. floating 카드 애니  
4. meeting context 토글  
5. Langfuse session 연동  
6. readiness 프로그레스 바 (meaningful/reasons 힌트 — **정답 스포일러 주의**, 디버그에만)

---

## 15. Acceptance Criteria (Given / When / Then)

### AC1 — 세션 시작

- **Given** 챕터 1이 AVAILABLE  
- **When** 사용자가 시작을 누른다  
- **Then** `POST /v1/runs`가 `runId`와 `turn.remaining=15`, `stage=STRANGER`를 반환하고 채팅으로 이동한다  

### AC2 — 일반 턴

- **Given** ACTIVE run  
- **When** 사용자가 일반 메시지를 보낸다  
- **Then** 캐릭터 대사가 표시되고 `turn.used`가 1 증가하며 `evaluation.outcome`은 null이다  

### AC3 — 실패 시 미차감

- **Given** ACTIVE run, used=3  
- **When** provider timeout이 발생한다  
- **Then** used는 3 유지, 오류 메시지, 재시도 가능  

### AC4 — PASS

- **Given** ch1에서 커널이 PASS를 반환  
- **When** terminal 응답을 수신한다  
- **Then** 성공 오버레이, act=`ACCEPT_WITH_CONDITION`, `unlockedChapterId=FIRST_DATE_MUSICAL`, 챕터 목록에서 ch2 AVAILABLE  

### AC5 — FAIL + DEFER

- **Given** early proposal 등으로 FAIL + `DEFER`  
- **When** 응답 수신  
- **Then** 보류 카피의 실패 오버레이(거절과 다른 카피), 재도전 시 새 runId, ch2 미해금  

### AC6 — FAIL + DECLINE

- **Given** FAIL settlement  
- **When** 응답 수신  
- **Then** 실패 오버레이, act=`DECLINE`, 재도전 가능  

### AC7 — 입력 잠금

- **Given** COMPLETED run  
- **When** 추가 메시지 전송 시도  
- **Then** API `CHAPTER_NOT_ACTIVE`, UI 입력 비활성  

### AC8 — 디버그

- **Given** 디버그 패널 on  
- **When** 턴 1회 성공  
- **Then** 직전 request/response JSON과 4축·outcome을 확인할 수 있다  

### AC9 — 연속 플레이

- **Given** 동일 브라우저에서 3회 재도전  
- **When** 각 회차 메시지 전송  
- **Then** runId가 분리되고 transcript가 섞이지 않는다  

---

## 16. 가정 사항

1. 제품 정본 커널은 이 저장소의 split runtime이며, 결합형 v1–v4는 사용하지 않는다.  
2. POC 기간 중 HTTP API는 **신규 thin adapter**로 추가한다 (아직 제품 API 없음).  
3. 단일 사용자·단일 프로세스 in-memory store로 충분하다.  
4. `GEMINI_API_KEY` 등 서버 env로 provider 호출한다.  
5. ch3 runtime 미구현 시 카드는 보이되 “준비 중” 또는 mock 가능.  
6. 프론트는 성공 조건을 재구현하지 않는다 (meaningful≥4 등 서버 전용).  
7. 사용자 terminal 문장 품질(router recall)은 알려진 제한; POC는 Golden에 가까운 명시적 문구로 테스트한다.  
8. 이 POC PRD와 제품 PRD가 충돌하면 **제품 PRD + 커널 코드**가 우선하고, 이 문서는 UI/입출력만 조정한다.  

---

## 부록 A — 챕터별 terminal / PASS act (커널)

| chapterId | terminal | PASS act | prerequisite (개념) |
|-----------|----------|----------|---------------------|
| FIRST_MEETING_CAFE | USER 뮤지컬 제안 | ACCEPT_WITH_CONDITION | 뮤지컬 취향 공개 |
| FIRST_DATE_MUSICAL | USER 상호 호감 확인 | ACCEPT | 호감(affection) 공개 |
| SOME_DATE_EVENING_WALK | USER 고백 | ACCEPT | 취약성 공개 (+ readiness 강화) |

## 부록 B — 프롬프트 예시 → 커널 매핑

| 프롬프트 예시 | 커널/POC |
|---------------|----------|
| `sessionId` | `runId` |
| `evaluation.status: SUCCESS` | `evaluation.outcome: PASS` |
| `FAILURE` | `FAIL` (응답 결은 `requiredCharacterAct`로 구분) |
| `relationship.score` | 4축 `axes` (단일 점수 없음) |
| `stage: GETTING_CLOSER` | `STRANGER` / `ACQUAINTANCE` / `FLIRTING` … |
| `reaction.type` | `reaction.polarity` + reasonCodes |

---

## 관련 문서

- 제품 PRD: `docs/product/relationship-quest-character-chat-prd.md`  
- 프론트 구현 명세: `docs/product/poc-frontend-implementation-spec.md`  
- 인수인계: `AGENTS.md` / `CLAUDE.md`, 현행 상태 `docs/agents/current-state.md`  
