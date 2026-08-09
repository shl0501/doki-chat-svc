# [Superseded] Persona r5 Card-selected Progression Draft

- 작성일: 2026-08-09
- 상태: **폐기된 범위 초안 — 실행 금지**
- 선행 계획: `docs/superpowers/plans/2026-08-09-persona-r5-phase-1-core-candidate.md`
- 상위 로드맵: `docs/superpowers/plans/2026-08-09-persona-r5-prior-successful-transcript-carryover.md`

> 2026-08-09 범위 결정으로 이 문서는 Phase 2 정본이 아니다. 새 Phase 2 정본은
> `docs/superpowers/plans/2026-08-09-persona-r5-phase-2-langfuse-evaluation-readiness.md`다.
> 아래 내용은 향후 Phase 4 backend progression과 Phase 5 frontend POC를 분리 계획할 때 참고할
> 역사적 초안일 뿐이며, 한 작업으로 구현하거나 현재 worktree에 적용하지 않는다.

**Goal:** Phase 1의 immutable r5 persona/profile, PASS-only raw transcript archive, stage
검증, local prompt context를 기반으로 process-local quest session을 만든다. PASS는 성공 archive와
후속 카드 해금만 기록하며, 사용자가 카드 목록에서 해금된 카드를 선택한 경우에만 다음 chapter
run을 생성한다. 이 흐름을 Ch1→Ch2→Ch3 deterministic POC와 실제 frontend interaction까지
검증한다.

**Architecture:** `ChapterProgressionStore`가 quest별 canonical archive, 마지막 성공 관계 상태,
active run을 하나의 immutable session record로 관리한다. 카드 상태는 archive prefix와 active run에서
파생한다. `PocRunStore`가 단 하나의 process-local `RLock`을 소유하고 progression store에 주입해
session과 runtime snapshot의 모든 read/write 가시성을 함께 조정한다. 일반 chapter/retry는 카드
선택 create 시에만 contract/persona/profile/prior archive를 검증해 새 run을 연다. 완료된 quest의
별도 새 quest 동작만 신규 Ch1 예외다. frontend는 서버의 quest projection을 표시하고 create를
추론하거나 자동 실행하지 않는다.

**Completion boundary:** synthetic/deterministic POC에서 세 chapter의 저장·해금·명시적 create·복원과
UI를 완성한다. 실제 provider, live runner, Langfuse, Golden 신규 버전, A/B, DB persistence는 하지
않는다.

---

## 1. Phase 1 입력과 선행 gate

Phase 2는 다음 Phase 1 산출물을 수정 없이 소비한다.

1. `han-seoyun-musical-r5`와 source digest
2. 세 relationship profile revision과 digest
   - Ch1: `han-seoyun-first-meeting-r1`
   - Ch2: `han-seoyun-first-date-r1`
   - Ch3: `han-seoyun-some-date-r1`
3. `ChapterDialogueArchive`와 `build_successful_chapter_archive(...)`
4. `required_predecessor_chapter_ids(...)`
5. Ch2·Ch3 `entry_stage` fail-fast
6. `R5SplitGenerationContext`와 `resolve_character_context(...)`
7. r5 dialogue·assessor·final compiler와 legacy r1~r4 회귀 기준

구현 시작 전에 Phase 1 targeted test, 전체 Python suite, ruff가 green이어야 한다. 실패하면 Phase 2
코드를 추가해 우회하지 않고 Phase 1 회귀인지 기존 사용자 변경인지 먼저 구분한다.

Phase 2는 다음 Phase 1 불변식을 계속 지킨다.

- r1~r5 versioned persona/profile/chapter asset을 제자리 수정하지 않는다.
- r1~r4 parser/renderer/prompt wire와 Golden/Langfuse version·label을 바꾸지 않는다.
- prior archive와 current history를 합치지 않는다.
- 과거 transcript를 current trigger 또는 assessor evidence로 재평가하지 않는다.
- Ch2·Ch3 create에서 archive 누락을 static `relationshipCanon`으로 대체하지 않는다.
- dialogue·assessor·final에 들어갈 persona/profile/archive set은 run 생성 시 immutable하게 고정한다.

---

## 2. 포함 범위

1. process-local quest session aggregate
2. PASS archive의 canonical 저장과 archive 기반 카드 해금
3. 사용자 카드 선택에 의한 명시적 chapter create
4. 마지막 성공 관계 상태의 다음 chapter entry state 재기준화
5. HOLD/FAIL의 비정본 처리와 명시적 retry
6. Ch3 POC contract/router/synthetic path
7. 카드 create 시 r5 persona/profile/prior archive context 조립과 digest pin
8. quest session 조회·active run 복원 API
9. 서버 권위 card state를 사용하는 frontend
10. PASS/HOLD/FAIL 뒤 자동 create·자동 navigation 방지
11. frontend component test infrastructure
12. production progression aggregate를 사용하는 deterministic 3-chapter E2E
13. targeted/full pytest, ruff, frontend test/lint/build

## 3. 제외 범위

- Gemini/OpenAI-compatible provider를 포함한 모든 실제 모델 호출
- `split_chapter_live.py`, chapter별 live runner/CLI와 async assessment plumbing
- Langfuse local/remote managed prompt, label 이동, trace 변경
- Golden dataset/manifest 신규 버전과 replay candidate 발급
- provider A/B, token·latency·cost 실측과 승격
- r5 persona/profile/prompt 문안 또는 schema 변경
- r4 asset/parser/renderer/prompt wire 변경
- 데이터베이스, 인증, 다중 기기 복원, 개인정보 보존 정책
- transcript 압축·요약·retrieval
- DATING 이후 free-chat 또는 Ch4
- 같은 quest에서 CLEARED chapter 재실행·canonical archive 교체
- 큰 SDD 작성과 core SDD index 개편

Phase 2의 POC는 끝까지 `SYNTHETIC_DETERMINISTIC` generation mode다. r5 context는 create 시
검증·고정하지만 `SplitModelPipeline`이나 provider client를 호출하지 않는다.

---

## 4. 확정 결정

### 4.1 PASS와 카드 create

1. PASS는 현재 chapter의 성공 archive를 저장하고 다음 카드만 해금한다.
2. PASS 처리 중 다음 run을 생성하지 않는다.
3. PASS 처리 중 route를 변경하거나 다음 화면으로 이동시키지 않는다.
4. 일반 chapter 시작과 retry run은 사용자가 카드 목록에서 `AVAILABLE` 카드를 선택해
   `POST /v1/runs`를 호출할 때만 생성한다.
5. `ChapterCompletionAction.ADVANCE_TO_NEXT_CHAPTER`는 기존 settlement 결과 값으로 보존한다.
   이를 자동 시작 명령으로 해석하지 않는다.

### 4.2 관계 상태 승계와 재기준화

PASS snapshot에서 다음 entry state를 다음처럼 만든다.

```python
replace(
    snapshot.state,
    stage=snapshot.settlement.target_stage,
    recent_turn_reasons=(),
    version=0,
)
```

- rebase 전에 PASS settlement의 `target_stage`가 non-null이고 `contract.target_stage`와 정확히
  같은지 검증한다.
- familiarity/trust/comfort/attraction 네 축은 성공 run의 값을 그대로 승계한다.
- `flags`와 전체 `blockers` set도 임의로 세척하지 않고 그대로 승계한다. PASS가 보장하는 것은
  `state.blockers & contract.gate_table.terminal_blockers == frozenset()`이며, future non-terminal
  blocker가 생겨도 조용히 삭제하지 않는다.
- `recent_turn_reasons`는 novelty/반복 판단의 run-local window이므로 비운다.
- `version`은 새 run의 committed turn count와 맞도록 0으로 재기준화한다.
- evidence/topic/objective ledger는 `SplitChapterRuntime.start()`가 새 run id로 빈 ledger를 만든다.
- Golden의 Ch2 `35/30/35/30`, Ch3 `55/50/55/50`은 독립 replay fixture다. 연속 product
  transition의 초기값으로 사용하지 않는다.
- 모든 fresh `SplitChapterRuntime.start()`는 Ch1 retry를 포함해 `version != 0` 또는 non-empty
  `recent_turn_reasons`를 거부한다.

### 4.3 HOLD/FAIL과 retry

- HOLD/FAIL run의 state, ledger, transcript는 canonical progression으로 승격하지 않는다.
- archive와 새 card unlock을 만들지 않는다.
- active run만 해제하고 같은 card를 다시 `AVAILABLE`로 만든다.
- retry도 카드 목록에서 사용자가 같은 카드를 다시 선택하는 명시적 create다.
- retry 초기 state는 실패 run의 마지막 state가 아니라 마지막 PASS의 canonical state다. Ch1에서 아직
  PASS가 없으면 기본 STRANGER state다.
- settlement의 `END_RUN`은 해당 attempt 종료이며 quest 전체 삭제로 해석하지 않는다.

### 4.4 완료 chapter와 새 quest

- 한 quest에서 chapter별 canonical PASS archive는 최대 하나다.
- `CLEARED` card는 같은 quest에서 재실행할 수 없다.
- 완료된 quest의 전체 재플레이는 card 목록에 별도로 노출된 “새 퀘스트” 동작이 questSessionId 없이
  Ch1 create를 호출해 새 quest를 만드는 사용자 동작이다. CLEARED Ch1 card 클릭을 재사용하지 않는다.
- Ch1 HOLD/FAIL retry는 기존 questSessionId를 포함해 Ch1을 다시 create한다.
- 임의 client quest id로 새 session을 만들 수 없다. 신규 questSessionId는 서버만 발급한다.

### 4.5 Ch3 PASS

Ch3 PASS는 다음을 하나의 transition으로 기록한다.

- Ch3 archive를 세 번째 canonical archive로 저장
- canonical relationship stage를 `DATING`으로 변경
- `activeRunId = null`
- `questStatus = COMPLETED`
- 새 card unlock 없음
- `nextChapterId = null`

core settlement의 기존 `completionAction`, prompt version, digest 계산은 바꾸지 않는다.
`questStatus`가 product-level quest 완료 여부의 권위다.

### 4.6 archive와 card 상태의 단일 정본

- canonical archive는 `ChapterProgressionStore`가 소유한 immutable quest record 안에 정확히 한 번
  저장한다.
- `PocRunStore`, API DTO, frontend localStorage에 별도 mutable archive 목록을 만들지 않는다.
- run context가 보유하는 prior archive tuple은 immutable reference snapshot이며 progression 변경에
  쓰지 않는다.
- `completedChapterIds`와 `unlockedChapterIds`는 archive의 정확한 Ch1→Ch2→Ch3 prefix에서
  파생한다.
- card status는 `LOCKED | AVAILABLE | IN_PROGRESS | CLEARED`만 사용한다. card status로
  `COMPLETED`를 새로 만들지 않는다.

### 4.7 active run과 원자성

- 한 quest에는 active run이 최대 하나다.
- `PocRunStore`가 하나의 `RLock`을 만들고 `ChapterProgressionStore`와 공유한다. 두 객체가 별도 lock을
  만들지 않으며 모든 session/run read projection도 같은 lock을 획득한다.
- 모든 process-local mutation은 이 lock 경계와 copy-on-write session 교체를 사용한다.
- create는 모든 predecessor/stage/profile/context/runtime 검증에 성공한 뒤에만 run과 active pointer를
  함께 공개한다.
- PASS는 archive 생성·검증, canonical state 교체, unlock projection, active 해제를 하나의 mutation으로
  완료한다.
- create commit은 session revision을 다시 검사한 뒤 `_runs` 삽입과 session 교체를 같은 lock 안에서
  수행한다. stale plan은 재사용하지 않고 409로 종료한다.
- terminal send는 active ownership 확인부터 run snapshot 교체와 PASS/non-PASS session commit까지 같은
  lock 안에서 수행한다.
- 성공한 모든 session 교체는 revision을 정확히 1 증가시킨다.
- 중복 terminal 요청이나 동일 run/chapter archive 기록은 fail-fast하고 기존 정본을 바꾸지 않는다.

### 4.8 Ch2 beat 계약

계약은 다음으로 고정한다.

- `SHOW_BEGINS.trigger_response_no = 5`
- `selection_window_last_turn = 4`
- T4까지 projection된 `OPTION_SELECTED`는 response #5의 `WITH_SELECTION`에 반영한다.
- T5에서 새로 선택한 값은 selection window 밖이므로 response #5 선택으로 소급하지 않는다.
- terminal proposal turn 자체는 assessment하지 않으므로 readiness evidence에 포함하지 않는다.

Phase 2의 synchronous POC는 T4 assessment가 이미 제출된 상태에서 response #5 직전에
`resolve_beat()`를 호출해 이 계약을 지킨다. 현재 live async path의 pending T4 drain 문제는 Phase 3의
별도 RED/fix다. Phase 2에서는 `split_chapter_live.py`를 수정하지 않는다.

### 4.9 frontend 권위

- 서버 quest projection이 session이 존재하는 동안 card status와 active run의 권위다.
- session이 아직 없는 `NO_SESSION` bootstrap만 client-side 예외로 두며 Ch1만 AVAILABLE이다.
- frontend는 `clearedChapterIds` 순서만 보고 다음 card를 추론하지 않는다.
- 일반 chapter와 retry는 `ChapterSelectPage`의 AVAILABLE card 클릭만 create를 호출한다. 완료된 quest의
  별도 “새 퀘스트” 동작만 questSessionId 없는 Ch1 create를 추가로 허용한다.
- `ChatPage`는 active run GET/restore만 하며 mount, direct URL, retry, PASS에서 create하지 않는다.
- PASS/HOLD/FAIL overlay는 card 목록으로 돌아가는 사용자 동작만 제공한다.
- PASS 직후 현재 URL을 유지하고 card state만 갱신한다.
- CLEARED card의 “다시 하기” 버튼은 제거한다. 새 playthrough는 Ch1의 명시적 “새 퀘스트” 동작으로
  분리하고 최소한 현재 quest가 COMPLETED일 때만 노출한다.
- 기존 localStorage v1에는 server quest id/archive가 없으므로 이를 승계해 unlock을 추론하지 않는다.
  v2로 안전하게 초기화한다.
- quest hydration이 끝나기 전에는 card create, active restore, direct-route redirect를 판단하지 않는다.

---

## 5. 목표 데이터 계약

### 5.1 progression model

```python
class QuestStatus(StrEnum):
    ACTIVE = "ACTIVE"
    COMPLETED = "COMPLETED"


class ChapterCardStatus(StrEnum):
    LOCKED = "LOCKED"
    AVAILABLE = "AVAILABLE"
    IN_PROGRESS = "IN_PROGRESS"
    CLEARED = "CLEARED"


@dataclass(frozen=True, slots=True)
class QuestSessionRecord:
    quest_session_id: str
    character_id: str
    canonical_relationship_state: RelationshipState
    successful_archives: tuple[ChapterDialogueArchive, ...]
    run_ids: tuple[str, ...]
    active_run_id: str | None
    active_chapter_id: str | None
    revision: int
```

`quest_status`, completed/unlocked ids, card status는 위 필드에서 파생하는 read-only projection이다.
`successful_archives` 외에 canonical transcript를 저장하는 map/list를 두지 않는다.

### 5.2 chapter start plan

```python
@dataclass(frozen=True, slots=True)
class ChapterStartPlan:
    quest_session_id: str
    session_revision: int
    chapter_id: str
    initial_state: RelationshipState
    prior_chapter_transcripts: tuple[ChapterDialogueArchive, ...]
```

기존 session의 `prepare_selected_chapter(...)`는 read-only로 다음을 검사한다.

1. session 존재와 character 일치
2. quest가 `ACTIVE`인지
3. active run이 없는지
4. 선택 card가 `AVAILABLE`인지
5. 같은 chapter archive가 없는지
6. required predecessor가 정확한 순서로 존재하는지
7. 마지막 predecessor resulting stage와 contract entry stage가 같은지
8. canonical state의 stage, `version=0`, 빈 recent reason이 contract와 맞는지

questSessionId 없는 첫 Ch1 create는 별도 `prepare_new_quest(...)`를 사용한다. 서버가 unpublished
quest/run id와 초기 `QuestSessionRecord`/`ChapterStartPlan`을 메모리 안에서 만들고, Ch1
contract/profile/context/runtime 검증이 모두 성공한 뒤에만 session+run+active pointer를 한 번에
commit한다. 검증 실패 시 조회 가능한 ghost session을 남기지 않으며 client가 준 id를 신규 session
id로 사용하지 않는다.

service는 이 plan으로 contract/assets/persona/profile을 resolve하고
`R5SplitGenerationContext(persona, profile, prior_archives)`를 만든 뒤
`resolve_character_context(...)`를 호출한다. 모든 검증 후 runtime snapshot과 run record를 만들고,
session revision을 다시 확인해 active run을 commit한다.

### 5.3 run record

```python
@dataclass(slots=True)
class RunRecord:
    run_id: str
    quest_session_id: str
    character_id: str
    chapter_id: str
    snapshot: SplitChapterSnapshot
    r5_context: R5SplitGenerationContext
    resolved_character_context: ResolvedCharacterContext
    generation_mode: Literal["SYNTHETIC_DETERMINISTIC"]
```

RunRecord에 고정된 persona/profile/archive set은 run 도중 교체하지 않는다. archive message 본문은 일반
frontend DTO로 노출하지 않는다.

### 5.4 chapter mapping

| Chapter | Contract | Entry | Profile | Required archives |
| --- | --- | --- | --- | --- |
| `FIRST_MEETING_CAFE` | `first_meeting_contract()` | STRANGER | `han-seoyun-first-meeting-r1` | `()` |
| `FIRST_DATE_MUSICAL` | `first_date_contract()` | ACQUAINTANCE | `han-seoyun-first-date-r1` | `(Ch1,)` |
| `SOME_DATE_YAJANG` | `some_date_contract()` | FLIRTING | `han-seoyun-some-date-r1` | `(Ch1, Ch2)` |

모든 chapter는 `han-seoyun-musical-r5`를 사용한다. mapping lookup 실패나 router/profile lookup
실패를 Ch1 default로 fallback하지 않는다.

### 5.5 REST DTO

`POST /v1/runs`는 additive하게 확장한다.

```json
{
  "characterId": "han-seoyun",
  "chapterId": "FIRST_DATE_MUSICAL",
  "questSessionId": "quest_..."
}
```

- questSessionId가 없는 create는 Ch1 신규 quest에서만 허용한다.
- 기존 session의 AVAILABLE card create와 retry는 questSessionId가 필수다.
- `meetingContext`는 Ch1에서만 허용한다.

추가 endpoint:

```http
GET /v1/quest-sessions/{questSessionId}
```

create/get/send와 quest-session GET이 공유하는 authoritative projection:

```json
{
  "questSessionId": "quest_...",
  "characterId": "han-seoyun",
  "questStatus": "ACTIVE",
  "relationshipStage": "ACQUAINTANCE",
  "unlockedChapterIds": ["FIRST_MEETING_CAFE", "FIRST_DATE_MUSICAL"],
  "completedChapterIds": ["FIRST_MEETING_CAFE"],
  "activeRunId": null,
  "activeChapterId": null,
  "chapterCards": [
    {"chapterId": "FIRST_MEETING_CAFE", "status": "CLEARED"},
    {"chapterId": "FIRST_DATE_MUSICAL", "status": "AVAILABLE"},
    {"chapterId": "SOME_DATE_YAJANG", "status": "LOCKED"}
  ]
}
```

기존 `unlockedChapterId` singular field는 한 migration window 동안 compatibility field로만 남긴다.
terminal PASS 응답에서만 `settlement.nextChapterId`를 담고 그 외에는 null이다. frontend와 새 test는
plural projection을 권위로 사용한다.

POC character context metadata는 raw transcript 없이 다음만 노출한다.

- persona revision/digest
- relationship profile revision/digest
- prior chapter ids
- prior archive digests와 message counts
- `transcriptPolicyVersion=successful-chapter-transcript-v1`
- `generationMode=SYNTHETIC_DETERMINISTIC`

### 5.6 API error contract

| Code | HTTP | 의미 |
| --- | --- | --- |
| `QUEST_SESSION_NOT_FOUND` | 404 | 저장된 session이 없음 |
| `RUN_NOT_FOUND` | 404 | run이 없음 |
| `CHAPTER_CARD_LOCKED` | 409 | predecessor PASS가 없어 create 불가 |
| `QUEST_SESSION_HAS_ACTIVE_RUN` | 409 | 같은 quest에 active run 존재 |
| `QUEST_SESSION_REVISION_CONFLICT` | 409 | prepare 뒤 session이 바뀐 stale create plan |
| `CHAPTER_ALREADY_CLEARED` | 409 | immutable canonical chapter 재실행 시도 |
| `QUEST_ALREADY_COMPLETED` | 409 | Ch3 PASS 뒤 create 시도 |
| `CHAPTER_NOT_ACTIVE` | 409 | terminal/abandoned run에 message 전송 |
| `PROGRESSION_INVARIANT_VIOLATION` | 500 | archive order/stage/context 내부 정본 손상 |
| `BAD_REQUEST` | 400 | unknown character/chapter 또는 잘못된 필드 조합 |

`poc_api.app`은 typed service error만 매핑한다. 광범위한 `except Exception`으로 다른 router나 Ch1
동작에 fallback하지 않는다.

`activeRunId`가 non-null인 내부 projection은 해당 `RunRecord.quest_session_id`와
`RunRecord.chapter_id`가 session의 active quest/chapter와 같아야 한다. 불일치는 사용자 오류로
복구하지 않고 `PROGRESSION_INVARIANT_VIOLATION`으로 처리한다.

### 5.7 frontend local state와 hydration

```ts
type ProgressHydration = "UNHYDRATED" | "READY" | "STALE_RESET";

type ProgressStateV2 = {
  questSessionId: string | null;
  projection: QuestProgressDto | null;
  hydration: ProgressHydration;
};
```

- localStorage에는 `questSessionId`와 마지막 server projection cache만 저장한다. `hydration`은 매 mount
  `UNHYDRATED`로 시작하는 runtime field이며 persisted 값을 신뢰하지 않는다. raw archive는 저장하지
  않는다.
- fresh browser는 `questSessionId=null`, `projection=null`인 `NO_SESSION` bootstrap으로 Ch1만
  AVAILABLE하게 표시한다.
- 저장된 quest id가 있으면 `UNHYDRATED` 동안 create/restore/redirect를 금지하고 quest GET이 끝난
  뒤 `READY`에서만 판단한다.
- quest GET 404는 v2 전체를 지우고 `STALE_RESET`으로 목록 안내를 표시한 다음 NO_SESSION 상태로
  복귀한다. 이 경로에서도 implicit create는 없다.
- v1 `clearedChapterIds`/stale active-run map은 Ch2/Ch3 unlock으로 승격하지 않는다. v2 fresh state를
  실제 저장하고 v1 key는 삭제하거나 영구 ignore해 매 mount 재마이그레이션하지 않는다.

---

## 6. 상태 전이

| 현재 | 사용자/engine event | 결과 | 자동 run/navigation |
| --- | --- | --- | --- |
| fresh frontend | Ch1 card 선택 | 새 quest + Ch1 active run | card 클릭에 의한 create만 |
| COMPLETED quest | 별도 “새 퀘스트” 선택 | 새 quest + Ch1 active run | 명시 동작에 의한 create만 |
| ACTIVE run | 일반 turn | 같은 run 갱신 | 없음 |
| ACTIVE Ch1/Ch2 | PASS | archive 저장, 다음 card AVAILABLE, active null | 없음 |
| ACTIVE Ch3 | PASS | Ch3 archive, DATING, quest COMPLETED, active null | 없음 |
| ACTIVE run | HOLD/FAIL | active null, archive/unlock 없음, 같은 card AVAILABLE | 없음 |
| AVAILABLE card | card 선택 | predecessor/context 검증 후 새 active run | 선택 성공 후 chat 이동 |
| IN_PROGRESS card | card 선택 | 기존 run 복원 | create 없음 |
| LOCKED/CLEARED card | card 선택 | disabled 또는 409 | 없음 |

HOLD/FAIL 이후 retry와 PASS 이후 다음 chapter는 모두 card 목록을 거친다.

---

## 7. File Structure

### Python production

- Create: `src/relationship_quest_chat/application/chapter_progression.py`
- Modify: `src/relationship_quest_chat/application/split_runtime.py`
- Modify: `src/relationship_quest_chat/poc_api/service.py`
- Modify: `src/relationship_quest_chat/poc_api/app.py`

### Python tests

- Create: `tests/test_chapter_progression.py`
- Modify: `tests/test_split_chapter_runtime.py`
- Modify: `tests/test_poc_api_service.py`
- Create: `tests/test_poc_api_app.py`
- Create: `tests/test_cross_chapter_carryover.py`

### Frontend production

- Modify: `apps/poc-web/package.json`
- Modify: `apps/poc-web/package-lock.json`
- Modify: `apps/poc-web/src/types/api.ts`
- Modify: `apps/poc-web/src/config/catalog.ts`
- Modify: `apps/poc-web/src/api/runs.ts`
- Modify: `apps/poc-web/src/api/mock/handlers.ts`
- Modify: `apps/poc-web/src/state/ProgressContext.tsx`
- Create as needed: `apps/poc-web/src/state/progress.ts`
- Modify: `apps/poc-web/src/pages/ChapterSelectPage.tsx`
- Modify: `apps/poc-web/src/pages/ChatPage.tsx`
- Modify/Create: Vitest config and setup

### Frontend tests

- Create: `apps/poc-web/src/state/progress.test.ts`
- Create: `apps/poc-web/src/api/mock/handlers.test.ts`
- Create: `apps/poc-web/src/pages/ChapterSelectPage.test.tsx`
- Create: `apps/poc-web/src/pages/ChatPage.test.tsx`

### Documentation

- Create after implementation: `docs/evaluations/persona-r5-phase-2-progression-20260809.md`
- Modify only if actual API differs: POC-facing implementation documentation

`domain/prompting`, persona/profile assets, live/evaluation/observability loaders는 Phase 2에서 변경하지
않는다. local context 통합에 core 수정이 반드시 필요해지면 먼저 Phase 1 invariant와 충돌 근거를
기록하고 범위를 다시 검토한다.

---

## 8. 기존 prototype 처리

현재 전용 worktree에는 Phase 1 변경만 유지한다. 이전에 작성된 범위 밖 prototype은 recoverable
stash hash `1e0645e85bbf0d41324a14f7156c19ac68b9fe97`에 보존되어 있다.

- stash 전체 `pop`/`apply`는 금지한다.
- Phase 3 live/Langfuse/Golden 파일은 읽기만 하고 Phase 2에 복원하지 않는다.
- progression duplicate/stage-chain 검사, gate fixture, Ch3 stub 아이디어는 RED test를 먼저 만든 뒤
  현재 정본에 맞춰 다시 구현한다.
- `QuestSessionRecord.successful_archives`와 별도 store archive map을 동시에 두지 않는다.
- test-only card aggregate로 E2E를 통과시키지 않는다.
- raw archive를 frontend DTO에 노출하지 않는다.
- router 예외를 Ch1 router로 fallback하지 않는다.
- `COMPLETED` card status, `UNLOCK_NEXT_CHAPTER` mock completionAction, 존재하지 않는 Ch3 act를
  복원하지 않는다.
- stash 존재나 hash가 최종 구현의 correctness dependency가 되어서는 안 된다.

원래 사용자 worktree의 dirty/untracked evaluation 파일은 사용자 소유이며 수정·정리·되돌리지
않는다.

---

## 9. 구현 순서

각 Task는 RED test → 최소 구현 → targeted test → 전체 Python suite/ruff 순서로 끝낸다. frontend를
건드린 Task는 frontend test/lint/build도 함께 통과해야 한다.

### Task 0: Phase 1 baseline과 scope 고정

**Read/record:**

- dedicated worktree의 `git status --short`
- Phase 1 plan과 local baseline 문서
- r5 persona/profile digests
- current POC API/frontend behavior
- prototype stash name-status와 hash

**Gate:**

- [ ] Phase 1 targeted tests green
- [ ] 전체 `uv run pytest -q` green
- [ ] `uv run ruff check .` green
- [ ] r4 hash fixture unchanged
- [ ] Phase 3/evaluation/user-owned files 미변경

### Task 1: progression aggregate와 next-entry state

**Files:**

- Create: `application/chapter_progression.py`
- Modify: `application/split_runtime.py`
- Create: `tests/test_chapter_progression.py`
- Modify: `tests/test_split_chapter_runtime.py`

**RED:**

- PASS 외 snapshot record 거부
- incomplete PASS/final pair 거부
- PASS target stage null/contract 불일치 거부
- duplicate run/chapter archive 거부
- foreign quest/session 혼합 거부
- Ch2 predecessor 누락, Ch3 누락·역순, resulting stage 불일치 거부
- locked/already-cleared/active-conflict create plan 거부
- Ch1을 포함한 모든 fresh initial state의 nonzero version과 stale recent reason 거부
- stale session revision plan commit 거부 및 기존 session/run 불변
- Ch3 PASS 뒤 completed quest create 거부

**Implement:**

- frozen `QuestSessionRecord`, card/quest status projection
- archive prefix 기반 completed/unlocked/card 계산
- `prepare_new_quest`, `prepare_selected_chapter`, active commit, PASS record, non-PASS close
- PASS state의 axes/flags/blockers 승계와 stage/version/recent rebase
- shared `RLock`, copy-on-write, revision+1, duplicate/session/stage validation
- runtime start의 `version=0`/empty recent reason validation

**Done when:**

- [ ] Ch1 initial card만 AVAILABLE
- [ ] Ch1 archive 뒤 Ch2만 AVAILABLE
- [ ] Ch2 archive 뒤 Ch3만 AVAILABLE
- [ ] Ch3 archive 뒤 전부 CLEARED, quest COMPLETED
- [ ] HOLD/FAIL 뒤 canonical state와 archive tuple byte-for-byte unchanged
- [ ] PASS 뒤 네 축/flags/전체 blockers는 동일하고 stage/version/recent만 정책대로 바뀜

### Task 2: POC backend/API와 Ch3 synthetic path

**Files:**

- Modify: `poc_api/service.py`
- Modify: `poc_api/app.py`
- Modify: `tests/test_poc_api_service.py`
- Create: `tests/test_poc_api_app.py`

**RED:**

- 신규 Ch1만 questSessionId 생략 허용
- 신규 Ch1 context/runtime 검증 실패 시 ghost quest/run이 남지 않음
- later chapter session 누락, locked card, active conflict, cleared replay 거부
- 동시에 준비된 두 create 중 하나만 commit되고 나머지는 active/revision 409
- PASS 응답 직후 `activeRunId is None`이며 run count가 늘지 않음
- explicit card create에서만 run count 증가
- Ch2 context는 Ch1 archive/profile, Ch3는 Ch1→Ch2 archive/profile 고정
- profile/persona/stage/archive mismatch가 runtime/client 전 실패
- Ch3 PASS는 DATING/COMPLETED/no unlock
- GET quest restore exact shape와 typed 400/404/409/500 mapping
- raw transcript 미노출
- activeRunId의 run/session/chapter ownership 불일치가 내부 invariant error

**Implement:**

- server-generated quest id와 quest↔run ownership
- chapter→contract/assets/profile/router registry의 exact lookup
- card-selected create orchestration과 immutable r5 context pin
- PASS archive/state/unlock/active atomic transition
- HOLD/FAIL active release와 canonical non-mutation
- `some_date_contract()` router, vulnerability prerequisite synthetic fixture, ACCEPT final
- broad router fallback 제거
- DTO turn limit을 `snapshot.contract.turn_limit`에서 읽기
- `create_app(store=...)` factory와 typed errors
- Ch2 T1–T4에서 실제 감지된 OPTION_SELECTED만 project하고 response #5 직전에 beat resolve

**Done when:**

- [ ] provider/client call count 0
- [ ] 모든 response가 같은 quest projection schema 사용
- [ ] legacy `unlockedChapterId`는 compatibility-only
- [ ] duplicate terminal request가 archive를 추가하지 않음
- [ ] stale create plan을 retry/reuse하지 않음

### Task 3: server-authoritative frontend

**Files:**

- Modify API types/client/mock, catalog, progress state/context, chapter list, chat page
- Add Vitest/jsdom/Testing Library setup과 component tests

**RED:**

- AVAILABLE card click만 create 1회
- LOCKED/CLEARED click create 0회
- IN_PROGRESS card는 기존 run restore, create 0회
- direct chat URL에 active run이 없으면 create 0회
- 저장된 active quest의 GET이 지연되는 동안 create/redirect 0회, hydration 뒤 run GET 정확히 1회
- PASS response 뒤 create 0회, route 자동 변경 0회, 목록 버튼만 표시
- HOLD/FAIL 뒤 unlock 없음, active 해제, 목록에서 같은 card AVAILABLE
- AVAILABLE create의 409/network 실패는 navigation 0회이며 오류를 card page에 표시
- pending/double click은 create 1회만 전송
- COMPLETED quest의 별도 “새 퀘스트”는 old session id 없이 Ch1 create 1회 후 새 quest로 이동
- session GET 404 시 stale local state reset, create 0회
- v1 cleared/stale-active fixture가 Ch2/Ch3 unlock이나 restore를 만들지 않음
- Ch3 id가 `SOME_DATE_YAJANG`이고 kernel-ready

**Implement:**

- `rq-poc-progress-v2`: questSessionId와 server projection cache만 저장
- v1 inferred progress를 server state로 승격하지 않고 fresh Ch1로 reset
- `UNHYDRATED | READY | STALE_RESET` gate와 `ProgressProvider` mount의 quest GET/404 recovery
- ChapterSelectPage에서 create/restore 결정 후 성공 시에만 navigation
- ChatPage에서 active run GET만 수행하고 boot/reset create 제거
- terminal overlay의 next/retry create 제거, card 목록 action만 유지
- mock handler를 실제 backend quest/card lifecycle과 동일하게 변경
- `devUnlockAll`이 backend create authority를 우회하지 못하게 함

**Done when:**

- [ ] 새 browser는 Ch1만 시작 가능
- [ ] refresh는 active run을 복원
- [ ] PASS 뒤 사용자가 목록과 다음 card를 각각 선택해야 다음 create 발생
- [ ] CLEARED chapter replay UI 없음
- [ ] COMPLETED quest에서만 별도 새 quest action이 보임
- [ ] v1 local state가 server progress로 오인되지 않음

### Task 4: deterministic 3-chapter acceptance

**Files:**

- Create: `tests/test_cross_chapter_carryover.py`
- Extend focused service/frontend tests only where integration evidence is missing

happy/hold 3-chapter E2E는 test-only card aggregate나 수동 store 조립이 아니라 `PocRunStore`의 public
create/send/get-session API가 사용하는 production orchestration을 통과한다. 그 내부에서 production
`ChapterProgressionStore`, `SplitChapterRuntime`, router, archive builder, r5 context resolver/compiler를
사용한다. assessment와 dialogue만 deterministic adapter로 주입하고 provider는 호출하지 않는다.
직접 runtime 조립은 각 contract의 negative gate matrix에만 허용한다.

**Required happy/hold path:**

1. 사용자가 Ch1 card를 선택해 새 quest/run을 만든다.
2. Ch1 musical prerequisite와 readiness를 충족한 뒤 `USER_PROPOSE_ACTIVITY`로 PASS한다.
3. ACQUAINTANCE state와 Ch1 archive가 생기고 Ch2 card만 AVAILABLE이며 active run은 없다.
4. 사용자가 Ch2 card를 선택해 create한 뒤에만 Ch1 archive/profile context가 조립된다.
5. Ch2 첫 attempt에서 turn 4 `USER_CONFIRM_MUTUAL_INTEREST`는 `HOLD_BEFORE_SHOW`다.
6. Ch2 archive와 Ch3 unlock은 없고 active run은 해제된다.
7. 사용자가 Ch2 card를 다시 선택해 retry를 create한다.
8. T4 `OPTION_SELECTED`가 response #5 `WITH_SELECTION`에 반영된다.
   response #5가 pin된 뒤 들어온 T5 선택은 variant/candidate를 바꾸지 않는다.
9. affection prerequisite와 readiness를 충족한 turn 6 이후 confirmation은 PASS한다.
10. FLIRTING state와 Ch2 archive가 생기고 Ch3 card만 AVAILABLE이며 active run은 없다.
11. 사용자가 Ch3 card를 선택해 create한 뒤에만 Ch1→Ch2 archive/profile context가 조립된다.
12. vulnerability prerequisite, positive meaningful ≥5, distinct positive reasons ≥3,
    `THOUGHTFUL_SELF_DISCLOSURE`를 충족한 뒤 `USER_CONFESS`로 PASS한다.
13. Ch3 archive가 저장되고 stage는 DATING, quest는 COMPLETED, active run과 다음 unlock은 없다.

**Required negative matrix:**

각 Ch1/Ch2/Ch3 contract에서 다음을 검증한다.

- common terminal blocker → FAIL
- prerequisite 없음 → FAIL
- readiness 부족 → HOLD
- proposal 없이 turn limit → HOLD
- HOLD/FAIL은 archive, completed id, next unlock, canonical state를 바꾸지 않음
- locked next card direct create는 409/fail-fast
- terminal proposal은 committed turn/assessment/readiness count에 포함되지 않음
- prior archive의 text는 current assessor evidence exact-substring grounding으로 인정되지 않음
- archive 순서·session·stage를 변조한 create는 run 생성 전 실패
- prior archive 조회와 optional local compiler 확인은 explicit create가 pinned run context를 반환한 뒤에만
  수행하며 create 전 조회/compile call count는 0

**Frontend acceptance:**

- PASS 직후 현재 chat route 유지
- next card create/navigation 없음
- 목록 버튼 뒤에만 card list 표시
- next AVAILABLE card 클릭 뒤에만 create 및 chat navigation
- HOLD/FAIL도 목록에서 같은 card를 다시 클릭한 뒤에만 retry create
- direct chat URL이나 refresh는 새 run을 만들지 않음
- AVAILABLE card create 실패나 double click이 navigation/중복 run을 만들지 않음
- 완료된 quest의 별도 새 quest action만 old session id 없이 새 Ch1 quest를 만듦

### Task 5: 결과 기록과 Phase 3 handoff

**Files:**

- Create: `docs/evaluations/persona-r5-phase-2-progression-20260809.md`
- Update this plan의 상태/실제 divergence만 필요한 만큼 기록

**Record:**

- actual quest/API DTO와 error code
- persona/profile/archive digests와 context pin evidence
- state carry/rebase policy와 Ch3 completion representation
- backend/frontend/E2E 실제 test count
- synthetic mode와 provider call 0 근거
- process-local restart 시 session 유실 동작
- prototype에서 재사용/폐기한 항목
- Phase 3에 남긴 live beat barrier, Langfuse, Golden, provider A/B

큰 SDD와 core SDD index 개편은 Phase 3 release documentation까지 보류한다.

---

## 10. Verification

### Phase 1 regression

```bash
uv run pytest \
  tests/test_modular_persona.py \
  tests/test_relationship_profiles.py \
  tests/test_chapter_transcript.py \
  tests/test_modular_split_prompting.py \
  tests/test_split_generation.py -q
```

### Phase 2 backend

```bash
uv run pytest tests/test_chapter_progression.py -q
uv run pytest tests/test_split_chapter_runtime.py -q
uv run pytest tests/test_poc_api_service.py -q
uv run pytest tests/test_poc_api_app.py -q
uv run pytest tests/test_cross_chapter_carryover.py -q
```

### Frontend

```bash
cd apps/poc-web
npm test -- --run
npm run lint
npm run build
```

`package.json`에는 `"test": "vitest"`를 추가한다. CI/local에서 watch mode가 남지 않도록 `--run`을
사용한다.

### Final

```bash
uv run pytest -q
uv run ruff check .
git diff --check
```

검증 중 provider credential이 존재해도 provider 또는 Langfuse remote 호출을 수행하지 않는다.

---

## 11. Acceptance gate

Phase 2는 다음이 모두 참일 때만 완료다.

- [ ] Phase 1/r4 regression green
- [ ] archive가 PASS에만 기록되고 terminal pair를 포함함
- [ ] PASS는 card unlock만 하며 next run/navigation을 만들지 않음
- [ ] 일반 chapter/retry는 AVAILABLE card click만 create하며, COMPLETED quest의 별도 새 quest 동작만
      questSessionId 없는 Ch1 create를 허용함
- [ ] 한 quest에 active run이 최대 하나임
- [ ] fresh Ch1 prepare 실패와 stale revision create가 ghost/partial session·run을 남기지 않음
- [ ] Ch2/Ch3 predecessor order/session/stage/profile mismatch가 fail-fast함
- [ ] 네 관계 축과 flags/blockers를 승계하고 version/recent/ledgers를 새 run으로 재기준화함
- [ ] HOLD/FAIL retry가 마지막 PASS baseline에서 시작함
- [ ] 같은 quest의 CLEARED chapter를 재실행하지 못함
- [ ] Ch3 PASS가 DATING + quest COMPLETED + no next unlock으로 표현됨
- [ ] Ch1→Ch2→Ch3 deterministic E2E가 production progression aggregate로 통과함
- [ ] blocker/prerequisite/readiness/no-proposal negative matrix가 세 chapter에서 통과함
- [ ] terminal proposal이 readiness evidence에 포함되지 않음
- [ ] prior transcript가 current assessor evidence로 재사용되지 않음
- [ ] T4 OPTION_SELECTED가 local response #5 WITH_SELECTION에 반영되고 T5 선택은 pinned beat를
      바꾸지 않음
- [ ] frontend PASS/HOLD/FAIL/direct URL에서 implicit create가 0회임
- [ ] frontend hydration 전 판단, v1 inferred unlock, failed/double create가 run/navigation을 만들지 않음
- [ ] frontend test/lint/build green
- [ ] 전체 pytest/ruff/diff-check green
- [ ] provider와 Langfuse remote call 0회

---

## 12. Phase 3 handoff

Phase 2는 다음 검증된 산출물만 Phase 3에 넘긴다.

- process-local quest/session/card progression contract
- canonical PASS archive store와 state rebase policy
- explicit card-selected create API
- Ch1→Ch2→Ch3 r5 context assembly
- Ch3 quest completion representation
- server-authoritative frontend progression
- deterministic cross-chapter fixtures와 negative gate matrix

Phase 3가 시작할 때 별도로 수행할 항목:

1. `split_chapter_live.py`에서 T4 pending assessment를 response #5 beat resolve 전에 drain하는 RED/fix
2. live runner/CLI에 quest/profile/archive context 전달
3. Langfuse local managed prompt parity와 별도 승인 후 remote change
4. next-unused Golden candidate 발급과 dry/stub replay
5. 별도 승인 후 real provider 3-chapter A/B
6. token/latency/cost 관측과 promotion decision
7. 최종 SDD/index/release handoff

Phase 3도 Decision 17을 바꾸지 않는다. 실제 모델 경로에서도 PASS는 저장·해금만 하고 card-selected
create만 새 run을 만든다.

---

## 13. Self-review checklist

- [ ] archive가 store와 session에 이중 mutable 저장되지 않는가.
- [ ] unlock/card status가 frontend 추론이 아니라 server projection인가.
- [ ] PASS code path 어디에도 next create/navigation이 없는가.
- [ ] HOLD/FAIL state가 canonical baseline을 오염시키지 않는가.
- [ ] state axes/flags를 보존하면서 version/recent/ledgers만 새 run 기준으로 초기화하는가.
- [ ] Golden fixed initial state를 product progression에 사용하지 않는가.
- [ ] Ch3 PASS가 `nextChapterId=null`만이 아니라 quest COMPLETED로 표현되는가.
- [ ] CLEARED retry와 immutable archive가 충돌하지 않는가.
- [ ] create 전에 predecessor/profile/persona/stage/context를 모두 검사하는가.
- [ ] router/profile lookup이 Ch1 fallback을 갖지 않는가.
- [ ] raw transcript가 browser/localStorage/API debug에 노출되지 않는가.
- [ ] direct URL, refresh, PASS, retry overlay가 implicit create를 만들지 않는가.
- [ ] live/provider/Langfuse/Golden 변경이 Phase 2 diff에 섞이지 않는가.
