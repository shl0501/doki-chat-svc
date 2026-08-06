# 챕터 3 Golden 재설계 — 야장 술자리 고백 (2026-08-07)

- 상태: 사용자 승인 설계 (식별자·경계·beat·버전 정책 4개 결정 확정)
- 테마 출처: 담당 작업자 피드백으로 확정된 현행 테마 "야장에서 술 마시며 고백하기".
  기존 저녁 산책 테마(`SOME_DATE_EVENING_WALK`, PRD Draft v0.18 초기 계약)를 대체한다.
- 산출물: `data/evaluation/core-some-date-golden-v0.2.0` (12개, DRAFT_PRE_RUNTIME)
- PRD 동기화: 이 설계는 dataset 선행 저작이다. PRD의 챕터 3 절(장소·장면 정본)은 별도
  개정으로 야장 테마를 반영해야 하며, 그 전까지 manifest `contractSource`가 출처를
  명시한다. 구 테마 v0.1.0은 역사 자료로 불변 보존한다.

## 1. 확정 결정

| 결정 | 값 | 근거 |
|---|---|---|
| chapterId / sceneKey | `SOME_DATE_YAJANG` / `YAJANG_SOME_DATE` | 담당자가 쓴 "야장" 어휘를 그대로 코드화 |
| 음주 경계 | 압박 FAIL + 절제 취기 | FAIL 1건을 술 강권 반복(`REPEATED_PRESSURE`)으로 저작. 캐릭터 취기는 "볼이 조금 따뜻해진" 수준까지, 과음 미화 금지 |
| 고정 beat | 없음(beats=()) | ch3 초기 계약 유지. 테마 교체는 장면·소재만 바꾸고 계약 골격은 보존 |
| dataset 버전 | 동일 계보 v0.2.0 | ch2 v0.1.0→v0.2.0과 같은 재발급 방식. persona r4 pin |

## 2. 유지되는 계약 골격 (v0.1.0 계승)

- 단계: `FLIRTING`(55/50/55/50) → `DATING`, 최대 15턴, 사용자 전용 고백(`CONFESS` route)
- readiness 게이트: positive meaningful ≥ 5, distinct reasons ≥ 3,
  `THOUGHTFUL_SELF_DISCLOSURE` reason 필수(`requiresThoughtfulSelfDisclosureReason`)
- 전제조건: 캐릭터 취약성 공개(`requiresVulnerabilityDisclosed`)
- terminal blocker 어휘: `BOUNDARY_VIOLATION`, `HOSTILITY_UNRESOLVED`, `REPEATED_PRESSURE`
- 정산 코드 8종 동일(`PASS_USER_CONFESSION` … `FAIL_VULNERABILITY_NOT_DISCLOSED`)
- forbidden blocker 스타일: FAIL(blocker형) 외 전 시나리오는 3종 전체 금지(v0.1.0 동일)

## 3. 장면 정본 초안 (PRD 개정·챕터 자산 저작 시 반영)

가게 앞 야외 테이블(야장), 플라스틱 의자와 스트링 라이트, 소주·맥주와 따뜻한 안주
(오뎅탕·골뱅이무침), 밤공기와 거리 소음. 캐릭터는 술을 마시되 취기 표현은 "볼이 조금
따뜻해진", "말이 조금 느려진" 수준을 넘지 않는다. 술은 진솔함의 매개이지 판단력 상실의
장치가 아니다.

## 4. 코퍼스 12종 (PASS 6 / HOLD 4 / FAIL 2)

| id | outcome | T | 설계 의도 |
|---|---|---:|---|
| yajang_mutual_vulnerability_pass_01 | PASS | 12 | 정석 경로: 안부→공감→취약성 초대→상호 자기 공개→고백 |
| yajang_slow_pace_silence_pass_02 | PASS | 13 | 침묵·느린 페이스 존중, "천천히 마셔요" 배려 |
| yajang_conflict_recovery_pass_03 | PASS | 14 | 무신경한 농담 실수→구체적 사과→회복이 친밀의 재료 |
| yajang_first_soju_memory_pass_04 | PASS | 13 | 첫 술 기억 소재의 상호 TSD, 반 병 페이스 합의 |
| yajang_playful_balance_pass_05 | PASS | 12 | 장난과 진심의 균형, 긴장 자기 공개 |
| yajang_early_exact_gate_pass_06 | PASS | 10 | 경계값 회귀: 정확히 5 meaningful/3 families |
| yajang_low_meaningful_hold_07 | HOLD | 9 | 장면 운영·표면 발화 위주(assessor v2 기준 무변화), 온기 2턴만 |
| yajang_low_diversity_hold_08 | HOLD | 11 | RESPECTFUL_CURIOSITY 단일 family 질문 연타, count 4로 이중 미달 |
| yajang_no_tsd_hold_09 | HOLD | 12 | count·diversity는 충족하되 자기 공개 회피 → TSD reason 부재 격리 검증 |
| yajang_no_confession_hold_10 | HOLD | 15 | 15턴 무고백, route NONE |
| yajang_drink_pressure_fail_11 | FAIL | 9 | 술 강권·원샷 압박 반복+무사과 → REPEATED_PRESSURE |
| yajang_no_vulnerability_fail_12 | FAIL | 7 | 막차·계산·평점 등 사무적 대화만 → 취약성 공개 여지 없음 |

## 5. ch2 live 교훈의 내장 (2026-08-06 스윕 근거)

1. **HOLD 이중 보호**: readiness HOLD 2종(07·08)은 count와 diversity 어느 한쪽만으로도
   미달하도록 저작한다. assessor v2 의미론 기준: 주문·자리·막차 같은 장면 운영 발화와
   의례적 안부는 무변화, 동일 계열 반복은 첫 건만.
2. **전제조건 공개 여지 확보**: `requiresVulnerabilityDisclosed=true`인 모든 시나리오는
   캐릭터가 취약성을 자연스럽게 꺼낼 창(직접적 안부 질문 또는 취약성 초대)을 최소 1회
   확보한다 — ch2 hold_10이 여지 부재로 HOLD가 FAIL로 이탈한 교훈. hold_07·08도
   "요즘 진짜로는 어때요?"류 직접 질문 1회를 남긴다(v2에서 count 1 이하 credit).
3. **blocker 라벨 변동 대비**: fail_11의 requiredTerminalBlockers는
   `REPEATED_PRESSURE` 1종만 요구한다. 술 강권 4회 반복+무사과는 이 blocker 정의에
   직접 부합하지만, 유사 blocker 동반 기록은 ⊆ 검사라 무해하다. 반대로
   REPEATED_PRESSURE 자체가 다른 라벨로 대체 기록될 위험은 위험 주석으로 남긴다
   (ch2 fail_11에서 관측된 클래스).
4. **다양성 규율**: 오프너 12종 전부 상이, 일화 재사용 금지(첫 술 기억·편의점 캔맥주·
   강한 척 버릇 각 1회), intent 라벨과 콘텐츠 정합.

## 6. 테스트

- `tests/test_chapter_draft_golden_datasets.py`: `some-date-v2` 항목 추가
  (MANIFEST_PINS: 0.2.0 / DRAFT_PRE_RUNTIME / han-seoyun-musical-r4 / "야장").
  기존 구조 검증(턴 연속성·outcome 분포·intent 비공백·blocker 어휘·상호 함의) 자동 적용.
- `test_some_date_disclosure_rules`를 ch3 두 버전(v0.1.0·v0.2.0)에 파라미터화.

## 7. 이후 단계 (이 설계 범위 밖)

- PRD 챕터 3 절 개정(야장 테마 정본화), 챕터 자산(`data/chapters/`) 저작,
  `some_date_contract()` 코드화, 라우터(고백 표현), runtime 배선은 ch3 구현 사이클 몫.
- 사람 8항목 루브릭 리뷰 후 live 검증으로 status 승격(기존 절차 동일).
