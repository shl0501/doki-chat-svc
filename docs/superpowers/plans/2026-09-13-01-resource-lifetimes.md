# R01 Resource Lifetimes Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 취소 시 close 이전 permit 반환을 막고 session 수명과 물리 점유를 혼동하는 예산을 정리한다.

**Architecture:** 기존 안전한 drain 패턴을 공통화하고 foreground 중복 semaphore를 제거한다. background의 짧은 DB 작업은 기존 4개 상한 안에서 수행한다.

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

## 파일

- [app/services/common/db_work_budget.py](/private/tmp/rqc-completion-progress-api-20260912/app/services/common/db_work_budget.py)를 수정 대상으로 삼는다.
- [app/db/session.py](/private/tmp/rqc-completion-progress-api-20260912/app/db/session.py)를 수정 대상으로 삼는다.
- [app/services/conversation/finalization_worker.py](/private/tmp/rqc-completion-progress-api-20260912/app/services/conversation/finalization_worker.py)를 수정 대상으로 삼는다.
- [app/services/conversation/finalization_lifecycle.py](/private/tmp/rqc-completion-progress-api-20260912/app/services/conversation/finalization_lifecycle.py)를 수정 대상으로 삼는다.
- [app/services/common/lane_sizing.py](/private/tmp/rqc-completion-progress-api-20260912/app/services/common/lane_sizing.py)를 수정 대상으로 삼는다.
- [app/config.py](/private/tmp/rqc-completion-progress-api-20260912/app/config.py)를 수정 대상으로 삼는다.
- [tests/test_db_work_budget.py](/private/tmp/rqc-completion-progress-api-20260912/tests/test_db_work_budget.py)를 수정 대상으로 삼는다.
- [tests/integration/test_db_capacity_postgres.py](/private/tmp/rqc-completion-progress-api-20260912/tests/integration/test_db_capacity_postgres.py)를 수정 대상으로 삼는다.
- [docs/api-capacity.md](/private/tmp/rqc-completion-progress-api-20260912/docs/api-capacity.md)를 수정 대상으로 삼는다.

신규 시험은 `tests/test_db_work_cleanup_lifetime.py`에 만든다.

## Task 1: 실제 제어 흐름 회귀를 고정한다

**Interfaces:** 기존 `db_work_session(role, session_factory)` 및 worker `_session(session_factory, role=...)` 호출 계약을 유지한다. cleanup 종료 시점만 강화한다.

- [ ] close_started/allow_close/closed Event를 가진 가짜 session을 만든다. body 종료 후 close_started에서 outer task를 취소한다. closed 전 active permit이 줄거나 outer task가 종료하면 실패하도록 시험한다. 최초 재현은 기존 foreground 경로에서 수행하고, Task 2에서 foreground semaphore를 제거한 뒤에도 background 경로에서 같은 수명 단언을 반드시 유지한다.
- [ ] 첫 취소뿐 아니라 close 대기 중 두 번째 취소도 주입한다. 실패 close→invalidate 완료까지 동일한 계약을 확인한다.
- [ ] worker `_drained_session`의 bounded close/invalidate와 반복 취소 처리 코드를 재사용 가능한 좁은 helper로 추출한다. shield 한 번으로 대체하지 않는다. helper 파일은 `app/services/common/session_cleanup.py`로 만들고 원래 예외와 CancelledError를 보존한다.
- [ ] close/invalidate의 유한 deadline을 기존 설정으로 유지한다. 정리 실패를 성공 close로 표시하지 않으며 pool에 불확실한 연결을 재사용하지 않는다.

## Task 2: 의미가 다른 예산을 정리한다

**Interfaces:** `db_work_session`의 foreground는 추가 semaphore 없이 기존 pool을 사용하고 background는 기존 B=4를 사용한다. snapshot은 실제 의미를 `background_db_work`로 표시하며 F=11 연결 예약을 주장하지 않는다.

- [ ] R00 caller 목록에서 get_db와 짧은 session, background의 직접 engine 사용을 구분한다. role ContextVar는 분류에만 쓰며 실행권 상속으로 사용하지 않는다.
- [ ] 네트워크/observer를 기다리는 session scope를 짧은 DB 작업 전후로 나눈다. API `/end`의 접수 commit과 이후 refresh를 유지하고 관측 중 permit 0을 검증한다.
- [ ] foreground session semaphore를 제거하고 config·snapshot·테스트를 함께 갱신한다. 물리 pool 15와 request owner 100은 유지한다. background B=4는 유지하며 별도 engine을 추가하지 않는다.
- [ ] 남아 있는 `execution_budget`의 모든 caller를 조사한다. 고정 worker 수가 이미 제한하는 dispatch/completion 경로의 중복 permit을 제거한다. legacy/요청 경로의 직접 실행이 있으면 고정 worker로 합류시키거나 기존 안전 상한을 유지하고 이유를 기록한다. 단순히 semaphore를 삭제해 무제한 task를 만들지 않는다.
- [ ] 역할별 최소 연결 보장을 새로 주장하지 않는다. 미분류 background checkout이 있으면 완료 전에 바로잡거나 지원 범위 밖 경로로 명시한다.

## Task 3: 자원 수명 통합 검증

- [ ] 관측 중인 `/end` 요청 100개를 Event로 유지하고 별도 요청의 짧은 DB 작업이 진행되는지 시험한다. 실제 성능 부하 대신 worker 완료를 제어하는 통합 시험으로 만든다.
- [ ] 실제 PG statement 대기 중 취소와 connection checkin 후 permit 반환 순서를 검증한다. deadline 시험 두 개의 기존 간헐 실패는 재실행으로 지우지 않고 cleanup 완료→lease 회수 순서로 단언을 바꾼다.
- [ ] event loop 교체 시험과 동일 loop의 여러 task를 검증한다. loop가 바뀌었는데 살아 있는 이전 소유자가 있다면 counter를 무조건 초기화하지 않도록 한다. 동시 다중 loop는 지원 계약 밖으로 명확히 제한한다.

**완료 조건:** cleanup 완료 전에 permit이 반환되지 않고, 관측 대기가 DB 작업을 막지 않아야 한다. **rollback:** cleanup 결함 수정은 보존하며 예산 단순화는 별도 commit으로 되돌릴 수 있게 나눈다.

## 검증·완료·인계

```bash
cd /private/tmp/rqc-completion-progress-api-20260912
.venv/bin/python -m pytest tests/test_db_work_cleanup_lifetime.py tests/test_db_work_budget.py tests/test_control_role_budget.py tests/integration/test_db_capacity_postgres.py -q
```

- [ ] 새 경쟁 시험은 Event/Barrier로 실행 순서를 정하고 수정 전 실패·수정 후 통과를 확인한다. 타이밍이 맞으면 우연히 통과하는 시험으로 대체하지 않는다.
- [ ] 실제 PG 시험의 skip을 통과로 세지 않는다. API는 `FINALIZATION_TEST_DATABASE_URL`, Chat은 `RQC_DATABASE_URL`과 `RQC_PG_TEST_DATABASE`를 기존 fixture가 검증하는 전용 loopback 일회용 DB에 연결한다.
- [ ] API를 수정하면 `.venv/bin/python scripts/llmwiki validate`와 `.venv/bin/python scripts/sync-agent-skills --check`를 실행한다. 새 실패를 해결하고 기존 실패는 같은 환경의 기준 SHA에서 재현한 경우만 분류한다.
- [ ] 결과는 `/Users/johnhuh619/.codex/worktrees/160d/relationship-quest-chat/docs/reports/2026-09-13-R01-handoff.md`에 두 SHA, 변경 파일, 인터페이스, 재현 결과, 실제 명령·실패·skip, 남은 위험과 rollback commit을 기록한다.
- [ ] 이 작업의 조건부 변경을 수행하지 않았다면 기각 근거를 남긴다. 무수정 판정을 성능 개선으로 표시하지 않는다. 선행 결과를 확인한 뒤 자기 파일만 커밋한다.

**Opus 5 max 실행 요청문:** 공통 설계와 R01를 읽고 선행 인계를 확인하라. 확정 계약은 보존하고 조건부 구조 변경은 명시한 증거가 있을 때만 수행하라. 이 문서가 소유한 범위를 구현·검토하고 인계 문서에 실제 결과를 남겨라. R04 전에는 성능 부하를 실행하지 마라.
