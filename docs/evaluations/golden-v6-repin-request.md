# Golden v6.0.0 재고정 요청 (eval-svc)

**요청 일자:** 2026-09-16
**요청 근거:** PRD 확정 v0.21 항목 23 — metric catalog version·judge rule set version·golden
version은 함께 올린다(§9.1.2 동반 상향 표).
**색인:** [docs/evaluations/README.md](README.md)의 "Golden v6.0.0 re-pin" 항목이 이 요청의
배경과 판정 변경 내역을 담고 있다. 이 문서는 그중 chat-svc가 이미 올린 것과 eval-svc에 남은
것을 갈라 적는다.

## chat-svc 쪽에서 이미 올린 것

2026-09-16 발행으로 활성 15개 챕터 정의의 두 버전 문자열이 PRD §9.1.2 표가 예약해 둔 값으로
올라갔다. 옛 이름은 챕터별로 셋이었고, 새 이름은 하나다.

| 챕터 | 옛 `settlementRuleSetVersion` / `metricCatalogVersion` | 새 값 |
|---|---|---|
| ch1 (첫 만남) | `first-meeting-settlement-rules-v2` / `first-meeting-success-metrics-v5` | `affinity-settlement-rules-v1` / `affinity-metrics-v6` |
| ch2 (첫 데이트) | `first-date-settlement-rules-v1` / `first-date-success-metrics-v1` | 같음 |
| ch3 (썸 데이트) | `some-date-settlement-rules-v1` / `some-date-success-metrics-v1` | 같음 |

셋이 하나로 모이는 이유는 판정 근거가 하나이기 때문이다. 세 챕터 전부 같은 공략도 점수표
(`affinity-rules-v1`)로 판정되므로 규칙 집합 이름이 챕터를 가릴 이유가 없다. PRD가 고른
`affinity-` 접두사가 이미 챕터 중립인 것도 같은 이유다.

적용 범위는 `runtime.gate.affinity`를 저작한 활성 15개 정의뿐이다. 게이트를 저작하지 않은
계약(아카이브 정의·자유 통화 4챕터)은 옛 값을 바이트 동일하게 유지하며, 그쪽 정산 digest는
공략도 게이트가 생기기 전과 같다.

## eval-svc 쪽에 남은 것

1. Golden v5.1.0을 v6.0.0으로 재고정 발행한다. 판정 계약이 개수(긍정 4턴·이유 2종)에서
   공략도 점수(≥ 챕터 목표)로 바뀌었으므로, 기대 PASS/FAIL이 같더라도 그 근거 필드가
   달라진다.
2. v6.0.0으로 활성 15챕터 회귀를 돌리고 PASS 집합이 v5.1.0과 같은지 본다. 달라지면 그것이
   공략도 목표값 보정의 첫 신호다.
3. 정산 기록을 규칙 집합으로 짝지을 때 위 표의 새 이름을 쓴다. 2026-09-16 이전 기록은 옛
   이름을 그대로 싣고 있고, 그 기록들은 실제로 개수로 판정된 것이 아니라 공략도로 판정되고
   이름만 옛것이었다 — 이 요청이 닫는 갭이 바로 그 구간이다.

## 이 요청이 닫히기 전까지 성립하는 것

chat-svc의 판정은 이미 공략도로 돌고 있고 이 요청과 무관하게 정확하다. 막혀 있는 것은 회귀
짝짓기뿐이다 — v6 계약을 v5 골든으로 재는 동안 골든이 재는 것은 판정 결과이지 판정 근거가
아니다.

PRD와 CLAUDE.md는 두 문자열과 골든을 "같은 발행에서" 올린다고 적었는데, 이번 발행은 그
절반만 했다. 골든은 이 저장소에 없기 때문이다. 그 결과 지금은 **버전 이름이 판정 근거와는
맞고 골든과는 어긋난 상태**다. 직전 상태는 그 반대였다(골든과 맞고 판정 근거와 어긋남).
둘 중 이쪽을 고른 이유는, 정산 기록이 스스로를 설명하는 것이 회귀 짝짓기의 편의보다 앞서기
때문이다. 회귀는 이 문서를 보고 짝을 맞출 수 있지만, 기록은 자기가 무엇으로 판정됐는지
말할 다른 자리가 없다.

## 2026-09-16 추가: 평가기 wire에서 관계 4축이 빠졌다

골든을 v6.0.0으로 재고정할 때 위의 두 버전 문자열과 **함께** 반영해야 할 변경이 하나 더
있다. 평가기가 관계 4축을 제안하지 않게 됐다.

활성 15개 챕터의 평가기 응답 계약이 `turn-assessment-v2`에서 `turn-assessment-v3`으로
올랐다. 바뀐 것은 근거 배열 하나다.

| | `turn-assessment-v2` | `turn-assessment-v3` |
|---|---|---|
| 배열 이름 | `impacts` | `reasons` |
| 항목 필드 | `axis`·`direction`·`magnitude`·`reasonCode`·`evidence` | `reasonCode`·`evidence` |
| 어휘 라벨 | `v4` | `v5` |
| 이유 코드 | 22종(`relationship-rules-v3`) | 같음 |
| 나머지 필드 | `flagCandidates`·`blockerCandidates`·`topicEventCandidates`·`meaningful` | 같음 |

**이유 코드 어휘는 바뀌지 않았다.** 22종의 코드·극성이 그대로이므로 공략도 점수표
(`affinity-rules-v1`)와 카테고리 매핑도 그대로다. 같은 이유 코드 집합이 나오면 공략도
점수는 변경 전과 정확히 같다(`tests/domain/relationship/test_axis_free_assessment.py`).

골든에 영향을 주는 것은 두 파생값의 재정의다.

- `meaningful`: 옛 정의는 축 delta가 하나라도 0이 아니거나 flag·blocker가 붙은 턴이었다.
  새 정의는 이유 코드·flag·blocker 중 하나라도 있으면 참이다.
- `positive`: 옛 정의는 delta 합이 양수이고 blocker가 없는 턴이었다. 새 정의는 긍정 극성
  코드가 하나라도 있고 blocker가 없으면 참이다.

두 정의가 갈리는 자리는 **축 감쇠가 delta를 0으로 만든 턴**이다. 실측 120턴에서 적용된
impact 130건 중 41건이 delta 0이었고, 그 턴들은 옛 정의로는 무의미했지만 새 정의로는
관찰이 있는 턴이다. 정산의 `positive_meaningful_turns`와 `distinct_positive_reasons`가
그만큼 늘어날 수 있다. 두 지표는 공략도를 저작한 계약에서는 진단용이고 판정에 쓰이지
않지만, **골든이 그 필드를 비교한다면 기대값을 다시 떠야 한다.**

공략도를 저작하지 않은 계약(아카이브 정의·자유 통화)은 옛 wire(`turn-assessment-v1/v2`)를
그대로 타며 정산 decision digest가 바이트 동일하다
(`tests/domain/chapter/test_settlement_affinity.py::test_gate_without_affinity_is_byte_identical`).

프레임은 `split-frame-r5-v31`로 올랐고 활성 20챕터의 번들·정의·퀘스트·포인터가 재발급됐다.
프롬프트에서는 코드마다 허용·금지 축과 최대 크기를 적던 `[REASON_AXIS_MATRIX]`가 코드와
극성만 적는 `[REASON_CODE_LIST]`로 바뀌었다. 평가기 프롬프트에 축 이름이 한 글자도 실리지
않는다.

## 2026-09-18 추가: 축 정수 네 개까지 걷어냈다

위 문단이 적던 "아직 남아 있다"는 상태는 더 이상 사실이 아니다. 후속 두 변경이 그것을 닫았다.

- chat-svc `RelationshipState`와 저장·DTO에서 네 축과 `deltas`가 사라졌다. `RelationshipEngine`은
  이유 코드를 기록하는 자리만 남았고, `meaningful`·`positive`는 위에서 적은 새 정의로 돈다.
- api-svc `member_character`의 `affinity_{familiarity,trust,comfort,attraction}` 네 컬럼과
  `affinity_updated_at`, `chat_run_finalization.affinity_base`가 080 마이그레이션으로 제거됐다.
  `start_run`의 `affinity_base` 기록과 `MISSING_AFFINITY_BASE` 분기도 함께 사라졌다.

골든에 미치는 영향은 위 절이 적은 것과 같다. 정산의 `positive_meaningful_turns`와
`distinct_positive_reasons`가 늘어날 수 있고, 공략도를 저작하지 않은 계약의 정산 digest는
바이트 동일하게 유지된다.

전후 비교 결과도 함께 남긴다. 같은 대본 8턴을 5개 캐릭터로 3회씩 돌린 15회 120턴에서 이유 코드
일치율은 기준선과 같았고(완전일치 48%, 쌍별 Jaccard 평균 0.725), 목표 50 통과는 12/15에서
14/15로 늘었다. 대본별 평균 점수가 전부 올랐는데, 그 원인은 `THOUGHTFUL_SELF_DISCLOSURE` 코드
발행이 24회에서 53회로 늘어난 것이다. 어휘 22종과 극성, 점수표 `affinity-rules-v1`은 그대로다.
