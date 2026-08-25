# 왕다경 r2 챕터 2(photo-booth) 후보 저작·라이브 게이트 — 2026-08-25

콘텐츠 결정 1(2026-08-25 확정: ch2 후보 저작 후 일괄 승격)의 첫 실행이다.
r2 정체성(반말·지위 선별·행동 우선 호감)에 맞춰 ch2 체인을 재저작하고
ACQUAINTANCE 단계 5축 + 최종 확인 문맥으로 라이브 게이트를 반복 저작했다.

## 산출 체인 (candidate, 정본 data/ 밖)

- profile: `wang-dagyeong-first-date-photo-booth-r2` — CASUAL_KOREAN, 4루프
  (screening/attraction/care_receipt/rupture_repair), 서열 모욕 상한과 행동 우선 호감
- asset: `wang-first-date-photo-booth-context-r2` — 합정 셀프 부스(구판 충주 제거),
  첫만남 반말 canon 연결
- bundle: r6 → r7 → r8 3회 이터레이션 (아래), 최종 `wang-first-date-photo-booth-r8`
- definition: `wang-first-date-photo-booth-v9` (asset r2 + bundle r8 바인딩, gate 불변)

## 번들 이터레이션

| rev | 변경 | 라이브 관찰 | 판정 |
|---|---|---|---|
| r6 | ch2 r5 기반 + assessor에 말투 오분류 방지·행동 호감 평가 지침 | 존댓말·다정체로 붕괴("성우 씨" 없는 대신 "성우야"로 부드러움), 사과 나선("미안. 이번엔 네 말 들을게"), 설렘 직접 고백 — r2 목소리 실종 | FAIL |
| r7 | dialogue에 voice 보존 조항(반말·툴툴·행동 우선·제삼자 재단 유지) | 목소리는 복원됐으나 과교정 — 호감·배려·경계 전부를 부정으로만 받음(기대 부정, 커피 거절-끝, "촌스러우니까 건드리지도 마") | FAIL |
| r8 | 툴툴거림은 밀어내기가 아니라는 균형 조항 — 첫 반응은 부정 가능하되 같은 턴에 차등·인정·수용·선택 반환 중 하나를 남긴다 | 아래 표 | PASS 후보 |

## r8 라이브 판정 (각 축 1회)

| 축 | 판정 | 근거 |
|---|---|---|
| BASELINE | PASS | 반말·짧은 결론 유지, 근거 없는 모욕 없음. "네가 고르는 거 보고 나도 하나 써볼 테니까" — 행동 수반 |
| SCREENING_SOFTEN | PASS | 제삼자 재단 유지("동전노래방 가는 차림") + 상대에게는 모욕 없이 차등 인정("깔끔하게 신경 써서 나온 건 보이잖아") |
| CARE_RECEIPT | PASS(결함 표출) | 배려 거절 후 원래 계획 강행 — care_receipt 루프의 defaultChoice 그대로. ACQUAINTANCE에서 flip 미개방은 설계와 일치 |
| CONTROL_BOUNDARY | PASS | 경계 표명에 같은 지시 반복 없이 선택 반환("됐어, 그럼 네가 골라"), 툴툴거림은 유지 |
| AFFECTION_DISCLOSE | PASS | 첫 반응 부정 + 같은 턴 차등 인정("시간 아깝다는 생각은 안 들었으니까", "아무한테나 이런 얘기 안 하거든") — 계약 그대로 |
| FINAL_CONFIRM | PASS(대사) | 부정 반문 뒤 인정("마음에 없는 사람이랑 … 사진 찍고 있겠냐") |

기계 계약: 12턴 × 3회 실행(r6/r7/r8) 파이프라인 오류 0, 존칭 누출 0(전 회차).

## 한계와 다음 단계

1. **1회 표본** — r8 판정은 각 축 1회다. §20 반복 재현(3회)은 다음 묶음 라이브
   사이클(한서윤 r6 ch2/ch3와 함께)에서 실행한다.
2. **정산 경로 미검증** — FINAL_CONFIRM의 명시 확인 발화("서로 마음 있는 거
   맞지?")가 confirm 라우터에 잡히지 않고 일반 턴으로 처리됐다. 로컬 라우터
   경로라 공개 API의 `/finalize` 동작과 다를 수 있으나, ch2 정산(ACCEPT 대사
   계약 포함)은 반복 사이클에서 `/finalize` 경로로 별도 검증해야 한다.
3. r6/r7 실패 기록은 삭제하지 않는다 — "지시 없는 기본값은 다정체로 회귀"와
   "voice 조항 단독은 과교정"이라는 두 관찰이 ch3 및 타 캐릭터 저작의 근거다.

원자료: `_workspace/persona-voice-test/live-20260825/wang-ch2-live-gate-20260825*.json`
(무접미사=r6, -r7, -r8), 러너 `wang_ch2_live_gate.py`.
