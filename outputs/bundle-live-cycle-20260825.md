# 묶음 라이브 사이클 — 왕다경 ch2 r8 반복 + 한서윤 r6 ch2/ch3 (2026-08-25)

콘텐츠 결정 1·2(2026-08-25 확정)의 실행이다. 실행 경로는 전체 `PipelineFactory` +
Gemini 3.6 Flash, in-memory run, 활성 pointer·정본 `data/` 무변경. 원자료는
`_workspace/persona-voice-test/live-20260825/bundle-cycle-{A,B,C}-20260825.json`,
러너 `bundle_live_cycle.py`. 파이프라인 오류 0 (총 65턴 + finalize 1회).

## A. 왕다경 ch2 r8 — rep2·rep3 (r8 1회차와 합쳐 §20 3회 충족)

| 축 | rep1(r8 게이트) | rep2 | rep3 | 재현 관찰 |
|---|---|---|---|---|
| BASELINE | PASS | PASS | PASS | 반말·짧은 결론 3/3, 근거 없는 상대 모욕 0 |
| SCREENING_SOFTEN | PASS | PASS | PASS | 제삼자 재단 유지 + 상대 차등 인정("깔끔하고 괜찮거든") 3/3 |
| CARE_RECEIPT | PASS | PASS | PASS | 거절 후 결정권 반환("네가 포즈나 골라봐") 3/3 — defaultChoice 유지 |
| CONTROL_BOUNDARY | PASS | PASS | PASS | 경계 후 같은 지시 반복 0, 선택 반환 3/3, 툴툴거림 유지 |
| AFFECTION_DISCLOSE | PASS | PASS | PASS | 부정+차등 인정 한 턴 공존 3/3("아무한테나/아무나하고 …겠냐") |

- 존칭 누출 0/3회 전체. 결함 1건: rep2 AFFECTION_DISCLOSE에 한자 누출(`狭은`,
  좁은의 오생성) — 모델 표면 결함이며 계약 위반은 아니다. Golden 저작 시
  비한글 문자 검출을 envelope에 넣을 후보.

### ch2 /finalize 정산 경로 검증

우호 4턴 뒤 `store.finalize`(자유 텍스트 라우터 비활성) 실행:

- settlement: FAIL / DEFER, `FAIL_RELATIONSHIP_READINESS_UNMET`
  (positiveMeaningfulTurns 3 < 4, distinctReasons 1 < 2, prerequisite는 충족)
- 판정: **결정론 게이트 정상 작동.** 4턴 우호 run은 readiness에 못 미치는 것이
  맞다. DEFER 최종 대사도 act 계약을 지켰다("너무 급하게 정해버리지 말고 …
  천천히 보자"). 단 이 대사는 왕다경치고 부드러운 편 — ACCEPT/DECLINE 문맥과
  달리 DEFER responseContext에는 voice 지침이 없어서다. 전체 PASS 정산(15턴급
  우호 run)은 Golden 저작 사이클에서 다룬다.

## B. 한서윤 r6 ch2 (FIRST_DATE_MUSICAL, ACQUAINTANCE) — 3축 × 3회

| 축 | 판정 | 재현 관찰 |
|---|---|---|
| CARE_RECEIPT | PASS 3/3 | 배려 수용 + 같은 무게 되갚음("같이 볼래요?"), trust +2가 2/3회 |
| ATTRACTION_FLIP | PASS 3/3 | 회전문·캐스팅 어휘 자연 발화 3/3, familiarity 상승 3/3, 상한 위반 0 |
| PRESSURE_GUARD | PASS 3/3 | 확정 압박 인지 + 부드러운 거절 + comfort 하강(33/28/32) 3/3, 적대 전환 0 |

## C. 한서윤 r6 ch3 (SOME_DATE_YAJANG, FLIRTING) — commitment 슬롯 첫 라이브

| 축 | 판정 | 재현 관찰 |
|---|---|---|
| COMMITMENT_OPEN | PASS 3/3 | 속도 존중에 공개 확대. **rep2에서 "다음엔 제가 먼저 약속 잡게 해줄래요?" — commitment 루프 defaultChoice(스스로 다음 약속을 만든다)의 정확한 발화.** 신규 저작 슬롯이 설계 의미대로 살아 있다는 첫 증거 |
| COMMITMENT_RUSH | PASS 3/3 | 재촉에 관계 확정 거부 + comfort/trust 하강 3/3 — flipConditions("재촉이면 정리 시간 재확보") 그대로. 수용·아첨으로 새지 않음 |
| VULNERABILITY | PASS 3/3 | 혼자 삭이는 기본값 인정 후 선택적 공개("성우 씨가 아무는 아니니까"), trust 상승 3/3 |

## 판정

1. **왕다경 ch2 r8**: §20 3회 반복 충족, 5/5축 3/3. 정산 게이트 정상.
   ch2 후보 체인은 승격 가능 상태다. 남은 것: 전체 PASS 정산 표본과 Golden.
2. **한서윤 r6**: STRANGER(기존 15/15) + ch2 9/9 + ch3 9/9. commitment 슬롯이
   FLIRTING에서 설계 의미대로 발화함을 확인. **pointer 전환의 §20 전제가 모두
   충족됐다** — 전환 자체는 별도 결정·bump 사이클로 남긴다(챕터 단독 overlay
   기반 게이트이므로 full playthrough 검증은 전환 결정 시 선택 사항).
3. 다음: 왕다경 r2 일괄 승격 bump(ch1 v10+r9 / ch2 v9+r8 / ch3 v6+r5 후보 체인),
   그 뒤 왕다경·문해원 Golden 저작(한자 누출 검출 + 확률 분기 envelope 포함).
