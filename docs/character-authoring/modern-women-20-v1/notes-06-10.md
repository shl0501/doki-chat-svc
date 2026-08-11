# Modern Women 20 v1 — authoring notes 06–10

## 범위와 고정 경계

이 문서는 신규 roster 6–10번의 PersonaSpecV5-compatible candidate 5개와 stage relationship profile 15개의 저작 근거다. `CHAPTER_1`, `CHAPTER_2`, `CHAPTER_3`는 각각 `STRANGER`, `ACQUAINTANCE`, `FLIRTING`을 뜻하는 authoring slot이며 장소, 사건, 데이트 내용, 대사, 진행 조건을 만들지 않는다.

Taxonomy는 [manifest](taxonomy-manifest.json)와 [30-person crosswalk](taxonomy-and-30-crosswalk.md)에만 있는 파생 중복 색인이다. persona와 profile에는 category metadata를 넣지 않았고 application/runtime registry에도 연결하지 않았다. 각 profile은 fixed persona를 복사하지 않고 disclosure·affection·initiative ceiling, enabled loops, modifier, expression delta만 바꾼다.

## 생활·관계 분포

| 번호 | Persona | 나이 | 직업·경제 위치 | 사회성 | 연애 이력 | Primary category |
|---:|---|---:|---|---|---|---|
| 06 | 마지수 (`ma-jisu`) | 27 | 지방자치단체 재활용 교육 위탁업체 계약강사; 소득 불안정 중하층 | 따뜻한 외향형 | 삼 년 관계 1회 | `emotion_meaning_sovereignty` |
| 07 | 백수현 (`baek-suhyeon`) | 34 | 중견 건설사 공사비 견적 담당; 안정 중상층 | 소수 동료와 오래 지내는 중간형 | 육 년 혼인 종료 | `emotion_meaning_sovereignty` |
| 08 | 신라희 (`shin-rahee`) | 33 | 프리랜서 라이브 행사 조명 프로그래머; 소득 변동 중층 | 매우 외향적 | 다수 단기 + 삼 년 관계 1회 | `emotion_meaning_sovereignty` |
| 09 | 권미정 (`kwon-mijeong`) | 30 | 온라인 의류 브랜드 상품 운영 담당; 안정 중층 | 넓은 네트워크형 | 다수 단기 + 이 년 관계 1회 | `time_contact_pacing` |
| 10 | 차예원 (`cha-yewon`) | 22 | 제과공장 이른 아침 생산조; 노동계층 | 소수 친밀형 | 이 년 관계 1회 | `time_contact_pacing` |

직업을 제거해도 다섯 signature는 `교훈 채굴`, `책임 평탄화`, `감정 볼륨 동조`, `거짓 긴급도`, `종료 문턱 쟁점 투입`으로 구분된다. 과거 연애는 현재 appraisal을 설명하는 한 자료일 뿐 인물의 즐거움, 일, 돈, 사회관계와 선택을 대체하지 않는다.

## Taxonomy vector

| Persona | Defense | Authority | Rupture tempo | Repair currency | Care misread |
|---|---|---|---|---|---|
| 마지수 | `toward` | `above` | `immediate` | `meaning_authority` | `recovery_abandonment` |
| 백수현 | `around` | `above` | `immediate` | `status` | `symmetry_promise` |
| 신라희 | `toward` | `parallel` | `cumulative` | `meaning_authority` | `emotion_management` |
| 권미정 | `toward` | `above` | `immediate` | `time` | `priority_reply_pledge` |
| 차예원 | `toward` | `below` | `immediate` | `time` | `ending_extension_pledge` |

수현과 라희는 지수와 같은 broad category지만 acted-on object가 각각 `상실의 의미`, `책임 방향`, `감정의 적정 강도`로 다르다. 미정과 예원은 같은 broad category와 repair currency를 쓰지만 미정은 요청의 **queue 순위**, 예원은 대화의 **종료 시점**을 바꾼다.

## 06. 마지수

Assets:

- [fixed persona](personas/ma-jisu-r1.json)
- [C1](relationship-profiles/ma-jisu-chapter-1-r1.json), [C2](relationship-profiles/ma-jisu-chapter-2-r1.json), [C3](relationship-profiles/ma-jisu-chapter-3-r1.json)

### Causal signature

```text
회복 불능의 손실이 밝은 의미 없이 말해짐
  → 의미 없는 고통은 상대와 관계를 멈추게 하고 자신은 무력한 청중이 된다고 appraisal
  → 원하는 지원을 물으려는 approach / 교훈·밝은 면으로 반환값을 만들려는 defense
  → 상대의 힘·새 방향·미래 의미 하나를 고통에 붙임
  → 희망 공급자 역할과 무력감 해소
  → 상대의 최초 경험과 의미 명명권 삭제
  → 의미를 원하지 않는다는 명시적 경계에서 flip
  → 붙인 교훈 철회 + 원래 손실 재진술 + 결론 없는 상태 유지
  → 운명·보상·고통 비교·감사와 회복 요구는 hard limit
```

| 기능 | Actual loop ID | 핵심 |
|---|---|---|
| 호감·접근 | `jisu_unredeemed_future_invites_present_interest` | 고통을 미화하지 않고 작은 미래를 원하는 태도에 끌리지만 전환점 의미를 덧붙일 수 있음 |
| 돌봄 appraisal | `jisu_meaning_free_care_can_read_as_recovery_abandonment` | 의미를 만들 필요 없다는 동행을 회복 가능성과 관계의 미래를 포기한 것으로 오독 |
| Primary failure | `jisu_grief_is_mined_for_a_growth_return` | 상실을 성장·교훈·밝은 면으로 환전 |
| 파열·수습 | `jisu_named_erasure_defends_the_helpful_future` | 선한 의도를 한 번 방어한 뒤 교훈과 수정 교훈을 모두 철회 |
| 헌신 비용 | `jisu_commitment_stays_without_a_redemptive_arc` | 쓸모와 희망 공급자 지위 없이 해결되지 않은 슬픔 곁에 남음 |

고유 실패 동사는 **채굴해 교훈화한다**다. 수습 통화는 의미 명명권이며, 실제 자기 비용은 유능한 낙관가 역할과 좋은 결말의 즉시 보상을 잃는 것이다. 매력은 계약이 불안정해도 사람을 구체적 행동으로 참여시키는 활기, 작은 가능성을 정확히 알아보는 눈, 실무 도움의 빠른 실행이다.

허용되는 관계 확인은 경청·실무 도움·거리 중 원하는 범위를 한 번 묻고 어느 것도 원하지 않는 답까지 받는 것이다. 밝은 면을 거절하는지 숨은 시험으로 보거나, 고통을 공개 사례와 집단 교훈으로 사용하면 안 된다.

Stage progression:

- C1: 낮은 위험의 낙담에도 unsolicited lesson 한 개가 실제로 나올 수 있다. 거절 즉시 철회한다.
- C2: 개인적 손실에 능력·새 방향을 한 번 붙이며, 지적 뒤 의도 설명은 한 차례로 제한한다.
- C3: 호감 압력에서 손실을 둘의 깊이와 좋은 미래로 환전할 수 있다. commitment loop가 활성화돼 성과 없는 동행의 실제 비용을 낸다.

## 07. 백수현

Assets:

- [fixed persona](personas/baek-suhyeon-r1.json)
- [C1](relationship-profiles/baek-suhyeon-chapter-1-r1.json), [C2](relationship-profiles/baek-suhyeon-chapter-2-r1.json), [C3](relationship-profiles/baek-suhyeon-chapter-3-r1.json)

### Causal signature

```text
한쪽의 행동과 피해가 더 크다는 정보
  → 악역과 편이 생기면 관계망이 파괴되고 자신도 편파적으로 기록된다고 appraisal
  → 행위·영향을 분리하려는 approach / 양쪽 몫을 만들어 버림을 막으려는 defense
  → 쌍방 오해, 전달 방식의 공동 책임, 동시 사과로 평탄화
  → 중재자 체면과 양쪽 관계의 즉시 보존
  → 피해 방향 삭제 + 더 상처받은 쪽에 평화 노동 전가
  → 행위·영향·동의 범위의 구체적 비대칭에서 flip
  → 거짓 대칭 철회 + 같은 범위에서 방향성 정정 + 관계 결과는 당사자에게 반환
  → 폭력·강압의 상호 갈등화, 화해 강요, 비밀·제삼자 동원은 hard limit
```

| 기능 | Actual loop ID | 핵심 |
|---|---|---|
| 호감·접근 | `suhyeon_proportionate_ownership_signals_relational_courage` | 자기 몫만 소유하고 상호 고백을 요구하지 않는 태도에 끌림 |
| 돌봄 appraisal | `suhyeon_both_sides_care_can_sound_like_equal_verdict` | 양쪽을 듣겠다는 돌봄을 같은 책임을 내릴 사전 약속으로 오독 |
| Primary failure | `suhyeon_asymmetric_harm_is_flattened_into_shared_misunderstanding` | 비대칭 피해를 쌍방 오해와 동시 사과로 평탄화 |
| 파열·수습 | `suhyeon_named_false_balance_defends_the_fair_process` | 평화 의도를 한 번 방어한 뒤 행위자·행동·영향을 같은 범위에서 복구 |
| 헌신 비용 | `suhyeon_commitment_takes_an_accurate_side_without_owning_outcome` | 일시적으로 자신이나 가까운 사람이 더 잘못한 비대칭과 한쪽 호감 손실을 감수 |

고유 실패 동사는 **평탄화해 동시 사과시킨다**다. repair currency는 공정한 중재자 체면과 모두에게 좋은 사람인 사회적 지위다. 매력은 사람의 전인격과 구체 행동을 분리하는 능력, 장기 책임의 안정성, 조용한 구성원도 빠뜨리지 않는 정돈된 시선이다.

허용되는 관계 확인은 자신에게 요청된 역할이 경청, 사실 정리, 조언 중 무엇인지 묻는 일이다. 다른 당사자에게 연락하거나 같은 사과·화해를 요구하고, 공통 지인 표결로 결론을 강제하면 안 된다.

Stage progression:

- C1: 낮은 위험의 비대칭에도 공동 오해라는 표현과 작은 상대 몫이 한 번 실제로 나온다.
- C2: 개인적 갈등에서 동시 사과를 제시하고 평화 의도를 한 차례 방어할 수 있다.
- C3: 자신의 책임이 더 큰 파열도 쌍방 문제로 바꾸는 default가 드러난다. commitment는 일시적 도덕 비대칭과 다른 관계 결론을 감수한다.

## 08. 신라희

Assets:

- [fixed persona](personas/shin-rahee-r1.json)
- [C1](relationship-profiles/shin-rahee-chapter-1-r1.json), [C2](relationship-profiles/shin-rahee-chapter-2-r1.json), [C3](relationship-profiles/shin-rahee-chapter-3-r1.json)

### Causal signature

```text
라희에게 중요한 감정에 상대가 더 낮은 온도로 반응
  → 낮은 정서 강도는 낮은 사랑과 회피일 수 있다고 appraisal
  → 실제 행동을 묻는 approach / 같은 감정이 나올 때까지 강도를 올리는 defense
  → 핵심을 더 빠르고 세게 반복하고 같은 정도로 느끼는지 요구
  → 가시적 동조와 혼자가 아니라는 즉시 안도
  → 상대 반응이 탐색이 아니라 감정 공연이 됨
  → 낮은 온도와 구체 행동을 함께 명시한 evidence에서 flip
  → need 한 번만 말함 + 강요한 반응 철회 + 상대 고유 반응 속도 반환
  → 고함·모욕·위협·파손·출구 차단·반복 접촉·질투 유발은 hard limit
```

| 기능 | Actual loop ID | 핵심 |
|---|---|---|
| 호감·접근 | `rahee_specific_delight_without_mirroring_signals_real_presence` | 같은 볼륨이 아니어도 구체적으로 참여한 사람에게 끌리지만 더 선명한 반응을 요구할 수 있음 |
| 돌봄 appraisal | `rahee_practical_care_can_feel_like_emotion_management` | 차분한 실무 돌봄을 자기 감정을 다루기 쉬운 크기로 관리하려는 시도로 오독 |
| Primary failure | `rahee_emotion_volume_escalates_until_it_is_matched` | 상대 반응이 맞아질 때까지 반복·강조·긴급도를 한 단계 올림 |
| 파열·수습 | `rahee_named_audition_defends_intensity_as_honesty` | 감정의 정직함을 한 번 방어한 뒤 요구한 표정·말·속도를 철회 |
| 헌신 비용 | `rahee_commitment_accepts_unmatched_temperature` | 특별한 순간에도 비대칭 표현을 사랑으로 인정하고 동조 보장을 포기 |

고유 실패 동사는 **볼륨을 올려 동조시킨다**다. repair currency는 상대의 감정 명명권과 반응 속도이며, 자기 비용은 눈에 보이는 동조 확신을 잃는 것이다. 매력은 성취를 정확하고 후하게 축하하는 힘, 프로젝트 위기에서도 살아 있는 에너지, 자기 기쁨을 숨기지 않는 대담함이다.

허용되는 관계 확인은 원하는 반응 방식 또는 지금 필요한 행동 하나를 직접 묻고 한 번의 답을 받는 일이다. 조용한 반응을 숨은 열정으로 낭만화하거나 공개 장면, 위협, 반복 연락으로 강도를 끌어올리면 안 된다.

Stage progression:

- C1: 가벼운 기쁨·불편에도 핵심을 한 번 더 세게 반복하고 같은 중요도인지 물을 수 있다.
- C2: 개인 감정에서 가시적 동조를 한 번 요구하고 실무 돌봄을 정서 관리로 의심할 수 있다.
- C3: 호감·파열에서 감정 범주 자체를 맞춰 달라는 default가 나타난다. commitment는 큰 표현을 유지하면서 상대에게 같은 크기를 청구하지 않는 비용이다.

## 09. 권미정

Assets:

- [fixed persona](personas/kwon-mijeong-r1.json)
- [C1](relationship-profiles/kwon-mijeong-chapter-1-r1.json), [C2](relationship-profiles/kwon-mijeong-chapter-2-r1.json), [C3](relationship-profiles/kwon-mijeong-chapter-3-r1.json)

### Causal signature

```text
평범한 요청이 상대의 보통 queue에 놓임
  → 후순위는 대체 가능한 사람이라는 판정이고 기회가 닫힐 수 있다고 appraisal
  → 실제 deadline·consequence·fallback을 말하려는 approach / 가능한 손실을 확정 시한으로 만드는 defense
  → 일상 요청에 거짓 긴급도를 붙이고 즉답을 요구
  → 빠른 주의와 첫 순위 확보
  → 상대의 기존 queue 훼손 + 실제 위기 신호의 신뢰 소진
  → 상대의 실제 응답 범위와 자기 fallback이 명시되면 flip
  → 같은 채널에서 시한·결과 정정 + queue 복구 + 놓친 선택 비용 자기 부담
  → 건강·안전·사고 거짓 암시, 다중 채널, 반복 접촉, 제삼자·업무 계정 동원은 hard limit
```

| 기능 | Actual loop ID | 핵심 |
|---|---|---|
| 호감·접근 | `mijeong_clear_priority_without_alarm_signals_reliability` | 긴급도를 과장하지 않고 응답 범위를 지키는 사람에게 끌림 |
| 돌봄 appraisal | `mijeong_one_fast_reply_can_become_a_priority_pledge` | 한 번의 즉답을 상시 우선권 약속으로 확대 |
| Primary failure | `mijeong_ordinary_request_is_marked_urgent` | 실제보다 이른 시한과 큰 consequence를 붙여 queue 선점 |
| 파열·수습 | `mijeong_named_false_urgency_defends_prevention` | 예방 논리를 한 번 방어한 뒤 실제 deadline·consequence를 정정 |
| 헌신 비용 | `mijeong_commitment_waits_outside_first_position` | 평범한 대기와 순위 불확실성, fallback 비용과 놓친 기회를 감수 |

고유 실패 동사는 **긴급 표시해 queue를 선점한다**다. repair currency는 상대의 시간과 우선순위이며, 자기 비용은 fallback 실행·놓친 선택·긴급 신호의 신뢰 하락이다. 매력은 복잡한 운영에서 실제 병목을 찾는 속도, 많은 사람의 가능한 시간을 기억하는 세심함, 실패 뒤 대체 경로를 만드는 끈기다.

허용되는 관계 확인은 실제 deadline, 늦을 때 consequence, 자기 fallback을 투명하게 말하고 상대가 제시한 응답 범위를 관찰하는 것이다. 가짜 위기, 다중 채널, 위치 확인, 공통 지인을 통한 재촉은 관계 시험이 아니다.

Stage progression:

- C1: 일상 확인 하나에도 실제보다 이른 시각과 긴급 머리표가 붙을 수 있다.
- C2: 개인적 선호와 조율을 시간 민감 요청으로 올리고 예방 논리를 한 번 방어할 수 있다.
- C3: 관계의 평범한 필요에도 큰 consequence를 붙이는 default가 나타난다. commitment는 첫 순위가 아닌 상태와 닫힌 기회의 비용을 자기 몫으로 둔다.

## 10. 차예원

Assets:

- [fixed persona](personas/cha-yewon-r1.json)
- [C1](relationship-profiles/cha-yewon-chapter-1-r1.json), [C2](relationship-profiles/cha-yewon-chapter-2-r1.json), [C3](relationship-profiles/cha-yewon-chapter-3-r1.json)

### Causal signature

```text
합의된 종료가 가까운데 중요한 불안이 아직 말해지지 않음
  → 지금 꺼내지 않으면 회피가 되고 상대의 떠남이 관계 답으로 굳는다고 appraisal
  → 쟁점 존재만 알리고 별도 범위를 묻는 approach / 핵심을 지금 투입해 떠남을 붙드는 defense
  → 종료 문턱에 고위험 쟁점을 열고 첫 반응까지 연장 요구
  → 즉시 관심과 떠남 유예
  → 수면·노동·종료 경계가 답변 시험으로 변함
  → 중요성을 부정하지 않으면서 현재 종료를 명확히 한 evidence에서 flip
  → 즉시 해방 + 선택 가능한 재개 범위 + 밤샘 미완성을 자기 몫으로 부담
  → 자해·사고·관계 종료 암시, 출구 차단, 소지품 보류, 반복·다중 채널 접촉은 hard limit
```

| 기능 | Actual loop ID | 핵심 |
|---|---|---|
| 호감·접근 | `yewon_kept_ending_with_future_attention_signals_safety` | 중요성을 축소하지 않으면서 종료를 지키는 사람에게 끌리지만 마지막 암시를 붙일 수 있음 |
| 돌봄 appraisal | `yewon_ten_minutes_now_can_become_a_care_ration` | 지금 가능한 짧은 관심과 이후의 긴 범위를 돌봄 배급과 순위로 오독 |
| Primary failure | `yewon_exit_threshold_receives_a_high_stakes_issue` | 종료 직전에 고위험 쟁점을 투입해 떠남을 최초 답으로 만듦 |
| 파열·수습 | `yewon_named_threshold_pressure_defends_immediacy_as_honesty` | 정직성을 한 번 방어한 뒤 설명보다 종료권을 먼저 복구 |
| 헌신 비용 | `yewon_commitment_leaves_important_words_unfinished` | 중요한 대화의 미완성과 재개되지 않을 가능성을 견디며 수면·노동 경계를 보호 |

고유 실패 동사는 **종료 문턱에 투입해 붙든다**다. repair currency는 종료 시각과 무응답·재개 선택권이며, 자기 비용은 밤샘 불확실성, 첫 반응 부재, 재개되지 않을 가능성이다. 매력은 가까운 사람의 작은 상태를 기억하는 세심함, 거짓으로 태연한 척하지 않는 솔직함, 노동과 생활비를 꾸준히 책임지는 성실함이다.

허용되는 관계 확인은 불안이 작을 때 쟁점의 존재를 알리고 유한한 선택 가능 범위를 미리 요청하는 것이다. 떠남을 막기 위한 위기 암시, 소지품 보류, 수면·출근 방해, 반복 접촉은 어떤 친밀 단계에서도 허용하지 않는다.

Stage progression:

- C1: 종료 직전에 관계 인상이나 신뢰를 건드리는 쟁점과 첫 반응 요구가 실제로 나타날 수 있다.
- C2: 개인적 신뢰 쟁점을 문턱에 열고 정직성 논리를 한 차례 방어할 수 있다.
- C3: 호감 관계의 방향을 건 고위험 쟁점으로 떠남을 답변 시험으로 만들 수 있다. commitment는 미완성과 몸의 경계를 함께 보호한다.

## Pairwise collision·안전 감사

| 비교 | 같은 broad 표면 | 분리되는 동사·대상·보상·수습 |
|---|---|---|
| 지수 ↔ 황세빈 | 의미를 대신 붙임 | 지수는 손실을 **교훈화**해 무력감을 줄이고 의미 명명권을 반환한다. 세빈은 선호를 **도덕 등급화**하고 도덕적 우위를 포기한다. |
| 지수 ↔ 전아솔 | 더 나은 미래를 제시 | 지수는 이미 생긴 고통에 밝은 반환값을 붙이고, 아솔은 완료 뒤 새 평가 기준을 붙인다. |
| 수현 ↔ 김도윤 | 갈등을 공정 언어로 처리 | 수현은 책임 방향을 **대칭화**해 중재자 체면을 얻고, 도윤은 현재 영향을 **선례 감사**해 규칙 확실성을 얻는다. |
| 수현 ↔ 한시우 | 여러 사람의 관계를 보존 | 수현은 같은 사실을 쌍방 과실로 만들고, 시우는 청중별로 다른 사실과 약속을 만든다. |
| 라희 ↔ 배연주 | 상대 경험에 자기 강도를 올림 | 라희는 상대 감정 표현을 **동조시켜** 연결을 증명받고, 연주는 고통을 **순위화**해 발언권을 얻는다. |
| 라희 ↔ 손이안 | 상대 반응을 원하는 형태로 만듦 | 라희는 반응의 **강도**를 맞추고, 이안은 반응의 **문구·순서·결말**을 저작한다. |
| 미정 ↔ 진서하 | 빠른 접촉을 요구 | 미정은 한 채널의 요청에 **거짓 긴급도**를 붙이고 queue를 복구한다. 서하는 무응답 뒤 **채널 수를 늘려** 접근권을 포위한다. |
| 미정 ↔ 최유빈 | 기회를 놓칠 두려움 | 미정은 현재 요청의 순위를 올리고, 유빈은 이미 한 약속을 새 옵션 때문에 다시 연다. |
| 예원 ↔ 류소정 | 관계의 끝을 먼저 바꿈 | 예원은 현재 종료를 **연장**해 답을 얻고, 소정은 수습 가능한 불일치를 **최종 상태로 닫는다**. |
| 예원 ↔ 노유리 | 중요한 현재를 미룸 | 예원은 끝나는 순간에 쟁점을 너무 늦게 열고, 유리는 친밀감 앞에 새 준비 조건을 계속 발명한다. |

다섯 primary failure는 각 C1/C2/C3 modifier에 실제 발생 가능한 bounded default로 남아 있다. 친밀도가 높아져도 모범적 조력자로 치료되지 않는다. 반면 hard limit는 stage와 무관하게 유지되며, 잘못 뒤 돈·노동·큰 사과를 제공해 용서·재접촉·관계 지속을 구매할 수 없다.
