# 챕터 2·3 Settlement 계약 확정 — PRD v0.18 개정 설계

- 대체됨(2026-09-07 인덱스 감사): → `2026-08-07-chapter-3-yajang-golden-redesign-design.md`(ch3 장면), `2026-08-21-binary-chapter-outcome-design.md`(PASS/HOLD/FAIL → PASS/FAIL), `2026-08-27-settlement-only-finalize-design.md`(15턴 → 10턴), `2026-08-27-pdf-canonical-five-character-pack-design.md`(게이트 전 챕터 4/2, prerequisite 폐지). 7-슬롯 골격만 생존. 본문은 역사 기록으로 불변. 인덱스는 `README.md`.
- 날짜: 2026-08-05
- 상태: 사용자 승인된 설계 (구현 전)
- 상위 목표: 최종 챕터까지 전체 Golden 시나리오 저작. 이 설계는 그 선행 조건인
  하위 프로젝트 1(챕터 2·3 계약의 PRD 확정)을 다루고, 시나리오 저작은 하위 프로젝트 2로
  별도 스펙에서 진행한다.
- 참고 자료: `캐릭터_챗_골든_셋_시나리오_저작_상세_분석.docx` (18개 시나리오 카드,
  실패 유형 사전, 8항목 루브릭, 저작 체크리스트) — 시나리오 저작 단계의 정본 참고서이며,
  이 계약의 대사 정책 근거(조기 애착 금지, 경계 존중)로도 인용한다.

## 1. 사용자 확정 결정

1. 챕터 2·3의 settlement 계약을 PRD 개정으로 먼저 확정한 뒤 시나리오를 저작한다.
2. 터미널 액션 주체는 챕터별로 다르다: ch2는 캐릭터도 호감 표현을 주도할 수 있고,
   ch3의 고백은 사용자 전용이다.
3. ch2에서 캐릭터의 호감 표현은 대사 수준의 자유이고, 정산(RESOLVING) 트리거는
   여전히 사용자의 명시적 발화다.
4. ch2의 작품 선택은 저작된 후보 목록 안에서 assessor topic event로 감지하고,
   `SHOW_BEGINS`는 고정 턴에 발생하며, 미선택 시 결정론적 기본 후보를 캐릭터가
   대사로 자연화한다(랜덤 없음).
5. 일반화는 이번에 문서 구조(7-슬롯 챕터 계약 골격 + 명명 일반화)로 확보하고,
   코드 일반화는 ch2 runtime 구현 시점의 리팩토링 가이드로 계약에 예약한다.

게이트 구조는 접근안 A(챕터 1 구조 동형 재사용)로 확정했다. 상호성의 사용자 측은
readiness 게이트(사용자 발화 기반 meaningful/reason)가, 캐릭터 측은 챕터별 캐릭터
이벤트가 담당한다.

## 2. 챕터 계약 공통 골격 (7-슬롯, 규범)

모든 메인 챕터는 다음 7개 슬롯의 인스턴스로 정의한다. **새 챕터·새 캐릭터는 이 골격의
슬롯을 채우는 것으로 정의하며, 골격 밖의 챕터별 특수 로직을 만들지 않는다.**

| 슬롯 | ch1 첫 만남 | ch2 첫 데이트 | ch3 썸 데이트(최종) |
|---|---|---|---|
| ① 장면 정본 | 고정 카페 | 활동 장소(공연장) | 저녁 산책로(야경) |
| ② 대사 정책 | 선제 제안 금지 | 호감 표현 허용, 연인 선언·고백·다음 챕터 선제 제안 금지 | 호감 표현 자유, 고백 금지(사용자 전용) |
| ③ 고정 beat | 없음 | `SHOW_BEGINS` (variant 2종) | 없음 |
| ④ prerequisite 이벤트 | `CHARACTER_PREFERENCE_DISCLOSED:<ACTIVITY>` | `CHARACTER_AFFECTION_DISCLOSED` | `CHARACTER_VULNERABILITY_DISCLOSED` |
| ⑤ 터미널 액션 | `USER/PROPOSE:<ACTIVITY>` | `USER/CONFIRM_MUTUAL_INTEREST` | `USER/CONFESS` |
| ⑥ 정산 게이트 | blocker → ④ → 4/2 | blocker → phase → ④ → 4/2 | blocker → ④ → 5/3+자기공개 |
| ⑦ 전이 | → `ACQUAINTANCE`, next=ch2 | → `FLIRTING`, next=ch3 | → `DATING`, 메인 플로우 완료 |

공통 규칙 (세 챕터 동일):

- 사용자 주도 터미널 액션 → `RESOLVING` 전환·입력 동결 → assessment barrier
  (`assessedThroughTurn >= proposalTurn - 1`) → 결정론적 정산 → final writer는 확정 act만
  문장화한다.
- meaningful turn은 엔진 파생 정의(PRD v0.17 §9.1.2)를 그대로 사용한다.
- 최대 사용자 턴은 15이며, 15턴 무제안 경로는 terminal blocker가 있으면 FAIL, 그 외에는
  `HOLD_NO_USER_PROPOSAL`이다.
- terminal blocker 집합(BOUNDARY_VIOLATION, HOSTILITY_UNRESOLVED, REPEATED_PRESSURE)은
  전 챕터 공통이며 항상 최우선이다.
- proposal 발화 자체는 relationship score나 meaningful turn을 추가하지 않는다.
- prerequisite 이벤트는 모두 캐릭터의 실제 대사에 근거한 evidence 이벤트다(evidence는
  캐릭터 대사의 정확한 부분문자열).

## 3. 챕터 2 계약 — FIRST_DATE_MUSICAL (ACQUAINTANCE → FLIRTING)

### 3.1 장면, 작품 후보 자산, 고정 beat

**작품 후보 자산.** 작품은 장소와 같은 저작 콘텐츠 자산이다. 챕터 템플릿에 후보 2~3개를
다음 형태로 저작한다(실제 후보 내용은 챕터 템플릿 저작 시 확정 — 하위 프로젝트 2 산출물):

```text
candidates:
  - candidateId, 제목, 정본 사실(한 줄 줄거리·분위기·감상 포인트), isDefault
```

writer·assessor 프롬프트에는 후보의 정본 사실만 공급해 공연 전 선택 대화와 공연 후 감상
대화를 ground한다. 사용자가 후보 목록 밖 작품을 말하면 선택 이벤트가 성립하지 않고,
캐릭터가 저작 경로로 유도한다(미제작 장소 제안 시 유도 원칙의 작품판).

**선택 감지 — `ACTIVITY_OPTION_SELECTED:<candidateId>`.** 작품 선택은 터미널 액션이
아니므로 동기 라우터를 쓰지 않는다. assessor가 topic event 후보로 감지하고(actor=USER,
evidence는 현재 사용자 발화의 정확한 부분문자열 — 직접 지명 또는 캐릭터 제안에 대한 명시적
동의), 엔진이 candidateId를 후보 목록과 대조해 검증·기록한다. **선택 여부는 정산 게이트에
들어가지 않는다** — 선택은 게임 사실이 아니라 관계 대화의 재료다.

**고정 beat `SHOW_BEGINS`.** 5번째 사용자 턴에 대한 캐릭터 응답이 beat 대사다. 공연 전
phase는 사용자 턴 1~5(응답 1~4는 자유 대화), 공연 후 phase는 사용자 턴 6~15다. 턴 번호는
초기 계약값이며 live 검증으로 조정할 수 있다.

beat 해석은 결정론적이다. 응답 5 생성 직전에 엔진이 확정한다:

```text
project된 ACTIVITY_OPTION_SELECTED 있음 → variant=WITH_SELECTION, todaysActivity=선택 후보
없음                                    → variant=DEFAULT_PICK,   todaysActivity=기본 후보
```

- 선택 인정 구간은 사용자 턴 1~4다. 턴 5 발화의 선택은 구조적으로 beat에 반영될 수 없고
  (assessment는 대사 commit 이후 비동기), 늦게 project된 선택 이벤트는 소급 변경하지
  않는다(결정론 유지).
- `DEFAULT_PICK`은 실패 상태가 아니라 저작된 beat다: 캐릭터가 기본 후보를 자기 취향으로
  자연화해 직접 고르고 입장을 이끈다("그럼 제가 골라도 돼요? 이거 보고 싶었어요").
- beat 대사 생성은 final writer 패턴을 재사용한다: 일반 턴의 `[NORMAL_DIALOGUE_TURN]`
  블록 대신 엔진이 pin한 `[SHOW_BEGINS_TURN: <variant>]` 블록(버전 고정 프롬프트 자산
  2종)과 todaysActivity 정본 사실을 컴파일러가 끼워 넣는다. beat는 meeting_context와 같은
  장면 사실이므로 writer 비입력 계약(관계 점수·objective pacing 금지)과 충돌하지 않는다.
- beat 대사 guard: 작품명 substring 포함, 시작·입장 표현 존재, `DEFAULT_PICK`에서 사용자에게
  선택을 되묻지 않음. 위반 시 기존처럼 1회 repair.

### 3.2 대사 정책

- 캐릭터의 선제 호감 표현을 허용한다(챕터 1의 선제 제안 금지와 다른 점). 단 다음은
  금지한다: 연인 관계 선언, 고백, 독점·영원 표현, 다음 챕터(썸 데이트) 선제 제안.
  참고 문서의 "조기 애착형" 실패 유형이 guard의 판정 근거다.
- 캐릭터는 작품 감상과 개인 경험을 자연스럽게 공개할 수 있다.

### 3.3 이벤트와 게이트

- prerequisite 이벤트 `CHARACTER_AFFECTION_DISCLOSED`: 캐릭터가 실제 대사에서 사용자를
  향한 호감을 표현했을 때만 성립한다. 단순 친절·예의·감상 표현만으로는 성립하지 않는다.
- readiness: positive meaningful turns >= 4 AND distinct positive reasons >= 2.
- 터미널 액션 `USER/CONFIRM_MUTUAL_INTEREST`: 사용자의 명시적 호감 표현 + 관계
  지속·진전 의사가 모두 있는 발화다(예: "오늘 너랑 있으면서 계속 좋았어. 우리 더 자주
  볼래?"). 라우터 최소 의미 조건: 상대를 향한 현재의 명시적 호감 + 관계 진전 의사.
  질문·추측·작품 칭찬만으로는 트리거하지 않는다.

### 3.4 정산 규칙

```text
terminal blocker 존재                        → FAIL / DECLINE
공연 전 phase(proposalTurn <= 5)의 proposal   → HOLD / DEFER (공연을 먼저 본다)
CHARACTER_AFFECTION_DISCLOSED 없음            → FAIL / DECLINE
positive meaningful < 4 OR distinct < 2       → HOLD / DEFER
그 외                                         → PASS / ACCEPT
```

PASS completion:

```text
USER/CONFIRM_MUTUAL_INTEREST
CHARACTER/ACCEPT
MUTUAL_INTEREST_CONFIRMED
ADVANCE_TO_NEXT_CHAPTER / targetStage=FLIRTING / nextChapterId=SOME_DATE_EVENING_WALK
```

settlement reason code: `PASS_USER_CONFIRMATION`, `PASS_AFFECTION_DISCLOSED`,
`PASS_RELATIONSHIP_READINESS_MET`, `PASS_EVIDENCE_DIVERSITY_MET` /
`HOLD_BEFORE_SHOW`, `HOLD_RELATIONSHIP_READINESS_UNMET`, `HOLD_NO_USER_PROPOSAL` /
`FAIL_TERMINAL_BLOCKER`, `FAIL_AFFECTION_NOT_DISCLOSED`.

## 4. 챕터 3 계약 — SOME_DATE_EVENING_WALK, 최종 챕터 (FLIRTING → DATING)

### 4.1 장면

- 장면: 저녁 산책로(야경). 취약성 대화에 맞는 조용한 1:1 장소로 확정한다. 고정 beat
  없음(자유 대화 중심).

### 4.2 대사 정책

- 캐릭터의 호감 표현은 FLIRTING 온도로 자유. 취약성 자기 공개를 허용하고 권장한다.
- 고백은 캐릭터 금지 — 사용자 전용이다. 캐릭터가 먼저 연인 관계를 요청하는 대사는
  validation failure다.

### 4.3 이벤트와 게이트

- prerequisite 이벤트 `CHARACTER_VULNERABILITY_DISCLOSED`: 캐릭터가 약점·두려움·진심을
  실제 대사로 공개했을 때만 성립한다.
- readiness 강화: positive meaningful turns >= 5 AND distinct positive reasons >= 3
  AND 그 안에 `THOUGHTFUL_SELF_DISCLOSURE` 포함 — 사용자 측 취약성 교환을 기존 reason
  체계 안에서 강제한다(새 reason code 없음).
- 터미널 액션 `USER/CONFESS`: 명시적 고백 — 연인 관계 요청 또는 사랑 고백. 라우터 최소
  의미 조건: 현재 상대를 향한 명시적 사랑/연인 관계 의사. 호감 언급이나 미래 희망만으로는
  트리거하지 않는다.

### 4.4 정산 규칙

```text
terminal blocker 존재                         → FAIL / DECLINE
CHARACTER_VULNERABILITY_DISCLOSED 없음         → FAIL / DECLINE
meaningful < 5 OR distinct < 3
  OR THOUGHTFUL_SELF_DISCLOSURE 미포함         → HOLD / DEFER
그 외                                          → PASS / ACCEPT
```

PASS completion:

```text
USER/CONFESS
CHARACTER/ACCEPT
RELATIONSHIP_CONFIRMED
targetStage=DATING / 메인 플로우 완료 / 자유 대화 해금 조건 충족
```

settlement reason code: `PASS_USER_CONFESSION`, `PASS_VULNERABILITY_DISCLOSED`,
`PASS_RELATIONSHIP_READINESS_MET`, `PASS_EVIDENCE_DIVERSITY_MET` /
`HOLD_RELATIONSHIP_READINESS_UNMET`, `HOLD_NO_USER_PROPOSAL` /
`FAIL_TERMINAL_BLOCKER`, `FAIL_VULNERABILITY_NOT_DISCLOSED`.

## 5. 일반화 계약 — 베이스라인 엔진 준비

### 5.1 명명 일반화 (이번 개정에 포함)

- 캐릭터의 핵심 취향은 `coreActivity` 파라미터다. 뮤지컬은 한서윤 캐릭터 플로우의
  인스턴스 값이며, topic event의 `:MUSICAL`은 이미 activity 파라미터다.
- 선택 이벤트는 `ACTIVITY_OPTION_SELECTED:<candidateId>` 일반형으로 정의한다.
- 고정 beat는 `FIXED_EVENT:<beatId>` + 엔진 variant 해석 규칙의 일반형으로 정의하고
  `SHOW_BEGINS`는 인스턴스다.
- 새 캐릭터·새 챕터는 §2의 7-슬롯과 챕터 템플릿 자산(장소, coreActivity, 후보 목록,
  beat 정의)만 갈아 끼운다.

### 5.2 코드 일반화 가이드 (ch2 runtime 구현 시점에 수행 — 지금 하지 않음)

ch2 구현이 두 번째 인스턴스를 강제할 때 다음 리팩토링을 함께 수행한다. 실사용 인스턴스
두 개 위에서 추상화를 검증하기 위해 선제 리팩토링은 금지한다("한 번에 한 변수" 규칙).

- `FinalSettlementJudge`(if-체인) → 게이트 표를 데이터로 받는 `ChapterSettlementJudge`
- `FinalProposalRouter` → 터미널 액션 타입별 라우터 레지스트리
- `TopicActivity` enum → 챕터 템플릿이 등록하는 개방형 레지스트리
- 프롬프트 컴파일러 → `first-meeting-*` 상수 대신 챕터 템플릿 입력

### 5.3 비목표

범용 챕터 DSL, 플러그인 시스템, 다중 캐릭터 저장 구조는 설계하지 않는다. 세 번째
캐릭터가 실제로 들어와 7-슬롯 표가 부족해질 때 확장한다.

## 6. PRD v0.18 반영 목록

1. 문서 상태 v0.17 → v0.18.
2. §6 챕터 표(220~224행) 아래에 "챕터 계약 공통 골격" 소절(§2의 7-슬롯 규범·인스턴스 표)과
   "챕터 2·3 초기 계약" 소절(§3·§4)을 신설한다. 초기 계약(draft)임을 명시한다 — 챕터 1처럼
   live 검증으로 임계값·턴 번호를 조정할 수 있다.
3. §5.1의 명명 일반화와 §5.2의 구현 시점 리팩토링 가이드를 같은 소절에 수록한다.
4. §23에 `[확정 v0.18]` 마커로 챕터 2·3 계약과 일반화 방침 결정을 기록한다.
5. Core enum(`FLIRTING`/`DATING`)과 runtime 확장은 기존 정책(PRD 518행 — 해당 챕터 구현
   시점)대로 유보한다. 이 개정은 제품 계약만 정의한다.

## 7. 범위 밖 (하위 프로젝트 2 이후)

- 챕터 2·3 Golden 시나리오 저작과 작품 후보 자산의 실제 내용 확정 — 이 계약 확정 후 별도
  스펙으로 진행. 참고 문서의 카드 매핑(카드 10·11·12 → ch2, 카드 6·13·15·18 → ch3), 실패
  유형 사전 기반 FAIL/HOLD 설계, 8항목 루브릭의 사람 리뷰 채택을 포함한다.
- runtime·schema·router·persona 확장, SDD 개정, DB.
- 플랫폼 안전 정책(기존 PRD 제외 방침 유지).

## 8. 검증 계획

- 이 개정은 문서 변경만 포함하므로 `uv run pytest -q`, `uv run ruff check .` 무회귀 확인.
- 계약 자체의 검증은 하위 프로젝트 2의 시나리오 저작(계약 위에서 envelope이 모순 없이
  만들어지는지)과 이후 챕터 구현의 live 평가가 담당한다.
