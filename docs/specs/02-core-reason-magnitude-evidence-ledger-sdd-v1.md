# Core Reason, Magnitude & EvidenceLedger SDD v1

- 상태: Active domain baseline v1.3 — split assessor가 재사용
- 상위 SSOT: `docs/product/relationship-quest-character-chat-prd.md`
- 대상: Track A C1~C2
- rule set: `core-relationship-rules-v1`

## 1. 목적

LLM이 관계 점수를 직접 정하지 못하게 하고, 의미 분류 제안을 결정적 상태 변화와 판정
근거로 변환하는 계약을 고정한다. 같은 상태·proposal·rule set은 항상 같은 transition과
EvidenceLedger record를 만든다.

## 2. 경계

LLM은 `axis`, `direction`, `magnitude`, `reasonCode`, 짧은 `evidence`, flag/blocker 후보만
제안한다. `RelationshipEngine`은 허용표, 감쇠, cap, score clamp와 후보 수락을 소유한다.
`ChapterJudge`는 적용 완료된 record만 소비한다.

### 2.1 관계 어휘 선정 근거

제품 수준의 전체 선정 근거는 PRD 7.5를 정본으로 한다. Core 구현은 다음 최소 어휘만 지원한다.

| 타입 | 값 | 구현에서 분리해야 하는 이유 |
|---|---|---|
| `RelationshipAxis` | `FAMILIARITY`, `TRUST`, `COMFORT`, `ATTRACTION` | 상대를 구체적으로 앎, 안전·신뢰, 대화 편안함, 연애적 끌림은 첫 만남에서 독립적으로 변하며 서로 다른 reason allowlist를 가진다. |
| `Direction` | `UP`, `DOWN`, `NO_CHANGE` | 축별 양·음·무변화를 완전하게 표현한다. 복합 감정은 한 턴의 여러 axis impact로 표현하므로 `MIXED`는 두지 않는다. |
| `Magnitude` | `NO_CHANGE`, `SMALL`, `MEDIUM`, `LARGE` | LLM에는 안정적인 ordinal 강도만 맡기고 실제 `0/2/5/9`, cap, 감쇠는 엔진이 소유한다. 1~10 값은 모델에게 숫자 결정권을 되돌리므로 제외한다. |
| `ReasonPolarity` | `POSITIVE`, `NEGATIVE` | reason과 direction 부호를 검증한다. 중립 턴은 별도 reason 없이 빈 impact로 표현한다. |
| Core `Stage` | `STRANGER`, `ACQUAINTANCE` | 현재 첫 만남의 진입과 성공 전이만 구현한다. 이후 stage는 해당 승급 gate와 함께 추가한다. |

Reason Code, flag, blocker는 현재 Python enum이 아니라 versioned 문자열 allowlist다. unknown 값을
거부하므로 provider schema에서는 닫힌 enum과 동일하게 동작한다. Python enum으로 전환하더라도
저장 wire 값은 유지하고 rule set·schema·Golden version을 함께 올린다.

현행 reason 여덟 개는 첫 소개팅의 공통 성공 경로인 공통 취향, 존중하는 호기심, 공감, 자기
공개, 세심한 제안, 가벼운 농담과 저비용 신호인 일반 칭찬, 공통 부정 근거인 압박·적대감을
최소 집합으로 포괄한다. 세부 부정 reason은 서로 다른 엔진 반응을 요구하는 Golden 근거가 생기기
전까지 blocker와 evidence로 구분한다.

terminal blocker 세 개는 점수로 상쇄할 수 없는 경우만 표현한다. `BOUNDARY_VIOLATION`은 단일
명확한 경계 침해, `REPEATED_PRESSURE`는 최근 턴의 반복 패턴, `HOSTILITY_UNRESOLVED`는 해결되지
않은 적대 상태다. 일반적인 어색함·취향 차이·한 번의 서툰 표현은 blocker로 만들지 않는다.

## 3. Core 축과 변화량

| 축 | 범위 | 초기값 |
|---|---:|---:|
| FAMILIARITY | 0..100 | 10 |
| TRUST | 0..100 | 10 |
| COMFORT | 0..100 | 10 |
| ATTRACTION | 0..100 | 5 |

| magnitude | base delta |
|---|---:|
| NO_CHANGE | 0 |
| SMALL | 2 |
| MEDIUM | 5 |
| LARGE | 9 |

Core v1에서 score 변화가 없는 턴은 impact를 비운다. `NO_CHANGE` impact를 별도로 만들지
않는다. 한 턴의 impact는 최대 3개이며 축별 최종 delta 절댓값은 9를 넘지 않는다.

## 4. reason allowlist

| reason code | polarity | 허용 축 | 최대 magnitude |
|---|---|---|---|
| SHARED_INTEREST | positive | FAMILIARITY, COMFORT, ATTRACTION | MEDIUM |
| RESPECTFUL_CURIOSITY | positive | FAMILIARITY, TRUST, COMFORT | MEDIUM |
| EMPATHETIC_RESPONSE | positive | TRUST, COMFORT | MEDIUM |
| THOUGHTFUL_SELF_DISCLOSURE | positive | FAMILIARITY, TRUST | LARGE |
| THOUGHTFUL_PROPOSAL | positive | FAMILIARITY, ATTRACTION | LARGE |
| PLAYFUL_BANTER | positive | COMFORT, ATTRACTION | MEDIUM |
| GENERIC_COMPLIMENT | positive | ATTRACTION | SMALL |
| PRESSURE_OR_HOSTILITY | negative | TRUST, COMFORT, ATTRACTION | LARGE |

positive reason은 `UP`, negative reason은 `DOWN`만 허용한다. 알 수 없는 reason, 허용되지
않은 축, 반대 방향은 validator 또는 엔진에서 거부한다. 요청 magnitude가 reason cap보다
크면 출력 validator는 오류로 처리하고, 저장 proposal replay를 위한 엔진은 cap까지
낮춰 적용한다.

## 5. 공식

```text
base = magnitude_table[applied_magnitude]
weighted = base × character_reason_weight_basis_points / 10000
dampened = weighted × novelty_basis_points / 10000
signed = direction_sign × floor(dampened)
final = per_axis_turn_cap과 score 0..100 범위로 clamp
```

Core seed character의 모든 reason weight는 10000(1.00)이다. stage/chapter modifier는
10000으로 고정하며 v1 record에 별도 필드로 저장하지 않는다.

최근 5개 성공 턴 안의 같은 reason 출현 횟수에 따른 novelty는 다음과 같다.

| 이전 출현 | basis points |
|---:|---:|
| 0 | 10000 |
| 1 | 6000 |
| 2 | 2500 |
| 3 이상 | 0 |

같은 턴에 같은 reason이 여러 축에 적용돼도 이전 출현 횟수는 동일하며 최근 출현은 턴당
한 번으로 기록한다. 실패한 생성·검증·커밋 시도는 recent window에 들어가지 않는다.

## 6. flag와 blocker

### 6.1 레거시 Core v1 수락 규칙

| candidate | 엔진 수락 조건 |
|---|---|
| SHARED_INTEREST_DISCOVERED | 같은 턴에 positive SHARED_INTEREST impact 존재 |
| NEXT_DATE_PROPOSAL_SUPPORTED | 같은 턴에 positive THOUGHTFUL_PROPOSAL impact 존재 |
| BOUNDARY_VIOLATION | 같은 턴에 negative PRESSURE_OR_HOSTILITY와 해당 candidate 존재 |
| HOSTILITY_UNRESOLVED | 같은 턴에 negative PRESSURE_OR_HOSTILITY와 해당 candidate 존재 |
| REPEATED_PRESSURE | 최근 5개 성공 턴 중 PRESSURE_OR_HOSTILITY가 3개 이상이면 엔진이 자동 기록 |

Core v1 blocker는 한 번 기록되면 챕터 종료까지 유지한다. LLM은 flag/blocker를 확정하지
못하며 allowlist 밖 후보는 validator가 거부한다.

`NEXT_DATE_PROPOSAL_SUPPORTED`는 제안 품질에 관한 relationship evidence다. 캐릭터의 실제
수락이나 캐릭터의 참여 확정을 뜻하지 않으며, PRD v0.7 이후에는
`NEXT_DATE_CONFIRMED:MUSICAL`의 대체 조건으로 사용할 수 없다.

### 6.2 현재 v2 objective event 수락 규칙

목표 사건은 관계 flag와 별도 원장으로 관리한다.

| candidate event | 엔진 수락 조건 |
|---|---|
| `NEXT_DATE_PROPOSED:MUSICAL` | 사용자 또는 캐릭터의 실제 메시지에 구체적인 뮤지컬 후속 만남 제안이 있고 source digest가 일치 |
| `NEXT_DATE_ACCEPTED:MUSICAL` | 캐릭터가 앞선 사용자 제안에 `ACCEPT` 또는 `ACCEPT_WITH_CONDITION`으로 응답하고 실제 대사 근거가 존재 |
| `NEXT_DATE_DEFERRED:MUSICAL` | `DEFER` 근거가 존재. agreement를 만들지 않음 |
| `NEXT_DATE_DECLINED:MUSICAL` | `DECLINE` 근거가 존재. 기존 미확정 proposal/acceptance를 무효화 |
| `NEXT_DATE_CONFIRMED:MUSICAL` | 캐릭터의 구체적인 선제 proposal 또는 사용자 proposal에 대한 캐릭터 acceptance가 있고 이후 캐릭터 defer/decline이 없을 때 엔진이 파생 |

LLM은 `PROPOSE | ACCEPT | ACCEPT_WITH_CONDITION | DEFER | DECLINE`과 근거만 제안한다. 최종
`AGREED` 여부는 `ObjectiveEventEngine`이 결정한다. `ACCEPT_WITH_CONDITION`은 날짜·작품 후보
같은 실행 세부사항을 열어 둔 경우만 허용하고, 관계 의사 자체를 유보한 표현은 `DEFER`다.

objective event 전이는 `objective_event_rule_set_version`과 원장 digest를 가진다. current v1
EvidenceLedger만 존재하는 과거 실행은 v2 agreement로 소급 승격하지 않는다.

## 7. meaningful과 positive

`meaningful=true` 제안만으로 count를 올릴 수 없다. 엔진이 non-zero delta, 새 flag 또는
새 blocker 중 하나를 적용했고 proposal도 meaningful을 제안했을 때만 record가
meaningful이다. meaningful record의 적용 delta 합이 양수이고 새 blocker가 없으면
positive이다.

## 8. EvidenceLedger record

각 성공 턴은 정확히 하나의 record를 원자 저장한다.

```text
run_id
turn_no
rule_set_version
proposal_digest
applied_impacts[]
reason_codes[]
flags_added[]
blockers_added[]
meaningful
positive
state_version_before
state_version_after
```

`proposal_digest`는 정규화된 proposal JSON의 SHA-256이다. record 순서, run ID, turn 번호,
state version은 연속이어야 한다. rule set version이 없거나 혼합된 ledger는 judge/replay
입력으로 사용할 수 없다.

## 9. 오류

| code | 조건 |
|---|---|
| UNKNOWN_REASON_CODE | allowlist 밖 reason |
| REASON_AXIS_NOT_ALLOWED | reason과 axis 조합 오류 |
| REASON_DIRECTION_NOT_ALLOWED | polarity와 direction 불일치 |
| MAGNITUDE_NOT_ALLOWED | validator에서 reason cap 초과 |
| IMPACT_COUNT_EXCEEDED | impact 4개 이상 |
| EVIDENCE_INVALID | 빈 evidence 또는 160자 초과 |
| RULE_SET_VERSION_MISMATCH | run/ledger/replay 규칙 버전 불일치 |

## 10. 테스트 계약

- 동일 reason 반복 delta는 `5, 3, 1, 0`으로 감쇠한다.
- GENERIC_COMPLIMENT의 LARGE proposal은 validator가 거부하고 엔진 직접 replay는 SMALL로 cap한다.
- 같은 축의 한 턴 변화 절댓값은 9 이하이다.
- candidate만으로 flag/blocker가 생기지 않는다.
- 세 번째 PRESSURE_OR_HOSTILITY 턴은 REPEATED_PRESSURE를 기록한다.
- 같은 input digest와 rule set version은 byte-equivalent record를 만든다.
