# SDD 08 — 챕터 3 야장(SOME_DATE_YAJANG) Runtime

- 문서 상태: Draft v1.1 — 2026-08-16 hex 패키지 정렬 반영(식별자 현행화, 설계 의미 불변)
- 기준일: 2026-08-07
- 개정: 2026-08-16 — `SplitChapterRuntime→ChapterRuntime`. 대응표는
  `docs/superpowers/specs/2026-08-15-hexagonal-package-alignment-design.md` §16
- 상위 문서: PRD Draft v0.20 §챕터 3, SDD 07(챕터 계약 일반화 — 공유 메커니즘의 정본)
- 설계 정본: `docs/superpowers/specs/2026-08-07-chapter-3-yajang-golden-redesign-design.md`
- 구현 계획: `docs/superpowers/plans/2026-08-07-chapter-3-yajang-runtime.md`
- 구현 상태: 브랜치 `worktree-agent-a628362c4a19f2c89`(base `2846068`, 8커밋)에서 완료,
  main 병합 대기. 검증: 391 passed / ruff clean (리뷰어 독립 재현).

이 문서는 SDD 07이 정의한 공유 메커니즘(계약 인터프리터, 정산 판사, split runtime,
프롬프트 컴파일러 정책 분기)을 반복 기술하지 않는다. 챕터 3이 채운 슬롯 값과, 이번
사이클이 도입한 일반화 2건·신규 요소 3건만 기술한다.

## 1. 계약 슬롯 (`some_date_contract()`)

| 슬롯 | 값 |
|---|---|
| 식별 | `SOME_DATE_YAJANG` / `YAJANG_SOME_DATE` / policy `some-date-v1` |
| 단계 | `FLIRTING`(진입 55/50/55/50) → `DATING`, turn_limit 15 |
| 터미널 액션 | `USER_CONFESS` (사용자 전용 고백) |
| beat | 없음. phase gate 없음 |
| prerequisite | `CHARACTER/VULNERABILITY_DISCLOSED` (kind-only 매치, activity 없음) → 미충족 `FAIL_VULNERABILITY_NOT_DISCLOSED` |
| readiness | 5 meaningful / 3 distinct + `required_reason_code="THOUGHTFUL_SELF_DISCLOSURE"` (기존 GateTable 슬롯 — 첫 사용) |
| blockers | BOUNDARY_VIOLATION · HOSTILITY_UNRESOLVED · REPEATED_PRESSURE |
| PASS | act `ACCEPT`, codes 4종(PRD §챕터 3), completion `USER/CONFESS → CHARACTER/ACCEPT → RELATIONSHIP_CONFIRMED`, next_chapter 없음(최종) |
| 버전 | `some-date-settlement-rules-v1` / `some-date-success-metrics-v1` |

`Stage.DATING`은 이번에 enum에 추가됐다 — 어떤 챕터도 DATING에서 *시작*하지 않으므로
persona ByStage 블록·대사 정책이 이 값에 keyed되지 않는다(고백 PASS의 목적지 이름일 뿐).
챕터 2의 `next_chapter_id`는 `SOME_DATE_YAJANG`으로 개정됐다.

## 2. 이번 사이클의 일반화 2건 (ch3 선결 항목 해소)

1. **turn-limit 단일 소스화**: `ChapterRuntime`의 턴 한도 검사 5곳이 레거시
   `snapshot.template.turn_limit` 대신 `snapshot.contract.turn_limit`을 읽는다(SDD 07
   §13 item 4 해소). `template` 필드는 identity 용도로만 남는다.
2. **정산 metrics 필드 일반화**: `FinalSettlementMetrics.musical_preference_disclosed`
   → `prerequisite_disclosed`(SDD 07 §13 item 7 해소). **wire는 불변**: JSON artifact
   키(`musicalPreferenceDisclosed`)와 settlement digest 해시 페이로드의
   `"musical_preference_disclosed"` 키는 구명을 유지한다 — digest 키를 바꾸면 과거
   run의 정산 digest 비교가 조용히 전부 무효화되기 때문이다(구현 중 발견). 두 키의
   개명은 P3 영속화 스키마 버전과 함께 간다. 따라서 챕터별 rule set version 문자열도
   bump하지 않았다(메모리의 "version bump 동반" 가정은 wire 개명 전제였음).

## 3. 신규 요소 3건

1. **`TopicEventKind.VULNERABILITY_DISCLOSED`**: CHARACTER 전용. engine·wire validator
   변경 0줄 — 기존 "OPTION_SELECTED 외 kind = CHARACTER + characterDialogue grounding +
   candidateId null" 분기가 그대로 적용된다(설계 검증 성공). ch1/ch2 provider 스키마의
   kind enum이 자동으로 한 값 넓어지는 것은 AFFECTION 추가 때와 같은 허용 확장이다.
2. **`ConfessRouter`(`some-date-confess-router-v1`)**: 두 신호 동시 요구 — 1인칭 현재
   호감(`좋아해요|마음 있어요|…`) AND 연인 관계 요청(`사귀|사귈|연인(으로|이고|이 되|하고)`).
   `USER_CONFESS`로 레지스트리 등록. v0.2.0 전수 정밀도: terminal 11/11 FINAL,
   비terminal 126/126 NORMAL. 잔여 리스크("사람 사귀는 게 어려워요" + 호감 동시 발화)는
   dataset에 없어 좁히지 않고 docstring에 기록했다(정밀도 우선 원칙). 레지스트리에는
   "모든 TerminalActionType은 라우터를 가진다" 테스트가 추가돼 향후 액션 추가 시 라우터
   누락이 컴파일 게이트가 된다.
3. **`some-date-v1` 프롬프트 계약 3종**: `some-date-{dialogue-writer,turn-assessor,
   final-dialogue-writer}-v1`. 대사 정책: 야장 장면 고정, 캐릭터 선제 고백·연인 선언
   금지, **취기 절제·술 강권 금지**(PRD v0.20). assessor는 태생부터 near-output 행렬 +
   ch2 v2의 무변화 규율 2줄 + `CHARACTER/VULNERABILITY_DISCLOSED` TOPIC_EVIDENCE 규칙을
   포함한 단일 wire다(ctor 노브 없음). response schema는 기본 `turn-assessment-v1`
   (OPTION_SELECTED 없는 챕터라 candidateId 불요). 일반 턴 guard는
   `future_signal_required=True` 경로가 자동 적용된다 — 관통 테스트가 두 guard 모드가
   실제로 갈리는 문장("오늘은 같이 밥 먹어요": ch1 거부/ch3 허용)으로 이를 고정한다.

## 4. Loader와 replay

`some_date_golden_loader.py`는 ch2 loader 패턴이다: contract pin(chapterId/sceneKey),
expectation 11필드(beat 필드 없음, `requiresVulnerabilityDisclosed`/
`requiresThoughtfulSelfDisclosureReason` 포함), `FAIL_TERMINAL_BLOCKER` ⇔
`requiredTerminalBlockers` 상호 함의, manifest hash.

`tests/test_some_date_replay.py`는 ch2 replay보다 커버리지가 넓다: beat이 없는 대신
스크립트된 `TurnAssessment` 주입으로 **12개 시나리오의 라벨 outcome을 전부 재현**하고
게이트를 각각 격리한다(count·diversity·required reason·prerequisite·blocker). 주입은
라벨의 재현 fixture이지 live assessor 행동의 예측이 아니다(모듈 docstring 명시).
저작 관련 발견 1건: novelty decay(5턴 창) 때문에 동일 reason 반복은 붙여 쓰면 delta 0으로
집계에서 빠진다 — hold_08의 RESPECTFUL_CURIOSITY 4건은 3/5/7/9턴으로 간격을 뒀다. 반복
기반 시나리오 저작 시 준수할 규칙이다.

## 5. 알려진 제한

1. **live 미검증**: 이 SDD의 전 범위는 stub/replay다. live runner·CLI·Langfuse mirror
   (`some-date-v1` 3종)는 별도 승인 Phase 몫이며, ch2 Phase D 절차(§dry-run·call budget·
   smoke→전체)를 따른다.
2. replay의 assessment 주입은 저작자 해석이다 — live에서 assessor의 실제 분류가
   경계(특히 hold_07/08)에서 다를 수 있음은 ch2 전례와 동일한 관측 항목이다.
3. `ConfessRouter` recall은 v1이다(생략·대명사·간접 고백 미포착). Golden 없이 넓히지
   않는다.
4. digest·artifact 키의 구명 유지(§2-2)는 세 챕터가 ch1 이름으로 직렬화됨을 뜻한다 —
   P3에서 스키마 버전과 함께 개명한다.
5. `DATING` 단계의 자유 대화 해금(PRD §관계 자유 대화)은 이 SDD 범위 밖이다.
