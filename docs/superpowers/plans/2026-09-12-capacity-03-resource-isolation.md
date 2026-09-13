# P03 Resource Isolation Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 정상 요청이 background의 DB 점유에 밀리지 않도록 세션 예산과 네트워크 예산을 분리한다.

**Architecture:** 하나의 기존 DB pool 위에서 foreground/background 세션 동시 사용량을 분리한다. permit은 DB session의 실제 수명에만 적용하며 원격 대기는 기존 HTTP budget으로 관리한다.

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

P01·P02 완료 뒤 실행한다. DB checkout 횟수 자체는 과거보다 줄었으므로 횟수 증가를 원인으로 가정하지 않는다. P00의 점유 시간과 caller 목록을 사용한다.

- `/private/tmp/rqc-completion-progress-api-20260912/app/db/session.py`를 대상으로 한다.
- `/private/tmp/rqc-completion-progress-api-20260912/app/config.py`를 대상으로 한다.
- `/private/tmp/rqc-completion-progress-api-20260912/app/services/common/capacity.py`를 대상으로 한다.
- `/private/tmp/rqc-completion-progress-api-20260912/app/services/conversation/finalization_worker.py`를 대상으로 한다.
- `/private/tmp/rqc-completion-progress-api-20260912/app/services/conversation/finalization_lifecycle.py`를 대상으로 한다.
- `/private/tmp/rqc-completion-progress-api-20260912/app/api/routes/conversation_stream.py`를 대상으로 한다.
- `/private/tmp/rqc-completion-progress-api-20260912/tests/test_db_capacity.py`를 대상으로 한다.
- `/private/tmp/rqc-completion-progress-api-20260912/tests/test_control_role_budget.py`를 대상으로 한다.
- `/private/tmp/rqc-completion-progress-api-20260912/tests/test_shared_capacity.py`를 대상으로 한다.
- `/private/tmp/rqc-completion-progress-api-20260912/tests/integration/test_db_capacity_postgres.py`를 대상으로 한다.
- `/private/tmp/rqc-completion-progress-api-20260912/docs/api-capacity.md`를 대상으로 한다.

신규 모듈은 `app/services/common/db_work_budget.py`, 시험은 `tests/test_db_work_budget.py`에 만든다. P00에서 발견한 다른 직접 session caller를 같은 역할 경계로 옮기고 전체 목록을 인계에 적는다.

## Task 1: 역할과 수명을 확정한다

**Interfaces:** `DbWorkRole = Literal["foreground", "background"]`와 `db_work_slot(role: DbWorkRole)` async context manager를 만든다. process/engine별 공유 budget을 사용한다. permit은 session 열기 전에 받고 rollback/close/drain 완료 뒤 반환한다.

- [ ] foreground는 HTTP 접수·accepted 저장·요청 중 조회, background는 dispatch DB 단계·completion 적용·recovery·event/ACK 처리·주기 observer로 분류한다. `/end` 요청의 DB 조회는 foreground, 실제 정산 worker는 background이다.
- [ ] `get_db`, 직접 `AsyncSessionLocal()`, worker `_session`을 포함해 모든 애플리케이션 checkout 진입점을 목록화한다. 미분류 경로를 몰래 무제한 통과시키지 않는다.
- [ ] 동일 session을 전달하는 helper는 permit을 다시 얻지 않는다. 새 session을 열면서 ContextVar만 보고 permit을 생략하는 구현은 금지한다. 동시 child task에 permit 소유권을 암묵적으로 상속하지 않는다.

## Task 2: 연결 총량 안에서 자원을 분리한다

초기 배치는 API 전체 `P = pool_size + max_overflow = 15`를 유지하고 background DB 동시 점유를 `B=4`, foreground를 `F=P-B=11`로 나눈다. `B=4`는 측정으로 증명된 최적값이 아니라 기존 4개 완료 소비자가 DB 단계에서 함께 진행할 수 있는 최초 배치 정책이다. P05 전에 manifest에 고정하며 결과를 보고 몰래 늘리지 않는다.

- [ ] 설정 `db_background_max_connections`를 추가하고 혼합 역할은 `1 <= B < P`를 검증한다. HTTP-only는 F=P, control-only는 B=P로 설정하며 실행 역할별 실제 caller와 일치시킨다.
- [ ] 기존 engine의 pool/overflow를 그대로 유지한다. 별도 engine을 만들거나 DB 총 연결 상한을 중복 계산하지 않는다. foreground와 background 사이의 미사용 permit 대여는 첫 구현에 넣지 않는다.
- [ ] 대기 중 요청 소유권과 기존 deadline을 유지한다. 새로운 503 상한을 추가하지 않고 현재 permit 대기·취소 의미를 따른다. background에는 고정 task만 들어오므로 요청마다 background task를 만들지 않는다.
- [ ] 기존 전체 작업 `execution_budget`이 DB 크기로 원격 HTTP까지 감싸는 부분을 분리한다. DB는 새 budget, 원격 HTTP는 기존 REST lane, worker 수명은 고정 task 수가 관리한다. `capacity_scope`처럼 관측용 ContextVar는 permit이 아니므로 제거하지 않는다.
- [ ] 원래 session factory identity를 wake lookup에 유지한다. 취소 shielding과 DB 작업 drain을 삭제하지 않는다.

## Task 3: 포화와 취소를 정확성 시험으로 검증한다

- [ ] B개의 background DB session을 barrier로 유지해도 foreground가 connection을 얻는 실제 PG 시험을 만든다. 반대로 F개의 foreground session을 유지해도 background 한 건이 진행해야 한다.
- [ ] HTTP 응답을 event로 멈춘 background 작업에서 DB checked-out 및 DB permit 보유가 0인지 확인한다.
- [ ] permit 대기 취소, SQL 수행 취소, commit 오류, close timeout을 각각 주입하고 drain 뒤 permit과 pool checked-out이 0인지 검증한다.
- [ ] 동일 helper의 중첩 호출과 서로 다른 child task의 동시 session이 각각 올바르게 계산되는지 검증한다. max observed F/B와 합계 P를 확인한다.
- [ ] 역할 설정과 capacity manifest의 파생값을 갱신한다. 소비자 수 12를 DB 연결 12의 강제 최소값으로 취급하는 검증은 새 DB 단계 예산과 고정 task 예산을 분리해 대체한다.

**완료 기준:** 양쪽 포화에서도 반대 역할이 진행하고, 네트워크 대기·취소 후 DB permit 누수가 없어야 한다. 처리량 개선은 아직 판정하지 않는다.
**되돌리기:** 설정·호출부·budget 변경을 함께 되돌리되 pool 총량과 기존 오류 계약은 유지한다. 다른 서비스까지 전면 session framework로 바꾸지 않는다.

## 검증과 인계

```bash
cd /private/tmp/rqc-completion-progress-api-20260912
.venv/bin/python -m pytest tests/test_db_work_budget.py tests/test_db_capacity.py tests/test_control_role_budget.py tests/test_shared_capacity.py tests/integration/test_db_capacity_postgres.py -q
.venv/bin/python scripts/llmwiki validate
scripts/sync-agent-skills --check
```

- [ ] 신규 회귀 시험은 수정 전 실패, 수정 후 통과한 결과를 기록한다. 시간 지연만으로 경쟁을 만들지 않고 barrier/event 또는 실제 DB 잠금을 사용한다.
- [ ] 실제 PostgreSQL이 필요한 시험은 skip을 통과로 세지 않는다. 공통 설계의 시험 환경 절차를 따른다.
- [ ] 이 작업이 만진 파일만 커밋하고, 결과를 `docs/reports/2026-09-12-capacity-P03-handoff.md`에 남긴다. API 작업의 인계 문서도 Chat 저장소에 쓴다.
- [ ] 보고서에는 두 저장소 SHA, 변경한 인터페이스, 검증 명령과 실제 결과, 남은 위험, 후속 작업의 전제, 되돌릴 커밋을 적는다. 성능 개선 수치는 P05 전까지 쓰지 않는다.

**실행 요청문:** 공통 설계와 총괄 계획을 읽고 P03를 수행하라. 선행 산출물을 확인하고 이 문서의 범위만 구현하라. 기존 코드와 계획이 다르면 증거와 수정한 결정을 인계 문서에 남겨라. 승인된 보존 계약을 약화하지 말고, 시험과 자기 검토를 끝낸 뒤 작업 파일만 커밋하라. 부하 시험은 P05 전까지 실행하지 마라.
