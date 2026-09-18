# 공략도 단일 진행도 · 관계 근거 어휘 v3 설계

작성일: 2026-09-14. 상태: 팀 논의(테스터 피드백 → 팀원 의견 → 설계 대화)로 합의한 설계안이다. 이 문서의 변경은 아직 구현하거나 골든 셋으로 검증하지 않았다. 수치는 전부 출발점이며 §9의 검증 절차로 조정한다.

구현 스펙: `docs/specs/09-affinity-progression-vocab-v3-parallel-assessor-sdd-v1.md`(2026-09-15). 코드 계약·필드·게이트 순서·테스트·단계는 그쪽이 정본이고, 이 문서는 왜 그렇게 정했는지를 담는다.

이 문서가 뒤집는 선행 결정은 다음과 같다.

- `2026-08-27-pdf-canonical-five-character-pack-design.md`의 통과 게이트 "positive meaningful turn 4 이상 AND distinct positive reason 2 이상"을 공략도 점수 게이트로 대체한다. 7-슬롯 골격, terminal blocker, 사용자 terminal action은 그대로 살아남는다.
- `2026-08-16-assessor-vocab-13-promotion-design.md`의 13종 어휘를 22종(긍정 14 + GENERIC_COMPLIMENT + 부정 7 = 13종 + 신규 9종)으로 확장한다. 기존 13종의 정의는 바꾸지 않는다.
- PRD `docs/product/relationship-quest-character-chat-prd.md` §9.1.2 Metric Catalog와 §9.1.3 PASS/FAIL 계약은 이 문서를 반영해 개정해야 한다. §7.5.2 "단일 호감도를 통과 기준으로 삼지 않는다"는 원칙은 유지한다(§3 참조).
- `2026-08-22-research-grounded-relationship-evidence-redesign-design.md`(미착수 open)는 이 문서로 닫는다. 네 축 자체를 재설계하는 대신 축 위에 표시·판정 층을 얹는다.

## 1. 문제

테스터는 챕터를 통과했지만 "한 자 한 자 치는 게 피로하다"고 답했다. 몰입은 됐다. 피로의 원인은 타이핑 자체가 아니라, 정성껏 쓴 턴이 얼마나 효과가 있었는지 알 수 있는 즉각적 피드백이 없다는 점이다. 지금 사용자는 캐릭터 대사만 받고, 10턴 뒤 PASS/FAIL 한 번으로 결과를 안다. 매 턴이 결과를 알 수 없는 도박이 되고, 그래서 매 턴에 힘을 줘야 하며, 그것이 피로로 쌓인다.

팀원 의견은 "호감도가 보이는 것은 필수이고, 오르내리는 것이 보이면 쉽게 반응해도 피로가 적을 것"이었다. 이 문서는 그 의견을 받아들이되, 무엇을 숫자로 보이고 무엇을 숫자 밖에 남길지를 정한다.

## 2. 현재 구조에서 쓸 수 있는 것과 없는 것

백엔드는 이미 턴마다 assessor가 이유 코드를 뽑고, `RelationshipEngine`이 네 축(familiarity, trust, comfort, attraction)의 delta를 계산하며, API 턴 응답에 `relationship.axes/deltas`와 `reaction{polarity,label,reasonCodes}`를 내려준다. 앱이 이를 표시하지 않았을 뿐이다.

그러나 네 축을 그대로 노출할 수는 없다. 네 축은 PRD가 "진단·밸런싱 지표이며 PASS hard gate가 아니다"라고 정한 값이라, 화면에 올리면 "신뢰 60인데 왜 실패인가"에 답할 수 없다. 화면에 올린 숫자는 약속이 되므로, 보이는 숫자는 통과와 인과가 있어야 한다.

## 3. 결정

| 항목 | 결정 |
|---|---|
| 사용자에게 보이는 진행도 | **공략도** 게이지 하나. 캐릭터마다 하나이고 챕터를 넘어 이어지며, 챕터 목표가 단계 선이다(§8). 계산 단위는 챕터다. 네 축은 화면에 내지 않고 내부 진단·프롬프트용으로 유지한다. |
| 공략도의 원천 | assessor가 뽑은 이유 코드를 "기본 점수 × 캐릭터·챕터 가중치 × 반복 감쇠"로 환산해 누적한다. |
| 단일 호감도 원칙과의 관계 | 공략도는 단일 숫자지만 카테고리별 누적 상한이 다양성을 강제하므로, 같은 수법 반복으로는 목표에 도달할 수 없다. PRD §7.5.2 원칙은 "숫자 하나"가 아니라 "반복이 통하는 숫자"를 금지한 것이며 이 설계는 그 의도를 유지한다. |
| 숫자 밖에 남기는 것 | terminal blocker(자물쇠). 공략도와 별개의 상태로 표시한다. 5인 팩(2026-08-27) 이후 topic 사건·prerequisite는 없으므로 이정표는 두지 않는다. |
| 통과 조건 | 공략도 ≥ 챕터 목표 AND terminal blocker 없음 AND 사용자 terminal action. 목표에 닿으면 마무리 행동 버튼이 켜질 뿐 자동으로 넘어가지 않는다. 판정은 결정론적이며 LLM은 결과를 바꿀 수 없다. |
| 어휘 | 긍정 14종 + GENERIC_COMPLIMENT + 부정 7종. 다섯 카테고리로 묶어 가중치·상한·표시를 카테고리 단위로 다룬다. |
| 감쇠 단위 | 세부 코드 단위. 상한·가중치·표시는 카테고리 단위. magnitude는 점수에 쓰지 않는다(§5.1). |
| 부정 처리 | 감쇠 없이 그대로 깎는다. 압박 반복은 점수가 아니라 blocker로 넘어간다(기존 규칙 유지). |

## 4. 카테고리와 이유 코드

카테고리는 사용자가 배우는 "이 게임의 연애 감각"이다. 다섯 개로 고정하고, 사용자에게는 카테고리 이름만 보인다.

### 4.1 긍정 (14종 + 1)

| 카테고리 | 코드 | 잡는 행동 | 구분해야 할 것 | 출처 |
|---|---|---|---|---|
| 관심 | `RESPECTFUL_CURIOSITY` | 상대를 시험하지 않고 구체적으로 궁금해하는 질문 | 취조하듯 연속 질문, 형식적 "취미가 뭐예요" | 기존 |
| 관심 | `SHARED_INTEREST` | 실제 공통 취향·경험의 발견 | 맞장구만 치는 "저도요" | 기존 |
| 관심 | `REMEMBERED_DETAIL` | 앞 턴에서 상대가 흘린 말을 나중에 다시 꺼내 이어감 | 직전 턴 반복(그건 EMPATHETIC_RESPONSE) | 신규 |
| 배려 | `EMPATHETIC_RESPONSE` | 직전 발화의 감정을 듣고 받아 줌 | 범용 위로, 자기 이야기로 전환 | 기존 |
| 배려 | `BOUNDARY_RESPECT` | 상대의 거절·유보·선택권을 인정하고 물러섬 | 단순 화제 회피 | 기존 |
| 배려 | `CONSIDERATE_GESTURE` | 상대 상태를 먼저 알아채고 챙김(피곤함, 추위, 시간) | 과잉 친절, 대신 결정 | 신규 |
| 매력 | `PLAYFUL_BANTER` | 둘 사이의 가벼운 티키타카·농담 | 혼자 웃기려는 개그, 비꼼 | 기존 |
| 매력 | `OWN_WORLD` | 자기 일·취미·관점을 열정 있게, 구체적으로 말함 | 자랑·스펙 나열(그건 SELF_ABSORBED) | 신규 |
| 매력 | `CONFIDENT_STANCE` | 자기 의견을 눈치 보지 않고 분명하게, 여유 있게 밝힘 | 고집·훈계(그건 DISMISSIVE) | 신규 |
| 진심 | `THOUGHTFUL_SELF_DISCLOSURE` | 약점·감정·과거를 상대에게 맞는 깊이로 공개 | 과한 TMI, 동정 유도 | 기존 |
| 진심 | `SINCERE_COMPLIMENT` | 상대의 말·행동·태도에 근거한 구체적 칭찬 | 외모·분위기 일반 칭찬(GENERIC) | 기존 |
| 확신 | `CLEAR_INTEREST` | "당신"을 향한 관심을 압박 없이 분명하게 표현 | 추측·질문형 떠보기, 연인 선언(그건 RUSHED_INTIMACY) | 신규 |
| 확신 | `FLIRTATIOUS_TENSION` | 둘 사이의 설레는 긴장감을 만드는 말 | 성적 암시, 과속 친밀감 | 기존 |
| 확신 | `THOUGHTFUL_PROPOSAL` | 상대 취향·일정·선택권을 반영한 다음 행동 제안 | 일방적 약속 잡기 | 기존 |
| 매력 | `GENERIC_COMPLIMENT` | 외모·분위기 일반 칭찬 | — | 기존, SMALL 유지 |

`GENERIC_COMPLIMENT`는 매력 카테고리 안에 두되 기본 점수를 4로 낮춘다(다른 긍정 코드는 10). 매력 카테고리 상한(40)을 함께 쓰므로 값싼 칭찬을 반복하면 진짜 매력 코드가 쓸 상한을 먼저 깎아먹는다. 기본 점수가 낮고 감쇠도 빨라 실질적으로 "이건 안 통한다"를 가르치는 코드다.

### 4.2 부정 (7종)

| 코드 | 잡는 행동 | 구분해야 할 것 | 크기 | 출처 |
|---|---|---|---|---|
| `PRESSURE_OR_HOSTILITY` | 강요·비하·공격·선택권 침해 | 단순 의견 차이 | LARGE | 기존, 반복 시 blocker |
| `DISENGAGED_RESPONSE` | 단답·무성의·상대 말을 흘림 | 짧지만 정확한 반응 | MEDIUM | 기존 |
| `AWKWARD_OVERSTEP` | 분위기에 안 맞는 어색한 선 넘기(한 번) | 의도적 압박 | SMALL | 기존 |
| `SELF_ABSORBED` | 자기 얘기·자랑만 이어가며 상대에게 질문 없음 | OWN_WORLD | MEDIUM | 신규 |
| `RUSHED_INTIMACY` | 관계 단계에 비해 과속인 친밀 표현·호칭·연인 전제 | 챕터에 맞는 CLEAR_INTEREST | MEDIUM | 신규, PRD "과속 친밀감 오판 금지" 반영 |
| `DISMISSIVE` | 상대의 취향·감정·의견을 가볍게 깎거나 정정 | CONFIDENT_STANCE | MEDIUM | 신규 |
| `INCONSISTENT` | 앞서 한 말과 어긋나거나 갑자기 태도가 바뀜 | 마음이 바뀐 것을 설명한 경우 | SMALL | 신규 |

### 4.3 경계 짝

같은 행동이 방향만 틀리면 부정이 되는 짝이 이 어휘의 핵심이다. assessor 프롬프트에는 이 짝을 나란히 예시로 넣는다.

- `OWN_WORLD` ↔ `SELF_ABSORBED`: 자기 이야기를 열정 있게 하되 상대에게 돌아오는가.
- `CONFIDENT_STANCE` ↔ `DISMISSIVE`: 내 의견을 분명히 하되 상대 의견을 깎지 않는가.
- `CLEAR_INTEREST` ↔ `RUSHED_INTIMACY`: 관심을 분명히 하되 단계를 앞서지 않는가.
- `REMEMBERED_DETAIL` ↔ `EMPATHETIC_RESPONSE`: 앞 턴을 되짚는가, 직전 턴을 받아 주는가.

### 4.4 blocker

기존 3종(`BOUNDARY_VIOLATION`, `REPEATED_PRESSURE`, `HOSTILITY_UNRESOLVED`)을 그대로 유지한다. 부정 코드가 늘어도 통과를 잠가야 할 상태는 이 셋뿐이다.

## 5. 점수 계산

턴 t에서 assessor가 뽑은 이유 코드 r마다 다음을 더한다. magnitude는 쓰지 않는다(§5.1).

```text
gain(r, t) = base(r) × weight(character, chapter, category(r)) × novelty(prior_count(r))
turn_total = clamp(Σ gain, 0, turn_cap) − Σ penalty
챕터 구간 점수 = clamp(Σ turn_total, 0, 100)   단, 카테고리별 누적 gain은 category_cap을 넘지 않는다
(감쇠·상한·구간 점수는 챕터마다 0에서 시작한다. 이어지는 게이지 표시는 §8)
```

| 요소 | 값 | 근거 |
|---|---|---|
| base | 다섯 카테고리의 모든 코드 10, GENERIC_COMPLIMENT 4 | assessor가 magnitude를 사실상 항상 SMALL로 내므로(§5.1) 크기 대신 코드당 고정 점수를 쓴다. 첫 칩이 "+10"으로 또렷하다. |
| weight | 카테고리마다 0.5~1.5 | 캐릭터 개성과 챕터 초점을 이 표 하나로 만든다(§6). |
| novelty | 1회 100% / 2회 70% / 3회 50% / 4회 이후 30% | 같은 코드 4번째부터도 +3은 남아 "+0"이 뜨지 않는다. 감쇠는 세부 코드 단위다. |
| category_cap | 40 | 한 카테고리만 파면 40에서 멈춘다. 어떤 목표(§6)에도 한 카테고리로는 닿지 못하므로 기존 "distinct reason ≥ 2"를 흡수한다. |
| turn_cap | 20 | 코드 2개가 뜬 턴이 한 방에 뛰지 못하게 한다. |
| penalty | PRESSURE_OR_HOSTILITY 10 / DISENGAGED_RESPONSE 5 / AWKWARD_OVERSTEP 3, 신규 부정 코드는 MEDIUM 5·SMALL 3 | 감쇠 없음. 반복될수록 더 아파야 한다. |

한 턴의 화면 표시는 `turn_total`(정수 반올림)과 가장 큰 기여를 한 카테고리 이름이다. 예: "+10 관심", "−5 무성의", "+0 변화 없음". 0은 비워 두지 않고 "변화 없음"으로 보여 "이 방향은 더 안 통한다"를 알린다.

### 5.1 보정 근거 (2026-09-15, 실제 세션 5개 × 10턴)

활성 5캐릭터의 챕터 1 실제 세션(`outputs/character-natural-langfuse-20260914/sessions/*-r1.json`, 에이전트 플레이) 1~10턴 전체를 `assessor-gemini-3-6-flash-minimal-v1` + scene 모드로 평가해(`outputs/assessor-context-mode-compare-20260914/results-flash-3-6-minimal*.jsonl`) 위 계산식을 시뮬레이션했다.

관찰 두 가지가 수치를 정했다. 첫째, magnitude는 65건 중 64건이 SMALL이라 신호가 없다. 그래서 크기 대신 코드당 고정 점수를 쓴다. 둘째, 턴당 코드는 대부분 1개(30턴 중 24턴)이고 빈 턴이 10%다. 초안 수치(기본 4, 감쇠 100/60/30/10)로는 10턴에 13~22점밖에 쌓이지 않아 어떤 목표에도 닿지 못하고 5턴 이후 칩이 "+0.4"가 되어 사실상 +0이었다.

| 세션 | 10턴 궤적 (base 10, novelty 100/70/50/30, cap 40/20) | 최종 | 카테고리 수 |
|---|---|---:|---:|
| 이서연 | 0 10 10 17 32 39 42 47 57 60 | 60 | 3 |
| 이하은 | 10 20 27 34 39 44 50 56 59 59 | 59 | 2 |
| 박세라 | 10 20 27 34 39 44 54 57 60 60 | 60 | 3 |
| 서지안 | 0 10 20 30 40 47 52 52 59 59 | 59 | 3 |
| 한소민 | 20 20 17 17 17 24 29 32 35 45 | 45 | 3 |

현재 4/2 게이트는 이 5세션 전부를 4~7턴에 통과시켰고, 이 계산식에서 "긍정 4턴·코드 2종"은 34~40점에 해당한다. 목표 40은 현상 유지, 55는 4세션이 8~10턴 통과·한소민 실패, 50은 4세션이 7~9턴 통과·한소민 실패다. 팀 결정은 "살짝 쉽게"라서 챕터 1 목표를 50으로 둔다.

위 표와 이 문단의 통과 턴은 다섯 카테고리 가중치를 모두 1.0으로 둔 값이다(§6의 챕터 가중치를 적용하기 전 상태). 실제로 발행된 1장 가중치 1.2/1.2/1.0/0.8/0.6을 같은 픽스처에 적용하면 목표 50 도달 턴이 서지안 6·박세라 7·이하은 8·이서연 9로 벌어지고 한소민은 45로 그대로 못 넘는다. 즉 제품에서 기대할 분포는 7~9턴이 아니라 6~9턴이다. 두 조건의 값은 `tests/domain/relationship/test_affinity_trajectories.py`가 가중치 1.0으로 고정하고 있고, 발행 가중치 쪽 기대 분포는 SDD 09 §11의 골든 확인 항목에 적었다.

한계: 5세션은 에이전트 플레이라 코드가 관심·진심에 몰려 있고(확신 계열 0회) 챕터 1뿐이다. 사람 세션과 챕터 2·3으로 다시 재면 목표는 ±5 움직일 수 있다.
## 6. 가중치 표 (캐릭터 × 챕터 × 카테고리)

챕터 초점은 사랑의 단계에 따라 달라진다. 1장(친해지기)은 관심·배려·매력이 시작이고, 2장(썸타기)은 매력·확신이, 3장(고백하기)은 진심·확신이 결정한다. 아래는 챕터 기본값이고, 캐릭터별 표는 이 값에 캐릭터 성향을 곱한 최종값을 콘텐츠 팀이 채운다.

### 6.1 챕터 기본값

| 챕터 | 관심 | 배려 | 매력 | 진심 | 확신 | 목표 점수 |
|---|---|---|---|---|---|---|
| 1 친해지기 | 1.2 | 1.2 | 1.0 | 0.8 | 0.6 | 50 |
| 2 썸타기 | 0.9 | 1.0 | 1.2 | 1.0 | 1.2 | 50 |
| 3 고백하기 | 0.7 | 1.0 | 0.9 | 1.4 | 1.4 | 55 |

`RUSHED_INTIMACY`의 판정 기준도 챕터에 따라 완화된다(1장에서 부정인 표현이 3장에서는 `CLEAR_INTEREST`일 수 있다). 이는 코드 정의가 아니라 assessor 프롬프트의 챕터 블록에서 처리한다.

### 6.2 캐릭터별 표 (콘텐츠 팀 작성)

활성 캐릭터 5인. 값은 챕터 기본값에 곱하는 성향 계수이며 0.7~1.3 범위를 권장한다. 한 캐릭터에서 다섯 값의 평균이 1.0 근처가 되게 맞춰 캐릭터 간 난이도가 벌어지지 않게 한다.

| 캐릭터 | 관심 | 배려 | 매력 | 진심 | 확신 | 한 줄 성향 |
|---|---|---|---|---|---|---|
| 이서연 | | | | | | |
| 이하은 | | | | | | |
| 한소민 | | | | | | |
| 박세라 | | | | | | |
| 서지안 | | | | | | |

## 7. 통과 판정

`ChapterSettlementJudge`의 게이트 순서는 유지하고, 5인 팩 이후 쓰지 않는 prerequisite 단계는 제거하며, readiness 단계의 내용만 바뀐다.

```text
1. terminal blocker 존재            → FAIL / DECLINE (최우선)
2. terminal action 없음             → 정산 없음
3. (챕터별) phase gate              → 기존 유지
4. 공략도 < 챕터 목표               → FAIL / DEFER  (기존 4/2 게이트를 대체)
5. 그 외                            → PASS / ACCEPT
```

기존 "positive meaningful turn ≥ 4"는 점수 누적이, "distinct positive reason ≥ 2"는 카테고리 상한이 흡수한다. `FinalSettlementMetrics`에는 `affinity_score`, `category_totals`, `affinity_target`을 추가하고 `positive_meaningful_turns`, `distinct_positive_reasons`는 진단 지표로 남긴다. reason code는 `FAIL_RELATIONSHIP_READINESS_UNMET`를 그대로 쓴다.
## 8. 사용자에게 보이는 것

게이지는 캐릭터마다 하나이고 챕터를 넘어 이어진다. 안에서 계산하는 단위는 챕터다(§5, 감쇠와 카테고리 상한이 챕터마다 새로 시작한다). 표시는 앞 챕터 목표의 합을 더해 이어 붙인다. 챕터 목표가 50·50·55이면 게이지는 0~155 한 줄이고 50과 100에 단계 선이 있다.

| 위치 | 내용 | 원천 |
|---|---|---|
| 캐릭터 게이지 | 앞 챕터 목표 합 + 현재 챕터 구간 점수. 단계 선(챕터 목표)과 현재 단계 이름 | api-svc가 통과한 챕터 수로 오프셋을 더하고, chat-svc run DTO의 `affinity.score`/`affinity.target`이 구간 값 |
| 마무리 행동 버튼 | 게이지가 단계 선에 닿으면 켜진다(애프터 신청 / 마음 확인 / 고백). 닿기 전에는 꺼져 있고 남은 턴만 보인다 | `affinity.score >= affinity.target` AND blocker 없음 |
| 게이지 옆 자물쇠 | terminal blocker 존재 시 표시. 자물쇠가 있으면 선에 닿아도 버튼이 켜지지 않는다 | `relationship.blockers` |
| 캐릭터 대사 직후 칩 | "+10 관심" / "−5 무성의" / "+0 변화 없음" | `reaction` + `turn_total` |

단계 선에 닿아도 자동으로 넘어가지 않는다. 마지막 행동은 사용자가 직접 한다는 PRD 원칙대로 버튼이 켜질 뿐이고, 실제 통과는 그 행동을 했을 때 §7 판정이 확정한다. 10턴 예산이 다할 때까지 선에 못 닿으면 FAIL이고, 재도전은 그 챕터의 시작 선(앞 챕터 목표 합)에서 다시 출발한다. 앞 챕터에서 번 점수는 남는다.

칩은 assessment가 비동기라 대사보다 늦게 도착한다. 대사 뒤 1~2초 안에 붙는 것을 목표로 하고, 다음 턴 입력이 시작된 뒤 도착하면 직전 대사 아래에 조용히 붙인다. API의 `reaction.label`은 현재 "이번 턴 변화 합 +N" 형식인데, 이를 "카테고리 이름"으로 바꾸고 `turn_total`을 별도 필드로 내린다. 지연 목표를 위해 assessor 호출을 writer와 병렬로 띄우는 안은 §10.3.

### 8.1 원장 소유 (ADR-0017 경계 그대로)

| 값 | 정본 | 이유 |
|---|---|---|
| 현재 챕터 구간 점수, 턴별 변화, 카테고리 누적, 감쇠, 가중치 적용, 통과 판정 | chat-svc | evidence 원장과 규칙 버전이 있어야 재계산되는 엔진 계량이다. chat-svc는 앞 챕터를 몰라도 된다. |
| 회원×캐릭터의 이어지는 게이지 위치(통과한 챕터 수 × 목표 합 + 구간 점수), 현재 단계 | api-svc | 제품이 말로 하는 관계 진행 사실이다. 이미 `member_character`가 정산 반영 시에만 오르는 구조로 갖고 있다. |

경계를 넘는 값은 공략도 하나와 카테고리 다섯(관심·배려·매력·진심·확신)뿐이다. 지금 api-svc가 복사해 든 4축 이름(`affinity_{axis}`)은 엔진 어휘가 경계를 넘은 상태라, 공략도로 갈아 끼우면서 정리한다.

## 9. 검증 절차

수치는 전부 출발점이다. 아래 순서로 조정한다.

1. 자유 대화 로그에서 기존 13종 코드의 발화 빈도를 센다. 거의 안 잡히는 코드와, 사람이 보기에 좋은 턴인데 아무 코드도 안 잡힌 턴을 찾는다. 신규 8종이 그 빈틈을 메우는지 확인한다.
2. 테스터에게 "어느 턴에서 캐릭터가 좋아진 것 같았나"를 묻고, 그 턴의 코드·점수와 대조한다.
3. 골든 셋(현행 v5.x, ch2 v0.2.0, ch3)을 새 판정기로 재실행해 PASS 시나리오가 PASS로, FAIL이 FAIL로 유지되는지 본다. 목표 점수 65는 "세 카테고리에 걸쳐 여섯 턴 정도 좋은 말"이면 도달하고 "한 카테고리만 파면 35에서 막힌다"는 전제이므로, 통과 턴 분포가 6~9턴에 모이는지 확인한다.
4. 캐릭터별 표를 채운 뒤 캐릭터 간 통과율 차이가 의도한 개성 차이 안에 있는지 본다.

## 10. 구현 범위

| 층 | 변경 | 비고 |
|---|---|---|
| `domain/relationship/rules.py` | 어휘 v3(22종), novelty 바닥 10%, 카테고리 매핑 | 기존 v1·v2는 pin 호환으로 보존 |
| `domain/relationship/` 신규 | 공략도 누적기(카테고리 상한, 턴 상한, 가중치 조회) | evidence ledger 위에서 결정론적으로 재계산 가능해야 한다 |
| `domain/chapter/contract.py`, `settlement.py` | `GateTable`에 `affinity_target`과 가중치 참조, 5단계 게이트 교체 | 7-슬롯 골격 유지 |
| 콘텐츠 번들 | 캐릭터별 가중치 표, assessor 프롬프트 v3(신규 코드·경계 짝·챕터별 RUSHED 기준) | backoffice 저작 경로 |
| API DTO | `affinity{score,target,categoryTotals}`, `reaction{polarity,category,turnTotal}` | `docs/deployment/chat-svc-internal-api.md` 개정 |
| 앱 | 게이지·자물쇠·턴 칩 | `apps/poc-web` |
| PRD | §7.5.2 어휘 표, §9.1.2 Metric Catalog v6, §9.1.3 PASS/FAIL 계약 | rule set·metric catalog·golden version 동반 상향 |

네 축과 `RelationshipEngine`은 그대로 둔다. 축은 프롬프트의 관계 온도와 진단에 계속 쓰이고, 공략도는 그 위에 얹는 별도 누적기다. 나중에 축이 필요 없다고 판단되면 그때 걷어낸다.

### 10.1 assessor 입력에서 캐릭터 문맥 제거 (2026-09-14 구현)

assessor 프롬프트는 writer와 같은 캐릭터 컨텍스트(페르소나 6천 자, 반응 루프가 담긴 관계 컨텍스트 6천~1만 자, 이전 챕터 참조)를 앞에 붙이고 있었다. 활성 15개 챕터에서 assessor 입력 1.4만~2.3만 자 중 이 블록이 62~76%였고, 평가 계약과 현재 턴은 4천 자 남짓이었다.

이 설계에서 "이 캐릭터가 무엇을 얼마나 좋아하는가"는 가중치 표로 옮겨 가므로 assessor는 캐릭터를 몰라도 된다. 사용자가 무엇을 했는지만 분류하면 되고, 그 행동이 이 캐릭터에게 얼마짜리인지는 표가 정한다. LLM은 관찰, 표는 평가라는 분리다. 같은 행동이 어느 캐릭터에서든 같은 코드로 잡혀 사용자가 보는 숫자의 일관성이 생기고, assessor 프롬프트와 골든 셋이 캐릭터 무관하게 하나로 줄며, 입력이 줄어 모델을 바꾸지 않아도 지연이 내려간다.

구현은 prompt frame `assessment.contextMode`다. `character`(기본)는 기존 wire를 byte-불변으로 유지하고, `scene`은 페르소나·반응 루프·이전 챕터 참조 대신 `[ASSESSMENT_CONTEXT]` 한 블록(actor, chapter/scene/stage, 장면 사실, `[SCENE_BOUNDARIES]`, 있으면 `[CHAPTER_PREREQUISITE]`)만 넣는다. 남기는 문맥의 근거는 다음과 같다. 챕터 단계와 장면 사실은 RUSHED_INTIMACY처럼 "지금 단계에 비해 과속인가"의 기준이고, 캐릭터의 직전 대사는 EMPATHETIC_RESPONSE·DISMISSIVE가 "그녀가 방금 한 말에 대해" 판단되기 때문에 현재 턴 쌍에 이미 들어 있으며, 최근 턴은 REMEMBERED_DETAIL과 반복 여부를 위해 history로 그대로 들어간다. 이전 챕터 archive는 assessor wire에서 빠지지만 provenance(`prior_chapter_uids`)에는 남는다.

`split-frame-r5-v29` = v28 + `assessment.contextMode="scene"`. `bump --frame`으로 활성 20챕터 번들·정의·5개 퀘스트·포인터를 재발급했다. 측정(예시 대화 12줄 포함) 결과 assessor 입력은 챕터별 62~73% 줄었다(예: HAN_SOMIN_DATE_REHEARSAL_ROOM 19,709자 → 5,785자). 지연과 골든 셋 코드 일치율은 아직 측정하지 않았다(§9).

한 가지 남는 우려는 캐릭터별 허용 폭이다. 장난기 많은 캐릭터에게는 PLAYFUL_BANTER인 발화가 차분한 캐릭터에게는 AWKWARD_OVERSTEP일 수 있다. 캐릭터가 대화에서 어떻게 반응했는지는 전사에 남으므로 assessor가 그 반응을 보고 가를 수 있고, 반응이 같은데 선호만 다른 경우는 가중치가 처리한다. 이 가정이 깨지는 코드가 §9의 1·2단계에서 드러나면 그 코드만 장면 사실에 캐릭터 허용 폭 한 줄을 추가하는 것으로 대응한다.

### 10.2 발견: OpenAI 호환 엔드포인트는 마지막 system 블록만 전달했다 (2026-09-14)

§10.1의 live 비교(`scripts/assessor_context_mode_compare.py`, 활성 5캐릭터 챕터 1 실제 세션 30쌍)에서 두 모드의 provider 보고 prompt_tokens가 29쌍 전부 동일했다(문자 수는 1.3만 대 4.5천). 원시 HTTP로 재현한 결과 Google의 OpenAI 호환 엔드포인트(`/v1beta/openai/`)는 system 역할 메시지가 여러 개면 마지막 하나만 쓰고 앞선 것을 버린다(첫 system에 8,000자 → prompt_tokens 27, 마지막 system에 같은 글 → 4,018). 근거는 `outputs/assessor-context-mode-compare-20260914/analysis.md`.

컴파일된 프롬프트는 페르소나·관계 컨텍스트·역할 계약을 별도 SYSTEM 블록으로 내보내므로, 이 엔드포인트를 쓰는 역할은 계약 블록만 받고 있었다. 활성 설정 기준으로 영향을 받은 역할은 assessor(`assessor-gemini-3-6-flash-low-v1`)와 최종 대사 writer(`final-dialogue-gemini-3-6-flash-minimal-v1`)다. 일반 대사 writer는 Gemini 네이티브(`generate-content`)를 쓰고 `gemini_native._native_messages`가 SYSTEM 블록을 전부 합치므로 영향이 없다. 즉 §10.1의 "페르소나 제거"는 assessor 실효 입력을 바꾸지 않았고, 최종 고백·수락 대사는 페르소나 없이 생성되고 있었다.

수정은 `adapters/llm/chat_messages.py`의 `chat_completions_messages`다. 두 OpenAI 호환 어댑터가 SYSTEM 블록을 순서대로 하나의 선행 system 메시지로 병합해 보낸다(네이티브 어댑터와 같은 의미). 수정 뒤 6쌍 재측정(`report-merged-system.md`): provider 보고 토큰 character 6,552 / scene 2,068, 지연 p50 3,749ms / 2,339ms. 이제 scene 모드의 축소가 실제로 모델에 도달한다. 단, 이 지연 차이는 "수정으로 빨라졌다"가 아니라 "페르소나를 온전히 받게 된 character가 무거워졌다"는 뜻이다. 운영이 실제로 겪던 상태(마지막 블록만 도달, 약 1.8천 토큰)와 비교하면 scene(2.07천 토큰)은 같거나 미세하게 크므로 지연 개선은 없다. 6쌍의 p95는 최댓값 하나에 가까워 인용하지 않는다.

따라 오는 일 두 가지. 첫째, 최종 대사 writer가 처음으로 페르소나를 받게 되므로 최종 대사 품질을 골든 셋으로 다시 봐야 한다(의도한 동작이지만 배포 시 관찰 대상). 둘째, 같은 입력·같은 모드 재호출에서도 이유 코드가 바뀌는 샘플링 변동이 확인됐으므로(`report-control.md`), §9의 코드 일치율 측정은 쌍당 반복 호출 평균으로 해야 한다.

### 10.3 병렬 assessor와 페르소나 조각 (2026-09-15 합의, 미구현)

칩 지연 목표(대사 뒤 1~2초)는 모델 교체만으로는 닿지 않는다(3.6 minimal p50 2.9초, p95 8.6초; lite는 1.4초지만 판정이 무너짐 — `outputs/assessor-context-mode-compare-20260914/model-compare-flash-vs-lite.md`). 대신 사용자 메시지 수락 시점에 writer와 assessor를 동시에 띄우면 평가 시간이 대사 생성 뒤에 숨는다. 5인 팩 이후 topic 사건과 prerequisite가 없으므로 assessor가 이번 턴 캐릭터 대사를 기다릴 이유가 없다. FLIRTATIOUS_TENSION의 "되받음" 조건만 "직전 턴 캐릭터가 만든 기류를 사용자가 되받은" 방향으로 좁힌다.

이번 턴 캐릭터 반응이 없어지는 빈자리는 페르소나의 평가용 조각으로 메운다. 페르소나 전체(6천 자)는 판정을 바꾸지 않으면서 입력만 4배 키웠고 lite에서는 취향 목록을 SHARED_INTEREST로 오인하게 했다. 넣는 조각은 CAUSAL_CORE의 VALUES·NON_NEGOTIABLES·BLIND_SPOTS·FEARS(합쳐 1천 자 안팎)이고, 말투·일상 소재는 writer용이라 제외한다. 검증은 같은 30쌍에서 현재 턴 캐릭터 대사를 빼고 장면만·장면+조각·페르소나 전체 세 변형을 비교한다.

assessor 모델은 2026-09-15에 `assessor-gemini-3-6-flash-minimal-v1`로 통일했다(활성 15챕터 번들 재발급, `DEFAULT_ASSESSOR_MODEL_CONFIG_VERSION` 동기화). 병렬 호출이 되면 assessor 지연은 대사 생성 뒤에 숨으므로 판정을 잃는 lite 대신 판정이 같은 minimal을 택했다.

## 11. 근거와 한계

카테고리 선정은 끌림 연구(반응성: Reis·Clark·Holmes 2004, 자기 공개: Collins·Miller 1994, 호감의 상호성: Montoya·Horan 2014, 유사성: Montoya·Horton·Kirchner 2008, 유머·자신감 선호: Buss 1989, Lippa 2007, Hone·Hurst·Miller 2015)와 한국 연애 담론의 관용 표현("확신을 주는 남자", "자기 세계가 있는 남자", 이상형 설문의 유머·배려 상위)에서 끌어냈다. 후자는 학술 근거가 아니라 언어 관찰이다. 어느 쪽도 이 제품의 데이터가 아니므로 §9의 1·2단계가 이 어휘를 확정하는 실제 근거가 된다.
