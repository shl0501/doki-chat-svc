# Chat History Retrieval Simplification Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development. Steps use checkbox syntax for tracking.

**Goal:** Chat 원문 조회와 API 참조 이력으로 본문 복제 및 별도 전달 워커를 제거한다.

**Architecture:** Chat은 저장된 특정 생성의 유한 조회를 제공한다. API는 기존 ID 공간에 본문 없는 참조를 기록하고 응답에서만 원문을 결합한다. 정산은 기존 API 처리 경로가 담당한다.

**Tech Stack:** Python 3.12, FastAPI, SQLAlchemy, PostgreSQL, pytest; API 테스트는 aiosqlite도 사용한다.

**Spec:** ../specs/2026-09-08-chat-history-retrieval-simplification-design.md

## Global Constraints

- 새 대화 본문은 API의 history나 새 요청 원장에 영속적으로 복제하지 않는다.
- 기존 데이터와 앱의 정수 메시지 ID·커서·사진·통화 기록을 보존한다.
- run 소유권, 실행 차수와 멱등 완료 검증을 유지한다.
- DB 트랜잭션을 열어 둔 채 원격 조회를 기다리지 않는다.
- 생성·평가·SSE event 저장을 유지하고 새 전달 작업을 만들지 않는다.
- 기존 자동 정산과 명시적 종료 보장을 보존한다. 새 배경 워커를 추가하지 않는다.
- 운영 배포, 데이터 삭제, 기존 migration 재작성은 수행하지 않는다.

## Task 1: Finite Chat Generation Read

**Files:** Chat `application/run_query.py`, `adapters/http/service.py`, `adapters/http/app.py`, `ports/chapter_run_repository.py`, PostgreSQL/메모리 저장소, `domain/turn_output.py`, 생성 조회 테스트를 수정한다.

**Interface:** `GET /v1/runs/{run_id}/generation?clientMessageId=...`은 spec의 식별자·상태·사용자 원문·terminal envelope를 반환한다. 원본 occurredAt과 current attempt가 일관되어야 한다.

- [x] pending, ready, failed, opening, 소유권과 반복 조회 시각을 검증하는 실패 테스트를 먼저 실행한다.
- [x] 기존 message/job lookup을 재사용하는 유한 조회와 source timestamp를 구현한다.
- [x] 메모리와 PostgreSQL의 해당 동작 및 기존 SSE 회귀 테스트를 실행한다.
- [x] 구현 diff의 계약 및 코드 리뷰를 수행한다.

## Task 2: API Reference History and Direct Hydration

**Files:** API `app/models/chatting/chatting_history.py`, `chat_stream_turn.py`, 새 `alembic/versions/061_chat_history_references.py`, `app/services/chat_stream/{ledger,persistence,retrieval}.py`, `app/services/conversation/service.py`, `app/api/routes/conversation_stream.py`와 해당 테스트를 수정한다.

**Interface:** 참조 필드는 `chat_stream_turn_id`, `chat_segment_index`다. index -1은 사용자 본문, 0 이상은 확정 세그먼트다. `retrieval` 모듈은 유한 Chat 응답을 검증하고 미완료 턴 참조를 복구하며, 조회된 행은 원본 ORM을 수정하지 않는 응답 객체로 반환한다.

- [x] DB에 본문이 없지만 API 이력과 preview에 원문이 나타나는 실패 테스트를 작성하고 실행한다.
- [x] nullable 참조, 고유 제약, 원장 본문 fingerprint와 이전 데이터 호환 migration을 추가한다.
- [x] 완료 반영을 참조 저장으로 변경하고 원격 본문을 요청 범위에서만 결합한다.
- [x] 정상 SSE 완료와 요청 시 복구를 같은 멱등 경로로 연결한다.
- [x] 중복 요청, 커서, 사진, 통화 기록, legacy 본문, 조회 오류를 검증한다.
- [x] 기존 API 정산 경로에서 누락된 완료를 확인하도록 연결하고 자동·명시적 정산을 검증한다.
- [x] migration과 API 회귀 테스트를 실행하고 diff를 리뷰한다.

## Task 3: Remove Delivery Execution and Integrate

**Files:** Chat terminal 등록, `terminal_delivery_worker/`, 전용 outbound client/port/config, `deploy/roles.yaml`, compose/smoke/entrypoint와 관련 테스트·문서를 정리한다. API schema/ERD/ADR 및 raw 기록도 갱신한다.

- [x] 완료 저장 후 전달 큐가 증가하지 않는 테스트를 먼저 실행한다.
- [x] 전달 등록과 실행 설정을 제거하고 원본 대화·평가·재생 이벤트를 보존한다.
- [x] API 조회와 Chat 응답의 실제 계약을 대조하고 기존 이력의 전환 호환성을 검증한다.
- [x] 두 저장소의 관련 테스트, lint, migration, LLMWiki와 skill sync 검사를 실행한다.
- [x] 전체 diff 리뷰에서 확인된 오류를 수정하고 수정 범위의 테스트를 다시 실행한다.

## Progress

세 구현 작업, 최종 리뷰와 회귀 검증을 마쳤다. API 일반 테스트 628개와 PostgreSQL 정산·migration 검증이 통과했다. Chat은 일반 테스트와 로컬 HTTP 테스트를 검증했고, 최종 PostgreSQL 조회·저장소·migration 테스트 66개도 통과했다. deployments 설정은 기존 사용자 변경을 보존한 별도 작업 디렉터리에서 정리했으며 모든 shell 테스트가 통과했다. 구현 검증용 임시 DB 컨테이너는 종료했다. 이후 사용자의 각 저장소 `main` 병합 요청에 따라 최신 `origin/main`을 통합했다. API 마이그레이션은 기존 `060_character_voice_uuid` 뒤의 `061_chat_history_refs`로 연결했다. 통합한 API 일반 테스트는 660개, migration은 39개, PostgreSQL 정산은 5개가 통과했다. 통합한 Chat 일반 테스트는 2,565개가 통과했고, 별도 문서 계약 테스트 76개와 PostgreSQL 조회·저장소·migration 테스트 61개도 통과했다. deployments는 기존 로컬 변경을 복원한 상태에서 shell 테스트 11개를 통과했다. 원격 push와 실제 배포는 수행하지 않는다.
