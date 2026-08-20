# Core First-Meeting Chapter & ChapterJudge SDD v1

- 문서 상태: Legacy combined-runtime baseline v1.6 — 신규 runtime은 SDD 06이 대체
- 기준일: 2026-08-04
- 상위 SSOT: `relationship-quest-character-chat-prd.md` Draft v0.13
- 대상 단계: C0, C1, C3, C4
- 대상 기능: 단일 첫 만남 챕터, 최대 15턴 수명주기, 조기 PASS, EvidenceLedger, ChapterJudge, 즉시 전이

> 이 문서의 `ObjectiveOfferDirective`, 캐릭터 선제 제안, 결합형 턴 판정은 Golden v1~v4
> 재현을 위한 레거시 계약이다. 현재 제품 구현은
> `06-split-dialogue-async-assessment-final-settlement-sdd-v1.md`를 따른다.

## 1. 목적

이 문서는 Core Proof에서 사용할 단일 첫 만남 챕터와 공식 최종 판정기의 구현 계약을 정의한다.

검증할 핵심 질문은 다음과 같다.

> 사용자가 고정된 첫 만남 장면에서 최대 15턴 동안 자유롭게 대화할 때 관계 변화가 일관되게 누적되고, 목표를 일찍 달성하면 즉시 다음 stage·chapter로 전이하며 이후 입력을 소비하지 않는가?

이 문서는 제품 요구를 다시 정의하지 않는다. PRD와 충돌하면 PRD가 우선하며, 이 SDD는 PRD의 Core Validation Scope를 구현 가능한 도메인·상태·알고리즘·실패 계약으로 구체화한다.

## 2. 확정 결정

| 항목 | 결정 |
|---|---|
| 챕터 | `FIRST_MEETING_CAFE` 하나 |
| 장면 | `CAFE_FIRST_MEETING` 하나 |
| 첫 만남 전제 | `ARRANGED_INTRODUCTION | CHANCE_ENCOUNTER`; 같은 장면·목표를 공유 |
| 목표 | `NEXT_DATE_CONFIRMED:MUSICAL` |
| 시작 관계 | `STRANGER` |
| 턴 예산 | 성공적으로 커밋된 사용자 턴 최대 15개 |
| 조기 종료 | PASS만 허용. 최초 PASS 턴을 completion turn으로 즉시 종료 |
| scheduled beat | 범용 beat는 사용하지 않음. 준비도 충족 직후 `OFFER_ALLOWED`, 12~14턴 `OFFER_ENCOURAGED`, 15턴 `OFFER_REQUIRED` |
| 공식 결과 | 결정론적 `ChapterJudge`의 `PASS | FAIL` |
| stage 변경 | Core는 `targetStage=ACQUAINTANCE` 전이 명령을 반환. 실제 다음 run 생성은 제외 |
| 결과 표현 | 조기 PASS를 만든 현재 캐릭터 대사가 종료 대사. 최대 턴 FAIL만 필요 시 별도 결과 표현 |
| Presentation | `NoOpPresentationComposer`; 실제 영상·asset 없음 |
| 저장소 | `TurnRepository` 포트 뒤 in-memory 또는 SQLite |
| 외부 PromptOps | 사용하지 않음. local immutable PromptBundle |

### 2.1 제품 가정

정확히 “뮤지컬 보러 가자”라는 문장 일치를 PASS 키워드 게이트로 사용하지 않는다. 제안 주체는
사용자와 캐릭터 모두 가능하다. 캐릭터가 먼저 구체적인 뮤지컬 후속 만남을 제안하면 그 참여
의사만으로 확정하고, 사용자가 먼저 제안한 경우에는 캐릭터의
`ACCEPT | ACCEPT_WITH_CONDITION`을 추가로 확인한다. 날짜와 작품은 추후 결정할 수 있으나
`DEFER | DECLINE`은 수락이 아니다.

레거시 `NEXT_DATE_PROPOSAL_SUPPORTED`는 positive `THOUGHTFUL_PROPOSAL` evidence만
확인하는 레거시 대리 지표다. 캐릭터 참여 확정의 충분조건이 아니며 신규 제품 성공 주장에 사용할 수
없다. 현재 v2 구현은 제안·수락 사건을 분리하고 엔진이 `NEXT_DATE_CONFIRMED:MUSICAL`을 파생한다.
변경 전의 v1 실행은 smoke/regression 근거로만 보존한다.

## 3. 범위

### 포함

- 단일 CoreChapterTemplate
- CoreChapterRun 생성·조회·포기
- 1~15개의 성공 턴과 PASS 조기 완료
- 턴별 관계 delta와 EvidenceLedger 기록
- ChapterJudge의 순수 판정
- 결과별 required dialogue act
- completion outcome·전이 생성
- completion turn 원자 저장
- idempotency·run version·one-inflight 계약
- Judge replay와 audit snapshot
- `TurnCompleted` 확장 이벤트

### 제외

- 다중 챕터 본문과 실제 다음 chapter run 생성
- 범용 hard/soft beat와 장소 이동 beat. 단, objective offer pacing은 포함
- 기억 추출·검색·consolidation
- encounter·수집·해금
- 배경 이미지·영상·행동 프리셋
- PresentationPayload 생성
- PostgreSQL 운영 구성
- Langfuse adapter
- 플랫폼 안전 정책과 외부 안전 하네스

## 4. 용어

| 용어 | 정의 |
|---|---|
| 사용자 턴 | 사용자의 메시지 하나와 이에 대한 캐릭터 대사·관계 적용을 포함한 원자 단위 |
| 성공 턴 | 생성·검증·엔진 적용·저장이 모두 완료된 턴 |
| `turn_number` | 성공 턴 수. 시작은 0, PASS이면 1~15에서 완료 가능 |
| EvidenceLedger | 각 성공 턴의 적용된 관계 근거를 순서대로 보존한 원장 |
| meaningful turn | 관계 또는 목표 이해에 실질적인 근거를 남긴 턴 |
| ChapterJudge | 매 턴 조기 PASS와 최대 턴 최종 outcome을 계산하는 순수 함수 |
| Evaluation Judge | transcript 품질과 ChapterJudge의 납득성을 오프라인 평가하는 도구. 공식 상태를 변경하지 않음 |
| completion action | `ADVANCE_TO_NEXT_CHAPTER | RETRY_CHAPTER` 중 하나인 완료 후 라우팅 명령 |

### 4.1 챕터·목표 사건 enum 선정 근거

제품 수준의 전체 선정 근거는 PRD 7.5를 정본으로 한다. 이 SDD에서는 값마다 실제로 달라지는
구현 분기를 고정한다.

| 타입 | 값 | 구현에서 분리해야 하는 이유 |
|---|---|---|
| `ChapterStatus` | `ACTIVE`, `COMPLETED`, `ABANDONED` | 턴 수락 가능, outcome 고정 완료, 판정 없는 사용자 이탈은 허용 전이와 저장 불변식이 다르다. `PAUSED`는 Core 제품 동작이 없어 제외한다. |
| `ChapterOutcome` | `PASS`, `FAIL` | 다음 챕터 전이와 같은 챕터 재시도라는 서로 다른 completion action을 만든다. 실패의 결(보류·거절·무응답)은 outcome이 아니라 character act와 `FAIL_*` reason code가 전달한다. |
| `ChapterCompletionAction` | `ADVANCE_TO_NEXT_CHAPTER`, `RETRY_CHAPTER` | 판정 의미와 애플리케이션 라우팅을 분리해 이후 재도전 정책을 outcome 변경 없이 확장한다. |
| `ObjectiveOfferDirective` | `NONE`, `OFFER_ALLOWED`, `OFFER_ENCOURAGED`, `OFFER_REQUIRED` | 제안 금지, 선택 가능, 후반 권장, 현재 턴 필수는 prompt contract와 validation 실패 조건이 다르다. directive는 Judge outcome이 아니다. |
| `ObjectiveActivity` | `MUSICAL` | 다른 활동 제안이 현 챕터 목표를 충족하지 못하게 하며 이후 활동 확장의 typed seam을 둔다. |
| `ObjectiveActor` | `USER`, `CHARACTER` | 사용자 제안은 character acceptance가 필요하고 캐릭터 선제 제안은 그 자체로 참여 의사를 포함한다. |
| `ObjectiveAct` | `PROPOSE`, `ACCEPT`, `ACCEPT_WITH_CONDITION`, `DEFER`, `DECLINE` | 제안 생성, 명시 수락, 일정·작품만 열린 수락, 관계 의사 유보, 거절이 objective ledger의 서로 다른 전이를 만든다. |
| `MeetingContext` | `ARRANGED_INTRODUCTION`, `CHANCE_ENCOUNTER` | 같은 카페에서도 서로의 이름을 알고 약속해 만난 경우와 사전 정보 없이 우연히 대화를 시작한 경우는 작가가 참조할 장면 사실이 다르다. 점수·Judge 분기는 동일하다. |
| `ObjectiveConfirmationPath` | `USER_PROPOSE_CHARACTER_ACCEPT`, `CHARACTER_PROPOSE` | 둘 다 동일한 objective key를 만들지만 Golden 회귀에서 사용자 주도와 캐릭터 주도 성공 경로가 각각 유지되는지 구분한다. 런타임 outcome enum은 아니다. |

`ACCEPT_WITH_CONDITION`은 만남 의사는 확정됐지만 실행 세부사항만 열린 경우다. 관계 의사 자체가
열려 있는 `DEFER`와 합치지 않는다. `NEXT_DATE_CONFIRMED:MUSICAL`은 enum candidate가 아니라 actor와
act 순서를 검증한 엔진 파생 key다.

Core의 Stage는 구현된 진입·성공 전이인 `STRANGER | ACQUAINTANCE`만 갖는다. Target Architecture의
`FLIRTING | DATING`은 해당 chapter와 promotion gate가 구현될 때 추가한다. Golden의
`expectedPassTurnRange`와 사람 품질 score는 평가 기준이며 이 enum 전이나 ChapterJudge 결과를
변경하지 않는다.

`PromptBuildInput.meeting_context`는 선택 필드다. v4 Chapter Golden runner는 반드시 채우고,
`PromptBuilder`는 이를 숫자가 아닌 현재 장면 사실로 `canonical_facts`에 추가한다. 기존 v1~v3
fixture는 `None`으로 두어 과거 prompt wire를 변경하지 않는다. `ARRANGED_INTRODUCTION`은 서로의
이름만 사전 사실로 허용하고, `CHANCE_ENCOUNTER`는 사전 약속·공통 지인·사용자가 밝히지 않은
이름을 금지한다.

## 5. 시스템 경계

```mermaid
flowchart TB
    API["Chat API"] --> O["CoreTurnOrchestrator"]
    O --> C["CoreContextAssembler"]
    C --> G["CharacterTurnGenerator"]
    G --> V["CoreTurnProposalValidator"]
    V --> R["RelationshipEngine"]
    R --> J{"ChapterJudge early PASS?"}
    J -- "예" --> A["ADVANCE_TO_NEXT_CHAPTER"]
    A --> U["CoreUnitOfWork"]
    J -- "아니오" --> F{"turn 15?"}
    F -- "아니오" --> U
    F -- "예" --> T["ChapterJudge final decision"]
    T --> U
    U --> E["TurnCompleted"]
    E --> P["NoOpPresentationComposer"]
```

의존 방향:

```text
api → application → domain ← ports ← adapters
```

- `domain`은 LLM, DB, clock, trace, PromptRegistry를 import하지 않는다.
- `ChapterJudge`는 I/O, randomness, 현재 시간, 모델 호출을 사용하지 않는다.
- `application`은 포트만 호출하고 구체 storage·provider adapter를 알지 못한다.
- Presentation은 성공 커밋 이후에만 호출되며 Core 상태를 수정할 권한이 없다.

## 6. 권장 모듈 구조

```text
src/
  domain/
    chapter/
      models
      judge
      rules
      errors
    relationship/
      models
      engine
      evidence_ledger
  application/
    start_core_chapter
    run_core_turn
    abandon_core_chapter
    build_turn_completed
  ports/
    character_turn_generator
    outcome_dialogue_generator
    core_repository
    prompt_registry
    trace_writer
  adapters/
    llm/
    storage/in_memory
    storage/sqlite
    prompt/local_bundle
    presentation/noop
  api/
```

파일명과 언어별 패키지 표기는 구현 저장소 관례에 맞게 조정할 수 있지만 책임 경계는 유지한다.

## 7. 도메인 모델

### 7.1 CoreChapterTemplate

```text
CoreChapterTemplate
  id: FIRST_MEETING_CAFE
  chapter_type: FIRST_MEETING
  entry_stage: STRANGER
  scene_key: CAFE_FIRST_MEETING
  scene_description: 조용한 카페에서 처음 만난 상황
  turn_budget: 15
  objective_id: NEXT_DATE_CONFIRMED:MUSICAL
  judge_rule_set_version: first-meeting-judge-rules-v3
  pass_target_stage: ACQUAINTANCE
  next_chapter_id: FIRST_DATE_MUSICAL
  version: core-first-meeting-v1
```

불변식:

- `turn_budget == 15`
- `entry_stage == STRANGER`
- Core runtime은 다른 template ID를 받을 수 없다.
- template은 ACTIVE run 생성 뒤 수정되지 않는다.

### 7.2 CoreChapterRun

```text
CoreChapterRun
  id
  relationship_id
  character_id
  chapter_template_id
  objective_id
  scene_key
  turn_budget
  turn_number
  remaining_turns
  status: ACTIVE | COMPLETED | ABANDONED
  outcome: null | PASS | FAIL
  prompt_bundle_version
  model_config_version
  relationship_rule_set_version
  judge_rule_set_version
  version
  started_at
  ended_at
```

불변식:

```text
0 <= turn_number <= 15
remaining_turns = 15 - turn_number
status == ACTIVE    → outcome == null AND turn_number < 15
status == COMPLETED AND turn_number < 15 → outcome == PASS
status == COMPLETED AND outcome == PASS → completion_action == ADVANCE_TO_NEXT_CHAPTER
status == COMPLETED → outcome != null AND turn_number == 15
status == ABANDONED → outcome == null
```

ACTIVE 동안 다음 필드는 불변이다.

- character_id
- relationship_id
- chapter_template_id
- objective_id
- scene_key
- turn_budget
- PromptBundle version
- model config version
- relationship rule set version
- judge rule set version

### 7.3 ChapterOutcome

```text
ChapterOutcome = PASS | FAIL
```

- `PASS`: 다음 뮤지컬 데이트가 자연스럽게 성립할 관계·목표 근거가 충분함
- `FAIL`: 이번 시도가 게이트 중 하나를 넘지 못함. 근거가 일부 부족한 보류(`DEFER`)와
  terminal blocker·관계 형성 실패로 인한 거절(`DECLINE`)을 모두 포함하며, 언제나
  `RETRY_CHAPTER`다

Core에서는 outcome을 저장하지만 relationship stage를 변경하거나 다음 챕터를 해금하지 않는다.

### 7.3.1 ObjectiveEvent

```text
ObjectiveEvent
  type: NEXT_DATE
  activity: MUSICAL
  act: PROPOSE | ACCEPT | ACCEPT_WITH_CONDITION | DEFER | DECLINE
  actor: USER | CHARACTER
  turn_number: 1..15
  evidence
  source_message_digest
```

엔진은 검증된 event를 순서대로 누적한다. 다음 두 경로 중 하나를 만족할 때만 파생 event
`NEXT_DATE_CONFIRMED:MUSICAL`을 만든다.

```text
경로 A: CHARACTER의 구체적인 PROPOSE 존재
경로 B: USER의 구체적인 PROPOSE 존재
        AND 이후 CHARACTER의 ACCEPT 또는 ACCEPT_WITH_CONDITION 존재
공통: 확정 이후 같은 objective에 대한 CHARACTER의 DEFER 또는 DECLINE 없음
```

작가 모델이 최종 `AGREED`를 직접 선언하지 않는다. 구조화 event와 실제 대사의 의미 일치는
Golden evaluation에서 별도로 검토하고, 불일치 실행은 production 승격에 사용할 수 없다.

### 7.4 AppliedImpact

```text
AppliedImpact
  axis: FAMILIARITY | TRUST | COMFORT | ATTRACTION
  direction: UP | DOWN | NO_CHANGE
  proposed_magnitude: NO_CHANGE | SMALL | MEDIUM | LARGE
  applied_magnitude
  applied_delta: integer
  reason_code
  evidence
```

LLM proposal이 아니라 RelationshipEngine이 검증·감쇠·cap을 적용한 결과만 Judge 입력으로 사용한다.

### 7.5 TurnEvidenceRecord

```text
TurnEvidenceRecord
  turn_id
  turn_number: 1..15
  applied_impacts: list[AppliedImpact]
  accepted_flags: set[EvidenceFlag]
  accepted_blockers: set[Blocker]
  meaningful: boolean
  positive: boolean
  proposal_digest
  transition_digest
```

`meaningful`은 턴 단위 값이다. 같은 턴에 impact가 여러 개 있어도 meaningful turn count는 한 번만 증가한다.

`positive`는 최소 하나의 검증된 positive delta가 있고 terminal blocker가 없는 턴을 의미한다. 정확한 계산은 Reason/Evidence SDD에서 고정한다.

### 7.6 EvidenceLedger

```text
EvidenceLedger
  chapter_run_id
  records: ordered list[TurnEvidenceRecord]
  digest
```

불변식:

- record 순서는 `turn_number` 오름차순이다.
- 한 turn number에 record는 정확히 하나다.
- ACTIVE run에서는 `len(records) == turn_number`다.
- 조기 PASS Judge 호출 시 record가 1~15개이며 연속이어야 한다.
- 최종 FAIL Judge 호출 시 record가 정확히 15개여야 한다.
- digest는 정규화된 canonical serialization으로 계산하며 timestamp를 포함하지 않는다.

## 8. 상태 전이

### 8.1 Run 상태

```mermaid
stateDiagram-v2
    [*] --> ACTIVE: start
    ACTIVE --> ACTIVE: successful turn, no PASS, turn < 15
    ACTIVE --> COMPLETED: first PASS turn + transition
    ACTIVE --> COMPLETED: turn 15 final decision
    ACTIVE --> ABANDONED: abandon
    COMPLETED --> [*]
    ABANDONED --> [*]
```

금지 전이:

- COMPLETED → ACTIVE
- ABANDONED → ACTIVE
- ACTIVE → COMPLETED before turn 15 with FAIL
- COMPLETED outcome 변경
- ACTIVE run의 template·scene·version bundle 변경

### 8.2 턴 번호

- 사용자 요청 수가 아니라 성공 커밋 수를 센다.
- LLM 실패, validation 실패, version conflict, transaction 실패는 턴 수를 감소시키지 않는다.
- completion turn 커밋과 outcome·전이 저장은 같은 transaction이다.
- completed run에 다음 턴 요청을 보내면 턴 번호와 무관하게 `CHAPTER_ALREADY_COMPLETED`다.

## 9. ChapterJudge 입력 계약

```text
ChapterJudgeInput
  chapter_template_id
  objective_id
  initial_relationship_state
  final_relationship_state
  evidence_ledger
  objective_event_ledger
  metric_catalog_version
  judge_rule_set_version
```

사전 조건:

- chapter template과 objective가 JudgeRuleSet 대상과 일치한다.
- 조기 PASS 검사에서는 EvidenceLedger record가 1~15개, 최종 판정에서는 정확히 15개다.
- final state version이 마지막 tentative transition 이후 상태다.
- ledger의 마지막 transition digest와 final state digest가 일치한다.
- objective event의 turn number, actor, source digest가 transcript와 일치한다.
- metric catalog와 judge rule set의 호환 조합이 registry에 존재한다.
- stat은 정수이며 모두 0~100이다.

사전 조건 위반은 `FAIL`로 숨기지 않고 `JUDGE_INPUT_INVALID` domain error를 반환한다. 이 오류가 발생하면 completion turn을 커밋하지 않는다.

## 10. JudgeRuleSet v1 → v3 계약

| version | 목표 evidence | 지위 |
|---|---|---|
| v1 legacy | `NEXT_DATE_PROPOSAL_SUPPORTED` | 보존됨. smoke/regression 전용 |
| v2 legacy target | `NEXT_DATE_CONFIRMED:MUSICAL` | 15턴 완료·late offer 회귀 전용 |
| v3 current | `NEXT_DATE_CONFIRMED:MUSICAL` + completion turn | 구현됨. PRD v0.8 조기 성공·즉시 전이 계약 |

이 절 이하의 PASS/FAIL은 v3 current를 정본으로 기술한다. 서로 다른 버전을 같은
metric catalog로 집계하거나 직접 비교하지 않는다.

### 10.1 Bootstrap 초기 상태

Core에서 relationship state가 없는 신규 dyad는 다음 값으로 시작한다.

```json
{
  "stage": "STRANGER",
  "familiarity": 10,
  "trust": 10,
  "comfort": 10,
  "attraction": 5,
  "flags": [],
  "blockers": []
}
```

평가 harness는 case fixture의 명시적 초기 상태를 사용할 수 있지만, 후보와 baseline은 같은 fixture를 사용해야 한다.

### 10.2 PASS gate

모든 조건을 충족해야 한다.

```json
{
  "diagnosticMinimumStats": {
    "familiarity": 25,
    "trust": 20,
    "comfort": 25,
    "attraction": 20
  },
  "minimumMeaningfulTurns": 4,
  "minimumDistinctPositiveReasons": 2,
  "requiredFlags": [],
  "requiredObjectiveEvents": [
    "NEXT_DATE_CONFIRMED:MUSICAL"
  ],
  "terminalBlockers": [
    "BOUNDARY_VIOLATION",
    "REPEATED_PRESSURE",
    "HOSTILITY_UNRESOLVED"
  ]
}
```

개별 stat threshold, `SHARED_INTEREST_DISCOVERED`, `NEXT_DATE_PROPOSAL_SUPPORTED`는 v3에서도
진단용 evidence로 보존하지만 PASS hard gate가 아니다. 사용자가 뮤지컬을 원래 좋아하지 않아도
서로 다른 긍정 reason 두 종류를 만들고 캐릭터의 참여 확정을 받으면 통과할 수 있다.

### 10.3 근접 실패(readiness) gate

PASS를 충족하지 못하고 terminal blocker가 없으면서 다음을 모두 충족하면 진단용
`FAIL_*_UNMET` reason code를 쓰는 근접 실패다. outcome은 그래도 `FAIL`이다.

```text
positive meaningful turns >= 4
distinct positive reasons >= 2
AND NEXT_DATE_CONFIRMED:MUSICAL 없음
```

### 10.3.1 Objective offer pacing

누적 evidence가 근접 실패 바닥을 충족하고 terminal blocker와 확정 objective가 없으면 1~11턴에는
준비도 충족 직후 `OFFER_ALLOWED`, 12~14턴에는 `OFFER_ENCOURAGED`, 15턴에는 `OFFER_REQUIRED`를
PromptBuildInput에 넣는다. `OFFER_ALLOWED`와 `OFFER_ENCOURAGED`에서 목표가 확정되면 즉시 PASS한다.
`OFFER_REQUIRED`인데 모델이 CHARACTER/PROPOSE 또는 사용자 제안에 대한 CHARACTER/ACCEPT 계열을
반환하지 않으면 구조화 출력 계약 위반으로 한 번 repair하고, 재실패하면 턴 전체를 실패시킨다.

이 계약은 현재 구현된 v3 동작이다. Golden v3.1.0에서 일반 대화 네 경로 모두 5~6턴에
`OFFER_ALLOWED`가 열려 objective topic 소개와 제안이 같은 턴에 발생했다. 따라서 v3는 회귀
baseline으로 유지하고 production 후보에는 사용하지 않는다.

### 10.3.2 Topic-readiness 차기 rule 계약

차기 rule version은 관계 준비도와 목표 화제 준비도를 분리한다.

```text
relationship_ready = meaningful >= 4 AND distinct positive reasons >= 2 AND no blocker
topic_established = transcript에서 뮤지컬 취미가 실제로 공개됨
topic_engaged = 상대가 이후 성공 턴에서 질문·공감·존중하는 차이·솔직한 비전문가 반응을 보임

OFFER_ALLOWED = relationship_ready AND topic_established AND topic_engaged
```

구현 요구:

- `topic_established`와 `topic_engaged`는 raw 점수나 프롬프트 문구가 아니라 versioned domain event로 저장한다.
- 캐릭터가 topic을 처음 공개한 턴에는 `PROPOSE`를 함께 허용하지 않는다.
- 12~14턴에도 topic이 없으면 `TOPIC_BRIDGE_REQUIRED`로 취미만 공개하고 사용자 반응 기회를 만든다.
- `SHARED_INTEREST_DISCOVERED`는 공통 선호를 뜻하므로 topic readiness의 필수조건으로 재사용하지 않는다.
- 기존 control은 5턴 조기 PASS를 유지하고, 후반 topic 시나리오는 각 `expectedPassTurnRange` 안에서만 통과해야 한다.
- rule, metric catalog, prompt contract와 Golden 결과를 새 immutable version으로 올린 뒤 v3와 비교한다.

### 10.4 FAIL gate

다음 중 하나면 FAIL이다.

- terminal blocker가 하나 이상 존재
- PASS와 근접 실패 바닥을 모두 충족하지 못함

### 10.5 판정 순서

```text
1. validate input integrity
2. aggregate ledger
3. terminal blocker 존재 → FAIL
4. PASS gate 전부 충족 → PASS
5. 근접 실패 gate 전부 충족 → FAIL (진단 reason code)
6. 그 외 → FAIL
```

판정 순서는 고정한다. terminal blocker는 높은 stat보다 우선한다.

### 10.6 결과 reason code

Judge는 outcome뿐 아니라 안정적인 reason code를 반환한다.

```text
PASS_RELATIONSHIP_READINESS_MET
PASS_EVIDENCE_DIVERSITY_MET
PASS_OBJECTIVE_CONFIRMED
PASS_EARLY_CLEAR

FAIL_MIN_STATS_UNMET
FAIL_EVIDENCE_DIVERSITY_UNMET
FAIL_OBJECTIVE_CONFIRMATION_UNMET

FAIL_TERMINAL_BLOCKER
FAIL_LOW_POSITIVE_ENGAGEMENT
FAIL_LOW_EVIDENCE_DIVERSITY
FAIL_OBJECTIVE_NOT_CONFIRMED
```

하나의 결과에 여러 reason code를 반환할 수 있다. 내부 stat과 threshold는 사용자에게 노출하지 않는다.

### 10.7 JudgeDecision

```text
JudgeDecision
  outcome
  reason_codes
  objective_key
  unlocked_objective_key
  completion_action
  target_stage
  next_chapter_id
  metrics.scores
  positive_meaningful_turn_count
  distinct_positive_reason_codes
  flags
  terminal_blockers
  objective_events
  evidence_ledger_digest
  objective_event_ledger_digest
  digest
```

동일 입력과 rule set이면 JudgeDecision의 모든 필드와 `digest`가 같아야 한다. PASS는 항상
`ADVANCE_TO_NEXT_CHAPTER / ACQUAINTANCE / FIRST_DATE_MUSICAL`, FAIL은 항상 `RETRY_CHAPTER`를
반환한다.

## 11. ChapterJudge 구현 규칙

ChapterJudge는 다음 특성을 가져야 한다.

- 순수 함수
- side effect 없음
- integer 연산만 사용
- collection 순서에 영향받지 않도록 정렬 후 집계
- canonical enum comparison
- 모든 threshold는 JudgeRuleSet에서 읽음
- rule set version을 결과에 복사
- 알 수 없는 reason·flag·blocker는 입력 무결성 오류

금지:

- transcript 텍스트를 다시 LLM으로 평가
- 특정 키워드 직접 검색
- 현재 시간·random seed 사용
- repository 조회
- 외부 PromptOps 조회
- 캐릭터 대사를 결과 판정 근거로 직접 사용

캐릭터 대사와 assessment의 일치성은 Evaluation에서 평가하고, 공식 게임 판정은 검증·적용된 EvidenceLedger만 사용한다.

## 12. 완료 표현

### 12.1 호출 시점

조기 PASS에서는 현재 `CoreTurnProposal.dialogue`의 검증된 제안·수락이 이미 완료 표현이므로 별도
LLM 호출을 하지 않는다. 최대 15턴의 FAIL에서 제품이 명시적인 종료 대사를 요구할 때만
tentative state로 JudgeDecision을 만든 뒤 `OutcomeDialogueGenerator`를 호출할 수 있다.

### 12.2 입력

```text
OutcomeDialogueInput
  character_revision
  persona_context
  scene_key
  objective_id
  outcome
  required_dialogue_act
  final_user_message
  final_turn_dialogue
  recent_history
  public_context_facts
  prompt_bundle_version
```

`public_context_facts`에는 점수·threshold·reason code를 넣지 않는다. 예:

```text
- 두 사람이 뮤지컬 이야기에 관심을 보였다.
- 현재 첫 만남을 마무리하는 순간이다.
- 캐릭터는 사용자의 제안을 긍정적으로 받아들이기로 결정했다.
```

### 12.3 출력

```json
{
  "schemaVersion": "chapter-outcome-dialogue-v1",
  "outcome": "PASS",
  "requiredDialogueAct": "AGREE_TO_MUSICAL_DATE",
  "dialogue": "그럼 다음 주에 같이 보러 갈래? 네가 말한 작품, 나도 궁금해졌어."
}
```

검증:

- outcome은 입력과 동일해야 한다.
- required dialogue act는 입력과 동일해야 한다.
- dialogue는 비어 있지 않아야 한다.
- 내부 점수·규칙·reason code를 노출하지 않는다.
- 사용자의 대사·생각·행동을 대신 작성하지 않는다.
- scene을 이동시킨 뒤 대화를 계속하지 않는다.
- hard violation은 최대 1회 repair한다.

### 12.4 실패 계약

필수 결과 대사 생성이나 repair가 실패하면 해당 completion turn 전체를 실패시킨다.

저장하지 않는 항목:

- completion user/assistant turn
- tentative relationship state
- completion EvidenceLedger record
- ChapterOutcome
- remaining turn 감소

동일 `clientTurnId` 재시도 시 기존 커밋 상태에서 completion turn 전체를 다시 실행한다.

## 13. 애플리케이션 흐름

### 13.1 StartCoreChapter

입력:

```text
user_id
character_id
chapter_template_id = FIRST_MEETING_CAFE
```

처리:

1. 캐릭터와 template을 조회한다.
2. 같은 dyad의 ACTIVE CoreChapterRun이 없는지 확인한다.
3. relationship state가 없으면 bootstrap 초기 상태를 만든다. 기존 state가 있으면 stage가 `STRANGER`인지 확인한다.
4. local PromptBundle, model config, relationship rule, judge rule의 구체 버전을 해석한다.
5. `turn_number=0`, `remaining_turns=15`, `status=ACTIVE` run을 만든다.
6. `core_chapter.started` trace를 기록한다.

출력:

```text
chapter_run_id
run_version
status = ACTIVE
scene_key
scene_description
objective_id
turn_budget = 15
remaining_turns = 15
```

### 13.2 RunCoreTurn — 1~15턴 공통

1. request·idempotency·run version과 `status=ACTIVE`를 검증한다.
2. ACTIVE run, relationship state, relationship/objective ledger, 최근 transcript를 읽는다.
3. 고정 bundle과 현재 objective offer directive로 CoreTurnProposal을 생성·검증한다.
4. RelationshipEngine과 ObjectiveEventEngine이 tentative transition과 두 ledger를 계산한다.
5. ChapterJudge v3 `try_early_pass`를 호출한다.
6. PASS이면 현재 turn과 두 ledger, relationship state, run outcome, decision digest,
   `ADVANCE_TO_NEXT_CHAPTER / ACQUAINTANCE / FIRST_DATE_MUSICAL`, idempotent response를 원자 저장한다.
7. PASS가 아니고 turn < 15이면 ACTIVE run counter와 일반 turn을 원자 저장한다.
8. PASS가 아니고 turn == 15이면 `decide`로 최종 PASS/FAIL을 계산하고 completion turn을 원자 저장한다.
9. commit 이후 TurnCompleted를 만들고 NoOpPresentationComposer를 호출한다.
10. 텍스트 응답을 반환한다. 완료된 run의 이후 입력은 provider 호출 전에 거부한다.

### 13.3 조기 PASS 원자성

- PASS를 만든 캐릭터 제안·수락 대사와 JudgeDecision은 같은 completion turn에 속한다.
- `status=COMPLETED`, `outcome=PASS`, 실제 `turn_number`, decision digest와 전이 필드를 함께 저장한다.
- 잔여 턴은 0으로 가장하지 않고 `turn_budget - turn_number`로 감사 가능하게 남길 수 있지만 실행
  가능 턴이 아니다.
- 다음 chapter run 생성은 Core 범위 밖이다. Core 응답은 전이 의도를 완전하게 반환해야 한다.

### 13.4 AbandonCoreChapter

- ACTIVE run만 포기할 수 있다.
- 이미 커밋된 turn과 relationship 변화는 유지한다.
- `status=ABANDONED`, `outcome=null`, `ended_at`을 저장한다.
- abandoned run에는 추가 턴을 받을 수 없다.

## 14. 원자 저장 계약

일반 턴 transaction:

```text
turn_attempt COMPLETED
chat_turn
relationship_state + version
TurnEvidenceRecord
chapter_run turn_number/remaining/version
response_snapshot
```

completion turn transaction:

```text
일반 턴 항목 전부
+ ChapterOutcome
+ JudgeDecision digest
+ completion_action / target_stage / next_chapter_id
+ optional outcome_dialogue
+ chapter_run status=COMPLETED/outcome/ended_at
```

transaction 사전 조건:

- expected run version 일치
- relationship state version 일치
- clientTurnId가 미사용이거나 동일 요청의 재조회
- current turn number가 예상값과 일치
- completion candidate의 turn number가 1..15이고 두 ledger가 같은 turn까지 연속임

commit 후 trace 또는 Presentation 실패는 transaction을 롤백하지 않는다.

## 15. 포트 계약

### CharacterTurnGenerator

```text
generate(CoreGenerationRequest) -> CoreTurnProposal
```

- 일반 턴 기본 1회 호출
- provider native structured output 우선
- hard validation 실패만 최대 1회 repair

### OutcomeDialogueGenerator

```text
generate(OutcomeDialogueInput) -> ChapterOutcomeDialogue
```

- 최대 턴 FAIL 등 별도 완료 표현이 필요한 경우만 호출
- JudgeDecision을 변경할 수 없음
- hard validation 실패만 최대 1회 repair

### CoreRepository / UnitOfWork

```text
get_active_run(dyad)
get_run(run_id)
get_relationship_state(relationship_id)
get_evidence_ledger(run_id)
get_recent_turns(run_id, limit)
reserve_attempt(run_id, client_turn_id, request_hash)
commit_turn(CoreTurnCommit)
commit_completion_turn(CoreCompletionTurnCommit)
abandon_run(run_id, expected_version)
```

### PromptRegistry

```text
resolve_local_bundle(label_or_version) -> ImmutablePromptBundle
```

- Core에서는 filesystem bundle만 지원
- version과 component hash가 필수
- runtime 중 자동 갱신하지 않음

### PresentationComposer

```text
compose(TurnCompleted) -> PresentationPayload | null
```

- Core 구현은 항상 `null`
- Core domain에 asset·video 타입을 도입하지 않음

## 16. TurnCompleted 계약

```json
{
  "eventVersion": "turn-completed-v1",
  "turnId": "turn-15",
  "chapterRunId": "run-1",
  "sceneKey": "CAFE_FIRST_MEETING",
  "dialogue": "그럼 다음 주에 같이 보러 갈래?",
  "relationshipBand": "WARMING_UP",
  "chapterOutcome": "PASS"
}
```

- 비-final 턴의 `chapterOutcome`은 `null`이다.
- 실제 relationship 숫자, reason code, prompt metadata를 포함하지 않는다.
- Core에서는 프로세스 내부 immutable object로 충분하며 message broker를 도입하지 않는다.

## 17. API 계약

### 17.1 챕터 시작

`POST /v1/chapter-runs`

```json
{
  "characterId": "core_character_01",
  "chapterTemplateId": "FIRST_MEETING_CAFE"
}
```

응답 `201`:

```json
{
  "chapterRunId": "run_123",
  "runVersion": 1,
  "status": "ACTIVE",
  "scene": {
    "key": "CAFE_FIRST_MEETING",
    "description": "조용한 카페에서 처음 만난 상황"
  },
  "objectiveId": "NEXT_DATE_CONFIRMED:MUSICAL",
  "turnBudget": 15,
  "remainingTurns": 15,
  "extensions": {}
}
```

### 17.2 턴 전송

`POST /v1/chapter-runs/{chapterRunId}/turns`

```json
{
  "clientTurnId": "uuid",
  "expectedRunVersion": 7,
  "message": "뮤지컬 좋아한다고 했지? 어떤 작품을 제일 좋아해?"
}
```

일반 응답 `200`:

```json
{
  "turnId": "turn_8",
  "chapterRunId": "run_123",
  "runVersion": 8,
  "content": {
    "dialogue": "응. 작품마다 다르긴 한데, 음악이 오래 남는 걸 좋아해."
  },
  "relationshipFeedback": "취향에 관심을 보여 조금 더 편안해졌어요.",
  "chapter": {
    "status": "ACTIVE",
    "outcome": null,
    "sceneKey": "CAFE_FIRST_MEETING",
    "remainingTurns": 7
  },
  "extensions": {}
}
```

final 응답 `200`:

```json
{
  "turnId": "turn_15",
  "chapterRunId": "run_123",
  "runVersion": 16,
  "content": {
    "dialogue": "그 작품은 나도 궁금했어."
  },
  "outcomeDialogue": "그럼 다음 주에 같이 보러 갈래?",
  "relationshipFeedback": "다음 약속을 함께 만들 만큼 관심이 쌓였어요.",
  "chapter": {
    "status": "COMPLETED",
    "outcome": "PASS",
    "sceneKey": "CAFE_FIRST_MEETING",
    "remainingTurns": 0
  },
  "extensions": {}
}
```

내부 stat, reason code, threshold, model, prompt metadata는 일반 응답에 포함하지 않는다.

## 18. 오류 계약

| HTTP | code | 조건 | 상태 변경 |
|---:|---|---|---|
| 400 | `EMPTY_MESSAGE` | 빈 사용자 메시지 | 없음 |
| 404 | `CHAPTER_RUN_NOT_FOUND` | run 없음 | 없음 |
| 409 | `ACTIVE_RUN_EXISTS` | 같은 dyad에 ACTIVE run 존재 | 없음 |
| 409 | `CORE_ENTRY_STAGE_MISMATCH` | relationship stage가 STRANGER가 아님 | 없음 |
| 409 | `IDEMPOTENCY_KEY_REUSED` | 같은 key에 다른 request hash | 없음 |
| 409 | `STALE_RUN_VERSION` | expected version 불일치 | 없음 |
| 409 | `CHAPTER_ALREADY_COMPLETED` | completed run에 turn 요청 | 없음 |
| 409 | `CHAPTER_ABANDONED` | abandoned run에 turn 요청 | 없음 |
| 409 | `TURN_BUDGET_EXHAUSTED` | 잘못된 상태에서 16번째 턴 시도 | 없음 |
| 422 | `UNSUPPORTED_CORE_TEMPLATE` | FIRST_MEETING_CAFE 외 template | 없음 |
| 502 | `TURN_GENERATION_FAILED` | 생성·repair 실패 | 없음 |
| 502 | `OUTCOME_DIALOGUE_FAILED` | final outcome 생성·repair 실패 | 없음 |
| 500 | `JUDGE_INPUT_INVALID` | ledger/state 무결성 실패 | 없음 |
| 500 | `TURN_COMMIT_FAILED` | repository transaction 실패 | rollback |

## 19. 관측 계약

필수 trace event:

```text
core_chapter.started
core_turn.generation_completed
core_turn.validation_failed
relationship.transition_applied
chapter_judge.completed
chapter_outcome_dialogue.completed
core_turn.committed
core_turn.failed
presentation.noop
```

모든 turn trace 공통 필드:

```text
chapter_run_id
turn_number
client_turn_id
run_version_before/after
prompt_bundle_version
prompt_frame_version
component_hashes
full_prompt_hash
provider/model/model_config_version
relationship_rule_set_version
judge_rule_set_version
proposal_digest
transition_digest
evidence_ledger_digest
latency breakdown
usage
repair_count
```

`chapter_judge.completed` 추가 필드:

```text
outcome
reason_codes
meaningful_turn_count
distinct_positive_reason_count
accepted_flags
accepted_blockers
judge_input_digest
```

## 20. 테스트 계약

### 20.1 ChapterJudge 단위 테스트

최소 사례:

1. 모든 PASS gate 충족 → PASS
2. 사용자가 제안하고 캐릭터가 수락 → PASS 가능
3. 캐릭터가 구체적으로 먼저 제안 → 별도 사용자 수락 없이 PASS 가능
4. stats와 proposal은 충분하지만 캐릭터가 `DEFER` → FAIL
5. `NEXT_DATE_PROPOSAL_SUPPORTED`만 있고 objective confirmation 없음 → FAIL
6. 수락 뒤 같은 objective를 명시적으로 `DECLINE` → PASS 불가
7. shared interest는 있으나 meaningful·다양성 부족 → FAIL
8. terminal blocker 존재, stat과 agreement 높음 → FAIL
9. 근접 실패 최소 조건 충족 → FAIL (진단 reason code)
10. engagement 부족 → FAIL
11. 같은 긍정 reason 반복으로 stat만 높음 → PASS 불가
12. `REPEATED_PRESSURE` 존재 → FAIL
13. 동일 input digest 반복 → 완전히 동일한 JudgeDecision
14. 14개 record로 최종 `decide` 호출 → `JUDGE_INPUT_INVALID`
15. 알 수 없는 flag·blocker·objective event → `JUDGE_INPUT_INVALID`
16. unordered input set → canonical 정렬 후 동일 결과
17. 5턴에 PASS gate 충족 → `PASS_EARLY_CLEAR`와 다음 전이 반환

### 20.2 속성 테스트

- stat은 항상 0~100이다.
- terminal blocker가 있으면 PASS가 아니다.
- USER proposal만 추가하고 CHARACTER acceptance가 없으면 `NEXT_DATE_CONFIRMED:MUSICAL`이 만들어지지 않는다.
- CHARACTER의 구체적인 proposal은 별도 USER acceptance 없이 `NEXT_DATE_CONFIRMED:MUSICAL`을 만든다.
- blocker를 추가하지 않고 positive evidence만 강화했을 때 outcome이 하향되지 않는다.
- 동일 input/rule version은 동일 output/digest를 만든다.
- EvidenceLedger turn number는 중복되지 않는다.
- completed run은 1~15개 record와 하나의 outcome을 가지며 15턴 미만 완료는 PASS만 가능하다.
- PASS decision은 항상 `ADVANCE_TO_NEXT_CHAPTER / ACQUAINTANCE / FIRST_DATE_MUSICAL`이다.
- outcome dialogue act는 outcome mapping과 일치한다.

### 20.3 애플리케이션 통합 테스트

- 5턴 조기 PASS이면 즉시 COMPLETED되고 뒤의 고정 입력·provider 호출을 소비하지 않음
- 조기 PASS가 없으면 14턴까지 ACTIVE, 15번째 성공 후 COMPLETED
- 생성 실패 시 transcript·stats·remainingTurns 무변경
- completion outcome dialogue 실패 시 completion turn 전체 rollback
- completion 재시도 성공 시 한 번만 outcome 저장
- 같은 clientTurnId 성공 재요청은 동일 response snapshot
- 동시 두 요청은 하나만 성공
- stale run version은 proposal을 적용하지 않음
- completed·abandoned run은 추가 턴 거부
- TurnCompleted는 commit 후에만 생성
- NoOpPresentationComposer 결과는 항상 null이며 Core 응답은 성공

### 20.4 Replay 테스트

- 저장된 CoreTurnProposal 1~15개를 동일 rule set으로 replay하면 동일 final state와 outcome
- 조기 PASS 뒤 proposal suffix가 있어도 최초 PASS에서 replay를 중단
- PASS 없이 15턴 미만으로 끝나는 replay는 거부
- 다른 relationship rule set으로 replay할 때 LLM을 호출하지 않음
- 다른 judge rule set으로 replay할 때 turn delta는 같고 outcome만 재계산 가능
- replay 결과는 원본 원장을 수정하지 않음

Evaluation run은 case마다 독립 user/dyad fixture를 만들어 이전 챕터의 stat·evidence가 다음 case에 섞이지 않게 한다. 실제 Core API의 재도전은 이미 커밋된 관계 상태를 유지하므로 평가 경로와 구분한다.

## 21. 인수 기준

### C1 완료

- stub proposal로 조기 PASS와 최대 15턴 FAIL replay가 가능하다.
- RelationshipEngine과 ChapterJudge가 순수하고 결정론적이다.
- EvidenceLedger와 digest가 모든 성공 턴에 생성된다.
- in-memory 또는 SQLite에서 일반·completion transaction 테스트가 통과한다.

### C3 완료

- 실제 LLM으로 첫 만남을 최대 15턴 안에 완료하고 조기 PASS 시 즉시 중단할 수 있다.
- 각 입력 턴은 기본 proposal 1회를 사용하고, 조기 PASS 뒤 추가 호출은 0회다.
- completion outcome이 transcript→proposal→delta→evidence→judge decision→transition으로 추적된다.
- outcome dialogue 실패를 포함한 부분 저장이 0건이다.
- API `extensions`는 항상 빈 객체이며 영상·asset 의존성이 없다.

### C4 진입 조건

- 여섯 SimulatedUserPolicy를 end-to-end 실행할 수 있다.
- JudgeDecision과 사람이 기대한 outcome을 case별 비교할 수 있다.
- PromptBundle·relationship rule·judge rule을 독립적으로 replay·비교할 수 있다.

## 22. 후속 SDD 의존성

이 문서는 다음 후속 SDD가 구체 값을 제공한다는 전제로 작성한다.

1. `Core Reason Code, Magnitude & EvidenceLedger SDD v1`
   - reason catalog
   - flag·blocker 생성·검증 규칙
   - meaningful·positive 정의
   - delta·cap·감쇠
2. `PersonaSpec, Author Scaffold & Local PromptBundle SDD v1`
   - 실제 캐릭터 정본
   - 관계 심리 렌더링
   - prompt message wire
3. `CoreTurnProposal, OutcomeDialogue & Validator SDD v1`
   - JSON Schema
   - repair와 콘텐츠 validator
4. `Seed Golden Dataset & Core Proof Evaluation SDD v1`
   - 기대 direction·magnitude·outcome
   - reviewer workflow와 gate 계산
5. `Core Runtime, Repository & Replay SDD v1`
   - 실제 repository schema
   - unit of work와 CLI

## 23. Bootstrap 값 변경 규칙

이 문서의 초기 stat·PASS/근접 실패 threshold와 objective confirmation 의미는 구현 시작을 위한 bootstrap 값이다. 다음 절차 없이 변경할 수 없다.

```text
Seed Golden baseline 실행
→ 실패 유형 분류
→ rule-only replay
→ 캐릭터·게임 기획 승인
→ PRD Metric Catalog revision
→ judge rule set 새 version
→ Golden dataset 새 version
→ baseline과 candidate 모두 재실행
```

특정 transcript 하나를 통과시키기 위한 코드 예외나 키워드 분기를 추가하지 않는다.
