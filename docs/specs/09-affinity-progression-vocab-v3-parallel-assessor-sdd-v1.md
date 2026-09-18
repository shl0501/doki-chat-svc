# SDD 09 — 공략도 진행도 · 관계 근거 어휘 v3 · 병렬 assessor

- 문서 상태: Draft v1.0
- 기준일: 2026-09-15
- 상위 문서: PRD Draft v0.21 §7.5·§9 (§9.1.2 Metric Catalog v6·§9.1.3 PASS/FAIL 계약은 이 SDD를 반영해 v0.21 확정 항목 23으로 개정됐다 — `metric_catalog_version`·`settlement_rule_set_version` 문자열과 Golden v6.0.0 재고정 발행만 남아 있다), SDD 07(챕터 계약 일반화 — 게이트 인터프리터 정본), SDD 06(비동기 assessment·final settlement)
- 설계 정본: `docs/superpowers/specs/2026-09-14-affinity-score-evidence-vocab-v3-design.md` (§5 계산식·§5.1 보정 근거·§8 게이지·§8.1 원장 소유·§10.3 병렬 assessor)
- 경계 정본: api-svc `llmwiki/decisions/ADR-0017-conversation-progression-ownership.md`
- 선행 구현(2026-09-14~15, Phase A Task 0에서 커밋): frame `assessment.contextMode=scene`(v29), OpenAI 호환 어댑터 system 블록 병합(`adapters/llm/chat_messages.py`), assessor 모델 `assessor-gemini-3-6-flash-minimal-v1` 통일
- 구현 계획: Phase A `docs/superpowers/plans/2026-09-15-affinity-progression-phase-a.md`. Phase B·C는 A 완료 뒤 별도 계획

이 문서는 SDD 07이 정의한 계약 인터프리터·정산 판사·split runtime을 반복 기술하지 않는다. 그 골격 위에서 (1) 정산 readiness 게이트를 4/2 개수에서 공략도 점수로 바꾸고, (2) assessor 어휘를 13종에서 22종으로 늘리며, (3) 턴 응답에 공략도와 카테고리 칩을 싣고, (4) assessor를 writer와 병렬로 띄우기 위해 바뀌는 코드 계약만 적는다.

## 1. 목적

테스터는 챕터를 통과했지만 "한 자 한 자 치는 게 피로하다"고 했다. 원인은 매 턴의 효과를 알 수 있는 즉각 피드백이 없다는 것이다(설계 §1). 이 SDD는 다음을 코드 계약으로 확정한다.

1. 사용자에게 보이는 진행도는 **공략도** 하나다. 캐릭터마다 게이지 하나가 챕터를 넘어 이어지고, 챕터 목표가 단계 선이다. 계산 단위는 챕터다.
2. 공략도는 evidence 원장에서 결정론적으로 재계산되는 값이다. LLM은 이유 코드만 내고, 점수·상한·감쇠·가중치·통과 판정은 코드가 한다.
3. 통과 조건은 "terminal blocker 없음 → 사용자 terminal action → 공략도 ≥ 챕터 목표"다. 기존 `min_positive_meaningful=4`·`min_distinct_reasons=2`는 점수 누적과 카테고리 상한이 흡수한다.
4. assessor는 사용자 행동을 분류하고, 캐릭터가 그 행동을 얼마나 반기는지는 가중치 표가 정한다. 그래서 assessor는 이번 턴 캐릭터 대사를 기다리지 않고 writer와 병렬로 뜬다.

## 2. 확정 결정

| 항목 | 결정 |
|---|---|
| 점수 원천 | `TurnEvidenceRecord.reason_codes`(assessor 이유 코드). `applied_impacts.delta`(4축 delta)와 magnitude는 점수에 쓰지 않는다 — 활성 assessor는 magnitude를 65건 중 64건 SMALL로 내서 신호가 없다(설계 §5.1). |
| 계산 단위 | 챕터(run). 감쇠·카테고리 상한·구간 점수는 run마다 0에서 시작한다. 이어지는 게이지 표시는 api-svc가 통과한 챕터 수로 오프셋을 더한다(§10). |
| 계산식 | `gain = base(code) × weight(chapter definition, category) × novelty(prior_count(code))`, 카테고리 상한 40, 턴 상한 20, 부정은 감쇠 없이 차감, 구간 점수 0~100 clamp. 값은 §3.2. |
| 어휘 | `relationship-rules-v3`: 긍정 14 + GENERIC_COMPLIMENT + 부정 7 = 22종. 기존 13종 정의 불변, 신규 9종 추가(§4). 카테고리 5종은 코드에 고정 매핑. |
| 게이트 | `GateTable`에 `affinity: AffinityGate | None` 추가. 있으면 5단계 readiness를 `affinity_score >= target`으로 판정하고, 없으면 기존 4/2 판정(아카이브 챕터·골든 v5 회귀 호환). |
| 가중치 위치 | 챕터 정의 `runtime.gate.affinity`(챕터 정의는 캐릭터별이므로 캐릭터 × 챕터 행렬이 자연히 된다). 코드에 캐릭터 이름을 넣지 않는다. |
| 영속화 | 새 테이블 없음. 공략도는 evidence 원장에서 매번 재계산하고(≤10턴), 정산 시 `FinalSettlementMetrics`에 스냅샷으로 남긴다. |
| API | run DTO·턴 결과 DTO에 `affinity{score,target,categoryTotals,lastTurn}`, `reaction`에 `category`·`turnTotal` 추가. 4축 `relationship.axes/deltas`는 유지(내부 진단·호환). |
| 병렬 assessor | 사용자 메시지 접수 시 dialogue 생성과 동시에 assessment 잡을 만든다. 입력에서 `characterDialogue`가 빠진다(§8). 결과 전달은 `GET /events`의 새 `assessment_ready` 이벤트와 run DTO. |
| assessor 문맥 | frame `assessment.contextMode=scene` 유지 + 선택 `personaSlice`(VALUES·NON_NEGOTIABLES·BLIND_SPOTS·FEARS). 조각 도입 여부는 Phase B 실험으로 결정(§8.4). |
| 버전 | `settlement_rule_set_version=affinity-settlement-rules-v1`, `metric_catalog_version=affinity-metrics-v6`, `relationship_rule_set_version=relationship-rules-v3`, assessor 응답 스키마 `turn-assessment-v2`. 골든 셋은 v6.0.0으로 재고정. |

## 3. 도메인 모델 (`domain/relationship/affinity.py`, 신규)

### 3.1 타입

```python
class AffinityCategory(StrEnum):
    INTEREST = "INTEREST"      # 관심
    CARE = "CARE"              # 배려
    CHARM = "CHARM"            # 매력
    SINCERITY = "SINCERITY"    # 진심
    CERTAINTY = "CERTAINTY"    # 확신

CATEGORY_OF: Mapping[str, AffinityCategory]   # reason code → category. GENERIC_COMPLIMENT는 CHARM으로 표시하되 base 4.

@dataclass(frozen=True, slots=True)
class AffinityRules:
    version: str                                   # "affinity-rules-v1"
    base_by_code: Mapping[str, int]                # 기본 10, GENERIC_COMPLIMENT 4
    penalty_by_code: Mapping[str, int]             # 부정 코드 → 차감
    novelty_basis_points: tuple[int, ...]          # (10_000, 7_000, 5_000, 3_000); 마지막 값이 바닥
    category_cap: int                              # 40
    turn_cap: int                                  # 20

@dataclass(frozen=True, slots=True)
class AffinityGate:                                # GateTable 슬롯
    target: int                                    # 챕터 목표(예: 50)
    category_weights: Mapping[AffinityCategory, int]   # basis points, 5_000~15_000
    rules_version: str                             # AffinityRules.version 핀

@dataclass(frozen=True, slots=True)
class TurnAffinity:
    turn_no: int
    gains: tuple[tuple[str, int], ...]             # (reason code, 적용 점수) — 상한 적용 후
    penalty: int
    turn_total: int                                # clamp(Σgain, 0, turn_cap) − penalty, 정수
    top_category: AffinityCategory | None          # 가장 큰 gain의 카테고리. gain이 없으면 None
    score_after: int

@dataclass(frozen=True, slots=True)
class AffinityLedger:
    run_id: str
    rules_version: str
    turns: tuple[TurnAffinity, ...]
    category_totals: Mapping[AffinityCategory, int]
    score: int                                     # 0~100

    @classmethod
    def from_evidence(cls, ledger: EvidenceLedger, *, gate: AffinityGate, rules: AffinityRules) -> AffinityLedger: ...
```

`from_evidence`는 순수 함수다. 같은 evidence 원장·같은 gate·같은 rules면 바이트 동일한 결과를 내야 하고, 정산 digest에 `rules_version`과 `score`가 들어간다.

### 3.2 계산 규칙 (rules v1 값)

턴 t의 `TurnEvidenceRecord.reason_codes`를 순회한다. 순서는 코드 문자열 정렬로 고정한다(결정론).

1. 긍정 코드 r: `g = base[r] × weight[category(r)] / 10_000 × novelty[min(prior_count(r), len−1)] / 10_000`. `prior_count`는 이 run에서 r이 앞선 턴에 등장한 횟수(같은 턴 중복은 1회로 센다). 나눗셈은 왼쪽에서 오른쪽으로 두 번 내림한다 — 가중치를 적용해 한 번 내리고, 그 정수에 감쇠를 적용해 다시 내린다(`(base × weight // 10_000) × novelty // 10_000`). 한 번에 곱한 뒤 마지막에만 내리면 값이 달라지므로 순서가 계약이다. 예로 base 10 · 가중치 0.8 · 감쇠 70%는 5(8 → 5)이지 5.6의 반올림이 아니다.
2. 카테고리 상한: `g = min(g, category_cap − category_total[category(r)])`, 0 미만이면 0. 적용 후 `category_total`에 더한다.
3. 턴 합: `gain_sum = min(Σg, turn_cap)`. 턴 상한으로 깎인 몫은 카테고리 누적에서도 되돌린다(마지막 코드부터 역순 차감).
4. 부정 코드: `penalty = Σ penalty_by_code[r]`. 감쇠·상한 없음.
5. `turn_total = round(gain_sum) − penalty`, `score_after = clamp(score_before + turn_total, 0, 100)`.
6. `top_category`는 g가 가장 큰 코드의 카테고리. 동률이면 코드 문자열 정렬 앞.

| 값 | rules v1 |
|---|---|
| base | 다섯 카테고리 코드 10, GENERIC_COMPLIMENT 4 |
| penalty | PRESSURE_OR_HOSTILITY 10, DISENGAGED_RESPONSE 5, SELF_ABSORBED 5, RUSHED_INTIMACY 5, DISMISSIVE 5, AWKWARD_OVERSTEP 3, INCONSISTENT 3 |
| novelty | 100% / 70% / 50% / 30%(바닥) |
| category_cap / turn_cap | 40 / 20 |

챕터 기본 가중치와 목표(설계 §6.1): 1장 관심 1.2·배려 1.2·매력 1.0·진심 0.8·확신 0.6, 목표 50. 2장 0.9/1.0/1.2/1.0/1.2, 목표 50. 3장 0.7/1.0/0.9/1.4/1.4, 목표 55. 캐릭터 계수(0.7~1.3, 평균 1.0 근처)를 곱한 최종값을 챕터 정의에 적는다.

### 3.3 기존 엔진과의 관계

`RelationshipEngine`(4축, novelty_basis_points 100/60/25/0, per-axis cap)은 그대로 둔다. 축은 프롬프트 관계 온도와 진단에 계속 쓰인다. `AffinityLedger`는 그 위에 얹는 별도 누적기이며 `TurnEvidenceRecord`만 읽는다. 두 감쇠 표가 다른 것은 의도다 — 축 감쇠는 4번째부터 0이라 "meaningful" 파생에 쓰이고, 공략도 감쇠는 바닥 30%라 칩이 "+0"이 되지 않는다.

## 4. 어휘 v3 (`domain/relationship/rules.py`)

`RelationshipRuleSet.v3()`는 `v2()`의 13종을 바이트 동일하게 유지하고 아래 9종을 추가한다. `for_version("relationship-rules-v3")`로 핀한다. 허용 축은 기존 코드의 관례(설계 §4.1 카테고리)에 맞춘다.

| 코드 | 극성 | max magnitude | 허용 축 | 카테고리 |
|---|---|---|---|---|
| REMEMBERED_DETAIL | + | MEDIUM | FAMILIARITY, TRUST | 관심 |
| CONSIDERATE_GESTURE | + | MEDIUM | TRUST, COMFORT | 배려 |
| OWN_WORLD | + | MEDIUM | FAMILIARITY, ATTRACTION | 매력 |
| CONFIDENT_STANCE | + | MEDIUM | ATTRACTION | 매력 |
| CLEAR_INTEREST | + | MEDIUM | ATTRACTION | 확신 |
| SELF_ABSORBED | − | MEDIUM | FAMILIARITY, COMFORT | — |
| RUSHED_INTIMACY | − | MEDIUM | COMFORT, TRUST | — |
| DISMISSIVE | − | MEDIUM | TRUST, COMFORT | — |
| INCONSISTENT | − | SMALL | TRUST | — |

카테고리 매핑(기존 13종): RESPECTFUL_CURIOSITY·SHARED_INTEREST → 관심, EMPATHETIC_RESPONSE·BOUNDARY_RESPECT → 배려, PLAYFUL_BANTER → 매력, THOUGHTFUL_SELF_DISCLOSURE·SINCERE_COMPLIMENT → 진심, FLIRTATIOUS_TENSION·THOUGHTFUL_PROPOSAL → 확신, GENERIC_COMPLIMENT → 매력(base 4). `CATEGORY_OF`는 v3 긍정 코드 전부를 덮어야 하며 빠진 코드가 있으면 import 시점에 실패한다.

assessor 쪽 변경:
- 응답 스키마 `TURN_ASSESSMENT_JSON_SCHEMA_VOCAB_V3`(`turn-assessment-v2`): `impacts[].reasonCode` enum이 22종. `characterDialogue`가 없는 입력에서도 유효하도록 `topicEventCandidates`는 항상 빈 배열(5인 팩 이후 topic 없음).
- frame `assessment.reasonSemantics`에 신규 9종 정의와 경계 짝 4쌍(OWN_WORLD↔SELF_ABSORBED, CONFIDENT_STANCE↔DISMISSIVE, CLEAR_INTEREST↔RUSHED_INTIMACY, REMEMBERED_DETAIL↔EMPATHETIC_RESPONSE)을 나란히 적는다. 새 frame 리비전(v30)으로 발행한다.
- FLIRTATIOUS_TENSION 성립 조건을 "직전 턴 캐릭터가 만든 기류를 현재 사용자 발화가 되받은 경우"로 좁힌다(병렬 호출에서 같은 턴 캐릭터 대사가 없다).
- RUSHED_INTIMACY 판정 기준은 챕터 단계에 따라 다르므로 bundle `assessment.contract`의 장면 로컬 규칙에 챕터별 문장을 둔다(1장: 호칭·연인 전제 금지, 3장: 고백 표현 허용).
- 검증기 `turn_proposal_validation`는 v3 코드의 극성·축 규칙을 v2와 같은 방식으로 강제한다.

## 5. 게이트와 정산 (`domain/chapter/contract.py`, `settlement.py`)

`GateTable`에 `affinity: AffinityGate | None = None`을 추가한다. `ChapterSettlementJudge.decide`의 5단계만 바뀐다.

```text
1. terminal blocker 존재                 → FAIL / DECLINE (불변)
2. terminal action 없음                  → 정산 없음 (불변)
3. phase gate                            → FAIL / DEFER (불변)
4. prerequisite 미달성                   → FAIL / DECLINE (불변; 활성 챕터는 prerequisite_kind=None이라 항상 통과)
5. readiness:
     gate.affinity is not None → AffinityLedger.from_evidence(...).score < gate.affinity.target
     gate.affinity is None     → 기존 4/2 판정
                                         → FAIL / DEFER, reason FAIL_RELATIONSHIP_READINESS_UNMET
6. PASS / ACCEPT (불변)
```

`FinalSettlementMetrics`에 `affinity_score: int | None`, `affinity_target: int | None`, `affinity_category_totals: tuple[tuple[str, int], ...]`, `affinity_rules_version: str | None`을 추가한다. `positive_meaningful_turns`·`distinct_positive_reasons`는 진단 지표로 남고 판정에는 쓰지 않는다. digest 입력에 새 필드가 들어가므로 `affinity`가 있는 계약의 digest는 바뀌고, 없는 계약(아카이브)은 바이트 동일해야 한다(§11 테스트).

`ChapterDefinition` 파서(`domain/chapter/definitions.py`): `runtime.gate.affinity = {"target": 50, "categoryWeights": {"INTEREST": 12000, ...}, "rulesVersion": "affinity-rules-v1"}`. 다섯 카테고리 모두 필수, 5_000~15_000 범위, target 1~100. `affinity`가 있으면 `minPositiveMeaningful`·`minDistinctReasons`는 무시되지만 파일에는 남겨도 된다(loader가 경고만).

## 6. 콘텐츠

- 챕터 정의: 활성 15챕터(자유 통화 제외)에 `runtime.gate.affinity` 추가. 캐릭터 계수는 콘텐츠 팀이 설계 §6.2 표를 채운 뒤 반영한다. 채워지기 전에는 챕터 기본 가중치 × 1.0으로 발행한다.
- 번들: `assessment.responseSchemaVersion=turn-assessment-v2`, `relationshipRuleSetVersion=relationship-rules-v3`, contract의 `[REASON_CODE_SPLIT]`에 챕터별 RUSHED_INTIMACY 기준. `promptVersion` 재발급.
- frame v30: `reasonSemantics` 확장, `contextMode=scene`, (Phase B) `personaSlice`.
- 발행: `content_release bump --frame split-frame-r5-v30` + 챕터 정의 재발급. `freeze_served_wire.py` 재생성.

## 7. API (`docs/deployment/chat-svc-internal-api.md` 개정)

run DTO와 턴 결과 DTO에 추가:

```json
"affinity": {
  "score": 32,
  "target": 50,
  "rulesVersion": "affinity-rules-v1",
  "categoryTotals": { "INTEREST": 17, "CARE": 10, "CHARM": 0, "SINCERITY": 5, "CERTAINTY": 0 },
  "lastTurn": { "turnNo": 4, "turnTotal": 7, "topCategory": "INTEREST", "gains": [["RESPECTFUL_CURIOSITY", 7]], "penalty": 0 }
},
"reaction": { "polarity": "POSITIVE", "category": "INTEREST", "turnTotal": 7, "label": "관심", "reasonCodes": ["RESPECTFUL_CURIOSITY"] }
```

- `affinity`는 assessment 계약이 있는 챕터에만 있고 자유 통화는 `null`.
- `reaction.label`은 카테고리 표시명(관심/배려/매력/진심/확신, 부정이면 가장 큰 차감 코드의 표시명, 변화 없으면 "변화 없음")으로 바꾼다. 표시명 문자열은 chat-svc 상수이며 앱이 다시 매핑해도 된다.
- `settlement`에 `affinityScore`, `affinityTarget`, `affinityCategoryTotals` 추가.
- `GET /v1/runs/{runId}/events`에 `assessment_ready` 이벤트(SSE id 있음, 저장·재생 대상): `{ "turnNo", "affinity", "reaction" }`. 인라인 POST 스트림은 바꾸지 않는다 — `output_ready` 시점에 이미 평가가 끝나 있으면 같은 payload를 `output_ready.affinity`에 함께 싣는다.
- 4축 `relationship.axes/deltas`는 그대로 둔다. 앱은 이 값을 표시하지 않는다.

## 8. 병렬 assessor (`application/turn_intake.py`, `inline_generation.py`, `assessment_input.py`)

### 8.1 현재

`commit_turn(..., enqueue_assessment=True)`가 dialogue 커밋과 같은 트랜잭션에서 assessment 잡을 만든다. 잡 입력은 `(history, current_user_message, character_dialogue)`이고, `assessment_input_fingerprint`가 셋을 모두 해시한다. 사용자는 "대사 생성 + 평가" 시간을 순차로 기다린다.

### 8.2 변경

1. `AssessmentPromptInput.character_dialogue: str | None`. None이면 `[CURRENT_COMMITTED_TURN]` JSON에서 `characterDialogue` 키를 뺀다. 검증기의 "evidence는 userMessage의 부분문자열" 규칙은 그대로다.
2. 사용자 메시지 접수(`turn_intake`)에서 dialogue 생성 admission 직후 `assessment_jobs`에 잡을 INSERT한다. 키는 `(run_id, turn_no, client_message_id)`, 상태 `PENDING_DIALOGUE`. 입력 fingerprint는 `(history, current_user_message)`만 해시한다.
3. assessment worker/inline 실행기는 `PENDING_DIALOGUE` 잡도 집는다. 결과는 `assessment_results`에 turn_no 없이 `client_message_id`로 먼저 쓰고, dialogue가 커밋되면 `commit_turn`이 같은 트랜잭션에서 그 결과를 turn_no에 결합해 evidence 원장에 적용한다(기존 적용 경로 재사용). dialogue가 먼저 커밋되고 평가가 늦으면 기존 경로(커밋된 잡을 나중에 적용)와 같다.
4. dialogue 생성이 실패해 턴이 커밋되지 않으면 잡은 `ORPHANED`로 표시하고 결과를 버리지 않는다. 같은 `client_message_id`로 재시도가 오면 그 결과를 재사용한다(사용자 메시지가 같으므로 입력이 같다).
5. `assessment_ready` 이벤트는 evidence 적용 커밋 뒤에 발행한다. 즉 사용자에게 보이는 값은 항상 원장에 반영된 값이다.
6. 정산 barrier(`chapter_close`)는 바뀌지 않는다. cutoff까지의 모든 턴이 `DONE`이어야 한다는 조건이 `PENDING_DIALOGUE`·`ORPHANED`를 자연히 배제한다.

### 8.3 불변식

- 한 턴의 evidence는 정확히 한 번 적용된다(기존 `EvidenceAppendBoundary`).
- 평가 결과는 dialogue 커밋 없이는 원장에 들어가지 않는다.
- `assessment_ready`는 `output_ready` 이전에 발행될 수 있다. 앱은 순서를 가정하지 않는다.

### 8.4 assessor 문맥 (Phase B 실험 후 확정)

frame `assessment.contextMode=scene`는 유지한다. 선택 필드 `assessment.personaSlice: list[str]`(예: `["CAUSAL_CORE/VALUES", "CAUSAL_CORE/NON_NEGOTIABLES", "CAUSAL_CORE/BLIND_SPOTS", "CAUSAL_CORE/FEARS"]`)가 있으면 `assessment_scene_context`가 그 섹션만 페르소나에서 뽑아 `[ASSESSMENT_CONTEXT]` 뒤에 `[CHARACTER_STANCE]`로 넣는다. 도입 여부는 같은 30쌍에서 `characterDialogue` 없이 장면만·장면+조각·페르소나 전체 세 변형을 `scripts/assessor_context_mode_compare.py`로 비교해 정한다. 판정 분포가 장면만과 같으면 넣지 않는다.

## 9. 영속화와 재계산

- 새 테이블 없음. `AffinityLedger`는 `run_query`가 run DTO를 만들 때 evidence 원장에서 재계산한다. 10턴 × 코드 몇 개라 비용은 무시할 수준이다.
- 정산 스냅샷(`FinalSettlementMetrics`)과 `settlement` DTO에 값이 박히므로, 이후 rules 버전이 바뀌어도 과거 run의 정산 결과는 재계산되지 않는다. 열린 run은 계약이 핀한 `rules_version`을 계속 쓴다(챕터 정의 → run content snapshot).
- `assessment_jobs`에 상태 `PENDING_DIALOGUE`·`ORPHANED`와 `client_message_id` 컬럼을 추가하는 마이그레이션 1건(`0015_parallel_assessment`).

## 10. api-svc 경계 (ADR-0017)

| 값 | 정본 | 이 SDD에서의 계약 |
|---|---|---|
| 챕터 구간 점수, 턴별 변화, 카테고리 누적, 통과 판정 | chat-svc | §3·§5·§7 |
| 회원×캐릭터 게이지 위치·현재 단계 | api-svc | `member_character`에 `affinity_score`(구간)·`affinity_offset`(통과한 챕터 목표 합)·`affinity_stage_targets`(챕터별 목표) — 기존 `affinity_{axis}` 4컬럼은 이 값으로 대체 |
| 턴 칩·게이지 값의 앱 전달 | api-svc 프록시 | chat-svc `assessment_ready`·run DTO를 그대로 전달. api-svc는 `offset + score`만 더한다 |
| 정산 반영 | api-svc `apply_settlement` | `settlement.affinityScore`를 읽어 offset을 올린다(PASS 시 `offset += target`). max()로 멱등 |

api-svc는 이유 코드·규칙 버전을 알지 않는다. 경계를 넘는 값은 score·target·categoryTotals·category 표시명뿐이다. api-svc 쪽 변경은 별도 ADR/SDD로 낸다.

## 11. 테스트

도메인(순수):
- `test_affinity_rules_v1_matches_design_table`: base·penalty·novelty·cap이 §3.2 값.
- `test_from_evidence_is_deterministic`: 같은 원장 두 번 → 동일 결과·digest.
- `test_category_cap_forces_diversity`: 한 코드만 10턴 → score 40, top_category 고정.
- `test_turn_cap_rolls_back_category_totals`: 한 턴 코드 3개(30) → turn_total 20, category_totals 합 20.
- `test_novelty_floor_never_zero`: 같은 코드 5회 → 마지막 gain 3.
- `test_penalty_ignores_novelty`: PRESSURE 3회 → 매번 −10.
- `test_real_session_trajectories`: 설계 §5.1 표의 5세션 evidence 픽스처(`tests/fixtures/affinity/*.json`) → 10턴 궤적 바이트 동일. 설계 표와 같은 조건, 즉 다섯 카테고리 가중치를 모두 1.0으로 둔 게이트로 비교한다. 목표 50에서 4세션 PASS 턴은 이하은 7·박세라 7·서지안 7·이서연 9이고 한소민은 45로 FAIL이다. (서지안을 8턴으로 적었던 초안은 오기였다 — 설계 §5.1 표의 서지안 7턴 값이 52라 그 표대로도 이미 목표를 넘는다. 실제 챕터 1 가중치에서의 값은 설계 §5.1 참조.)

정산:
- `test_gate_with_affinity_uses_score_not_counts`: 긍정 4턴·코드 2종이지만 score 34 → DEFER; score 50 → PASS.
- `test_gate_without_affinity_is_byte_identical`: 아카이브 한서윤 계약의 decision digest가 변경 전과 같다.
- `test_blocker_beats_full_score`: score 100 + BOUNDARY_VIOLATION → DECLINE.

어휘·프롬프트:
- `test_v3_keeps_v2_rules_byte_identical`, `test_category_of_covers_every_positive_code`, `test_schema_v2_enum_matches_rule_set_v3`, `test_frame_v30_semantics_name_each_boundary_pair`.
- served-wire 스냅샷 재생성 diff는 assessor 역할만 바뀌어야 한다.

병렬 assessor(실 PostgreSQL):
- `test_assessment_before_dialogue_commit_is_joined_on_commit`, `test_assessment_after_dialogue_commit_applies_once`, `test_orphaned_assessment_reused_on_retry`, `test_finalize_barrier_excludes_pending_dialogue_jobs`, `test_assessment_ready_event_is_replayable`.

라이브(수동, 골든): v6.0.0 골든 셋 재실행으로 PASS 시나리오가 PASS로 유지되는지, 통과 턴 분포가 6~9턴에 모이는지 확인. 이 범위는 실제 발행 가중치(1장 1.2/1.2/1.0/0.8/0.6) 기준이다 — 설계 §5.1의 "7~9턴"은 가중치 1.0 시뮬레이션 값이라 골든 판정에 그대로 쓰지 않는다. 코드 일치율은 쌍당 3회 호출 평균(설계 §10.2 샘플링 변동).

## 12. 단계

| Phase | 내용 | 배포 조건 |
|---|---|---|
| A | §3 affinity 모듈, §5 게이트, §4 어휘 v3, §6 콘텐츠(가중치 1.0), §7 run·정산 DTO의 `affinity` 블록, frame v30 | 도메인·정산 테스트 통과, 골든 v6.0.0 재고정, served-wire 재생성 |
| B | §8 병렬 assessor + 마이그레이션, §8.4 조각 실험 후 확정, `assessment_ready` 이벤트, §7 턴 칩(`reaction`)의 턴 응답 전달 | PostgreSQL 테스트 통과, 부하 프로파일(`normal-1000`)에서 assessment 큐 p95 회귀 없음 |
| C | 캐릭터 계수 표 반영, api-svc 원장 교체, 앱 게이지·칩 | 콘텐츠 팀 표 확정, api-svc ADR 승인 |

A는 B 없이 배포할 수 있다. 다만 A에서 사용자에게 도달하는 것은 run DTO와 정산 DTO의 `affinity` 블록, 즉 게이지 값까지다. 턴 칩은 A 범위가 아니다 — `reaction`을 만드는 함수는 이 계획 이전부터 제품 호출 지점이 없었고(정산 응답만 같은 키 집합을 쓴다), 칩이 턴에 붙으려면 그 턴의 평가 결과가 턴 응답과 함께 전달돼야 하는데 그 수송이 §8의 `assessment_ready`이기 때문이다. 그래서 칩 전달은 B에서 닫는다. B는 A 위에서만 의미가 있다.

## 13. 범위 밖 · 미결

- 캐릭터별 계수 값(설계 §6.2 빈 표). 콘텐츠 팀 결정.
- 챕터 2·3 목표 보정. 현재 50/55는 챕터 1 실제 세션 5개로만 잡은 값이다.
- assessor 모델의 1~2초 지연 목표. 병렬화로 대사 뒤에 숨기므로 이 SDD에서는 다루지 않는다. lite 후보는 few-shot 실험 뒤 별도 결정.
- magnitude 신호 복구. assessor가 크기를 실제로 구분하게 프롬프트를 고치면 `base_by_code`에 곱하는 항으로 rules v2에서 도입한다.
- 4축 `RelationshipEngine` 제거 여부. 이 SDD는 유지한다.
