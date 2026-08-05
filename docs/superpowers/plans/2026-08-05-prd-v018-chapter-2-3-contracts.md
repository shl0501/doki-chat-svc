# PRD v0.18 챕터 2·3 계약 + 일반화 골격 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** PRD를 v0.18로 개정해 챕터 2·3의 초기 settlement 계약과 7-슬롯 챕터 계약 골격(일반화 규범)을 확정한다.

**Architecture:** 문서 전용 개정이다. `docs/product/relationship-quest-character-chat-prd.md` 한 파일의 5개 지점을 수정한다: 헤더 버전, §6 챕터 표의 성공 결과 2행, §6에 신설 소절 2개(공통 골격 + 챕터 2·3 초기 계약), §23 확정 마커, Core GO 목록 주석. anchor 문자열이 정본이고 행 번호는 힌트다.

**Tech Stack:** Markdown, uv/pytest/ruff (무회귀 확인용).

**Spec:** `docs/superpowers/specs/2026-08-05-chapter-2-3-settlement-contracts-design.md`

## Global Constraints

- 문서 전용 — `.py`, schema, `data/` 수정 금지.
- 아래 스텝의 before/after 텍스트와 삽입 블록은 verbatim-binding이다.
- PRD의 다른 섹션(특히 §9 정산, §11 스키마, §12 프롬프트)은 수정 금지. 이 개정은 제품 계약만 추가한다.
- Core enum(`FLIRTING`/`DATING`) 유보 정책(PRD "Core `Stage`" 표)은 그대로 둔다.
- 작업 종료 시 `uv run pytest -q`(194 passed 예상), `uv run ruff check .` 통과 확인.
- 커밋 메시지는 마지막 줄에 `Co-Authored-By: Claude Fable 5 <noreply@anthropic.com>`를 넣는다.

---

### Task 1: PRD v0.18 개정

**Files:**
- Modify: `docs/product/relationship-quest-character-chat-prd.md` (5개 지점: 3행, 223~224행, 250행 앞 삽입, §23 목록 끝, Core GO 목록 2항)

**Interfaces:**
- Consumes: 없음 (독립 문서 개정).
- Produces: PRD Draft v0.18 — 하위 프로젝트 2(챕터 2·3 시나리오 저작)와 이후 ch2 runtime 구현이 이 계약을 SSOT로 인용한다. 신설 식별자: `SOME_DATE_EVENING_WALK`, `CHARACTER_AFFECTION_DISCLOSED`, `CHARACTER_VULNERABILITY_DISCLOSED`, `ACTIVITY_OPTION_SELECTED`, `USER/CONFIRM_MUTUAL_INTEREST`, `USER/CONFESS`, `SHOW_BEGINS`(variant `WITH_SELECTION`/`DEFAULT_PICK`), `MUTUAL_INTEREST_CONFIRMED`, `RELATIONSHIP_CONFIRMED`.

- [ ] **Step 1: 헤더 버전 bump (3행)**

```text
# 변경 전
- 문서 상태: Draft v0.17
# 변경 후
- 문서 상태: Draft v0.18
```

- [ ] **Step 2: §6 챕터 표 성공 결과 갱신 (223~224행)**

```text
# 변경 전 (2행)
| 2. 첫 데이트 | `ACQUAINTANCE` | 앞 챕터에서 합의한 취향 기반 장소 | 함께 활동하고 취향·감정을 교환하며 상호 호감을 확인한다 | `FLIRTING` |
| 3. 썸 단계 데이트 | `FLIRTING` | 친밀감을 쌓기 좋은 저작된 단일 장소 | 감정적 친밀감과 상호 애정 표현을 쌓아 최종 고백을 진행한다 | `DATING` |
# 변경 후 (2행)
| 2. 첫 데이트 | `ACQUAINTANCE` | 앞 챕터에서 합의한 취향 기반 장소 | 함께 활동하고 취향·감정을 교환하며 상호 호감을 확인한다 | `FLIRTING`, `MUTUAL_INTEREST_CONFIRMED` |
| 3. 썸 단계 데이트 | `FLIRTING` | 친밀감을 쌓기 좋은 저작된 단일 장소 | 감정적 친밀감과 상호 애정 표현을 쌓아 최종 고백을 진행한다 | `DATING`, `RELATIONSHIP_CONFIRMED` |
```

- [ ] **Step 3: §6 신설 소절 2개 삽입**

anchor: `#### 첫 만남 전제 계약` 제목 행(250행 부근). 이 행 **바로 앞**에 아래 블록 전체를 삽입한다(앞뒤 빈 줄 유지). `~~~` 안의 내용이 삽입 본문이며 내부 ```text 펜스까지 그대로 넣는다.

~~~markdown
#### 챕터 계약 공통 골격

모든 메인 챕터는 아래 7개 슬롯의 인스턴스로 정의한다. 새 챕터와 새 캐릭터는 이 골격의
슬롯을 채우는 것으로 정의하며, 골격 밖의 챕터별 특수 로직을 만들지 않는다.

| 슬롯 | 1. 첫 만남 | 2. 첫 데이트 | 3. 썸 데이트(최종) |
|---|---|---|---|
| ① 장면 정본 | 고정 카페 | 활동 장소(공연장) | 저녁 산책로(야경) |
| ② 대사 정책 | 선제 제안 금지 | 호감 표현 허용, 연인 선언·고백·다음 챕터 선제 제안 금지 | 호감 표현 자유, 고백 금지(사용자 전용) |
| ③ 고정 beat | 없음 | `SHOW_BEGINS` (variant 2종) | 없음 |
| ④ prerequisite 이벤트 | `CHARACTER_PREFERENCE_DISCLOSED:<ACTIVITY>` | `CHARACTER_AFFECTION_DISCLOSED` | `CHARACTER_VULNERABILITY_DISCLOSED` |
| ⑤ 터미널 액션 | `USER/PROPOSE:<ACTIVITY>` | `USER/CONFIRM_MUTUAL_INTEREST` | `USER/CONFESS` |
| ⑥ 정산 게이트 | blocker → ④ → 4/2 | blocker → phase → ④ → 4/2 | blocker → ④ → 5/3+자기공개 |
| ⑦ 전이 | → `ACQUAINTANCE`, next=첫 데이트 | → `FLIRTING`, next=썸 데이트 | → `DATING`, 메인 플로우 완료 |

공통 규칙은 세 챕터에서 동일하다.

- 사용자 주도 터미널 액션 → `RESOLVING` 전환·입력 동결 → assessment barrier
  (`assessedThroughTurn >= proposalTurn - 1`) → 결정론적 정산 → final writer는 확정 act만
  문장화한다.
- meaningful turn은 엔진 파생 정의(§9.1.2)를 그대로 사용한다.
- 최대 사용자 턴은 15이며, 15턴 무제안 경로는 terminal blocker가 있으면 FAIL, 그 외에는
  `HOLD_NO_USER_PROPOSAL`이다.
- terminal blocker 집합은 전 챕터 공통이며 항상 최우선이다.
- proposal 발화 자체는 relationship score나 meaningful turn을 추가하지 않는다.
- prerequisite 이벤트는 모두 캐릭터의 실제 대사에 근거한 evidence 이벤트다.

명명은 캐릭터·활동 중립으로 일반화한다. 캐릭터의 핵심 취향은 `coreActivity` 파라미터이며
뮤지컬은 한서윤 플로우의 인스턴스 값이다. 활동 선택 이벤트는
`ACTIVITY_OPTION_SELECTED:<candidateId>`, 고정 beat는 `FIXED_EVENT:<beatId>` + 엔진 variant
해석 규칙의 일반형으로 정의하고 `SHOW_BEGINS`는 그 인스턴스다.

코드 일반화는 챕터 2 runtime 구현 시점에 수행하며 선제 리팩토링은 금지한다. 그 시점의
리팩토링 대상: `FinalSettlementJudge` → 게이트 표를 데이터로 받는 판정기,
`FinalProposalRouter` → 터미널 액션 타입별 라우터 레지스트리, `TopicActivity` enum → 챕터
템플릿 등록 레지스트리, 프롬프트 컴파일러 → 챕터 템플릿 입력. 범용 챕터 DSL·플러그인
시스템·다중 캐릭터 저장 구조는 설계하지 않는다.

#### 챕터 2·3 초기 계약

아래 계약은 초기 계약이며 챕터 1과 같은 live 검증으로 임계값·턴 번호를 조정할 수 있다.

##### 챕터 2 — FIRST_DATE_MUSICAL (ACQUAINTANCE → FLIRTING)

작품은 장소와 같은 저작 콘텐츠 자산이다. 챕터 템플릿에 후보 2~3개를
`candidateId, 제목, 정본 사실(한 줄 줄거리·분위기·감상 포인트), isDefault` 형태로 저작하고,
writer·assessor 프롬프트에는 후보의 정본 사실만 공급해 공연 전 선택 대화와 공연 후 감상
대화를 ground한다. 후보 목록 밖 작품 발화는 선택 이벤트가 되지 않으며 캐릭터가 저작
경로로 유도한다.

작품 선택은 터미널 액션이 아니므로 동기 라우터를 쓰지 않는다. assessor가
`ACTIVITY_OPTION_SELECTED:<candidateId>` topic event 후보로 감지하고(actor=USER, evidence는
현재 사용자 발화의 정확한 부분문자열 — 직접 지명 또는 캐릭터 제안에 대한 명시적 동의),
엔진이 candidateId를 후보 목록과 대조해 검증·기록한다. 선택 여부는 정산 게이트에 들어가지
않는다.

고정 beat `SHOW_BEGINS`는 5번째 사용자 턴에 대한 캐릭터 응답이다. 공연 전 phase는 사용자
턴 1~5, 공연 후 phase는 사용자 턴 6~15다. beat 해석은 응답 5 생성 직전에 엔진이
결정론적으로 확정한다: project된 `ACTIVITY_OPTION_SELECTED`가 있으면
variant=`WITH_SELECTION`, 없으면 variant=`DEFAULT_PICK`과 기본 후보다. 선택 인정 구간은
사용자 턴 1~4이며 늦게 project된 선택은 소급 변경하지 않는다. `DEFAULT_PICK`은 실패 상태가
아니라 저작된 beat다 — 캐릭터가 기본 후보를 자기 취향으로 자연화해 직접 고르고 입장을
이끈다. beat 대사는 일반 턴 지시 대신 엔진이 pin한 `[SHOW_BEGINS_TURN: <variant>]` 블록과
todaysActivity 정본 사실로 생성하며(장면 사실이므로 writer 비입력 계약과 충돌 없음), 작품명
포함·시작 표현 존재·`DEFAULT_PICK`에서 선택 재질문 금지를 guard로 검증하고 위반 시 1회
repair한다.

대사 정책: 캐릭터의 선제 호감 표현을 허용한다. 단 연인 관계 선언, 고백, 독점·영원 표현,
다음 챕터 선제 제안은 금지한다. prerequisite 이벤트 `CHARACTER_AFFECTION_DISCLOSED`는
캐릭터가 실제 대사에서 사용자를 향한 호감을 표현했을 때만 성립하며 단순 친절·감상 표현으로는
성립하지 않는다. 터미널 액션 `USER/CONFIRM_MUTUAL_INTEREST`의 최소 의미 조건은 상대를 향한
현재의 명시적 호감 + 관계 진전 의사이며, 질문·추측·작품 칭찬만으로는 트리거하지 않는다.

```text
terminal blocker 존재                        → FAIL / DECLINE
공연 전 phase(proposalTurn <= 5)의 proposal   → HOLD / DEFER (HOLD_BEFORE_SHOW)
CHARACTER_AFFECTION_DISCLOSED 없음            → FAIL / DECLINE
positive meaningful < 4 OR distinct < 2       → HOLD / DEFER
그 외                                         → PASS / ACCEPT
```

PASS completion은 `USER/CONFIRM_MUTUAL_INTEREST`, `CHARACTER/ACCEPT`,
`MUTUAL_INTEREST_CONFIRMED`, `ADVANCE_TO_NEXT_CHAPTER / targetStage=FLIRTING /
nextChapterId=SOME_DATE_EVENING_WALK` 순서로 기록한다. settlement reason code는
`PASS_USER_CONFIRMATION`, `PASS_AFFECTION_DISCLOSED`, `PASS_RELATIONSHIP_READINESS_MET`,
`PASS_EVIDENCE_DIVERSITY_MET`, `HOLD_BEFORE_SHOW`, `HOLD_RELATIONSHIP_READINESS_UNMET`,
`HOLD_NO_USER_PROPOSAL`, `FAIL_TERMINAL_BLOCKER`, `FAIL_AFFECTION_NOT_DISCLOSED`다.

##### 챕터 3 — SOME_DATE_EVENING_WALK (FLIRTING → DATING, 최종 챕터)

장면은 저녁 산책로(야경)이며 고정 beat는 없다. 캐릭터의 호감 표현은 FLIRTING 온도로
자유이고 취약성 자기 공개를 허용·권장한다. 고백은 캐릭터 금지 — 사용자 전용이며, 캐릭터가
먼저 연인 관계를 요청하는 대사는 validation failure다.

prerequisite 이벤트 `CHARACTER_VULNERABILITY_DISCLOSED`는 캐릭터가 약점·두려움·진심을 실제
대사로 공개했을 때만 성립한다. readiness는 positive meaningful turns >= 5 AND distinct
positive reasons >= 3 AND 그 안에 `THOUGHTFUL_SELF_DISCLOSURE` 포함으로 강화한다(새 reason
code 없음). 터미널 액션 `USER/CONFESS`의 최소 의미 조건은 현재 상대를 향한 명시적
사랑/연인 관계 의사이며, 호감 언급이나 미래 희망만으로는 트리거하지 않는다.

```text
terminal blocker 존재                         → FAIL / DECLINE
CHARACTER_VULNERABILITY_DISCLOSED 없음         → FAIL / DECLINE
meaningful < 5 OR distinct < 3
  OR THOUGHTFUL_SELF_DISCLOSURE 미포함         → HOLD / DEFER
그 외                                          → PASS / ACCEPT
```

PASS completion은 `USER/CONFESS`, `CHARACTER/ACCEPT`, `RELATIONSHIP_CONFIRMED`,
`targetStage=DATING`(메인 플로우 완료, 자유 대화 해금 조건 충족) 순서로 기록한다.
settlement reason code는 `PASS_USER_CONFESSION`, `PASS_VULNERABILITY_DISCLOSED`,
`PASS_RELATIONSHIP_READINESS_MET`, `PASS_EVIDENCE_DIVERSITY_MET`,
`HOLD_RELATIONSHIP_READINESS_UNMET`, `HOLD_NO_USER_PROPOSAL`, `FAIL_TERMINAL_BLOCKER`,
`FAIL_VULNERABILITY_NOT_DISCLOSED`다.
~~~

- [ ] **Step 4: §23 확정 마커 추가**

anchor: `19. `[확정 v0.16]` settlement의 최종 캐릭터 행동은` 으로 시작하는 항목(§23 "Core C0에서 확정" 목록의 마지막 항목, `... 최대 턴으로 종료된 경우다.`로 끝남). 그 **바로 뒤**에 새 항목을 추가한다:

```text
20. `[확정 v0.18]` 챕터 2·3 초기 계약과 챕터 계약 공통 골격(7-슬롯)을 확정한다. 챕터 2는 캐릭터 호감 표현을 허용하되 정산 트리거는 사용자의 명시적 발화이고, 챕터 3의 고백은 사용자 전용이다. 작품 선택은 저작 후보 목록 안의 assessor 이벤트이며 `SHOW_BEGINS`는 고정 턴에 variant로 발생하고 미선택 시 결정론적 기본 후보를 쓴다. 코드 일반화는 챕터 2 runtime 구현 시점에 수행한다.
```

- [ ] **Step 5: "Core GO 이후 확정" 2항 주석**

```text
# 변경 전
2. 세 챕터의 장소, 15~20턴 예산과 hard event 위치
# 변경 후
2. 세 챕터의 장소, 15~20턴 예산과 hard event 위치. `[초기값 v0.18]` 챕터 2·3의 장소, 15턴 예산, `SHOW_BEGINS` 위치는 초기 계약으로 정했고 live 검증으로 조정한다.
```

- [ ] **Step 6: 검증**

Run: `grep -n "Draft v0.18" docs/product/relationship-quest-character-chat-prd.md`
Expected: 3행 1건.

Run: `grep -c "챕터 계약 공통 골격\|챕터 2·3 초기 계약" docs/product/relationship-quest-character-chat-prd.md`
Expected: 3 (신설 제목 2행 + §23 신규 항목 1행).

Run: `grep -n "SOME_DATE_EVENING_WALK\|MUTUAL_INTEREST_CONFIRMED\|RELATIONSHIP_CONFIRMED" docs/product/relationship-quest-character-chat-prd.md | wc -l`
Expected: 5 이상 (표 2행 + 신설 소절 내 참조).

Run: `uv run pytest -q && uv run ruff check .`
Expected: 186 passed, All checks passed (문서 변경이므로 무회귀).

- [ ] **Step 7: Commit**

```bash
git add docs/product/relationship-quest-character-chat-prd.md
git commit -m "docs: PRD v0.18 - chapter 2/3 initial contracts and chapter skeleton

Co-Authored-By: Claude Fable 5 <noreply@anthropic.com>"
```

---

## 후속 (이 계획 범위 밖)

- 하위 프로젝트 2: 챕터 2·3 Golden 시나리오 저작 + 작품 후보 자산 내용 확정 (별도 브레인스토밍/스펙, 참고 docx 카드 매핑 포함).
- SDD 개정과 ch2 runtime 구현(§5.2 리팩토링 가이드 적용)은 시나리오 저작 이후.
