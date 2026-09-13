# P02 Completion Scheduling Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 정상 진행은 필요한 완료 처리만 깨우고 복구는 실제 due 작업만 독점 claim하도록 만든다.

**Architecture:** durable inbox와 기존 run lease를 정본으로 유지한다. 중복 알림과 원격 재전달이 로컬 실행을 중복 소유하지 않게 하고 recovery poll을 남긴다.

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

P00과 P01 인계를 읽는다. 현행 후보 batch는 비잠금 조회이고 소비자들이 같은 후보를 볼 수 있다. `already_applied=True`가 실제 진행으로 처리되는 점과 receipt의 광범위한 wake를 함께 고친다.

- `/private/tmp/rqc-completion-progress-api-20260912/app/services/conversation/finalization_lifecycle.py`를 대상으로 한다.
- `/private/tmp/rqc-completion-progress-api-20260912/app/services/conversation/finalization_worker.py`를 대상으로 한다.
- `/private/tmp/rqc-completion-progress-api-20260912/app/services/conversation/finalization.py`를 대상으로 한다.
- `/private/tmp/rqc-completion-progress-api-20260912/app/services/conversation/run_event_application.py`를 대상으로 한다.
- `/private/tmp/rqc-completion-progress-api-20260912/tests/test_completion_inbox.py`를 대상으로 한다.
- `/private/tmp/rqc-completion-progress-api-20260912/tests/test_completion_wakeup.py`를 대상으로 한다.
- `/private/tmp/rqc-completion-progress-api-20260912/tests/test_completion_durable_due.py`를 대상으로 한다.
- `/private/tmp/rqc-completion-progress-api-20260912/tests/test_run_event_rollback_drain.py`를 대상으로 한다.
- `/private/tmp/rqc-completion-progress-api-20260912/docs/api-capacity.md`를 대상으로 한다.

신규 시험은 `tests/test_completion_claim_progress.py`, `tests/integration/test_completion_claim_postgres.py`에 만든다.

## Task 1: 실제 진행과 중복 확인을 분리한다

**Interfaces:** 내부 결과 enum `CompletionProgress`에 `ADVANCED`, `DEFERRED`, `DUPLICATE`, `NO_WORK`를 정의한다. `_process_completion`과 소비 루프가 이를 사용하며, immediate drain은 `ADVANCED` 또는 아직 미처리인 독점 claim에 대해서만 수행한다.

- [ ] 이미 적용된 동일 digest를 반복 반환하는 fixture를 만든다. ACK token 갱신은 가능하지만 완료 소비자가 쉬지 않고 재실행해서는 안 된다.
- [ ] 결과 분류를 적용한다. `DEFERRED`는 durable due와 원인을 commit하며 정상 경로에서 원격 release/reclaim하지 않는다.
- [ ] ACK 업무의 진전과 settlement 업무의 진전을 분리한다. ACK 갱신만으로 dispatch wake를 발생시키지 않는다.

## Task 2: due 후보를 원자적으로 claim한다

**Interfaces:** `async claim_due_completions(db: AsyncSession, *, now: datetime, lease_seconds: float, limit: int = 20) -> tuple[ClaimedCompletion, ...]`을 정의한다. immutable `ClaimedCompletion`의 필드는 `claim: FinalizationClaim`, `event: transport.Completion`이다. `FinalizationClaim`은 `app.services.conversation.finalization_types`, `transport`는 기존 `app.services.character.chat_svc_lifecycle` alias를 사용한다. `datetime`은 timezone-aware 값만 받으며 기존 `database_now`로 DB 기준 시각을 얻는다. 호출자는 commit한 뒤 반환된 claim만 처리한다.

- [ ] 4개 소비자가 같은 due run을 동시에 선택하는 실제 PG 시험을 작성한다. lease 소유자는 한 명이고 다른 run도 진행해야 한다.
- [ ] `FOR UPDATE SKIP LOCKED`를 이용해 선택과 lease/version 갱신을 하나의 짧은 트랜잭션으로 묶는다. `available_at, run_id` 정렬과 최대 20건을 유지한다.
- [ ] 기존 pair→run lock 순서와 충돌하지 않도록 claim 트랜잭션에서는 run lease만 갱신한다. settlement나 pair lock이 필요한 적용은 claim commit 뒤 기존 순서로 수행한다. 반대 순서 잠금을 새로 넣지 않는다.
- [ ] lease가 살아 있는 running row, 미래 due row, 적용 완료 row는 선택하지 않는다. 만료 lease 회수는 request_version/claimed_version과 기존 fencing 검증을 유지한다.
- [ ] 20건을 claim한 뒤 직렬 처리해서 뒤쪽 lease가 만료되는 문제를 피한다. 로컬 소비자가 즉시 처리 가능한 수만 claim한다. 기본은 소비자당 1건이며 최대 20건은 상한일 뿐이다. 대기 claim을 처리할 경우 기존 소유권 검증을 다시 수행한다.
- [ ] remote completion 수신은 먼저 inbox를 저장한다. 원격 token 변경만으로 살아 있는 로컬 lease를 빼앗지 않는 기존 경합 시험을 유지한다.

## Task 3: wake의 목적을 분리한다

**Interfaces:** `wake_completions()`는 완료 소비 revision만 변경하고 dispatch를 깨우지 않는다. 기존 `wake()`는 dispatch 용도로 유지한다. `wake_ready_completion`은 durable readiness를 결정하며 commit 이후 caller가 원래 session factory로 알린다.

- [ ] 이벤트 적용 및 DUPLICATE 수신에서 조건 없이 모든 worker를 깨우는 경로를 조사한다. readiness에 영향을 주는 run에 대해서만 완료 wake를 요청한다.
- [ ] “available_at 값이 바뀌었을 때만 notify”로 좁히지 않는다. 이미 due인 항목도 이전 알림이 유실됐을 수 있다. commit된 ready 상태가 있으면 notify할 수 있어야 한다.
- [ ] commit 직전 소비자 sleep, commit 뒤 notify, notify 유실, 다른 프로세스 commit, 프로세스 재시작을 각각 시험한다. revision 검사와 fallback poll로 모두 회복해야 한다.
- [ ] recovery scan은 기존 주기와 bounded batch로 유지한다. empty poll과 중복 응답은 sleep하며, ACK 두 loop는 별도 task로 유지한다.

**완료 기준:** 동일 run의 활성 claim 하나, duplicate-only 입력의 유한 반복, missing-turn deferral의 정확한 due 갱신, notify 유실 복구가 검증돼야 한다.
**되돌리기:** 스키마를 바꾸지 않고 소비 루프와 claim 호출부를 함께 되돌린다. 되돌릴 때도 inbox·lease·ACK 증거는 삭제하지 않는다.

## 검증과 인계

```bash
cd /private/tmp/rqc-completion-progress-api-20260912
.venv/bin/python -m pytest tests/test_completion_claim_progress.py tests/integration/test_completion_claim_postgres.py tests/test_completion_inbox.py tests/test_completion_wakeup.py tests/test_completion_durable_due.py tests/test_run_event_rollback_drain.py -q
.venv/bin/python scripts/llmwiki validate
scripts/sync-agent-skills --check
```

- [ ] 신규 회귀 시험은 수정 전 실패, 수정 후 통과한 결과를 기록한다. 시간 지연만으로 경쟁을 만들지 않고 barrier/event 또는 실제 DB 잠금을 사용한다.
- [ ] 실제 PostgreSQL이 필요한 시험은 skip을 통과로 세지 않는다. 공통 설계의 시험 환경 절차를 따른다.
- [ ] 이 작업이 만진 파일만 커밋하고, 결과를 `docs/reports/2026-09-12-capacity-P02-handoff.md`에 남긴다. API 작업의 인계 문서도 Chat 저장소에 쓴다.
- [ ] 보고서에는 두 저장소 SHA, 변경한 인터페이스, 검증 명령과 실제 결과, 남은 위험, 후속 작업의 전제, 되돌릴 커밋을 적는다. 성능 개선 수치는 P05 전까지 쓰지 않는다.

**실행 요청문:** 공통 설계와 총괄 계획을 읽고 P02를 수행하라. 선행 산출물을 확인하고 이 문서의 범위만 구현하라. 기존 코드와 계획이 다르면 증거와 수정한 결정을 인계 문서에 남겨라. 승인된 보존 계약을 약화하지 말고, 시험과 자기 검토를 끝낸 뒤 작업 파일만 커밋하라. 부하 시험은 P05 전까지 실행하지 마라.
