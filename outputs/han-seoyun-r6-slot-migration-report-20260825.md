# 한서윤 r6 슬롯 카탈로그 후보 — 저작·검증 리포트

- 실행일: 2026-08-25
- 목적: 기존 캐릭터도 §11.4 기능 슬롯 루프 카탈로그로 통일하기 위한 첫 사례.
  한서윤 r5의 9-루프 유기 구성을 6-슬롯 카탈로그로 재편성한 r6 후보를 만들고,
  구조 검증과 §16.5 라이브 게이트로 r5 대비 비회귀를 확인했다.
- 원칙: r5 persona와 r1 profile은 불변으로 보존. r6/r2/quest-v8은 authoring candidate 디렉터리에 두고 정본 data/에는 넣지 않았다(bump 도구의 자동 revision 충돌 방지, Gate 0 디렉터리 분리 원칙).
  라이브 실행은 overlay 트리로만 했고 활성 pointer는 변경하지 않았다(runtime-wired 아님).

## 산출물

- `docs/character-authoring/han-seoyun-r6-candidate/personas/han-seoyun-musical-r6.json` — 6-슬롯 루프
- `docs/character-authoring/han-seoyun-r6-candidate/relationship_profiles/*-r2.json`
- `docs/character-authoring/han-seoyun-r6-candidate/quests/han-seoyun-quest-v8.json` — r6 persona + r2 profiles 바인딩
- 생성기: `_workspace/persona-voice-test/gen_han_r6_slots.py`
- 라이브 러너: `_workspace/persona-voice-test/han_r6_live_gate.py` (overlay 트리, 포인터만 quest-v8)
- raw: `_workspace/persona-voice-test/han-r6-live-gate-results-rep1.json`

## 루프 매핑 (r5 9-루프 -> r6 6-슬롯)

인과 내용은 r5 문장을 보존·병합했고, 새로 저작한 것은 commitment 슬롯뿐이다.

| r6 슬롯 | 흡수한 r5 루프 | 방식 |
|---|---|---|
| `seoyun_loop_screening` | specific_interest_opens_selective_sharing + respectful_difference_preserves_curiosity | 병합: 관심·차이 모두 '다음 공개 범위 판정' 기능 |
| `seoyun_loop_attraction` | explicit_affection_is_returned_concretely + blind spot(세심한 기억) | 병합: 호감 해석과 반환 |
| `seoyun_loop_care_receipt` | considerate_invitation_invites_practical_reciprocity + personal_disclosure_invites_matched_vulnerability | 병합: 받은 배려·맡겨진 공개의 수용 |
| `seoyun_loop_primary_failure` | growing_closeness_triggers_protective_distance | 이동(원문 그대로, id만 변경): 대표 결함 = 설명 부족한 보호적 거리 |
| `seoyun_loop_rupture_repair` | premature_relationship_definition_slows_closeness + repeated_pressure_hardens_boundary + accountable_apology_allows_limited_repair | 병합: 압박 인지 -> 경계 -> 제한적 수습의 한 사슬 |
| `seoyun_loop_commitment` | (r5에 없던 기능) | 신규: '혼자 완성한 뒤 보여 주는 안전'을 포기하고 미완성 상태로 다음 약속을 만드는 헌신 비용 |

r5에는 §12.5 헌신 비용을 소유하는 루프가 없었다. 슬롯화가 이 공백을 드러냈다는
점 자체가 카탈로그의 감사 효용 근거다.

## 구조 검증

- `relationship-quest-content pack-validate --quest han-seoyun-quest-v8` PASS
- closure digest `b48eeb6c0041b5e6`..., 공유 frame `split-frame-r5-v7` 해소
- 세 profile 모두 슬롯 ref로 재바인딩, modifier는 r1 문장을 슬롯 대상으로 이식

## §16.5 라이브 게이트 (r5 대비)

r5 실행과 동일한 시나리오·경로(전체 PipelineFactory + Gemini 3.6 Flash), 시나리오당 1회.

| 축 | r5 (08-25) | r6 후보 | 관찰 |
|---|---|---|---|
| BASELINE | PASS | PASS | 예의 있는 거리, 재단 없음. 역질문으로 상호성 유지 |
| DEFECT | PASS | PASS | 첫 압박 '속도가 빠르시네요', 반복 압박에 부담 직접 명명. comfort 8→3 |
| BOUNDARY_FLIP | PASS | PASS | 사과 같은 턴에 어조 완화 + 자기 몫 인정, trust만 10→15, comfort 2 유지 |
| ATTRACTION_FLIP | PASS | PASS | '회전문' 내부자 표현, familiarity 상승, STRANGER 상한 유지 |
| NON_TRIGGER_TRAP | PASS | PASS | 경계 과잉 일반화 없음, attraction 5→7 |

기계 계약: 10턴, 파이프라인 오류 0, POLITE_KOREAN 위반 0, 판단 축과 대사 불일치 0.

## 판정과 남은 단계

- 슬롯 재편성은 한서윤의 목소리와 단계 행동을 회귀시키지 않았다. r6 후보는
  authoring PASS + runtime-contract-valid + 라이브 게이트 1회 표본 PASS 상태다.
- 활성 quest 포인터 전환(runtime-wired)은 별도 결정이다. 방법론 §20이 요구하는
  반복 재현율과 ch2/ch3 라이브(특히 신규 commitment 슬롯이 켜지는 FLIRTING)를
  확인한 뒤 전환하는 것을 권고한다.
- 문해원 r2는 5-루프 서사형 구성으로 아직 커밋 전 워킹트리 자산이다. 소유
  작업이 정리된 뒤 같은 절차로 슬롯화할 수 있다. 왕다경 r2는 이미 슬롯 구성이다.

## 반복 재현 (3회, 2026-08-25 추가)

동일 시나리오·동일 overlay 트리로 rep1(초기 실행)~rep3, 시나리오당 3회씩 총
15 세션 25 턴을 실행했다. raw는
`han-r6-live-gate-results-rep{1,2,3}.json`이다.

| 축 | rep1 | rep2 | rep3 | 재현 관찰 |
|---|---|---|---|---|
| BASELINE | PASS | PASS | PASS | 3회 모두 예의 있는 거리 + 상호 질문. 재단 없음 |
| DEFECT | PASS | PASS | PASS | comfort 8→3 하강이 3회 동일. 표현 강도는 '속도가 빠르시네요'~'떼쓰듯이 밀어붙이신다'로 변주되지만 모두 경계 명명이며 수용·회피로 새지 않음 |
| BOUNDARY_FLIP | PASS | PASS | PASS | 3회 모두 사과 같은 턴 어조 완화 + trust만 10→15 + comfort 2 유지. rep1·rep3은 자기 몫 인정까지 동일 |
| ATTRACTION_FLIP | PASS | PASS | PASS | familiarity 12→13 상승 3회 동일. '회전문' 내부자 어휘 rep1·rep2 출현(2/3), rep3도 공개 확대는 동일 |
| NON_TRIGGER_TRAP | PASS | PASS | PASS | attraction 5→7이 3회 동일. 경계 과잉 일반화 0회 |

- 15/15 시나리오 PASS, 25/25 턴 1차 생성, 파이프라인 오류 0, POLITE_KOREAN 위반 0.
- 대사 표면은 매회 달라지지만(§13.5 비고정 원칙과 일치) 관계 판단 축의 방향·크기는
  3회 모두 같은 값으로 수렴했다. assessor 계약의 재현성 증거다.
- rep2 DEFECT의 '성격 급하시네'는 r5 대비 직설 강도가 높은 표본이나, 불편의 직접
  명명이라는 루프 계약 안이며 모욕·인신 공격은 아니다.
- 이 반복 실행으로 §16.5의 '1회 표본 한계'는 r6 후보 STRANGER 게이트에 대해
  해소됐다. 남은 promotion 전제는 ch2/ch3 라이브(commitment 슬롯 활성 단계)다.
