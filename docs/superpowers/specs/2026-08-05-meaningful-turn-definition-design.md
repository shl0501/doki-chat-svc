# Meaningful Turn 정의 확정 — PRD v0.17 개정 설계

- 후속 참고(2026-09-07 인덱스 감사): `2026-08-22-research-grounded-relationship-evidence-redesign-design.md`가 이 정의의 교체를 선언했으나 미착수 — 이 문서가 여전히 현행이다(`README.md` open 참조).
- 날짜: 2026-08-05
- 상태: 사용자 승인된 설계 (구현 전)
- 해소 대상: PRD §23-5 미확정 결정 중 meaningful turn 정의
- 관련 코드: `src/relationship_quest_chat/domain/relationship/engine.py:61`,
  `src/relationship_quest_chat/domain/chapter/settlement.py:20-21`

## 1. 배경과 문제

`positive meaningful turns >= 4`는 첫 만남 챕터의 PASS hard gate다. 그런데 meaningful의
정의가 PRD·프롬프트 어디에도 없어 assessor LLM이 매 턴 자의로 boolean을 찍고, 엔진은
`meaningful = proposal.meaningful and has_evidence`(AND)라서 그 값을 거부만 할 수 있고
복구할 수 없다. assessor가 false를 주면 유효한 긍정 impact가 있어도 그 턴은 게이트에
영원히 들어가지 못한다. 조기 HOLD live run에서 같은 첫 질문이 실행마다 다르게 처리되어
Golden 조건이 깨진 변동성이 이 경로에서 발생했다.

## 2. 확정 결정

| 항목 | 결정 |
|---|---|
| 개정 범위 | meaningful 정의만. §23-5의 distinct reason·evidence·blocker는 기존 enum·rule set 운영 정의 유지 |
| 의미론 | 엔진이 파생하는 결정론적 사실. LLM 판단을 판정에서 배제 |
| 실현 방식 | turn-assessment-v1 스키마·assessor 프롬프트 유지, 엔진이 `meaningful` 필드를 무시하고 재계산 |

검토 후 기각한 대안: (a) 스키마 v2로 필드 제거 — 계약은 깨끗하나 schema·prompt·mirror·
Golden 연쇄 bump 폭이 과함. (b) validator 정규화 — validator는 novelty 감쇠·상한 적용 후의
"실제 반영" 여부를 알 수 없어 정의와 구현이 어긋남. (c) 루브릭 명문화로 LLM 판단 유지 —
low-effort 모델의 판정 편차가 남음.

## 3. 확정 정의 (PRD 수록 문안)

> meaningful turn은 엔진이 해당 턴에 실제 반영한 evidence — 0이 아닌 적용 delta, 새 flag,
> 새 blocker — 가 하나 이상 있는 턴이다. positive meaningful turn은 그중 적용 delta 합이
> 양수이고 새 blocker가 없는 턴이다. meaningful 여부는 RelationshipEngine이 파생하는
> 결정론적 사실이며, assessor의 `meaningful` 필드는 turn-assessment-v1 호환을 위해
> 유지하되 판정 입력으로 사용하지 않는다.

## 4. PRD v0.17 텍스트 변경 목록

1. 3행 문서 상태: `Draft v0.16` → `Draft v0.17`.
2. §9.1.2 (752행) 제목: `First-meeting Metric Catalog v4` → `v5`. metric 표 앞에 §3의 정의
   본문을 추가한다. `positive_meaningful_turns` 행은 유지한다.
3. §11.1 검증 규칙 (1030행): "`meaningful`과 flag·blocker 후보는 LLM의 최종 판정이 아니며
   엔진이 evidence와 rule로 재검증한다" → "flag·blocker 후보는 엔진이 evidence와 rule로
   재검증한다. `meaningful`은 엔진이 반영된 evidence에서 직접 파생하며 LLM 값은 판정에
   사용하지 않는다"로 교체.
4. §23-5 (2479행): `[확정 v0.17]` 마커를 붙이고 meaningful은 엔진 파생으로 확정, 나머지
   항목은 기존 enum·rule set 운영 정의를 유지한다고 기록.

## 5. 버전 bump (PRD 753-756행 규칙 준수)

| 대상 | 현재 | 변경 |
|---|---|---|
| `FINAL_SETTLEMENT_METRIC_CATALOG_VERSION` | `first-meeting-success-metrics-v4` | `first-meeting-success-metrics-v5` |
| `FINAL_SETTLEMENT_RULE_SET_VERSION` | `first-meeting-settlement-rules-v1` | `first-meeting-settlement-rules-v2` |
| Golden dataset | `core-split-chapter-golden-v5.0.0` | `v5.1.0` 신설 |

settlement 판정표(게이트 임계값) 내용은 바뀌지 않는다. bump는 metric 입력 의미가
바뀌었음을 표시한다. Golden v5.1.0은 scenario 내용을 그대로 두고 manifest의
`metricCatalogVersion`·`settlementRuleSetVersion` pin만 갱신한다. v5.0.0은 불변 보존한다.

## 6. 구현 cascade

1. `engine.py:61`: `meaningful = proposal.meaningful and has_evidence` →
   `meaningful = has_evidence`. `proposal.meaningful`은 수신·기록만 하고 판정에 쓰지 않는다.
2. 테스트: 기존 meaningful 기대치 수정 + 신규 고정 2건 —
   (a) assessor false + 유효 evidence → meaningful true,
   (b) assessor true + 반영 evidence 없음 → meaningful false (기존 방어 유지).
3. assessor 프롬프트·스키마: 변경 없음. 프롬프트의 meaningful 문구 정리는 판정에 영향이
   없는 비기능 변경이므로 P0 assessor candidate에 편입한다.
4. 문서 동기화: SDD 06 v1.5 → v1.6에 정의·버전 반영, CLAUDE.md 갱신.

## 7. 행동 변화와 리스크

- 게이트가 느슨해지는 방향의 변화다: 지금까지 LLM이 false로 찍어 버려지던 유효 긍정 턴이
  카운트된다. PASS가 이전보다 약간 쉬워질 수 있다.
- 반복 공략 방어는 유지된다: 같은 reason 반복은 novelty 감쇠로 delta가 0이 되어 자동으로
  meaningful에서 빠지고, `distinct positive reasons >= 2` 게이트도 그대로다.
- blocker가 추가된 턴은 meaningful=true가 되지만 positive가 아니므로 게이트에 영향이 없다.
- 기존 live 결과(Golden v5 전체 10개 등)는 이전 정의 기준의 기록으로 보존하고 소급
  재해석하지 않는다.

## 8. 검증 계획

1. 로컬: `uv run pytest -q`, `uv run ruff check .` 전체 통과.
2. live: P2 반복 계획에 편입해 baseline과 candidate를 새 metric 기준으로 재실행한다
   (PRD 753-756행 요구). live 호출 전 dry-run과 call budget을 확인한다.

## 9. Out of scope

- §23-5의 나머지 항목 명문화.
- P0 assessor contract candidate (reason-axis 행렬 재배치, repair 가이드 강화).
- assessor 프롬프트의 meaningful 문구 정리 (P0에 비기능 변경으로 편입).
- learned router, DB 영속화 등 기존 로드맵 항목.
