# R00 Command Evidence Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 종료 명령과 바인딩 대기를 요청별로 분해하고 다음 구조 변경의 근거를 만든다.

**Architecture:** 기존 telemetry에 operation별 monotonic stage를 추가하고 durable 시각과 commit 관측 시각을 분리한다.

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

## 파일과 입력

- [app/services/conversation/service.py](/private/tmp/rqc-completion-progress-api-20260912/app/services/conversation/service.py)를 수정 대상으로 삼는다.
- [app/services/conversation/finalization_worker.py](/private/tmp/rqc-completion-progress-api-20260912/app/services/conversation/finalization_worker.py)를 수정 대상으로 삼는다.
- [app/services/conversation/finalization_lifecycle.py](/private/tmp/rqc-completion-progress-api-20260912/app/services/conversation/finalization_lifecycle.py)를 수정 대상으로 삼는다.
- [app/services/conversation/call_session.py](/private/tmp/rqc-completion-progress-api-20260912/app/services/conversation/call_session.py)를 수정 대상으로 삼는다.
- [app/services/chat_stream/capacity.py](/private/tmp/rqc-completion-progress-api-20260912/app/services/chat_stream/capacity.py)를 수정 대상으로 삼는다.
- [src/relationship_quest_chat/adapters/http/app.py](/Users/johnhuh619/.codex/worktrees/160d/relationship-quest-chat/src/relationship_quest_chat/adapters/http/app.py)를 수정 대상으로 삼는다.
- [src/relationship_quest_chat/adapters/storage/postgres/lifecycle.py](/Users/johnhuh619/.codex/worktrees/160d/relationship-quest-chat/src/relationship_quest_chat/adapters/storage/postgres/lifecycle.py)를 수정 대상으로 삼는다.
- [scripts/capacity/completion_measurement_report.py](/Users/johnhuh619/.codex/worktrees/160d/relationship-quest-chat/scripts/capacity/completion_measurement_report.py)를 수정 대상으로 삼는다.

신규 시험은 API `tests/test_command_stage_diagnostics.py`, Chat `tests/capacity/test_command_stage_report.py`에 만든다.

## Task 1: 이벤트 계약과 identity 연결

**Interfaces:** `command_stage` 레코드는 schema_version=1, role, request_id, call_id, run_id, operation_id, attempt, phase, started_ns, ended_ns, outcome을 가진다. 아직 없는 identity는 null이며 이후 association 레코드로 연결한다. phase 값은 아래 목록만 허용한다.

- [ ] API phase를 `intent_commit`, `dispatch_queue`, `dispatch_claim`, `http_send`, `completion_receive`, `settlement_commit`, `observer_wait`, `response_end`로 정의한다.
- [ ] Chat phase를 `command_commit`, `ready_wait`, `execution_queue`, `execution_claim`, `execution_run`, `completion_commit`으로 정의한다. ready_wait reason은 `generation`, `assessment`, `retry_due`로 구분한다.
- [ ] `db_pool_wait`, `db_checkout`, `runner_wait`, `request_owner`는 별도 중첩 구간으로 기록한다. 부모·자식 시간을 더해 중복 계산하지 않는다.
- [ ] 최초 eligible 관측과 진짜 ready 전환 commit을 구분한다. 기존 자료에서 알 수 없는 시각은 null로 둔다. 만료 lease 재시도는 새 attempt로 구분한다.
- [ ] 동일 호스트에서 검증된 monotonic 축만 cross-process 연결에 사용한다. wall-clock DB default now를 실제 commit 시각으로 사용하지 않는다. telemetry drop은 계측 무결성 실패이다.

## Task 2: 소유권과 세 종류 명령을 분해한다

**Interfaces:** request-owner 보고서는 preparation/binding/upstream/stream/cleanup 구간과 phase별 거절 건수, 관측 표본 수를 제공한다. 명령은 call-session/end/check로 분리한다.

- [ ] 119건 거절을 초기화·paced·cleanup으로 나눈다. 현재 평균 74.42 binding waiter는 거절 순간 표본이라는 설명을 유지한다.
- [ ] 동일 요청의 binding 대기를 session due→API claim→Chat 응답→binding commit과 연결한다. 이전 call 종료 장벽 대기는 별도 reason으로 남긴다.
- [ ] deadline은 최초 요청의 절대 마감으로 추적한다. 재시도마다 45초를 다시 주거나, observer 대기를 DB 대기로 기록하지 않는다.

## Task 3: 작은 결정적 구조 재현

- [ ] Chat 첫 run 실행을 Event로 멈추고 다른 ready run을 제출한다. 현행 직렬 drain에서는 두 번째 실행이 시작되지 않는 것을 재현한다. 같은 run/다른 run 결과를 구분한다.
- [ ] API의 네 dispatch 소비자가 지연된 session 전송을 수행하는 동안 end를 due로 만든 경우와 반대 경우를 재현한다. 한 슬롯 반환 뒤 선택 순서를 기록한다.
- [ ] 두 구간 fixture (10ms, 30ms), 누락 1건, attempt 불일치 1건으로 집계를 시험한다. p95=30ms, 유효 count=2이며 누락은 0ms가 아니다.
- [ ] 단계별 점유 원인을 R01–R03에 인계한다. 성능 수치를 얻으려는 동시성 sweep은 수행하지 않는다.

**완료 조건:** 명령 전 구간의 identity·누락 규칙과 재현 순서가 검증돼야 한다. **rollback:** 계측과 집계 commit만 되돌린다. durable business state를 변경하지 않는다.

## 검증·완료·인계

```bash
cd /private/tmp/rqc-completion-progress-api-20260912
.venv/bin/python -m pytest tests/test_command_stage_diagnostics.py tests/test_completion_phase_diagnostics.py -q
```

- [ ] 새 경쟁 시험은 Event/Barrier로 실행 순서를 정하고 수정 전 실패·수정 후 통과를 확인한다. 타이밍이 맞으면 우연히 통과하는 시험으로 대체하지 않는다.
- [ ] 실제 PG 시험의 skip을 통과로 세지 않는다. API는 `FINALIZATION_TEST_DATABASE_URL`, Chat은 `RQC_DATABASE_URL`과 `RQC_PG_TEST_DATABASE`를 기존 fixture가 검증하는 전용 loopback 일회용 DB에 연결한다.
- [ ] API를 수정하면 `.venv/bin/python scripts/llmwiki validate`와 `.venv/bin/python scripts/sync-agent-skills --check`를 실행한다. 새 실패를 해결하고 기존 실패는 같은 환경의 기준 SHA에서 재현한 경우만 분류한다.
- [ ] 결과는 `/Users/johnhuh619/.codex/worktrees/160d/relationship-quest-chat/docs/reports/2026-09-13-R00-handoff.md`에 두 SHA, 변경 파일, 인터페이스, 재현 결과, 실제 명령·실패·skip, 남은 위험과 rollback commit을 기록한다.
- [ ] 이 작업의 조건부 변경을 수행하지 않았다면 기각 근거를 남긴다. 무수정 판정을 성능 개선으로 표시하지 않는다. 선행 결과를 확인한 뒤 자기 파일만 커밋한다.

**Opus 5 max 실행 요청문:** 공통 설계와 R00를 읽고 선행 인계를 확인하라. 확정 계약은 보존하고 조건부 구조 변경은 명시한 증거가 있을 때만 수행하라. 이 문서가 소유한 범위를 구현·검토하고 인계 문서에 실제 결과를 남겨라. R04 전에는 성능 부하를 실행하지 마라.

Chat 집계 시험은 `/Users/johnhuh619/.codex/worktrees/160d/relationship-quest-chat`에서 `.venv/bin/python -m pytest tests/capacity/test_command_stage_report.py tests/capacity/test_completion_measurement.py -q`로 실행한다.
