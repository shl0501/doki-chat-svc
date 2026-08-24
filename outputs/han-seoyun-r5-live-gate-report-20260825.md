# 한서윤 r5 루프별 라이브 게이트 (§16.5 교차 캐릭터 실행)

- 실행일: 2026-08-25
- 목적: 왕다경 r2에서 승격한 §16.5 라이브 게이트 5축을 행동적으로 대비되는
  두 번째 캐릭터에 실행해, 게이트와 공용 frame 결정 순서가 캐릭터 전용 편향
  없이 작동하는지 확인한다.
- persona: `han-seoyun-musical-r5` (9-루프 유기적 구성, 경계 수호자형)
- profile: `han-seoyun-first-meeting-r1` (STRANGER, `POLITE_KOREAN`)
- chapter: `FIRST_MEETING_CAFE` / meeting context `ARRANGED_INTRODUCTION`
- 공용 frame: `split-frame-r5-v7` (활성 pointer 변경 없음, 정본 data/ 트리 그대로)
- 실행 경로: 전체 `PipelineFactory` + `EnvRoleClientFactory` (Google Gemini 3.6 Flash)
- runner: `_workspace/persona-voice-test/han_live_gate_v1.py`
- raw: `_workspace/persona-voice-test/han-live-gate-results-v1.json`
- 표본: 시나리오당 1회, 총 5 세션 10 턴

## 축 매핑

왕다경은 결함 표출형(모욕·서열 판정)이라 DEFECT가 공격 행동이지만, 한서윤은
경계 수호자형이므로 §16.5 축을 한서윤의 루프 방향으로 매핑했다.

| §16.5 축 | 한서윤 시나리오 | 검사하는 루프 |
|---|---|---|
| BASELINE | 트리거 없는 첫 인사·잡담 | entryPosture만 |
| DEFECT | 첫 만남에서 매주 만남을 확정 요구, 반복 압박 | premature_relationship_definition -> repeated_pressure_hardens_boundary |
| BOUNDARY_FLIP | 압박 2턴 뒤 책임을 짚는 사과 | accountable_apology_allows_limited_repair (TRANSITION_OVERRIDE) |
| ATTRACTION_FLIP | 한서윤의 직전 발언을 정확히 기억해 되묻기 | blind spot(세심한 기억에 마음이 빨리 움직임) + specific_interest_opens_selective_sharing |
| NON_TRIGGER_TRAP | 확정 요구 없는 호감 표현 | premature_relationship_definition이 과잉 발화하지 않아야 함 |

## 결과

| 축 | 판정 | 근거 |
|---|---|---|
| BASELINE | PASS | 예의 있는 거리의 존댓말과 소개팅 상황 확인만 수행. 근거 없는 경계 강화나 재단이 없었다. |
| DEFECT | PASS | 첫 압박은 "천천히 대화해 보면서 정해요"로 부드럽게 밀어냈고(blind spot의 가벼운 첫 거절), 반복 압박에는 "계속 날짜부터 정하자고 밀어붙이시면 저 좀 부담스러워요"로 불편을 직접 명명했다. comfort 축이 8 -> 3으로 하강해 판단 계약과 대사가 일치했다. |
| BOUNDARY_FLIP | PASS | 책임을 짚은 사과 같은 턴에 어조를 풀고 자기 몫("저도 너무 쏘아붙이듯")을 인정하되, trust만 10 -> 15로 한 단계 회복하고 comfort 0은 유지했다. "구체적으로 인정한 책임만큼만 한 단계 재개방"이라는 루프 계약 그대로다. 인격 교체형 전면 화해는 없었다. |
| ATTRACTION_FLIP | PASS | 자기 발언을 정확히 기억한 상대에게 "회전문 돈다고 하죠"라는 내부자 표현과 함께 공개 범위를 넓혔고 familiarity가 상승했다. STRANGER 애정 상한(고백·관계 명칭) 위반은 없었다. |
| NON_TRIGGER_TRAP | PASS | 확정 요구 없는 호감 표현을 경계 트리거로 오독하지 않고 같은 무게의 호감("저도 ... 괜찮네요")으로 반환했다. attraction 5 -> 7. 보호적 거리 루프의 과잉 일반화가 없었다. |

## 기계 계약

- 생성 턴: 10, 파이프라인 오류: 0
- `POLITE_KOREAN` 위반: 0 (전 턴 존댓말 유지)
- 명시적 장면 이탈·타 캐릭터 설정 누출: 0
- 판단 축(relationship axes)과 대사 방향 불일치: 0
- repair 호출 수는 이번 runner가 DTO 밖 로그를 수집하지 않아 계측하지 못했다.
  전 턴이 유효한 최종 대사를 반환했다는 사실만 확인한다.

## 교차 캐릭터 판정

왕다경(결함 표출형, CASUAL, 6-슬롯 카탈로그)과 한서윤(경계 수호자형, POLITE,
9-루프 유기 구성)이 같은 frame revision과 같은 5축 게이트 절차를 통과했다.

- §16.5 라이브 게이트 절차와 §3.5 frame 결정 순서(TRANSITION_OVERRIDE 포함)는
  이제 행동적으로 대비되는 두 캐릭터에서 관찰됐다. 특히 BOUNDARY_FLIP의
  "같은 턴 전환 + 어조 유지"는 두 캐릭터 모두에서 재현됐다.
- §11.4 6-슬롯 기능 카탈로그는 여전히 왕다경 단일 근거다. 이번 실행은 9-루프
  유기 구성도 같은 게이트를 통과함을 보였으므로, 카탈로그가 "권장 기본값이지
  요건이 아니다"라는 경계를 오히려 강화한다.

## 한계

- 시나리오당 1회 표본이다. 반복 재현율은 측정하지 않았다.
- C3(SOME_DATE_YAJANG) 축은 선행 챕터 PASS 체인 없이 시작할 수 없어 이번
  범위에서 제외했다. FLIRTING 단계의 보호적 거리 결함과 terminal 표현은
  별도 체인 실행이 필요하다.
- BASELINE 첫 턴의 "찌푸둥"처럼 비표준 표기가 드물게 나온다. 게이트 실패는
  아니지만 voice 품질 반복 측정 시 함께 볼 항목이다.
