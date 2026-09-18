# 관계 4축 은퇴 계획 (공략도 일원화)

**작성:** 2026-09-16
**결정:** 네 축(친밀도·신뢰·편안함·끌림)을 제거하고 공략도 다섯 카테고리로 일원화한다.
사용자 판단은 "다섯 카테고리가 네 축을 충분히 대체하므로 삭제하고 전후를 비교한다"이다.

## 왜 지우는가 (조사로 확인한 사실)

네 축은 현재 어떤 판정에도 쓰이지 않는다. 세 곳에서 각각 확인했다.

1. **관계 단계는 축에서 나오지 않는다.** api-svc의 `apply_settlement`는 깬 챕터의 번호로
   단계를 올린다(`gated_index(chapter_uid) + 1`). 축 누적 블록은 그 위에 별도 조건문으로
   떨어져 있고 두 블록 사이에 참조가 없다.
2. **앱이 축을 읽지 않는다.** api-svc가 `GET /characters/{id}` 응답에 `affinity` 네 축을
   싣지만, frontend 저장소 전체에서 `affinity` 문자열이 한 건도 나오지 않는다.
3. **정산 판정이 축을 읽지 않는다.** `domain/chapter/settlement.py`에 축 이름이 하나도
   없다. 합격 판정은 공략도와 terminal blocker만 본다.

## 왜 그냥 지우면 안 되는가 (계획을 나눈 이유)

축은 장식이 아니라 **이유 코드를 원장으로 실어 나르는 통로**다. `engine.py`의 이 한 줄이
그것을 결정한다.

```python
turn_reasons = frozenset(impact.reason_code for impact in applied)
```

이유 코드는 평가기가 제안한 impact(축·방향·크기·코드·근거)에서 코드만 뽑아 만들어진다.
impact를 없애면 `turn_reasons`가 비고, `EvidenceLedger`가 비고, 공략도가 항상 0이 된다.
따라서 축 제거는 "평가기가 이유 코드를 직접 내고 엔진이 그것을 그대로 기록하는" 구조로
바꾸는 작업이며, 평가기 계약 변경을 동반한다.

추가로 두 파생값이 delta에 묶여 있어 재정의가 필요하다.

- `meaningful = any(impact.delta != 0) or flags_added or blockers_added`
- `positive = meaningful and sum(delta) > 0 and not blockers_added`

## 유리한 조건

api-svc는 이미 `axes=None`을 견딘다. `normalize_settlement`는 `relationship.axes`가 없으면
None으로 두고, `apply_settlement`는 `axes is not None`일 때만 누적한다. 다만
`last_error_code`에 `MISSING_AFFINITY_BASE`가 기록되므로 그 줄은 함께 정리한다.

## 태스크

### Task 0: 기준선 포착 (삭제 전 필수)

전후 비교의 "전"을 만든다. 이것을 먼저 뜨지 않으면 이후 비교가 불가능하다.

- 고정 대본 5개(활성 5인 각 1개, 각 8턴)를 현재 빌드로 3회씩 돌린다.
- 턴마다 기록한다: 평가기가 낸 이유 코드 집합, 적용된 축 delta, 공략도 턴 총합,
  누적 점수, 카테고리 누적, `meaningful`·`positive` 값.
- 산출물: `outputs/axes-retirement-baseline-20260916/baseline.json`
- 같은 대본을 쓰는 이유는 평가기 호출의 표본 변동을 3회 평균으로 눌러야 코드 일치율을
  의미 있게 읽을 수 있기 때문이다.

### Task 1: api-svc 누적 중단 (가역)

- `apply_settlement`에서 축 누적 반복문과 `affinity_updated_at` 갱신을 제거한다.
- `start_run`의 `affinity_base` 기록을 제거한다.
- `last_error_code`의 `MISSING_AFFINITY_BASE` 분기를 제거한다.
- `GET /characters/{id}`의 `affinity` 필드를 빈 dict로 고정한다.
- 컬럼은 남긴다. 되돌릴 수 있어야 한다.
- 읽는 클라이언트가 없으므로 화면 영향은 없다.

### Task 2: 평가기 계약에서 축을 제거한다 (핵심)

- 평가기 응답 스키마를 v3으로 올린다. `impacts` 대신 `reasons`(코드와 근거만)를 받는다.
- 프롬프트에서 `reason_axis_matrix`를 제거하고 코드 목록과 극성만 남긴다.
- frame을 v31로 발행한다. wire가 바뀌므로 served-wire 스냅샷을 재생성한다.
- `RelationshipEngine`을 evidence 기록기로 축소한다. `meaningful`은 이유 코드·flag·blocker가
  하나라도 있으면 참이고, `positive`는 긍정 극성 코드가 있고 blocker가 없으면 참이다.
- `RelationshipState`에서 네 정수 필드를 제거하고 stage·flags·blockers·version을 남긴다.
- 챕터 정의의 `initialState` 축 필드를 제거하고 활성 15개를 재발급한다.
- run DTO의 `relationship.axes`·`deltas`를 제거한다.

### Task 3: 전후 비교

- Task 0의 같은 대본을 새 빌드로 3회씩 재실행한다.
- 비교 지표는 셋이다.
  1. 이유 코드 일치율: 같은 턴에서 같은 코드 집합이 나오는 비율.
  2. 공략도 궤적 차이: 턴별 누적 점수의 절대 차이와 최종 점수 차이.
  3. 판정 뒤집힘: PASS/FAIL이 바뀐 대본의 수.
- 판단 기준: 코드 일치율이 기준선 대비 크게 떨어지거나 판정이 뒤집히면 Task 2를 되돌린다.
- 골든 v6.0.0 재고정 요청 문서에 이 변경을 추가한다.

### Task 4: 컬럼 제거 마이그레이션

- Task 3이 통과한 뒤에만 착수한다.
- chat-svc 스냅샷 직렬화에서 축 키를 제거한다.
- api-svc `member_character`의 `affinity_{axis}` 네 컬럼과 `affinity_base`,
  `affinity_updated_at`을 제거한다.
- `MemberChapterSettlement.axes` 컬럼의 처리 방침을 정한다(과거 기록 보존 여부).

## 실행 순서

```
0 ── 1 ── 2 ── 3 ── 4
```

0은 2보다 반드시 먼저다. 1은 2와 독립이지만 먼저 하면 2의 범위가 줄어든다.
4는 3의 결과가 통과했을 때만 연다.

## 범위 밖

- api-svc 원장을 `affinity_score`·`affinity_offset`·`affinity_stage_targets` 세 컬럼으로
  교체하는 작업(SDD 09 §10). 이 계획은 네 축을 없애는 데까지이며, 공략도를 api-svc에
  누적시키는 것은 Phase C의 별도 과제다.
- 칩을 api-svc까지 전달하는 SSE 계약 확장.
- 캐릭터별 카테고리 계수 표.

