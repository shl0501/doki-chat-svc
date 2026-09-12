# P04 인계: Chat 잠금 구간 검증

작성일 2026-09-12. 이 문서는 P04의 완료 보고이며 성능 판정이 아니다. **판정: 원인 확정, business 코드 무수정.**

## 저장소

| 저장소 | 경로 | P04 시작 SHA |
|---|---|---|
| Chat | `/Users/johnhuh619/.codex/worktrees/160d/relationship-quest-chat` | `fec46eac` (P03) |
| API | `/private/tmp/rqc-completion-progress-api-20260912` | `ffaa940` (P03) |

API 코드는 P04에서 바뀌지 않았다. Chat도 런타임 코드와 migration을 바꾸지 않았다. 추가한 것은 시험 한 파일뿐이다.

## 잠금 순서와 범위

`start_generation_attempt` 한 건이 실제로 잡는 잠금이다. trigger 내부 획득을 포함한다.

| 순서 | 잠금 | 범위 | 대기 상한 |
|---|---|---|---|
| 1 | `generation_jobs` 행 `FOR UPDATE` (run+client message) | job 단위 | 기본 |
| 2 | (trigger `track_generation_admission`) credit 행 조회 — 상태만 바뀌는 진행이면 여기서 조기 반환 | — | — |
| 3 | `chapter_runs` 행 `FOR UPDATE OF runs` (content pin JOIN) | run 단위 | 기본(무제한) |
| 4 | credit 행 `FOR UPDATE` | (run, turn) 단위 | 기본 |
| 5 | `assessment_admission_policy` **id=1 행 `FOR UPDATE`** | **전역** | 신규 attempt는 250ms, 그 외 무제한 |
| 6 | 유지되는 counter 조회(`assessment`, `assessment_member:<uid>`, `assessment_run:<run>`) 후 credit INSERT | — | — |
| 7 | (trigger `account_assessment_credit`) 다시 5의 전역 행을 잡고 `capacity_counters`의 `assessment` 전역 행을 UPDATE | **전역** | 기본 |

`runtime.reserve_capacity`(generation_delivery·run_state_delivery·lifecycle)도 scope마다 `capacity_counters` 한 행을 UPDATE하므로 scope 단위 전역 직렬화다.

## 재현한 것

모든 시험은 barrier나 다른 연결이 이미 쥔 잠금으로 순서를 고정한다. 시간 지연으로 경쟁을 만들지 않는다.

| 시험 | 결과 |
|---|---|
| 전역 policy 행을 쥔 상태에서 **무관한 run·member**의 접수 | 250ms 뒤 `AssessmentCapacityExceeded`로 실패(SQLSTATE 55P03). 잠금을 놓으면 같은 접수가 성공한다. |
| 다른 run의 run 행을 쥔 상태 | 접수가 막히지 않는다. run 잠금은 run 단위다. |
| 같은 run의 run 행을 쥔 상태 | 접수가 대기한다. 1초 안에 끝나지 않고, 잠금을 놓으면 완료한다. **이 대기는 상한이 없다.** |
| 전역 policy 행을 쥔 상태에서 상태만 바꾸는 UPDATE | 기다리지 않는다. 기존 조기 반환이 실제로 동작한다. |
| 전역 행을 쥔 연결이 statement를 끝낸 뒤 | 그 연결은 `idle in transaction`이고 다른 연결은 여전히 55P03으로 실패한다. |

**확정한 원인:** 접수가 새 credit을 만들 때 단 하나의 행(`assessment_admission_policy` id=1)을 `FOR UPDATE`로 잡고, 그 잠금은 **statement가 아니라 트랜잭션이 끝날 때까지** 유지된다. 따라서 모든 run·member의 신규 접수가 남은 트랜잭션 시간 동안 전역 직렬화된다. 신규 attempt 경로의 대기 상한이 250ms이므로 경합은 대기가 아니라 `AssessmentCapacityExceeded` 실패로 나타난다. 기존 측정의 SQL lock timeout 19건과 정상 메시지 실패 339건은 이 경로와 일치한다.

## 임계 구간을 줄이지 않은 이유

처음에는 "전역 잠금 아래에서 전체 credit을 COUNT한다"는 가설로 수정을 준비했다. 실측과 코드 확인 결과 **그 스캔은 이미 없다.**

- migration `0020_assessment_counters`가 `track_generation_admission`의 `count(*)`를 유지되는 counter 조회로 이미 대체했다. 현재 전역 잠금 아래 남은 일은 policy 행 읽기, 인덱스 존재 확인 하나, 단일 행 counter 조회 셋, credit INSERT 하나다.
- 참고로 과거형 스캔의 비용은 실측했다. 활성 credit 0·200·2,000·20,000건에서 중앙값 0.251→0.293→0.373→1.366ms(최대 2.401ms)로 표 크기를 따라 자랐다. 한계로 제한한 probe는 0.28→0.35ms로 평탄했다. 이 비교는 **이미 제거된 질의**에 대한 것이며 현재 경로의 개선 여지가 아니다.
- 남은 직렬화는 전역 hard limit의 원자성 그 자체다. 한 행을 커밋까지 잡는 것이 그 원자성을 만든다. 이를 줄이려면 한도의 구조(샤딩, 회원 단위 회계, 예약 분리)를 바꿔야 하며, 이 계획은 근거 없는 counter sharding을 허가하지 않고 구조 변경을 별도 제안으로 분리한다.
- lock timeout을 키워 통과시키거나 용량 제한을 없애는 것은 금지돼 있고 하지 않았다.

따라서 Task 2의 전제("긴 공유 잠금 보유 안에 관계없는 일이 있다")가 성립하지 않는다. **잠금 안에 옮길 것이 없다.** 계획이 허용한 migration은 만들지 않았고 기존 migration도 수정하지 않았다.

## 별도 제안 (이번 계획에서 수행하지 않음)

전역 접수 한도를 유지하면서 직렬화를 줄이려면 다음 중 하나가 필요하다. 각각 별도 설계·근거·측정이 필요하며 여기서 즉흥적으로 하지 않는다.

1. 전역 한도를 N개의 shard로 나누고 shard별 행을 잡는다. 한도의 정확도가 shard 경계에서 느슨해지므로 그 허용 범위를 먼저 정해야 한다.
2. 접수 트랜잭션에서 전역 회계를 분리하고, 한도 초과를 사후 보정으로 처리한다. 초과 승인 가능성을 받아들이는 정책 결정이 필요하다.
3. 전역 한도를 회원 단위 한도로만 대체한다. 회원 단위 counter는 이미 있고 경합 범위가 회원으로 좁아지지만, 전체 부하 상한을 잃는다.

세 안 모두 "hard limit의 원자성"을 어떤 형태로든 완화한다. 그래서 이 계획의 범위 밖이다.

## 검증과 실제 결과

```bash
cd /Users/johnhuh619/.codex/worktrees/160d/relationship-quest-chat
RQC_DATABASE_URL=<일회용 rqc_test_* DSN> RQC_PG_TEST_DATABASE=<같은 DB> \
  .venv/bin/python -m pytest tests/adapters/storage/test_admission_lock_scope_postgres.py \
    tests/adapters/storage/test_capacity_counters_postgres.py \
    tests/adapters/storage/test_capacity_query_plans_postgres.py \
    tests/integration/run_execution/test_run_execution_postgres.py -q
# 26 passed, 3 skipped
```

신규 시험은 수정 전에 존재하지 않았고, 잠금을 쥐지 않은 상태에서는 재현 단언이 실패한다(잠금이 없으면 접수가 그냥 성공한다). 실제 PostgreSQL 16 일회용 DB에 `alembic upgrade head`를 적용하고 실행했다.

**skip 3건은 통과로 세지 않았다.** `test_capacity_query_plans_postgres.py`의 "opt-in million-row plan probe" 3건으로, 백만 행 규모에서 계획을 확인하는 선택 시험이다. P05 부하 전에 이 규모를 만들 계획이 없으므로 미검증으로 남긴다.

## 후속 작업에 넘기는 것

- **P05:** 접수 실패가 나오면 `AssessmentCapacityExceeded`와 SQLSTATE 55P03의 건수를 **따로** 세야 한다. 이 실패는 용량 부족이 아니라 전역 policy 행 경합의 신호다. `assessment.admission_rejected` 운영 이벤트의 `rejectionReason`이 `sql_lock_timeout`인 건수가 그 지표다.
- P05는 이 잠금을 병목으로 **보고할 수는 있어도 해결됐다고 표시할 수 없다.** 이번 작업은 원인 확정까지이고 수정은 하지 않았다.
- 정책 현재값은 `global_limit=200`, `member_limit=10`, `mode='shadow'`다. shadow에서는 초과해도 거절하지 않으므로 활성 credit이 200을 넘어 자랄 수 있다. P05 측정 시 이 값을 기록해야 한다.

## 남은 위험

- run 행 대기에는 상한이 없다. 같은 run에 접수가 몰리면 요청이 무제한 대기할 수 있고, 이는 이번 시험으로 확인했지만 수정하지 않았다.
- 재현은 "다른 연결이 policy 행을 쥔 상태"로 만들었다. 실제 부하에서 그 행을 쥐는 것은 다른 접수 트랜잭션이며, 실부하에서 얼마나 오래 쥐는지는 P05 측정으로만 알 수 있다.
- 백만 행 규모의 계획(plan) 확인은 미검증이다.

## 되돌리기

Python·SQL·migration 변경이 없다. 시험 파일 하나를 지우면 원상태다.

