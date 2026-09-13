# R03 API Command Fairness Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 통화 시작과 종료의 공용 명령 대기를 분리해 측정하고 확인된 종류 간 차단만 고친다.

**Architecture:** 기존 durable call-session/finalization 테이블과 총 dispatch 소비자 수를 유지한다. 실행 가능한 종류를 공정하게 선택하고 시작 직전에 claim한다.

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

R00·R01 결과를 받는다. request-owner 거절 순간 binding waiter가 많다는 사실만으로 end가 원인이라고 단정하지 않는다. 현재 prefer_session 교대가 이미 충분하면 스케줄러를 새로 만들지 않는다.

- [app/services/conversation/finalization_worker.py](/private/tmp/rqc-completion-progress-api-20260912/app/services/conversation/finalization_worker.py)를 수정 대상으로 삼는다.
- [app/services/conversation/call_session.py](/private/tmp/rqc-completion-progress-api-20260912/app/services/conversation/call_session.py)를 수정 대상으로 삼는다.
- [app/services/conversation/finalization.py](/private/tmp/rqc-completion-progress-api-20260912/app/services/conversation/finalization.py)를 수정 대상으로 삼는다.
- [app/services/character/chat_svc.py](/private/tmp/rqc-completion-progress-api-20260912/app/services/character/chat_svc.py)를 수정 대상으로 삼는다.
- [app/services/chat_stream/capacity.py](/private/tmp/rqc-completion-progress-api-20260912/app/services/chat_stream/capacity.py)를 수정 대상으로 삼는다.
- [tests/test_stream_capacity_phases.py](/private/tmp/rqc-completion-progress-api-20260912/tests/test_stream_capacity_phases.py)를 수정 대상으로 삼는다.
- [tests/test_chat_stream_capacity.py](/private/tmp/rqc-completion-progress-api-20260912/tests/test_chat_stream_capacity.py)를 수정 대상으로 삼는다.

신규 시험은 `tests/test_command_dispatch_fairness.py`, `tests/integration/test_command_dispatch_fairness_postgres.py`에 만든다.

## Task 1: 지배적 바인딩 대기를 분류한다

**Interfaces:** R00의 binding reason을 `previous_call_barrier`, `session_due`, `session_http`, `identity_lookup`, `binding_commit`으로 집계한다. request owner의 생명주기는 바꾸지 않는다.

- [ ] opening의 기존 call 종료 대기와 새 session 생성 대기를 분리한다. accepted 이전 단계와 실제 active stream을 구분한다.
- [ ] session HTTP가 멈춘 경우, end HTTP가 멈춘 경우, DB checkout이 멈춘 경우를 각각 재현한다. 어느 종류가 다음 빈 dispatch 슬롯을 얻는지 검증한다.
- [ ] 현재 교대 선택이 기아를 막고 대기의 대부분이 Chat/assessment라면 Task 2를 기각한다. R02 또는 평가 처리로 원인 위치를 넘기고 API 상한을 늘리지 않는다.

## Task 2: 증명된 공용 큐 차단을 고친다

이 작업은 Task 1에서 같은 종류가 반환 슬롯을 독점하는 재현이 있을 때만 실행한다. 이미 실행 중인 느린 HTTP 네 건을 선점해 end를 다섯 번째로 실행하는 것은 기존 상한에서 불가능하므로 이를 스케줄러 결함으로 분류하지 않는다.

**Interfaces:** `run_one_due(session_factory, *, run_id=None, prefer_session=False)`의 외부 caller 계약을 유지한다. 내부 선택 정책은 call-session/end/check 종류와 직전 배정 종류를 소비하며 durable claim은 기존 함수가 수행한다.

- [ ] 작업 종류별 due 후보를 조회하되 읽기 후보를 lease 소유권으로 취급하지 않는다. 슬롯이 빈 뒤 실제 claim을 수행한다.
- [ ] 양쪽 종류가 대기할 때 교대 배정하고, 한쪽이 비면 다른 종류가 기존 총 dispatch 슬롯을 모두 사용할 수 있도록 한다. 새 전용 pool 또는 요청별 task를 만들지 않는다.
- [ ] `run_id` 지정 호출, 종료 장벽, retry available_at, request_version/lease fencing을 보존한다. 같은 call을 서로 다른 소비자가 claim할 때 한 소유자만 실행하는 PG 시험을 작성한다.
- [ ] 완료 적용·ACK·관측을 dispatch 슬롯에 끼워 넣지 않는다. 오래 기다리는 assessment는 Chat durable 상태가 담당하며 API가 실행 슬롯을 쥐고 poll하지 않는다.

## Task 3: 오류 계약과 큐 한계를 보존한다

- [ ] request_owner 100을 채운 상태에서 새 요청은 기존 오류를 내고, 기존 요청 취소·완료 뒤 정확히 소유권이 반환되는지 시험한다.
- [ ] binding 중인 요청을 stream으로 허위 promote하거나 소유권 밖으로 빼지 않는다. 반환된 503의 내부 reason과 공개 오류 매핑을 함께 검증한다.
- [ ] open/end 경쟁, retry, ready replay, shutdown 중 command 재전달을 검증한다. 선행 정산을 생략해서 새 통화를 시작하지 않는다.

**완료 조건:** 종류별 대기 증거와 선택 결과를 남기고 필요할 경우 공정성 회귀를 수정한다. **rollback:** 선택 정책 변경만 되돌리고 계측·오류 세부 집계는 유지한다.

## 검증·완료·인계

```bash
cd /private/tmp/rqc-completion-progress-api-20260912
.venv/bin/python -m pytest tests/test_command_dispatch_fairness.py tests/integration/test_command_dispatch_fairness_postgres.py tests/test_stream_capacity_phases.py tests/test_chat_stream_retry_race.py -q
```

- [ ] 새 경쟁 시험은 Event/Barrier로 실행 순서를 정하고 수정 전 실패·수정 후 통과를 확인한다. 타이밍이 맞으면 우연히 통과하는 시험으로 대체하지 않는다.
- [ ] 실제 PG 시험의 skip을 통과로 세지 않는다. API는 `FINALIZATION_TEST_DATABASE_URL`, Chat은 `RQC_DATABASE_URL`과 `RQC_PG_TEST_DATABASE`를 기존 fixture가 검증하는 전용 loopback 일회용 DB에 연결한다.
- [ ] API를 수정하면 `.venv/bin/python scripts/llmwiki validate`와 `.venv/bin/python scripts/sync-agent-skills --check`를 실행한다. 새 실패를 해결하고 기존 실패는 같은 환경의 기준 SHA에서 재현한 경우만 분류한다.
- [ ] 결과는 `/Users/johnhuh619/.codex/worktrees/160d/relationship-quest-chat/docs/reports/2026-09-13-R03-handoff.md`에 두 SHA, 변경 파일, 인터페이스, 재현 결과, 실제 명령·실패·skip, 남은 위험과 rollback commit을 기록한다.
- [ ] 이 작업의 조건부 변경을 수행하지 않았다면 기각 근거를 남긴다. 무수정 판정을 성능 개선으로 표시하지 않는다. 선행 결과를 확인한 뒤 자기 파일만 커밋한다.

**Opus 5 max 실행 요청문:** 공통 설계와 R03를 읽고 선행 인계를 확인하라. 확정 계약은 보존하고 조건부 구조 변경은 명시한 증거가 있을 때만 수행하라. 이 문서가 소유한 범위를 구현·검토하고 인계 문서에 실제 결과를 남겨라. R04 전에는 성능 부하를 실행하지 마라.
