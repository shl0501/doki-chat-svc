# P04 Chat Lock Scope Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Chat admission의 잠금 대기를 재현하고 증거로 확인한 임계 구간만 축소한다.

**Architecture:** 동일 run 직렬화와 durable capacity accounting을 유지한다. 서로 다른 run이 공유하는 잠금의 범위와 보유 시간을 먼저 검증한 뒤 좁힌다.

**Tech Stack:** Python 3.12, FastAPI, SQLAlchemy, PostgreSQL, asyncio, pytest.

**Spec:** [공통 설계와 보존 계약](/Users/johnhuh619/.codex/worktrees/160d/relationship-quest-chat/docs/superpowers/specs/2026-09-12-single-host-execution-design.md)

## Global Constraints

- Python 3.12와 각 저장소의 잠금 파일을 사용한다. 공용 가상환경을 변경하지 않는다.
- API 1개, Chat 1개, assessment worker 7개와 기존 DB 연결 총예산 80을 유지한다. 프로세스·레플리카·요청 소유권 상한을 늘려 통과시키지 않는다.
- `/end`는 정산 결과를 반환하는 동기 계약과 45초 상한을 유지한다. 목표 p95는 3초 이하이다.
- 승인·중복 방지·시도 번호·lease/version fencing·정산·ACK의 영속성을 보존한다. 네트워크 대기 동안 DB 트랜잭션을 유지하지 않는다.
- 구현 중에는 단위·통합·결정적 동시성 시험만 수행한다. 모든 구현과 검토를 끝낸 뒤 P05에서만 성능 부하를 실행한다.
- 관련 없는 변경과 과거 증거를 보존한다. 자기 파일만 stage하며 push·배포는 포함하지 않는다.

---

## 입력과 파일

P00 blocker 기록을 읽는다. Chat lock 대기 증가와 19건 SQL lock timeout은 확인됐지만 전역 잠금의 단독 원인은 아직 확정하지 못했다. 이 계획은 근거 없는 counter sharding을 허가하지 않는다.

- `/Users/johnhuh619/.codex/worktrees/160d/relationship-quest-chat/src/relationship_quest_chat/adapters/storage/postgres/repository.py`를 대상으로 한다.
- `/Users/johnhuh619/.codex/worktrees/160d/relationship-quest-chat/src/relationship_quest_chat/adapters/storage/postgres/admission.py`를 대상으로 한다.
- `/Users/johnhuh619/.codex/worktrees/160d/relationship-quest-chat/src/relationship_quest_chat/adapters/storage/postgres/capacity_accounting.py`를 대상으로 한다.
- `/Users/johnhuh619/.codex/worktrees/160d/relationship-quest-chat/src/relationship_quest_chat/adapters/storage/postgres/run_execution.py`를 대상으로 한다.
- `/Users/johnhuh619/.codex/worktrees/160d/relationship-quest-chat/tests/adapters/storage/test_capacity_counters_postgres.py`를 대상으로 한다.
- `/Users/johnhuh619/.codex/worktrees/160d/relationship-quest-chat/tests/adapters/storage/test_capacity_query_plans_postgres.py`를 대상으로 한다.

신규 시험은 `tests/adapters/storage/test_admission_lock_scope_postgres.py`에 만든다. SQL 함수·trigger의 실제 migration 정의는 `runtime.reserve_capacity` 참조를 검색해서 특정하고, 변경이 필요할 때 새 migration 파일명과 revision을 현재 migration graph에서 정한다. 기존 적용된 migration은 수정하지 않는다.

## Task 1: 잠금 순서와 범위를 재현한다

**Interfaces:** 기존 `start_generation_attempt(run_id, client_message_id, user_text, *, execution_mode, tts_client_id, lease_seconds, receipt=None, target_attempt=None) -> GenerationAttemptStart`, `reserve(conn, scope, identity, member_id=None) -> Reservation`, release의 공개 계약을 유지한다.

- [ ] generation 기존 job→run, 신규 run→job, capacity reservation과 trigger에서 사용하는 row/advisory 잠금 순서를 표로 만든다. 읽기뿐 아니라 trigger 내부 획득도 포함한다.
- [ ] 서로 다른 run·member 두 개, 동일 member의 다른 run 두 개, 동일 run 두 개를 각각 barrier로 제어한다. waiter가 기다리는 정확한 statement와 blocker 종료 시점을 기록한다.
- [ ] 글로벌 capacity counter 때문에 잠시 직렬화되는 것과 해당 잠금을 쥔 채 관계없는 조회·직렬화를 수행하는 것을 구분한다. hard limit의 원자성을 없애서 경쟁을 통과시키지 않는다.
- [ ] 재현이 없으면 “특정 잠금 원인 미확정, business 코드 무수정”으로 판정하고 시험과 계측을 남긴다. P05에서 단계·blocker 증거가 더 필요하다는 항목을 남기며 개선 완료로 표현하지 않는다.

## Task 2: 확인된 임계 구간을 축소한다

Task 1에서 긴 공유 잠금 보유가 확인된 경우에만 수행한다.

- [ ] 잠금 안의 immutable 계산·JSON 준비·관계없는 조회를 밖으로 옮긴다. 권한·현재 turn·활성 상태·종료 장벽 검증은 트랜잭션 안에서 다시 확인한다.
- [ ] capacity reserve를 가능한 늦게 하되 generation job·accepted event·reservation이 한 트랜잭션에서 commit/rollback되는 계약을 유지한다. 그 변경이 run→capacity와 capacity→run 교착을 만들지 않는지 확인한다.
- [ ] 같은 identity 재접수는 예약을 추가하지 않고 실패한 접수는 예약을 남기지 않는지 시험한다. ACK 전 예약 유지와 정확한 한 번 release를 보존한다.
- [ ] 정책 한도 축소 시 기존 debt를 보존하고, 경합 중 마지막 1자리에는 한 요청만 승인되는지 실제 PG로 시험한다.
- [ ] SQLSTATE 55P03의 기존 오류 변환을 유지한다. lock timeout을 키워 통과시키거나 용량 제한을 제거하지 않는다.

## Task 3: deadlock·재시도·완료 경합을 확인한다

- [ ] 신규 접수와 retry, generation terminal과 lifecycle accept, capacity ACK와 신규 reserve를 교차 실행한다. 보호돼야 하는 동일 run 순서와 무관한 run 진행을 검증한다.
- [ ] migration이 생기면 새 DB 적용과 기존 데이터 업그레이드를 각각 검증한다. rollback에서 살아 있는 예약을 삭제하지 않도록 절차를 문서화한다.
- [ ] 정확성상 불가피한 공유 잠금이 남으면 잠금 종류와 보호하는 불변 조건을 설명한다. 더 큰 구조 변경은 결과를 보고할 별도 제안이며 이번 계획에서 즉흥적으로 수행하지 않는다.

**완료 기준:** 재현·원인·수정 효과를 결정적 시험으로 입증하거나, 무수정 판정과 남은 관측 요구를 명확히 기록한다. 두 경우를 같은 “병목 해결”로 표시하지 않는다.
**되돌리기:** Python 변경은 해당 commit을 되돌린다. migration이 있으면 활성 reservation을 보존하는 호환 rollback 경로를 먼저 검증한다.

## 검증과 인계

```bash
cd /Users/johnhuh619/.codex/worktrees/160d/relationship-quest-chat
.venv/bin/python -m pytest tests/adapters/storage/test_admission_lock_scope_postgres.py tests/adapters/storage/test_capacity_counters_postgres.py tests/adapters/storage/test_capacity_query_plans_postgres.py tests/integration/run_execution/test_run_execution_postgres.py -q
```

- [ ] 신규 회귀 시험은 수정 전 실패, 수정 후 통과한 결과를 기록한다. 시간 지연만으로 경쟁을 만들지 않고 barrier/event 또는 실제 DB 잠금을 사용한다.
- [ ] 실제 PostgreSQL이 필요한 시험은 skip을 통과로 세지 않는다. 공통 설계의 시험 환경 절차를 따른다.
- [ ] 이 작업이 만진 파일만 커밋하고, 결과를 `docs/reports/2026-09-12-capacity-P04-handoff.md`에 남긴다. API 작업의 인계 문서도 Chat 저장소에 쓴다.
- [ ] 보고서에는 두 저장소 SHA, 변경한 인터페이스, 검증 명령과 실제 결과, 남은 위험, 후속 작업의 전제, 되돌릴 커밋을 적는다. 성능 개선 수치는 P05 전까지 쓰지 않는다.

**실행 요청문:** 공통 설계와 총괄 계획을 읽고 P04를 수행하라. 선행 산출물을 확인하고 이 문서의 범위만 구현하라. 기존 코드와 계획이 다르면 증거와 수정한 결정을 인계 문서에 남겨라. 승인된 보존 계약을 약화하지 말고, 시험과 자기 검토를 끝낸 뒤 작업 파일만 커밋하라. 부하 시험은 P05 전까지 실행하지 마라.
