# R02 Chat Ready Execution Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 준비된 명령 한 건에만 실행권을 주고 무관한 run의 직렬 대기를 줄인다.

**Architecture:** 기존 durable readiness/lease를 사용해 한 건 claim과 즉시 실행을 묶는다. 기존 lifecycle thread 상한 안에서 control과 execution을 공정하게 배정한다.

**Tech Stack:** Python 3.12, FastAPI, asyncio, SQLAlchemy, PostgreSQL, pytest.

**Spec:** [선행 구조 검토와 목표 설계](/Users/johnhuh619/.codex/worktrees/160d/relationship-quest-chat/docs/superpowers/specs/2026-09-13-ready-work-execution-design.md)

## Global Constraints

- Python 3.12와 각 저장소의 잠금 파일·전용 가상환경을 사용한다.
- API 1개, Chat 1개, assessment 프로세스 7개, 기존 pool·thread·HTTP·provider 상한과 DB 총예산 80을 유지한다. 요청 소유권 100을 늘리지 않는다.
- `/end`의 정산 결과 응답과 45초 계약을 유지하며 end100 p95 목표는 3초이다. ACK 완료는 응답의 새 선행 조건으로 만들지 않는다.
- P01 접수·P02 inbox/claim/fencing의 정확성 개선과 원래 정산·cursor·idempotency 계약을 보존한다.
- 네트워크·관측 대기는 DB 점유와 구분한다. 취소가 와도 실제 close/invalidate가 끝나기 전에는 점유 몫을 돌려주지 않는다.
- 이번 요청은 계획 작성이다. 이후 실행자는 R00–R03의 구현·정확성 검토를 모두 끝내고 R04에서만 성능 부하를 실행한다. 작은 결정적 재현과 기존 자료의 오프라인 분석은 앞 단계에서 허용한다.
- 기존 FAIL 증거와 무관한 dirty 파일을 보존한다. 자기 파일만 커밋하고 push·배포는 하지 않는다.

---

## 파일과 선행 조건

R00에서 직렬 batch의 독립 run 차단을 재현한 뒤 시작한다. CPU 지배 여부는 성능 미확정 사항으로 남기고 개선 폭을 약속하지 않는다.

- [src/relationship_quest_chat/adapters/http/app.py](/Users/johnhuh619/.codex/worktrees/160d/relationship-quest-chat/src/relationship_quest_chat/adapters/http/app.py)를 수정 대상으로 삼는다.
- [src/relationship_quest_chat/adapters/http/bounded_calls.py](/Users/johnhuh619/.codex/worktrees/160d/relationship-quest-chat/src/relationship_quest_chat/adapters/http/bounded_calls.py)를 수정 대상으로 삼는다.
- [src/relationship_quest_chat/adapters/storage/postgres/lifecycle.py](/Users/johnhuh619/.codex/worktrees/160d/relationship-quest-chat/src/relationship_quest_chat/adapters/storage/postgres/lifecycle.py)를 수정 대상으로 삼는다.
- [src/relationship_quest_chat/config.py](/Users/johnhuh619/.codex/worktrees/160d/relationship-quest-chat/src/relationship_quest_chat/config.py)를 수정 대상으로 삼는다.
- [tests/integration/run_execution/test_lifecycle_commands_postgres.py](/Users/johnhuh619/.codex/worktrees/160d/relationship-quest-chat/tests/integration/run_execution/test_lifecycle_commands_postgres.py)를 수정 대상으로 삼는다.
- [tests/integration/run_execution/test_lifecycle_completion_state_postgres.py](/Users/johnhuh619/.codex/worktrees/160d/relationship-quest-chat/tests/integration/run_execution/test_lifecycle_completion_state_postgres.py)를 수정 대상으로 삼는다.

신규 시험은 `tests/adapters/http/test_lifecycle_execution_fairness.py`, `tests/adapters/storage/test_lifecycle_one_ready_postgres.py`에 만든다.

## Task 1: 한 건 실행 계약을 만든다

**Interfaces:** `PostgresLifecycleCommandStore.run_one_ready() -> LifecycleProgress`를 추가한다. claimed는 0 또는 1이며 기존 `run_ready(limit=...)`는 호환 caller용으로 남긴다. 실행 소비자는 새 메서드만 사용한다.

- [ ] 동기 runner 슬롯을 얻은 뒤 `_claim_work(limit=1)`과 `_run_claim`을 수행한다. async 쪽에서 미리 20건 lease를 잡아 executor queue에 보관하지 않는다.
- [ ] pending readiness, assessment cursor, available_at, lease 만료 조건과 aggregate→run→command 잠금 순서를 유지한다. 한 claim이 기다림 상태로 돌아가면 실행 슬롯을 반환한다.
- [ ] 기존 run_ready의 recovery sweep을 한 건마다 반복하지 않는다. 전역 expired-generation sweep은 기존 주기와 batch를 가진 coordinator에 남기고 run별 필요 검증을 보존한다.
- [ ] 동일 run 복수 operation, 만료 claim, stale token, claim 뒤 crash, commit 뒤 emit 실패를 실제 PG로 시험한다. durable 완료와 ACK 증거를 새로 생성하지 않는다.

## Task 2: 기존 runner를 공정하게 사용한다

**Interfaces:** runner의 역할을 `lifecycle_control`, `lifecycle_execution`으로 구분한다. 역할별 queue와 active 값만 추가하며 총 max_workers는 기존 `lifecycle_max_concurrency` 그대로다.

- [ ] runtime 설정값을 읽고 기존 runner thread 수 이하의 고정 실행 consumer를 시작한다. 한도를 2라고 하드코딩하지 않는다. 한도가 1이면 안전하게 직렬 실행하며 성능 개선을 주장하지 않는다.
- [ ] control이 대기할 때 다음 반환 슬롯은 control에 배정하고, 양쪽이 계속 대기하면 교대로 배정한다. 비어 있는 역할에 슬롯을 놀려 두지 않는다. 실행 중 동기 작업은 선점하지 않는다.
- [ ] accept/status/completion claim/release/ACK 호출을 control로 매핑한다. 실행 consumer는 슬롯을 얻기 전 durable claim을 만들지 않는다. existing max_waiters/deadline을 유지한다.
- [ ] slow run 하나가 있어도 다른 run이 나머지 기존 슬롯에서 시작하고, 대기 중 control도 유한 반환 횟수 안에 시작하는지 Event로 확인한다. backlog가 큰 경우에도 task 수는 고정이어야 한다.

## Task 3: wake와 shutdown을 검증한다

- [ ] 공동 wake를 여러 consumer가 clear해서 신호를 잃지 않도록 revision+condition 또는 단일 coordinator를 사용한다. clear/scan/wait 경쟁과 commit 직후 신호를 시험한다.
- [ ] bounded drain을 유지하고 계속 ready가 남아 있으면 다음 차례로 양보한다. 미준비 작업은 poll마다 실행해서 CPU를 소비하지 않는다. 다른 process의 assessment commit은 기존 fallback poll로 회복한다.
- [ ] shutdown 중 executor future가 끝나기 전에 lease 회수나 permit 반환을 하지 않는다. 명령 execution과 control 둘 다 진행 중인 취소 시험을 추가한다.

**완료 조건:** 독립 run의 동시 실행, 같은 run의 정확성, control/execution 공정성, 취소 drain을 기존 thread 수 안에서 증명한다. **rollback:** HTTP runner wiring과 새 consumer를 한 commit으로 되돌려 기존 run_ready를 다시 사용한다. durable schema는 변경하지 않는다.

## 검증·완료·인계

```bash
cd /Users/johnhuh619/.codex/worktrees/160d/relationship-quest-chat
.venv/bin/python -m pytest tests/adapters/http/test_lifecycle_execution_fairness.py tests/adapters/storage/test_lifecycle_one_ready_postgres.py tests/integration/run_execution/test_lifecycle_commands_postgres.py tests/integration/run_execution/test_lifecycle_completion_state_postgres.py -q
```

- [ ] 새 경쟁 시험은 Event/Barrier로 실행 순서를 정하고 수정 전 실패·수정 후 통과를 확인한다. 타이밍이 맞으면 우연히 통과하는 시험으로 대체하지 않는다.
- [ ] 실제 PG 시험의 skip을 통과로 세지 않는다. API는 `FINALIZATION_TEST_DATABASE_URL`, Chat은 `RQC_DATABASE_URL`과 `RQC_PG_TEST_DATABASE`를 기존 fixture가 검증하는 전용 loopback 일회용 DB에 연결한다.
- [ ] API를 수정하면 `.venv/bin/python scripts/llmwiki validate`와 `.venv/bin/python scripts/sync-agent-skills --check`를 실행한다. 새 실패를 해결하고 기존 실패는 같은 환경의 기준 SHA에서 재현한 경우만 분류한다.
- [ ] 결과는 `/Users/johnhuh619/.codex/worktrees/160d/relationship-quest-chat/docs/reports/2026-09-13-R02-handoff.md`에 두 SHA, 변경 파일, 인터페이스, 재현 결과, 실제 명령·실패·skip, 남은 위험과 rollback commit을 기록한다.
- [ ] 이 작업의 조건부 변경을 수행하지 않았다면 기각 근거를 남긴다. 무수정 판정을 성능 개선으로 표시하지 않는다. 선행 결과를 확인한 뒤 자기 파일만 커밋한다.

**Opus 5 max 실행 요청문:** 공통 설계와 R02를 읽고 선행 인계를 확인하라. 확정 계약은 보존하고 조건부 구조 변경은 명시한 증거가 있을 때만 수행하라. 이 문서가 소유한 범위를 구현·검토하고 인계 문서에 실제 결과를 남겨라. R04 전에는 성능 부하를 실행하지 마라.
