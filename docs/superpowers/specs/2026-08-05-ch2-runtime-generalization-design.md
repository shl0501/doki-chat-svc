# ch2 Runtime 구현 설계 — 일반화 리팩토링 + persona 재구조화 + FIRST_DATE_MUSICAL

- 대체됨(2026-09-07 인덱스 감사): 부분 → `2026-08-09-poc-live-play-r5-carryover-design.md` — persona 'r4 전 챕터' → r5 고정. 계약 골격 인터프리터·라우터 레지스트리는 현행. 본문은 역사 기록으로 불변. 인덱스는 `README.md`.
- 날짜: 2026-08-05
- 상태: 사용자 승인된 설계 (구현 전)
- 계약 SSOT: PRD Draft v0.18 "챕터 계약 공통 골격"·"챕터 2·3 초기 계약"
- 관련: ch2 Golden `core-first-date-golden-v0.1.0`(DRAFT_PRE_RUNTIME), 메모리의
  ch2 runtime 구현 체크리스트·pre-live 체크리스트

## 1. 범위와 사용자 확정 결정

Phase A(일반화) → B(콘텐츠 자산) → C(ch2 runtime)를 이번 흐름에서 구현한다.
**Phase D(live 검증)는 별도 승인**이며, 범위는 ch2 smoke + ch1 v5.3.0(r4) 전체 재검증이다.

사용자 확정 결정:

1. persona에 **동적 전환 영역**을 둔다: 단계 키 영역을 렌더러가 현재 stage로 선택한다.
2. 동적 영역은 2종 — `relationshipExpressionPolicyByStage`, `reactionRulesByStage`(공통+단계 병합).
   `conversationDrivers`는 정적 유지(화제 시의성은 챕터 템플릿 장면 정본이 공급).
3. **성격 불변 규범**: ByStage 영역은 성격을 재정의할 수 없다. 노출 범위·표현 강도·거리만
   기술하며, 정적 영역과 모순되는 항목은 저작 오류다.
4. **시작 관계 정본**은 챕터 템플릿이 소유하고 scene contract에 렌더한다(writer·assessor 공통).
   ch1의 meeting context가 이 슬롯의 ch1 인스턴스다. ch2 정본은 meeting context를 중립화한다.
5. **단일 스키마 재구조화**: r3 평평한 구조의 렌더러 지원을 제거하고 전 챕터가 r4를 쓴다.
   ch1은 Golden v5.3.0 re-pin으로 이행하고 live 재검증은 Phase D에서 수행한다.
   r3 파일은 불변 자산으로 보존한다.

## 2. Phase A — 일반화 리팩토링 (ch1 의미 등가, 전체 스위트 green 유지)

### 2.1 ChapterContract (`domain/chapter/contract.py` 신설)

7-슬롯의 코드화. frozen dataclass:

- `chapter_id`, `scene_key`, `entry_stage`, `turn_limit=15`
- `starting_relationship_canon`: 정성 사실 목록 (ch1은 meeting context 2종 분기 유지)
- `dialogue_policy_id`: 챕터별 service contract·guard 선택 식별자
- `beats`: tuple[`BeatDefinition`] — beat_id, trigger_response_no, variant 해석 규칙 식별자
- `prerequisite_event`: (kind, activity | None)
- `terminal_action`: 타입 식별자 + router version
- `gate_table`: blocker 집합 → phase 규칙(있으면) → prerequisite → min_meaningful,
  min_distinct, required_reason(옵션) — 순서 있는 게이트 목록과 게이트별 reason code
- `transition`: target_stage, next_chapter_id | None, completion event 순서
- `settlement_rule_set_version`, `metric_catalog_version`

`FinalSettlementJudge` → contract의 gate_table을 순회하는 인터프리터
`ChapterSettlementJudge`로 개명·전환. ch1 contract 인스턴스가 기존 결정과 동일함을 기존
테스트(settlement·runtime·judge)가 그대로 증명한다. 기존 `FinalSettlementJudge` 이름은 ch1
인스턴스를 미리 구성한 호환 별칭으로 남긴다(기존 테스트 무수정 원칙).

### 2.2 라우터 레지스트리

`TerminalActionRouter` protocol + `{terminal_action_type: router}` 레지스트리.
`FinalProposalRouter`를 `USER_PROPOSE_ACTIVITY` 타입의 ch1 인스턴스로 등록.

### 2.3 컴파일러 템플릿 입력화

`SplitPromptCompiler`가 `ChapterContract`(+ 챕터 템플릿 자산)를 받아:

- scene contract에 stage(하드코딩 제거, `split.py:399`)·시작 관계 정본·장면 사실 렌더.
  기존 `render_canonical_facts`의 `CURRENT_RELATIONSHIP_FACTS` 섹션 라벨 재사용.
- 캐릭터명 하드코딩("한서윤" 2곳) 제거 — persona.display_name 사용.
- dialogue_policy_id로 챕터별 service contract 본문·턴 지시 블록 선택.
- ch1 wire는 r4·정본 렌더 반영으로 변경된다 — golden wire 테스트 기대값을 갱신하고,
  변경이 의도된 항목(persona 구조·정본 블록)뿐임을 리뷰로 확인한다.

### 2.4 PersonaSpec ByStage 단일 스키마

- `PersonaSpec`: `relationship_expression_policy` → `relationship_expression_common` +
  `relationship_expression_by_stage: {stage: [...]}`; `reaction_rules` → 공통 +
  `reaction_rules_by_stage`. `speech_level_by_stage` 기존 유지.
- `render_persona(persona, stage)`: 공통 + 활성 단계 항목 병합 렌더. 단계 키 누락 시
  fail-fast. 평평한 구조 지원 코드는 제거한다.
- 성격 불변 규범을 persona loader의 문서 주석과 스펙에 기록(코드 검증은 하지 않음 — 저작
  규범).

## 3. Phase B — 콘텐츠 자산

### 3.1 persona r4 (`data/personas/han-seoyun-musical-r4.json`)

- STRANGER/ACQUAINTANCE 영역: r3 내용의 **의미 보존 재배치**(새 의미 추가 금지 — live
  재검증 변수 최소화). 게임 규칙 2건(선제 제안 금지, 첫 만남 확정 금지 중 게임 규칙 성분)은
  persona에서 제거 — ch1 service contract와 deterministic guard가 계속 소유.
- `voiceSpec` 첫 항목(첫 만남 존댓말)은 ByStage로 재배치, 말투 뼈대는 정적 유지.
- `forbiddenShortcuts`의 "고정된 카페" 항목은 챕터 템플릿으로 이관.
- FLIRTING 신규 저작: `speechLevelByStage.FLIRTING=POLITE_KOREAN`, expression policy
  ("다정해지되 존댓말·건조한 유머 유지, 호감을 짧게 직접 말할 수 있음, 과장·애칭 금지"),
  reaction rules(호감 수신·취약성 화제 반응), `latentConflicts` 취약성 정본 보강(ch3 재료).
- ACQUAINTANCE reaction rules에 호감 수신 반응 추가(ch2 필요분).

### 3.2 챕터 템플릿 자산

- `data/chapters/first-meeting-cafe-v2.json`: ch1 정본(기존 meeting context 사실 + 카페 장면
  + forbiddenShortcuts에서 이관받은 장면 제약). 기존 코드 상수에서 자산으로 이동.
- `data/chapters/first-date-musical-v1.json`: 시작 관계 정본(중립화된 ch1 사실 + 오늘의 자리),
  공연장 장면 제약, 작품 후보 2종(canon — ch2 Golden manifest와 동일 내용), SHOW_BEGINS 정의.

### 3.3 ch2 프롬프트 3종 + beat 블록

- `first-date-dialogue-writer-v1`: 호감 표현 허용, 연인 선언·고백·독점·다음 챕터 제안 금지,
  작품 canon ground. ch1 P0 개선판(assessor v2 후속)의 형식 관례를 승계.
- `first-date-turn-assessor-v1`: reason 행렬(near-output 형식) + `CHARACTER_AFFECTION_DISCLOSED`
  ·`ACTIVITY_OPTION_SELECTED` topic 계약(evidence 규칙 포함).
- `first-date-final-dialogue-writer-v1`: act pin 구조 동일.
- `[SHOW_BEGINS_TURN: WITH_SELECTION|DEFAULT_PICK]` 버전 고정 블록 2종.
- model config 3종은 기존 재사용. golden wire 테스트로 ch2 컴파일 결과 고정.

### 3.4 Golden v5.3.0 re-pin

`core-split-chapter-golden-v5.3.0`: v5.2.0 시나리오 동일, manifest `personaRevision=r4`(+
chapterTemplateVersion v2). 테스트 repoint. v5.2.0 이하는 r3 시대 기록으로 불변 보존.

## 4. Phase C — ch2 Runtime

- `TopicEventKind`에 `AFFECTION_DISCLOSED`·`OPTION_SELECTED` 추가. OPTION_SELECTED는
  엔진이 챕터 템플릿 후보 목록과 candidateId 대조 검증(목록 밖 → 이벤트 불성립).
- beat 해석기: 응답 N(트리거) 생성 직전 projected OPTION_SELECTED 조회 → variant 확정 →
  컴파일러에 전달. 늦은 이벤트 소급 변경 없음. beat 대사 guard(작품명 substring·시작 표현·
  DEFAULT_PICK 재질문 금지) + 1회 repair.
- `MutualInterestConfirmRouter`: 명시적 호감 + 관계 진전 의사의 고정밀 한국어 패턴 v1
  (ch1 라우터 철학 — false positive 억제 우선, recall 확대는 Golden 검증 후).
- ch2 settlement 인스턴스: contract gate_table로 blocker → `proposalTurn <= 5`
  HOLD_BEFORE_SHOW → AFFECTION_DISCLOSED → 4/2. 15턴 무제안 HOLD 공통 규칙.
- enum·관측: `Stage.FLIRTING` 추가, `chapter_final_character_act`에 `ACCEPT` 추가
  (score config version 규율, PRD §12 관측 계약 v0.19 한 줄 개정 포함).
- ch2 Golden loader 신설(`first-date` 스키마 검증 + manifest pin 대조) + stub adapter 로컬
  replay 테스트: ch2 시나리오가 라우팅→beat→정산까지 로컬로 실행되어 기대 envelope과
  대조 가능해야 한다.
- SDD 07(`docs/specs/07-chapter-contract-generalization-first-date-runtime-sdd-v1.md`) 작성,
  CLAUDE.md 갱신.

## 5. Phase D (별도 승인, 이 스펙 범위 밖)

- ch2 Golden smoke → 전체 live. ch1 v5.3.0(r4) 전체 재검증 — r3 baseline과 비교.
- ch2 dataset pre-live 체크리스트(hold_08·hold_10 보강 등, 메모리 참조) 선행.
- Langfuse mirror(ch2 + v5.3.0), call budget·dry-run 선확인.
- 타 세션 assessor A/B와는 dataset personaRevision pin으로 트랙 분리.

## 6. 검증 계획

- Phase A: 기존 전체 스위트 green(wire 기대값 갱신 커밋 포함), ch1 settlement 동일성은
  기존 테스트가 증명.
- Phase B: r4 스키마 로드·렌더 테스트, ch1/ch2 golden wire 테스트.
- Phase C: ch2 로컬 replay 테스트(stub), 구조 테스트(`test_chapter_draft_golden_datasets`)
  상수와 contract 일치 재확인, 전체 스위트 + ruff.

## 7. 범위 밖

ch3 runtime(contract 인스턴스는 데이터로 추가 가능하나 저작·검증은 별도), DB/worker,
Langfuse mirror·live(Phase D), 범용 DSL·플러그인(PRD 비목표), ch2 dataset envelope 보강
(pre-live 체크리스트).
