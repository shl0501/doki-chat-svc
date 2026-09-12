# P01 Message Admission Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 이미 run이 연결된 활성 call의 신규 메시지를 하나의 짧은 API 접수 트랜잭션으로 처리한다.

**Architecture:** route가 트랜잭션을 소유하고 service가 소유권·call/run·idempotency·turn binding을 함께 검증한다. retry, opening, 미연결 call은 기존 경로를 유지한다.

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

P00의 세션 목록과 lock 순서를 읽는다. 현행 정상 경로의 여러 session scope는 줄일 대상이지만 과거부터 존재했으므로 이번 회귀의 단독 원인으로 쓰지 않는다.

- `/private/tmp/rqc-completion-progress-api-20260912/app/api/routes/conversation_stream.py`를 대상으로 한다.
- `/private/tmp/rqc-completion-progress-api-20260912/app/services/chat_stream/context.py`를 대상으로 한다.
- `/private/tmp/rqc-completion-progress-api-20260912/app/services/chat_stream/ledger.py`를 대상으로 한다.
- `/private/tmp/rqc-completion-progress-api-20260912/app/services/character/chat_svc.py`를 대상으로 한다.
- `/private/tmp/rqc-completion-progress-api-20260912/tests/test_internal_chat_stream.py`를 대상으로 한다.
- `/private/tmp/rqc-completion-progress-api-20260912/tests/test_chat_stream_retry_race.py`를 대상으로 한다.
- `/private/tmp/rqc-completion-progress-api-20260912/tests/test_chat_stream_accepted_recovery.py`를 대상으로 한다.

신규 서비스는 `app/services/chat_stream/admission.py`, 시험은 `tests/test_message_admission.py`와 `tests/integration/test_message_admission_postgres.py`에 만든다. repository 계층은 추가하지 않는다.

## Task 1: 접수 결과와 fallback 계약을 만든다

**Interfaces:** 새 service에서 다음 immutable 내부 결과를 정의한다. `binding`의 값은 기존 `_TurnBinding` 필드를 빠짐없이 옮긴 `MessageBinding`을 사용한다. route가 새 service를 import하고 service가 route를 import하지 않게 한다.

```python
from dataclasses import dataclass
from app.services.chat_stream.types import GenerationExecutionMode, StreamOperationKind

@dataclass(frozen=True, slots=True)
class MessageBinding:
    turn_id: str
    member_id: int
    character_id: int
    user_message: str
    client_message_id: str
    operation_kind: StreamOperationKind
    run_id: str | None
    video_chatting_id: int | None
    generation_job_id: str | None
    generation_attempt: int
    execution_mode: GenerationExecutionMode | None
    last_event_id: int
    terminal_event_id: int | None
    failure_retryable: bool | None
    status: str
    created: bool
    committed_turn_no: int | None = None

@dataclass(frozen=True, slots=True)
class BoundAdmission:
    binding: MessageBinding
```

함수 계약은 `async admit_bound_message(db: AsyncSession, *, member_id: int, character_ref: str, body: ChatStreamRequest) -> BoundAdmission | None`이다. `AsyncSession`은 SQLAlchemy의 기존 타입이며 `ChatStreamRequest`는 `app.api.schemas.chat_stream`에서 가져온다. `None`은 turn 생성·예약·binding을 쓰기 전에 fallback으로 판정했다는 뜻이다. route는 읽기 트랜잭션도 rollback/close한 뒤 기존 흐름을 시작한다. `BoundAdmission`을 반환할 때에는 `binding.created is True`와 `binding.run_id is not None`을 보장한다.

- [ ] 기존 `_TurnBinding` 전체 필드와 `_admit_turn`, `_bind_run`, `_assert_generation_allowed`, `ensure_run_for_call`의 검증을 표로 옮긴다. 각 검증의 새 위치 또는 fallback 위치를 명시한다.
- [ ] 활성 call+run+새 client id는 접수 commit 1회, 미연결 call·기존 client id·opening은 fallback이라는 시험을 작성한다. fallback 전에 turn 생성이나 retry 상태 변경이 없어야 한다.
- [ ] bound-run feature flag와 session_request의 기존 version/member/character/stage 검증을 보존한다. 플래그 비활성이나 legacy binding은 기존 경로로 보낸다.

## Task 2: 한 트랜잭션에서 접수한다

- [ ] 기존 pair lock 순서 아래 context를 해결하고 call/intent/run을 검증한다. call이 닫혔거나 종료 intent가 있으면 기존 status/code로 거절한다.
- [ ] fingerprint와 unfinished-turn 한도를 확인하고 turn을 생성·bind한다. commit은 route에서 한 번 수행하며 service는 flush만 사용한다.
- [ ] 신규 경로가 추가 검증을 위해 별도 session이나 Chat GET을 열지 않는지 시험한다. helper가 내부 session을 열면 동일 `db`를 받는 순수 DB helper로 추출하고 기존 caller도 유지한다.
- [ ] commit 이후 lease를 기존 규칙대로 promote하고 Chat POST를 실행한다. Chat에서 generation 실행을 거절하면 기존 오류 변환·복구를 사용한다.
- [ ] accepted identity 저장은 접수 트랜잭션과 별개로 유지한다. API의 접수 commit 1회 목표에 accepted commit이나 인증 세션을 섞어 세지 않는다.

## Task 3: 경쟁과 복구를 검증한다

| 시험 | 조작 | 기대 결과 |
|---|---|---|
| 동일 id 동시 요청 | 두 트랜잭션을 같은 barrier에서 시작한다. | durable turn은 하나이고 다른 요청은 기존 replay/conflict 계약을 따른다. |
| 다른 본문 재사용 | 같은 client id로 다른 message를 보낸다. | 기존 409 오류를 반환하고 기존 turn은 변하지 않는다. |
| end 경쟁 | 접수 전/후에 종료 장벽을 commit한다. | 잠금 순서대로 선후가 정해지고 종료 뒤 새 실행은 Chat에서도 차단된다. |
| POST 직전 취소 | API 접수 commit 직후 요청을 취소한다. | orphan은 기존 복구 대상이며 소유권·DB 연결이 반환된다. |
| accepted commit 실패 | Chat accepted 수신 뒤 DB commit을 실패시킨다. | 공개 accepted를 먼저 보내지 않고 재조회로 정확한 attempt를 회복한다. |
| retry/replay | 실패 또는 완료된 기존 client id를 보낸다. | 기존 attempt 상한·target pinning·READY replay를 유지한다. |

- [ ] 위 시험을 구현하고 실제 PG에서 서로 다른 pair가 API의 새 전역 lock으로 직렬화되지 않는지 확인한다.
- [ ] 기존 `_record_stream_accepted`와 ledger의 중복 lock 제거는 별도 정확성 증거가 없는 한 이번 범위에 넣지 않는다.

**완료 기준:** fast path의 접수 commit 1회와 네트워크 중 checkout 0을 검증하고 모든 기존 fallback 계약을 유지한다.
**되돌리기:** route를 기존 흐름으로 되돌리는 commit을 준비한다. 신규 durable schema를 추가하지 않는다.

## 검증과 인계

```bash
cd /private/tmp/rqc-completion-progress-api-20260912
.venv/bin/python -m pytest tests/test_message_admission.py tests/integration/test_message_admission_postgres.py tests/test_internal_chat_stream.py tests/test_chat_stream_retry_race.py tests/test_chat_stream_accepted_recovery.py -q
.venv/bin/python scripts/llmwiki validate
scripts/sync-agent-skills --check
```

- [ ] 신규 회귀 시험은 수정 전 실패, 수정 후 통과한 결과를 기록한다. 시간 지연만으로 경쟁을 만들지 않고 barrier/event 또는 실제 DB 잠금을 사용한다.
- [ ] 실제 PostgreSQL이 필요한 시험은 skip을 통과로 세지 않는다. 공통 설계의 시험 환경 절차를 따른다.
- [ ] 이 작업이 만진 파일만 커밋하고, 결과를 `docs/reports/2026-09-12-capacity-P01-handoff.md`에 남긴다. API 작업의 인계 문서도 Chat 저장소에 쓴다.
- [ ] 보고서에는 두 저장소 SHA, 변경한 인터페이스, 검증 명령과 실제 결과, 남은 위험, 후속 작업의 전제, 되돌릴 커밋을 적는다. 성능 개선 수치는 P05 전까지 쓰지 않는다.

**실행 요청문:** 공통 설계와 총괄 계획을 읽고 P01를 수행하라. 선행 산출물을 확인하고 이 문서의 범위만 구현하라. 기존 코드와 계획이 다르면 증거와 수정한 결정을 인계 문서에 남겨라. 승인된 보존 계약을 약화하지 말고, 시험과 자기 검토를 끝낸 뒤 작업 파일만 커밋하라. 부하 시험은 P05 전까지 실행하지 마라.
