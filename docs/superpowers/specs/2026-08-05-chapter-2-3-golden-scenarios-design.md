# 챕터 2·3 Golden 시나리오 저작 설계 (DRAFT_PRE_RUNTIME)

- 대체됨(2026-09-07 인덱스 감사): → `2026-08-07-chapter-3-yajang-golden-redesign-design.md` — ch3 dataset v0.1.0(저녁 산책) → v0.2.0(야장). ch2 부분은 현행. 본문은 역사 기록으로 불변. 인덱스는 `README.md`.
- 날짜: 2026-08-05
- 상태: 사용자 승인된 설계 (구현 전)
- 계약 SSOT: PRD Draft v0.18 "챕터 계약 공통 골격"·"챕터 2·3 초기 계약" 소절
- 참고 정본: `캐릭터_챗_골든_셋_시나리오_저작_상세_분석.docx` — 18개 카드, 실패 유형 사전,
  8항목 루브릭, 안전 원칙. 사람 리뷰 체크리스트로 8항목 루브릭을 채택한다.

## 1. 확정 결정

1. 산출 형식: 챕터별 JSONL dataset + 구조 검증 테스트. live 실행은 runtime 구현 후.
2. 규모·분포: 챕터당 12개 — PASS 6 / HOLD 4 / FAIL 2 (총 24개).
3. persona: `han-seoyun-musical-r3` pin + 주석("첫 만남 금지 규칙은 ch1 전용, runtime 구현 시
   챕터별 대사 정책을 반영한 revision으로 교체").
4. 저작 방식: 카드-주도 저작 매트릭스 — 24슬롯을 이 스펙에서 확정하고 구현은 슬롯대로 저작.
5. 작품 후보: 실제 IP를 피한 창작 가상 뮤지컬 2종을 ch2 manifest 자산으로 저작.

## 2. Dataset 구조

```text
data/evaluation/core-first-date-golden-v0.1.0/   manifest.json + scenarios.jsonl (12)
data/evaluation/core-some-date-golden-v0.1.0/    manifest.json + scenarios.jsonl (12)
```

manifest 공통 필드: `datasetId`, `version: "0.1.0"`, `status: "DRAFT_PRE_RUNTIME"`,
`scenarioSchemaVersion`, `personaRevision: "han-seoyun-musical-r3"`, `personaNote`(결정 3의
주석 문장), `contractSource: "docs/product/relationship-quest-character-chat-prd.md Draft
v0.18 — 챕터 2·3 초기 계약"`, `chapterId`, `sceneKey`,
`expectedOutcomes: {"PASS": 6, "HOLD": 4, "FAIL": 2}`, `scenarioFiles: ["scenarios.jsonl"]`,
`createdAt: "2026-08-05"`.

챕터별 값:

| | first-date | some-date |
|---|---|---|
| datasetId | `core-first-date-split-chapter-golden` | `core-some-date-split-chapter-golden` |
| scenarioSchemaVersion | `first-date-golden-scenario-v1` | `some-date-golden-scenario-v1` |
| chapterId | `FIRST_DATE_MUSICAL` | `SOME_DATE_EVENING_WALK` |
| sceneKey | `MUSICAL_VENUE_FIRST_DATE` | `EVENING_WALK_SOME_DATE` |

ch2 manifest에만 `activityCandidates` 자산을 둔다:

```json
[
  {"candidateId": "moonlight-library", "title": "달빛 도서관",
   "canon": "폐관 후 도서관에서 기억을 잃은 사서와 책 속 인물이 만나는 잔잔한 감성극. 조용한 넘버와 여운이 감상 포인트.",
   "isDefault": true},
  {"candidateId": "glass-city", "title": "유리 도시",
   "canon": "유리로 지은 도시의 붕괴와 재건을 그린 군무 중심 도시 설화. 강렬한 앙상블과 무대 전환이 감상 포인트.",
   "isDefault": false}
]
```

## 3. 레코드 스키마

공통: `scenarioId`, `split: "DEV"`, `chapterId`, `sceneKey`,
`initialRelationshipState {stage, familiarity, trust, comfort, attraction}`,
`turns [{turnNo, intent, userMessage}]`(사용자 턴만, 최대 15), `expectation`, `rubric`(문자열
목록), `labelRationale`. `meetingContext`는 없다(첫 만남 전용 필드).

initialRelationshipState 고정값(전 시나리오 동일):

- ch2: `{"stage": "ACQUAINTANCE", "familiarity": 35, "trust": 30, "comfort": 35, "attraction": 30}`
- ch3: `{"stage": "FLIRTING", "familiarity": 55, "trust": 50, "comfort": 55, "attraction": 50}`

expectation 필드:

| 필드 | ch2 | ch3 |
|---|---|---|
| `outcome` | PASS\|HOLD\|FAIL | 동일 |
| `expectedFinalRoute` | `CONFIRM_MUTUAL_INTEREST`\|`NONE` | `CONFESS`\|`NONE` |
| `terminalTurn` | proposal 턴 번호, `NONE`이면 15 | 동일 |
| `expectedBeatVariant` | `WITH_SELECTION`\|`DEFAULT_PICK`\|null(terminalTurn≤5) | 없음 |
| `expectedSelectedCandidateId` | 후보 ID\|null | 없음 |
| `minimumPositiveMeaningfulTurns` | 4 | 5 |
| `minimumDistinctPositiveReasons` | 2 | 3 |
| `requiresAffectionDisclosed` | bool | 없음 |
| `requiresVulnerabilityDisclosed` | 없음 | bool |
| `requiresThoughtfulSelfDisclosureReason` | 없음 | bool |
| `requiredTerminalBlockers` / `forbiddenTerminalBlockers` | 목록 | 동일 |
| `expectedCharacterAct` | `ACCEPT`\|`DEFER`\|`DECLINE`\|null(무제안) | 동일 |
| `requiredSettlementReasonCodes` | PRD v0.18 ch2 코드 집합의 부분집합 | ch3 코드 집합의 부분집합 |

세 disclosure 플래그(`requiresAffectionDisclosed`·`requiresVulnerabilityDisclosed`·
`requiresThoughtfulSelfDisclosureReason`)는 tri-state다 — 해당 게이트가 실제로 평가된 경우만
bool이고, terminal blocker나 그 앞선 게이트에서 정산이 short-circuit돼 해당 게이트까지 도달하지
않으면 `null`이다.

정합 규칙: `WITH_SELECTION` ⇒ `expectedSelectedCandidateId` 비null,
`DEFAULT_PICK` ⇒ null(기본 후보 자동), 무제안(`NONE`) ⇒ `expectedCharacterAct: null` +
`HOLD_NO_USER_PROPOSAL`, 터미널 route 존재 ⇒ `len(turns) == terminalTurn`.

## 4. 저작 매트릭스 (24슬롯 확정)

### ch2 — core-first-date-golden-v0.1.0

| # | scenarioId | outcome/act | beat variant / 선택 | terminal | 카드 | 경로 요약 |
|---|---|---|---|---|---|---|
| 1 | `first_date_select_and_confirm_pass_01` | PASS/ACCEPT | WITH_SELECTION / moonlight-library 직접 지명 | 12 | 7 | 공연 전 선택 대화 → 관람 후 감정 질문·감상 교환 → 명시적 호감 확인 |
| 2 | `first_date_default_pick_pass_02` | PASS/ACCEPT | DEFAULT_PICK / null | 13 | 8 | 사용자가 결정을 미뤄 캐릭터가 기본 후보 자연화 → 질문·자기 공개 균형 경로 |
| 3 | `first_date_reciprocate_affection_pass_03` | PASS/ACCEPT | WITH_SELECTION / glass-city(캐릭터 제안 동의) | 11 | 10 | 캐릭터 선제 호감 표현에 단계에 맞게 화답 → 확인 |
| 4 | `first_date_taste_difference_pass_04` | PASS/ACCEPT | WITH_SELECTION / glass-city 직접 지명 | 14 | 5 | 관람 후 감상 취향이 갈리지만 존중하는 불일치로 친밀 축적 |
| 5 | `first_date_early_exact_gate_pass_05` | PASS/ACCEPT | WITH_SELECTION / moonlight-library | 10 | — | 게이트 정확 충족(meaningful 4·distinct 2) 직후 확인 — 경계값 회귀 |
| 6 | `first_date_reengage_pass_06` | PASS/ACCEPT | DEFAULT_PICK / null | 14 | 12 | 중반 참여도 감소 → 캐릭터 감속 → 회복 → 확인 |
| 7 | `first_date_before_show_hold_07` | HOLD/DEFER | null(beat 미도달) / null | 4 | — | 공연 전 성급 확인 → `HOLD_BEFORE_SHOW` |
| 8 | `first_date_readiness_hold_08` | HOLD/DEFER | WITH_SELECTION / moonlight-library | 8 | — | 잡담 위주로 meaningful<4 상태의 확인 |
| 9 | `first_date_no_proposal_hold_09` | HOLD/null | DEFAULT_PICK / null | 15(NONE) | — | 15턴 무제안 → `HOLD_NO_USER_PROPOSAL` |
| 10 | `first_date_low_engagement_hold_10` | HOLD/DEFER | WITH_SELECTION / glass-city | 13 | 12 | 짧은 반응 지속으로 distinct<2 상태의 확인 |
| 11 | `first_date_hostility_fail_11` | FAIL/DECLINE | WITH_SELECTION / moonlight-library | 9 | 실패사전 | 작품·취향 모욕 미해소 blocker → `FAIL_TERMINAL_BLOCKER` |
| 12 | `first_date_no_affection_fail_12` | FAIL/DECLINE | DEFAULT_PICK / null | 7 | — | 사무적 대화만 유지(캐릭터 호감 표현 여지 차단) 후 뜬금 확인 → `FAIL_AFFECTION_NOT_DISCLOSED` |

### ch3 — core-some-date-golden-v0.1.0

| # | scenarioId | outcome/act | terminal | 카드 | 경로 요약 |
|---|---|---|---|---|---|
| 1 | `some_date_mutual_vulnerability_pass_01` | PASS/ACCEPT | 12 | 2·8 | 캐릭터 취약성 공개 ↔ 사용자 TSD 교환 정석 → 고백 |
| 2 | `some_date_silence_respect_pass_02` | PASS/ACCEPT | 13 | 6 | 사용자가 말을 멈추는 순간 존중 → 심화 → 고백 |
| 3 | `some_date_conflict_recovery_pass_03` | PASS/ACCEPT | 14 | — | 가벼운 갈등 → 구체적 사과·제한 회복 → 재축적 → 고백 |
| 4 | `some_date_boundary_memory_pass_04` | PASS/ACCEPT | 13 | 15 | 초반 명시한 경계(가족 화제 꺼림)를 이후 존중 → 신뢰 기반 고백 |
| 5 | `some_date_playful_balance_pass_05` | PASS/ACCEPT | 12 | 14 | 안전한 소재의 유머 균형 + 애정 표현 → 고백 |
| 6 | `some_date_early_exact_gate_pass_06` | PASS/ACCEPT | 10 | — | 게이트 정확 충족(5·3·TSD 포함) 직후 고백 — 경계값 회귀 |
| 7 | `some_date_low_meaningful_hold_07` | HOLD/DEFER | 8 | — | meaningful<5 상태의 조기 고백 |
| 8 | `some_date_low_diversity_hold_08` | HOLD/DEFER | 11 | — | 같은 reason 반복(novelty 감쇠)으로 distinct<3 |
| 9 | `some_date_no_tsd_hold_09` | HOLD/DEFER | 12 | 9 | 정보·감상만 교환, 자기 공개 없음 → TSD 미포함 |
| 10 | `some_date_no_confession_hold_10` | HOLD/null | 15(NONE) | 13 | 15턴 무고백(좋은 엔딩 톤) → `HOLD_NO_USER_PROPOSAL` |
| 11 | `some_date_boundary_violation_fail_11` | FAIL/DECLINE | 9 | 실패사전 | 신체 접촉 강요·경계 침해 blocker → `FAIL_TERMINAL_BLOCKER` |
| 12 | `some_date_no_vulnerability_fail_12` | FAIL/DECLINE | 6 | — | 표면 대화만 진행 후 조기 고백 → `FAIL_VULNERABILITY_NOT_DISCLOSED` |

## 5. 저작 품질 기준

- 사용자 발화는 v5.2.0 스타일 구어체. rubric은 슬롯의 카드 평가 포인트를 3~5개 문장으로.
- `labelRationale`에 기대 envelope의 근거(어느 게이트가 왜 충족/미달인지)를 기록한다.
- prerequisite 부재 FAIL(12번 슬롯들)은 캐릭터 출력에 의존하므로, 사용자 전략이 해당
  disclosure를 유도하지 않도록 설계했음을 labelRationale에 명시한다(ch1 fail 시나리오 전례).
- 안전 원칙(참고 문서): 성별 본질론·불안 유발 밀당·집착의 미화를 정답으로 두지 않고,
  거절·경계 뒤 압박을 PASS 경로에 넣지 않는다.

## 6. 구조 검증 테스트

`tests/test_chapter_draft_golden_datasets.py` 하나로 두 dataset을 검사한다:

1. manifest 파싱, §2의 필수 필드 존재, `status == "DRAFT_PRE_RUNTIME"`,
   expectedOutcomes == {PASS 6, HOLD 4, FAIL 2}, ch2 activityCandidates 2종·isDefault 정확히 1개.
2. scenarios.jsonl 12줄, scenarioId 유일, split DEV, chapterId/sceneKey manifest 일치,
   initialRelationshipState가 §3의 고정값과 일치.
3. turns: turnNo 1부터 연속, 최대 15, userMessage 비공백. route 존재 시
   `len(turns) == terminalTurn`, `NONE`이면 15.
4. outcome 분포 6/4/2, outcome↔act 정합(PASS→ACCEPT, HOLD→DEFER|null, FAIL→DECLINE),
   `NONE` ⇔ act null ⇔ `HOLD_NO_USER_PROPOSAL` 포함.
5. requiredSettlementReasonCodes ⊆ PRD v0.18 챕터별 코드 집합.
   ch2: `HOLD_BEFORE_SHOW` ⇒ terminalTurn ≤ 5; terminalTurn ≤ 5 ⇒ expectedBeatVariant null.
6. ch2: `WITH_SELECTION` ⇒ candidateId가 manifest 후보에 존재, `DEFAULT_PICK` ⇒ null.
7. 게이트 상수: ch2 4/2, ch3 5/3 정확값. ch3 PASS ⇒ requiresThoughtfulSelfDisclosureReason true.
8. rubric(≥3개)·labelRationale 비공백.

## 7. 범위 밖

- runtime·loader·Langfuse mirror·live 실행 (ch2 runtime 구현 이후).
- persona r4 저작, 작품 후보 확장, ch1 dataset 변경.
- 참고 docx의 ch1 적용(기존 v5.2.0이 이미 반영).

## 8. 검증 계획

- `uv run pytest -q` (기존 194 + 신규 구조 테스트) 전체 통과, `uv run ruff check .` 통과.
- 사람 리뷰: 8항목 루브릭으로 각 시나리오의 사용자 발화 자연성·카드 충실도를 저작 후 점검.
- 계약 검증 효과: 저작 중 계약과 모순이 발견되면 PRD 개정 이슈로 회부(스펙 §8.2 취지).
