# API Concurrency Redesign Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox syntax. 승인된 범위의 로컬 작업은 자율적으로 나누어 진행한다.

**Goal:** call·진행 소유권과 완료 의미를 유지하면서 정상 요청의 Chat 재조회와 check 작업을 줄인다.

**Architecture:** API는 Chat 정본 receipt를 한 로컬 트랜잭션으로 멱등 반영한다. 정상 반영과 누락 복구를 분리하고, control worker의 fleet 자원 총량을 고정한다.

**Tech Stack:** FastAPI, SQLAlchemy async, PostgreSQL, Alembic, pytest, uv를 사용한다.

**Spec:** [재설계](../specs/2026-09-09-concurrency-redesign.md)를 따른다.

## Global Constraints

- 공개 create201/openingSSE/end200과 FREE_CHAT의 전체 이력·전체 문맥 계약을 유지한다.
- pair → call → intent → run 잠금 순서를 유지하고, 로컬 DB transaction 안에서 원격 HTTP를 기다리지 않는다.
- 수락 generation을 모두 반영하기 전 public call completion과 ACK를 실행하지 않는다.
- 원격 push·CI·배포·Terraform은 검증 결과 후 사용자 최종 확인을 한 번 받는다.
- API 구현 사본은 감사 `d5c5260`에서 새로 격리하며 기존 `/private/tmp/api-capacity-1-5-20260908`을 편집하지 않는다.

아래 경로는 API 저장소 기준이다. 새 함수·파일은 구현할 계약이며 현재 있는 것으로 가정하지 않는다. `AGENTS.md`·wiki routing을 구현 시 다시 적용하고, 스키마 변경에 필요한 ADR-0019·ERD·schema를 읽은 뒤 additive migration을 만든다. 과거 migration 066은 바꾸지 않는다.

## A1. 연결된 run의 원격 상태 확인 제거

**Files:** `app/services/character/chat_svc.py`, `app/services/conversation/finalization.py`, `app/api/routes/conversation_stream.py`, `tests/test_conversation_stream_api.py`, 새 `tests/test_bound_run_admission.py`를 수정·생성한다.

**Interfaces:** 기존 `ensure_run_for_call(...) -> str | None`는 유지한다. 연결·owner·stage·end_requested를 API 원장으로 검증하고, Chat의 generation admission 오류를 기존 공개 오류로 변환한다. Chat C2에 의존한다.

- [ ] 유효한 pin이 있는 정상 메시지에서 원격 run GET mock이 호출되면 실패하도록 한다. call ownership conflict, 종료 의도, run/stage mismatch는 여전히 거절되어야 한다.
- [ ] API cache가 ACTIVE인 동안 Chat에서 end가 먼저 commit한 상황을 주입한다. Chat admission이 거절되고 API가 수락된 turn으로 잘못 확정하지 않는지 검사한다.
- [ ] unknown run·실제 자연 소진·동시 종료는 얇은 복구 조회를 한 번 예약하도록 구현한다. 정상 경로에는 `_is_usable()`를 호출하지 않는다. 재시도 키·요청 fingerprint는 유지한다.
- [ ] 신규 세션·end-before-bind·call 교체 회귀를 실행하고 commit한다.

```bash
uv run pytest tests/test_bound_run_admission.py tests/test_conversation_stream_api.py tests/test_call_lifecycle_commands.py -q
```

## A2. receipt 원자 반영

**Files:** 새 `app/services/conversation/run_event_application.py`, `app/services/character/chat_svc_events.py`, `app/models/chatting/chat_run_event_receipt.py`, migration, `tests/test_run_event_application.py`, `tests/integration/test_run_event_application_postgres.py`를 만든다. 기존 `chat_turn`·history 참조 모델의 정확한 위치를 schema와 import에서 확인해 확장한다.

**Interfaces:** `apply_run_event(db: AsyncSession, event: RunEventV1) -> ApplyOutcome`를 만든다. 결과는 `APPLIED`, `DUPLICATE`, `DEFERRED`, `QUARANTINED`다. event 타입은 Chat C6의 wire contract를 검증한다. caller가 commit하며 HTTP 조회는 함수 안에서 수행하지 않는다.

저장 모델은 `(event_id PRIMARY KEY, run_id, job_id, attempt, terminal_event_id, state_version, digest, applied_at, ack_pending)`과 정확한 정본 참조를 갖는다. generation reference의 unique 제약과 기존 turn idempotency를 함께 사용한다. canonical event timestamp를 history 정렬 시각으로 사용한다.

pending ACK에는 `claim_token, claim_until, schema_version, digest, next_due`를 저장한다. SSE 직접 반영에는 claim token이 없으므로 효과만 저장하고 feed가 같은 event를 claim했을 때 token을 기록한다. 재claim한 token은 새 lease로 갱신하되 같은 event의 제품 효과를 반복하지 않는다. `RUN_STATE`에서는 job/attempt/terminal 필드가 null이고 generation unique 제약은 해당 eventKind에만 적용한다.

- [ ] 같은 이벤트 20회, feed/SSE 동시 적용, 같은 ID·다른 digest, 다른 owner/run/stage, 이전 attempt를 테스트한다. 효과·history marker·ACK 의도는 유효한 최초 적용에서만 만들어져야 한다.
- [ ] 로컬 effect 저장 직전 rollback이면 receipt·ACK도 없어야 한다. commit 후 ACK 전 crash이면 재시작 시 effect를 반복하지 않고 ACK만 재시도해야 한다.
- [ ] 완전한 scalar 상태 event는 더 높은 stateVersion만 적용한다. generation 참조는 개별 반영하고 contiguous cursor는 gap을 건너뛰지 않게 계산한다.
- [ ] 모델·서비스·migration을 구현한다. 성공/실패 receipt, turn 0, nullable settlement, 원본 timestamp, segmentCount 불일치를 모두 처리한다.
- [ ] real PostgreSQL 동시성 시험과 migration upgrade를 수행하고 commit한다.

```bash
uv run pytest tests/test_run_event_application.py tests/integration/test_run_event_application_postgres.py -q
```

## A3. bounded feed·SSE 직접 반영

**Files:** `app/services/conversation/finalization_worker.py`, `app/api/routes/conversation_stream.py`, 새 `app/services/conversation/run_event_consumer.py`, `tests/test_run_event_consumer.py`를 수정·생성한다. `chat_svc_events.py`에 claim/ACK/release를 추가한다.

**Interfaces:** `consume_once(session_factory, limit: int) -> int`는 최대 20개의 event를 한 번 처리하고 반환한다. `flush_event_acks(session_factory, limit: int) -> int`는 pending ACK만 읽는다. SSE도 A2의 `apply_run_event()`를 사용한다.

- [ ] Chat 정본 receipt를 포함한 terminal을 받고 canonical GET을 호출하지 않은 채 history 참조·timestamp를 저장하는 시험을 작성한다. public terminal은 로컬 commit 이후에만 나가야 한다.
- [ ] receipt가 없는 구 SSE는 기존 reconciliation 경로로 처리한다. flag를 끄더라도 새 receipt의 pending ACK는 처리한다. 새·구 포맷 혼합 테스트를 작성한다.
- [ ] feed claim은 고정 수의 consumer만 수행하도록 한다. per-result task를 무한 생성하지 않는다. 정확한 lease token ACK와 durable ACK retry를 구현한다.
- [ ] consumer 취소·ACK 응답 소실·stale token·unknown digest·마지막 decoded event 보존을 검사한다. defer 시 DB next_due commit 이후 release해야 한다.
- [ ] 아래 회귀를 실행하고 commit한다.

```bash
uv run pytest tests/test_run_event_consumer.py tests/test_run_event_application.py tests/test_conversation_stream_api.py tests/test_chat_stream_lifespan.py -q
```

## A4. 정상 check와 읽기 전 reconciliation 제거

**Files:** `app/services/conversation/finalization.py`, `finalization_lifecycle.py`, `service.py`, `app/services/chat_stream/retrieval.py`, 새 `tests/test_event_driven_recovery.py`, 기존 `tests/test_chat_history_batch.py`를 수정·생성한다.

**Interfaces:** `schedule_turn_recovery(db, turn_id, due_at)`는 미반영 turn당 하나의 due 의도만 만든다. `recover_due_turns(session_factory, limit=20)`은 정확한 refs를 batch 조회한다. 단일 call이나 요청에서 전체 이력을 스캔하지 않는다.

- [ ] 정상 SSE·feed 반영 후 check enqueue가 0회이고 history GET이 복구 write·개별 canonical GET을 만들지 않는지 검사한다. 기존 batch 본문 조회는 허용한다.
- [ ] accepted 직후 SSE 연결을 끊고 feed도 잠시 막는다. due 복구가 정확한 참조만 조회하고 최종 history가 완전한지 확인한다.
- [ ] completion이 마지막 generation보다 먼저 오는 fixture를 만든다. call completion·제품 효과·ACK가 보류되고 generation 반영 후 정확히 한 번 완료되는지 검사한다.
- [ ] 정상 check 갱신을 제거하고 due recovery의 batch·lease·backoff를 적용한다. 영구 오류와 unknown identity는 격리하고 경고한다. 즉시 무한 재시도를 만들지 않는다.
- [ ] 기존 end-before-bind·재시도·final history 회귀를 실행한다.

```bash
uv run pytest tests/test_event_driven_recovery.py tests/test_chat_history_batch.py tests/test_call_lifecycle_commands.py tests/integration/test_call_lifecycle_postgres.py -q
```

## A5. control 역할·운영 수명·문서

**Files:** `app/config.py`, `app/main.py`, `finalization_worker.py`, `app/db/session.py`, `docs/api-capacity.md`, `docs/schema.sql`, `docs/erd.html`, 관련 wiki, 새 `tests/test_control_role_budget.py`를 수정한다.

**Interfaces:** 역할 설정은 `http`, `control`, `combined`를 제공한다. combined는 로컬 호환용이며 fleet 총 예산 검사를 통과해야 한다. 설정 이름은 기존 config prefix 관례를 따른다.

- [ ] HTTP replica 1/2/4개를 늘려도 control poller 수가 자동 증가하지 않는지 시험한다. combined 모드도 총 실행 수·연결 수를 명시해야 한다.
- [ ] 전체 control 실행 슬롯은 기존 총량을 유지하고 completion·ACK가 recovery 폭주 때문에 굶지 않도록 예약된 진행 몫을 둔다. idle loop는 backoff하며 ready backlog는 유한 batch로 처리한다.
- [ ] ACK한 operational payload는 compact하고 dedup identity는 유지한다. 완료 task/future·decoded payload가 idle 동안 남지 않게 한다.
- [ ] wiki에 정상 receipt 반영·복구·end200 의미·rollback을 기록한다. 역사 Context와 현재 결정이 다른 곳은 설명을 추가하고 무단 삭제하지 않는다.
- [ ] 변경 저장소의 필수 문서 검사를 실행하고 commit한다.

```bash
uv run pytest tests/test_control_role_budget.py tests/test_shared_capacity.py tests/test_call_finalization_worker.py -q
uv run python scripts/llmwiki validate
uv run python scripts/sync-agent-skills --check
git diff --check
```

## 전환 조건

Chat C6와 API A2·A3가 모든 replica에서 호환되기 전에 event 반영을 켜지 않는다. A4의 정상 check 제거는 receipt/history 정합성 대조 후에만 켠다. feature flag를 끄더라도 이미 수락한 event·command 소비·ACK는 유지한다. A5 역할 분리는 총량 고정 성능 비교 후 도입하며, replica 수 증가를 단독 개선 근거로 보고하지 않는다.
