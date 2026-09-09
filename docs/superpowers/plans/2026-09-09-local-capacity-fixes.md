# 로컬 용량 시험 결함 수정 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 일반 대화의 정산 대기, FREE_CHAT의 통화/run 연결과 종료, SSE 취소 정리를 수정하고 초기 제품 출시 목표인 실제 동시 통화 1,000개를 단계적으로 검증한다. 이 로컬 단계는 백엔드 동시 논리 session/message 1,000개의 데이터 유실·중복·재시도 일관성·복구·과부하와 자원 상한을 다룬다.

**Architecture:** PostgreSQL 정본, inline 생성, 평가 worker와 순차 projector, API의 제한된 durable runner를 유지한다. 실행 목적과 통화 소유권을 분리하고, 취소 정리를 접수된 작업의 수명 안에서 끝낸다. 수명주기 결함을 먼저 수정하며, 고부하의 도착률과 처리시간에 맞춰 worker 실행 슬롯을 산정하고 DB/HTTP/provider의 총예산을 제한한다.

**Tech Stack:** 각 저장소의 기존 Python/uv lock, FastAPI, Starlette/AnyIO, SQLAlchemy/Alembic, PostgreSQL, HTTP/SSE, 실제 SDK를 통과하는 로컬 모의 provider.

**Spec:** [수정 설계](../specs/2026-09-09-local-capacity-fixes-design.md). 상위 목표는 [100→1,000 설계](../specs/2026-09-07-chat-capacity-100-to-1000-design.md), 재현 근거는 [실패 보고서](../../capacity-baseline-20260908.md), 버전별 판정은 [출시 검증 기준](../../release-verification-20260909.md)이다. 이전 계획 전체를 다시 구현하는 작업이 아니다.

## Global Constraints

- 100명 시험과 로컬 백엔드 1,000 probe는 단계 검증이다. 실제 동시 통화 1,000개의 iOS·오디오·gateway·원격 topology·provider 검증도 출시 자격에 필요하며 현재 결과로 확대 해석하지 않는다.
- iOS 공개 POST/SSE와 통화 종료의 완료 `200`·재시도 가능한 오류 계약을 유지한다.
- 같은 통화는 고정된 run을 사용한다. 새로운 통화에서만 새로운 FREE_CHAT run을 만든다.
- FREE_CHAT은 평가·챕터 정산 없이 종료한다. 서버 턴 상한을 추가하지 않는다.
- 유한 챕터는 고정 cutoff까지 평가가 실제 반영된 뒤 정산한다.
- 외부 HTTP·provider 응답을 기다리는 동안 DB 트랜잭션을 유지하지 않는다.
- 실제 SDK 작업이 살아 있는 동안 해당 프로세스의 provider 슬롯을 먼저 반환하지 않는다.
- generation worker와 퇴역한 terminal delivery worker를 다시 시작하지 않는다.
- 구 assessment worker가 실제 0개가 된 뒤 새 worker를 시작한다. 구·신 혼합 rolling update를 하지 않는다.
- 미반영 원본 결과가 있으면 호환 API와 새 projector를 유지한다.
- 최종 원격 변경 직전에 사용자 확인을 한 번 받는다. 계획 작성만으로 main push·CI 배포를 승인받은 것으로 간주하지 않는다.

## 출발점과 작업 순서

현재 제품 후보 기준점은 API `aadc44e`와 Chat 제품 `a8366a4`다. 1,000 profile과 RSS v2 도구는 깨끗한 Chat harness `282e6e18070531aa85cc9221c3776fc4d7a1d496`에 통합했고 전체 Ruff와 capacity suite 366개를 통과했다. harness의 제품 source는 `a8366a4`와 동일하다. API는 실제 PostgreSQL·migration 환경 전체 suite 975개를 0 skip, 131.39초에 통과했다. `normal1000-v2-01`의 원래 실행은 **FAIL / report 없음 / audit INCOMPLETE**이고 복원본 추가 정본 감사는 **COMPLETE / FAIL**이다. 같은 설정의 `normal1000-v2-02`와 strict 증거를 보강한 `normal1000-v2-03`도 기능·지연·전체 판정이 **FAIL**이다.

이하 `API:`와 `Chat:` 경로는 각 구현 작업 트리의 상대 경로다. 제안하는 신규 이름은 해당 task에서 정의한다. migration 번호는 실행 시 fetch한 head와 충돌하면 순서만 유지해 재배정한다.

```text
API 1. 확인/정산 분리 → 2. 통화 session 의도·연결 → 3. FREE_CHAT 무정산 종료
Chat                    2. 동일 키 session 원자성 ───┘
Chat 4. 실제 취소 재현 → 정리 소유권 수정
공통 5. 재사용 가능한 통합 도구·계측
1–5 완료 → 6. 일반100 → multiworker·고활동100 → 30분·2시간 → 배포 검토
```

API 1→2→3은 공유 파일을 바꾸므로 순서대로 수행한다. Chat 4와 공통 도구 5는 API 작업과 병행할 수 있다. 각 task는 해당 회귀를 통과하고 독립 검토한 뒤 작업 트리에서 별도 커밋으로 남긴다. 이 커밋은 원격 push를 뜻하지 않는다.

## Task 1: 정상 확인과 필수 정산의 대기·재시도를 분리한다

**Files**

- Modify API: `app/services/conversation/finalization.py`, `finalization_worker.py`, `finalization_types.py`, `app/services/character/chat_svc.py`, `app/models/chatting/chat_run_finalization.py`.
- Create API: `app/services/conversation/finalization_policy.py`, `alembic/versions/063_finalization_retry_state.py`.
- Test API: `tests/services/test_call_finalization.py`, `tests/test_call_finalization_worker.py`, `tests/integration/test_call_finalization_postgres.py`, 신규 `tests/migrations/test_finalization_retry_state_migration.py`.

**Interfaces**

- 기존 `FinalizationClaim`, `_fenced`, `request_run`, `finish_check`, `record_retry`를 사용한다. `attempt_count`는 claim 총횟수로 유지하고 `failure_count: int = 0`을 row/claim에 추가한다. migration은 non-null default 0과 음수 금지 제약을 추가한다.
- `finalization_policy.py`는 정상 대기/실제 장애 분류와 지연 계산만 맡긴다. 새 helper `retry_delay_seconds(*, error_code: str, failure_count: int) -> float`는 `GENERATION_PENDING`에 1초, 실제 장애에 `min(60, 2 ** min(max(failure_count - 1, 0), 6))`를 반환한다. 1초는 로컬 검증 시작값이며 요청마다 별도 polling task를 만들지 않는다.
- `pending_barrier_run_id(db, *, member_id: int, character_id: int) -> str | None`는 필수 lifecycle 장벽만 선택한다. explicit end/cleanup/다음 단계에 필요한 소진 run은 기다리고, 현재 활성 run의 일반 확인만으로 다음 발화를 멈추지 않는다. 알려지지 않은 run 계약은 사용 가능하다고 추측하지 않고 기존 유한 조회로 확인한다.

- [x] 기존 재현을 회귀로 이식한다. claim 총횟수 7 이후 정상 확인→진행 중 생성→새 terminal에서도 60초 대기를 만들지 않아야 한다. 수정 전 실패를 먼저 확인한다.
- [x] pending 상태와 실행 중인 claim 양쪽에서 새 버전 도착을 시험한다. 다음 상태표를 DB 전이의 기준으로 사용한다.

| 사건 | failure_count | 다음 실행 |
|---|---|---|
| 정상 확인 완료 | 0 | 같은 version이면 idle, 새 version/종료면 pending |
| `GENERATION_PENDING` | 증가하지 않음 | 1초 뒤 재확인; 실행 중 새 terminal이 들어왔으면 즉시 pending |
| 실제 의존성 실패 | 1 증가 | 해당 failure_count의 bounded backoff |
| 새 terminal + 정상 대기 중 | 변경 없음 | `available_at=now` |
| 같은 terminal replay | 변경 없음 | version/시각을 변경하지 않음 |
| 새 terminal + 실제 장애 대기 중 | 장애 backoff 유지 | 기존 시각 유지; 새 version은 보존 |
| stale/만료 claim | 변경 없음 | row 수정 금지 |

- [x] 총 claim 수로 backoff를 계산하는 코드와 로그를 수정한다. 오류 성공 후 회복 시 `failure_count`와 장애 코드를 초기화한다. 정상 진행 대기는 별도 outcome으로 계측한다. 모든 완료/재시도 저장에서 현재 request version과 claim version을 함께 검사한다.
- [x] waiter의 조건을 수정한다. 같은 활성 run의 일반 확인을 건너뛰더라도 종료 접수, 실제 소진, 이전 run 정산, 사용자/챕터/baseline 검사는 남긴다. `/finalize`가 먼저 고정한 cutoff를 다음 발화가 넘어설 수 없어야 한다.
- [x] 실제 PG 연결 두 개로 새 terminal↔retry 저장, force 승격↔finish, lease 만료↔이전 claim 완료를 경합시킨다. 중복 terminal로 장애 backoff가 계속 깨지지 않는지 확인한다.

핵심 검증 형태:

```python
assert retry_delay_seconds(error_code="GENERATION_PENDING", failure_count=0) == 1.0
assert row.request_version > old_claim.claimed_version
assert row.available_at == now  # 정상 대기 중 새 terminal의 경우
assert duplicate_terminal_did_not_change_dependency_retry_at
assert ordinary_message_dispatched_without_waiting_for_progress_check
assert explicit_end_and_exhausted_run_still_block_new_generation
```

위 블록은 함수 결과와 DB 시나리오의 검증 조건이다. 시간은 주입한 DB 시계로 비교하고 sleep으로 순서를 추측하지 않는다.

- [x] `uv run pytest tests/services/test_call_finalization.py tests/test_call_finalization_worker.py tests/migrations/test_finalization_retry_state_migration.py -q`와 전용 PG의 `tests/integration/test_call_finalization_postgres.py`를 실행한다. PG skip은 통과로 세지 않는다.
- [x] 완료 조건: 정상 메시지가 background 확인의 45초 waiter에 들어가지 않으며, 필수 정산·실제 장애 backoff·기존 bounded runner 계약은 유지된다. 커밋 단위: `fix(api): separate reconciliation waits from settlement barriers`.

## Task 2: 통화의 session 생성과 run 연결을 재시작에도 보존한다

**Files**

- Modify API: `app/models/chatting/call_finalization_intent.py`, `app/services/conversation/finalization.py`, `finalization_worker.py`, `app/services/character/chat_svc.py`, `app/api/routes/conversation_stream.py`, `app/services/conversation/service.py`.
- Create API: `app/services/conversation/call_session.py`, `alembic/versions/064_call_session_intent.py`.
- Modify Chat: `src/relationship_quest_chat/application/journey.py`, `ports/chapter_run_repository.py`, `adapters/storage/postgres/repository.py`, `adapters/storage/in_memory.py`.
- Test API: `tests/test_conversation_stream_api.py`, 신규 `tests/integration/test_call_session_postgres.py`, `tests/migrations/test_call_session_intent_migration.py`.
- Test Chat: 신규 `tests/test_free_chat_session_concurrency_postgres.py`, 기존 `tests/test_free_chat_storage.py`, `tests/test_free_chat_journey.py`.

**Interfaces와 저장 계약**

`_TurnBinding`에 `video_chatting_id: int | None`을 추가한다. 신규 `ensure_run_for_call(member_id: int, ledger_character_id: int, character_uid: UUID, call_id: int) -> str | None`은 고정된 run을 읽거나 생성 의도를 저장하고, 기존 관찰 요청 예산 안에서 결과를 기다린다. 직접 별도 실행기를 만들지 않는다.

`CallFinalizationIntent`에 다음 필드를 추가한다. 기존 `run_id`가 연결의 정본이며 새 테이블에 같은 바인딩을 중복 저장하지 않는다.

| 필드 | 형식과 용도 |
|---|---|
| `session_idempotency_key` | nullable unique VARCHAR(64), 통화별 고정 생성 키 |
| `session_request` | nullable JSONB, version 1의 고정 요청 문맥 |
| `session_requested_at` | nullable timestamptz, 첫 claim 시 저장하는 외부 요청 가능 시각 |
| `session_available_at` | non-null timestamptz default now(), 다음 실행 시각 |
| `session_claim_token`, `session_claim_until` | nullable UUID/timestamptz, 실행 소유권과 만료 |
| `session_attempt_count`, `session_failure_count` | non-null integer default 0, 총 claim과 연속 실패 |
| `session_last_error_code` | nullable VARCHAR(64), 마지막 실패 |
| `end_reason` | nullable VARCHAR(32), `USER_END` 또는 `ABANDONED_REENTRY` |

요청 문맥은 회원·캐릭터 내부 ID, character/chapter UUID와 허용된 session body를 포함한다. body의 voiceId, userDisplayName, carryoverFromRunId, background를 최초 준비 때 고정한다. API token이나 DSN은 넣지 않는다. path는 고정한 UUID로 생성하며 외부 URL을 저장하거나 호출하지 않는다. 이후 재시도는 이 문맥을 다시 계산하지 않는다.

`call_session.py`에 아래 책임을 둔다. claim 타입은 `call_id`, 고정 key/request, `lease_token`, `lease_until`, `attempt_count`, `failure_count`를 가진 불변 `CallSessionClaim`으로 정의한다.

- `prepare_call_session_request(db, *, call_id: int, request: dict) -> None`
- `claim_due_call_session(db, *, now: datetime, lease_seconds: float) -> CallSessionClaim | None`
- `finish_call_session_bind(db, *, claim: CallSessionClaim, identity: RunIdentity, now: datetime) -> bool`
- `record_call_session_retry(db, *, claim: CallSessionClaim, error_code: str, now: datetime) -> bool`

위 선언은 구현할 인터페이스다. prepare는 pair→call→intent 순서의 짧은 잠금에서 최초 문맥만 저장한다. claim은 아직 run이 없고 문맥이 준비된 미완료 intent를 `SKIP LOCKED`로 선택하며 DB 시계의 token/lease를 발급한다. bind/retry는 token과 lease를 재검증한다. 이 타입은 run 단위 `FinalizationClaim`과 혼용하지 않는다.

- [x] 같은 call의 opening과 첫 message가 새 session을 반복 생성하는 회귀를 추가해 수정 전 실패를 확인한다.
- [x] Chat에 같은 키로 동시 요청해 둘 다 첫 조회에서 run을 못 찾는 순서를 강제한다. 뒤의 요청이 앞의 run을 닫고 중복 PK에서 실패하는지 재현한다. 이는 코드 검토로 찾은 경합이며 이전 부하 시험에서 재현했다고 쓰지 않는다.
- [x] Chat의 session 명령을 **owner별 동일 DB 트랜잭션**으로 만든다. `(user_id, character_uid)`의 안정적인 이름을 쓰는 transaction-scoped advisory lock을 잡고, 같은 키의 run을 부작용 전에 재조회한다. 이미 존재하면 완료된 과거 run도 그대로 반환한다. 새로운 키일 때만 이전 FREE_CHAT 종료·계보 확정·새 run과 content snapshot 삽입을 한 번에 commit한다.
- [x] 이 명령은 같은 connection을 끝까지 사용한다. 별도 transaction을 여는 기존 메서드를 advisory lock 바깥에서 호출해 원자성이 생겼다고 간주하지 않는다. 모든 session 생성 진입점이 참여하고, open-run 일관성 제약과 기존 run/aggregate 잠금 순서를 유지한다. lock timeout은 유한하게 두고 provider 호출은 하지 않는다.
- [x] 동일 키 경쟁, 서로 다른 키의 교체, 이전 run 종료 후 삽입 실패 rollback, 오래된 완료 키 재조회 중 최신 run 보존을 독립 PG 연결로 검증한다.
- [x] API는 생성 의도 저장→DB 반환→runner의 고정 key/body POST→짧은 DB bind 순서로 처리한다. 기존 run 정산과 call session claim은 같은 runner 슬롯을 번갈아 사용해 한 종류가 굶지 않게 한다. 기본 실행 슬롯 2개와 관찰 요청 상한 128개를 합산 예산으로 유지한다.
- [x] session lease는 해당 HTTP deadline, DB claim/bind, 취소 정리와 저장 여유를 합산한다. 프로세스가 죽으면 만료 뒤 같은 요청을 회수한다. HTTP 요청 취소가 이 runner를 취소하지 않으며, 같은 opening/message 재시도가 오류 backoff를 초기화하지 않는다.
- [x] 이미 바인딩된 call은 그 run을 재사용한다. 새 call은 새 키를 사용한다. `CALL_RUN_CONFLICT`를 무시하거나 journey의 FREE_CHAT `activeRunId=None`을 바꾸지 않는다.
- [x] 첫 claim 전 end가 이기면 원격 생성을 시작하지 않고 빈 call을 끝낸다. claim 후 end가 오면 원격 요청이 실행됐을 수 있으므로 동일 의도를 회수하고 Task 3의 close까지 진행한다. session 생성 응답 직후/API bind 전 프로세스를 종료하고, 클라이언트 재방문 없이 복구되는지 시험한다.
- [x] 기존 run이 있는 intent는 새 session을 만들지 않는다. 기존 run이 없고 요청 문맥도 없는 legacy intent는 임의의 최신 run에 연결하지 않는다. 소유권·원본 근거가 충분한 경우만 복구하고, 그 외에는 명시적인 복구 필요 상태로 보고한다.
- [x] migration은 필드 쌍의 일관성, 음수 counter 금지, claim 선택용 index를 포함한다. key/request 없이 requested_at이 생기지 않도록 하고 token/until도 함께 존재하게 한다. 오래된 writer가 만든 nullable 행을 읽는 회귀를 실행한다.

검증할 결과:

```text
같은 call의 opening/message/timeout 재시도 → 생성 키 1개, run 1개
같은 키로 Chat 동시 POST → 같은 run, 불필요한 close 0회
Chat 생성 후 API bind 전 재시작 → 원래 run 복구, 추가 run 0개
이전 call 종료 뒤 새 call → 새 키와 run, 이전 계보 보존
```

- [x] 응답에 등장한 run만 보지 말고 fixture 사용자의 전체 Chat run 목록도 감사해 고아 run을 검출한다. API route/migration/PG 및 Chat PG 경합 시험을 통과시킨다. API/Chat 커밋은 조합 검증이 끝나야 배포 후보가 된다.

## Task 3: FREE_CHAT을 정산 없이 영속적으로 종료한다

**Files**

- Modify API: `app/services/conversation/finalization.py`, `finalization_worker.py`, `finalization_types.py`, `service.py`, Task 2의 `call_session.py`.
- Test API: `tests/services/test_call_finalization.py`, `tests/test_call_finalization_worker.py`, `tests/routes/test_conversations_api.py`, `tests/integration/test_call_session_postgres.py`.
- Test Chat: `tests/test_inline_generation_postgres_integration.py`의 close↔commit 회귀.

**Interfaces**

신규 `complete_unjudged_call(db, *, call_id: int, now: datetime) -> CallEndState`는 정확한 FREE_CHAT run의 close 확인과 참조 복구를 전제로 한다. `USER_END`와 FREE_CHAT의 무정산 종료를 정상 완료로 읽되 `StoredSettlement`를 만들지 않는다. 유한 챕터의 `ABANDONED_REENTRY`와 혼합하지 않는다.

- [x] FREE_CHAT 종료를 503으로 기대하는 기존 테스트를 새 계약으로 바꾸고 수정 전 실패를 확인한다. 유한 챕터의 ABANDONED를 명시적 정산 완료로 취급하지 않는 회귀는 유지한다.
- [x] `request_call_end`가 무제한 턴에서 접수 전에 반환하지 않게 고친다. run 미연결 상태도 종료 의도와 `USER_END`를 먼저 저장하고 새 메시지 접수를 막는다.
- [x] 원격 생성 미시작인 빈 call은 새 run 없이 끝낸다. 시작 가능성이 있는 session intent는 같은 요청 회수→고정 run close→API 완료 순으로 처리한다.
- [x] worker가 pinned run의 FREE_CHAT 계약과 확정된 close를 검증한다. mutable API catalog만 보고 무정산 종료를 허용하지 않는다. 미완료 원본 참조를 복구한 다음 ended 시각·종료 마커·intent 완료를 한 DB 트랜잭션으로 기록한다.
- [x] end↔message 접수, end↔Chat commit, close 응답 유실, API 재시작, 중복 end를 실제 PG로 검증한다. commit이 먼저 성공한 마지막 발화는 남고, close가 먼저 확정되면 이후 commit은 거절돼야 한다.
- [x] 공개 HTTP로 12턴 이상→end→동일 end→새 call→opening/message를 실행한다. HTTP 취소 후에도 runner가 처리하며 재요청은 같은 결과를 반환해야 한다.

```text
end 완료: HTTP 200, call.status=ended, completed_at 존재, call_end 마커 1개
FREE_CHAT 전후 증가량: 평가 job/raw/반영 결과/credit/단계 정산 원장 모두 0
유한 챕터 ABANDONED: 가짜 판정·진행도 증가·정산 없는 완료 200을 만들지 않음
```

- [x] API unit/route/PG 회귀를 통과시킨다. 기존 데이터의 end_reason backfill은 입증 가능한 기존 종료 의도만 사용한다. 불명확한 무정산 상태를 성공으로 채우지 않는다. 커밋 단위: `fix(api): durably close free chat calls without settlement`.

## Task 4: 실제 ASGI 취소에서 생성 자원을 회수한다

**Files**

- Modify Chat: `src/relationship_quest_chat/application/inline_generation.py`, `adapters/http/generation_sse.py`, `adapters/http/app.py`, `adapters/http/inline_capacity.py`, `adapters/llm/provider_budget.py`.
- Test Chat: 신규 `tests/test_inline_generation_asgi_disconnect.py`, `tests/test_inline_generation_socket_postgres.py`; 기존 `tests/test_inline_generation_postgres_integration.py`, `tests/test_inline_generation_capacity.py`, `tests/test_provider_budget.py`, `tests/test_bounded_calls.py`, `tests/test_inline_lease_reconciliation_postgres.py`.

**Interfaces**

`InlineGenerationSession.aclose() -> None`을 추가한다. 여러 close 요청은 세션별 1개의 추적된 정리에 합류한다. admission 시작 전부터 소유자를 확보해 `open()`이 반환하기 전에 취소되고 DB 스레드만 accepted를 commit한 경우도 회수한다. 기존 `fail_generation`의 attempt/READY 확인과 credit 원자 갱신을 사용한다. 이번 Chat 취소 수정에는 migration을 추가하지 않는다.

- [x] Uvicorn/ASGI 2.3의 `http.disconnect`를 실제로 재현한다. accepted 직후, provider 대기, aclose 대기, DB commit 실행 중, commit 후/terminal 전을 나눈다. ASGI 2.4의 send OSError, outer iterator의 aclose, 반복 Task.cancel도 시험해 정확히 중단되는 await를 확인한다.
- [x] 소유권의 try/finally를 accepted 전부터 적용하고 외부 SSE iterator도 session을 명시적으로 닫게 한다. 일반 메시지와 생성 opening에 같은 정리 원칙을 적용한다.
- [x] 외부 cancel scope로부터 보호한 유한 대기에서 pending SDK 처리 cancel/drain→SDK close 확인→fenced terminal 확정→소유 슬롯 반환 순으로 처리한다. 동기 thread의 capacity는 실제 future가 끝날 때 반환하는 기존 규칙을 유지한다.
- [x] `inline_capacity`의 반환 플래그와 슬롯 감소를 같은 lock에서 갱신한다. 취소로 인해 실제로 반환하지 않은 슬롯을 반환 완료로 기록하지 않는다. 정리 오류가 원래 취소를 삼키지 않도록 한다.
- [x] **사전에 정의한 정상 취소 fixture 전체에서 서버의 disconnect 관측 시각부터 SDK 종료·DB terminal·credit 반환까지 5초 이내**인지 확인한다. 성공적으로 닫힌 표본만 나중에 골라 판정하지 않는다. SDK가 살아 있을 때 retryable failure를 먼저 공개하지 않는다.
- [x] 고의로 SDK close를 멈추거나 DB 완료를 불확실하게 만든 시험은 별도 장애 시나리오로 분류한다. cleanup-incomplete를 기록하고 소유자·permit·future를 유지한다. 요청의 기다림이 끝난 것과 실제 자원이 반환된 것을 구분한다.
- [x] `generating owners + cleanup owners <= configured inline slots`를 지킨다. 같은 프로세스의 생존 소유자가 있는 attempt는 다시 실행하지 않는다. 기존 120초 lease 회수는 남기되, 다른 replica의 회수가 외부 모델의 정확히 한 번 실행을 보장하지 않는다는 한계를 문서화한다.

검증 조건:

```python
assert terminal_recorded_at >= provider_closed_at
assert not (has_failed_terminal and has_output_ready_terminal)
assert old_attempt_cleanup_did_not_change_new_attempt
assert generating_owners + cleanup_owners <= configured_inline_slots
assert completed_replay_did_not_start_another_provider_call
```

- [x] commit이 먼저 이긴 PG 경합에서는 대사·평가 job·credit 이전을 보존한다. `_committed` 플래그만으로 DB 결과를 추정하지 않는다.
- [x] 실제 socket+PG 및 API→Chat 경로로 검증한다. 정상 취소 5초와 장애 시 실제 lease 회수를 별도로 보고한다. 커밋 단위: `fix(chat): own bounded cleanup across stream cancellation`.

### Task 4 보완: 재시도 attempt를 양쪽에서 고정한다 (현재 projection 후보 재검증 완료)

**Files**

- Modify Chat: 내부 message/opening 요청 모델과 동일 ID 접수·재생 경로.
- Modify API: Chat POST 전 유한 preflight와 재시도 원장 전이·내부 요청 본문.
- Test API/Chat: disconnect 뒤 같은 ID 재시도, 응답 유실, API 재시작, 중복 POST, pair 상한 경합.

- [x] API→Chat 내부 message와 opening 요청에 양의 정수 `targetAttempt`를 보낸다. Chat은 정확히 그 attempt만 시작하거나 재생하며, attempt 2의 중복 요청이 attempt 3을 자동으로 시작하지 않게 한다. 공개 iOS 계약은 바꾸지 않는다.
- [x] API는 POST 전에 유한한 preflight를 수행한다. 신규 요청임이 확인되면 attempt 1을 지정하고, 기존 요청은 알고 있는 접수·terminal 증거로 현재 attempt와 재생·재시도 target을 확정한다. 실행 중이거나 접수 여부가 불명확하면 재시도 가능한 응답을 반환하며 POST하지 않는다.
- [x] 실패한 attempt `N`을 `PENDING`으로 되돌릴 때 pair 상한 64개의 자리를 먼저 예약한다. `N+1`을 영속적인 target으로 사용해 API가 중단·재시작돼도 같은 target을 보낸다.
- [x] 요청별 최대 attempt를 유한 조회 전에 고정한다. 경쟁 요청이 더 새 실패를 반영해도 이 요청은 최대값을 넘겨 다음 attempt를 승인하지 않으며, 원장이 이미 앞섰으면 POST 없이 재시도 가능한 409를 반환한다.
- [x] Chat은 같은 target 요청에서 기존 접수 또는 terminal을 재생하고 다음 attempt를 만들지 않는다. API는 실행 중이거나 불명확한 preflight에서 POST하지 않으며, 완료 또는 재시도 불가능한 실패의 정확한 target 재생은 새 provider 실행이나 pair 용량을 만들지 않는다.
- [x] 재시도 `PENDING` 행을 나이만으로 삭제하거나 상한에서 제외하지 않는다. 늦은 이전 POST와 경합할 수 있으므로 정확한 target의 결과 또는 확인된 close/end로만 해소한다.
- [x] 원격 settlement, `ABANDONED`, FREE_CHAT `COMPLETED` 중 하나를 검증한 종료 sweep만 정확한 이전 FAILED target의 예약을 해제한다. 종료 의도·force 장벽만으로 해제하지 않고 pair·행·claim·job·attempt·terminal fence를 다시 확인한다.
- [x] 기존 데이터의 attempt 공백은 추측하거나 새 POST로 메우지 않는다. 재시도 가능한 진단 오류로 fail closed하고 별도 배포 진단 대상으로 남긴다.
- [x] `faults100-065-01`의 실패를 회귀 입력으로 유지했다. Chat이 attempt 2를 접수했지만 API가 attempt 1을 `STREAMING`으로 유지해 재시도가 `502 UPSTREAM_PROTOCOL_ERROR`가 된 경로는 `faults100-target-01`에서 처음 검증했고, 객체 수명 수정 뒤 `faults100-projections-01`에서도 요청 612개, 의도한 실패 22개, 예상 밖 실패 0개와 cleanup PASS를 다시 확인했다.
- [x] 별도 provider generation worker, 만료 전 admission, iOS 계약 변경은 이번 보완 범위에 넣지 않는다. 같은 fault 재시험이 끝나기 전에는 검증 완료로 표시하지 않는다.

## Task 5: 재사용 가능한 통합 시험과 요청별 계측을 저장한다

**Files**

- Create Chat: `scripts/capacity/run.py`, `driver.py`, `audit.py`, `measure.py`, `fixtures.py`, `fake_provider.py`, `profiles.json`, `README.md`; `tests/capacity/test_harness.py`.
- Modify API: `app/api/routes/conversation_stream.py`, `app/services/chat_stream/upstream.py`, `app/services/conversation/finalization_worker.py`의 필요한 trace 경계.
- Modify Chat: `src/relationship_quest_chat/application/inline_generation.py`, `operations/events.py`의 기존 이벤트에 상관 정보·소요시간을 추가한다.

**Interfaces**

```sh
uv run python scripts/capacity/run.py --api-source /private/tmp/api-capacity-1-5-20260908 --profile normal-100 --output /private/tmp/chat-capacity/run-001
```

실제 구현 작업 트리가 달라지면 `--api-source`만 그 경로로 바꾼다. profile은 `regressions`, `normal-10`, `normal-30`, `normal-100`, `multiworker`, `high-100`, `overload-100`, `normal-100-30m`, `high-100-30m`, `normal-100-2h`, `faults`를 정의한다. 결과는 manifest, requests, schedule, resources, audit, JSON/Markdown 보고서로 나눈다.

- [x] `/private/tmp/capacity-local-20260908`의 실증된 driver/audit를 이식한다. runtime/JWT/seed/DB dump는 복사하지 않는다. 앞선 시험 서버·전용 DB는 이미 종료·삭제했으므로 실행별로 새로 준비한다.
- [x] localhost 전용, 전용 DB 이름, 소유 PID/실행 명령 확인, 실행 잠금, 실행·정리 deadline을 유지한다. 기존 개발 자원은 건드리지 않는다. ambient `.env`나 실provider 자격 정보를 읽지 않는다. 실행별 비밀 설정은 0600으로 따로 저장한다.
- [x] source SHA/dirty 상태, migration, 역할별 모든 PID, pool/slot, fake 지연, 입력 길이, 예정/실제 도착률을 manifest에 저장한다. 다중 worker를 단일 `worker` 키나 고정 4슬롯으로 잘못 집계하지 않는다.
- [x] `api_turn_id/run_id/job_id/attempt`를 trace/log로 연결한다. 고유 ID를 metric label에 넣지 않는다. API ingress→Chat dispatch→provider await→commit→terminal 송신의 duration을 각 요청에 연결한다.
- [x] 서버 추가 시간은 요청별 전체 시간에서 해당 critical path의 외부 대기 구간을 빼고 그 결과로 p95를 계산한다. 중복 구간을 두 번 빼거나 비동기 평가·별도 clip 요청을 차감하지 않는다. 프로세스 간 duration 전달/시각 대응을 검증하며 누락·음수를 0으로 채우지 않는다.
- [x] 소수의 도구 검증을 추가한다. SSE ID/본문 오류, 기대 ID 누락, 추가 run, 실제 발행 부족, 무한 heartbeat, worker 인스턴스 누락이 모두 불합격을 만드는지 확인한다.
- [x] `uv run pytest tests/capacity/test_harness.py -q` 후 실제 API lifespan+HTTP+PG의 `regressions`를 실행한다. clip이 대체 client를 쓰면 실SDK 내부까지 검증했다고 표현하지 않는다. 커밋 단위: `test(capacity): preserve local regressions and correlated timings`.

### Task 5 보완: Chat run 객체 수명을 요청에 한정한다

`normal100-30m-target-01`은 약 314초에 중단을 결정했고 산출물에는 elapsed 318.9초가 기록됐다. 정적 검토에서 `AppContext.runs`가 완료된 `RunRecord`를 프로세스 수명 동안 계속 보존하는 경로를 확인했다. 중단 시점의 468/468 발행·누락 0은 부분 관찰이며 soak 통과나 메모리 상한 실패가 아니다. message `DRIVER_CANCELLED` 1건과 cleanup 중 end `ReadError` 2건을 중단 증거로 남기고, cleanup PASS와 별개로 전체 시험을 `INCOMPLETE`로 유지한다.

- [x] Chat `a8366a4`에서 새 요청이 소유하는 `RunHandle`에 필요한 projection만 두고, 완료·취소 뒤 프로세스 전역 run 참조가 남지 않게 했다.
- [x] 기존 계보를 DB 정본에서 반복 방식으로 구성했다. 재귀 깊이와 전체 계보의 프로세스 상주를 피하면서 owner·run·content pin·attempt 검사를 유지한다.
- [x] 여러 순차·동시 요청 뒤 살아 있는 handle 수가 진행 중 요청의 유한 상한으로 돌아가는 회귀와, DB에서 기존 계보를 다시 구성하는 회귀를 추가했다.
- [x] DB schema와 전체 prompt 계약은 바꾸지 않았다. 전체 prompt compaction은 별도 설계로 미루며 FREE_CHAT 100턴의 입력 증가를 해소했다고 주장하지 않는다.
- [x] API `67c9dc2`와 Chat `a8366a4` 조합은 Chat Ruff, serving canary 43개, 일반 2,906개, fresh PostgreSQL 415개와 `faults-100`, normal 10/30/100, `high-100`, `overload-100`, reconciliation backlog, FREE_CHAT 12턴·100턴 단기 시험 9개를 통과했다. 현재 API `aadc44e`·harness `282e6e1`의 재시험과 구분한다.

## Task 6: 단계 시험과 원격 반영 전 검토를 완료한다

**Files**

- Create Chat: 실행일의 `outputs/local-capacity-YYYYMMDD/` 보고서·증거, `docs/superpowers/reports/YYYY-MM-DD-local-capacity-fixes.md`.
- Modify Chat: `docs/runbooks/chat-svc-deploy-rollback.md`의 현행 역할·migration·복구 조건. 퇴역한 delivery 역할을 다시 실행하는 오래된 절차를 제거한다.

- [x] 이전 후보의 API 전체 895 passed/optional PG 61 skipped, API 실제 PostgreSQL 80 passed, Chat Ruff·serving canary 43·일반 2,906 passed/optional PG 412 skipped, Chat fresh PostgreSQL 415 passed를 실행했다. skip은 실제 PG 성공에 합산하지 않는다.
- [x] 현재 API `aadc44e`를 실제 PostgreSQL·migration 환경 전체 suite에서 975 passed / 0 skipped / 131.39초로 검증했다. 변경 파일 `F` Ruff와 wiki·skills sync/diff는 통과했고 기존 stale-doc warning 3개가 남았다. 전체 API `F` Ruff 34건도 기존 위반이므로 전체 Ruff clean으로 표시하지 않는다.
- [x] 생성 0.5초, 평가 1초, clip 0.1초를 유지해 normal10→30→100과 나머지 필수 단기 시험 9개를 Chat `a8366a4`로 통과했다.

| 판정 대상 | 통과 조건 |
|---|---|
| 장애 없는 구간 | 예상 밖 5xx/timeout/거절 0건, busy에 의한 예정 발행 누락 0건 |
| 부하 재현 | 모든 예정 시작 발행, scheduler lag 최대 250ms 이내. 실제 POST 수/실제 발행 구간 별도 보고 |
| 서버 추가 지연 | 상관 계측 누락 0건, p95 ≤250ms |
| 평가 queue | p95 ≤2초. retry가 포함된 총 job age와 구분 |
| projection | 필요한 연속 raw가 준비된 뒤 p95 ≤1초 |
| API 이력 | 확정 턴의 반영 p95 ≤1초 |
| 정합성 | 접수 유실, 이중 commit/반영, 잘못된 owner/run/body, 조기 정산, 고아 run 0건 |
| 자원 상한·계측 | 예상 역할/PID 전부 계측, 표본 오류·예상 밖 종료 0건, 실제 provider 동시 호출과 DB 연결이 manifest 예산 이내 |
| 정상 종료 후 회수 | end 요청 이후 30초 안에 대상 session/finalization/end intent·credit·cursor gap이 완료되고 transient owner/provider active가 기준선으로 복귀 |

- [ ] 30초는 장애를 넣지 않은 로컬 drain의 제안 판정값으로 profile에 미리 고정한다. lease 회수가 필요한 fault는 만료 시각+2회 회수 polling 간격+DB 작업 deadline+10초 안에 재claim하는 별도 기준을 적용한다. 이후 provider 재시도/반영의 최대 복구 시간도 해당 fault profile의 예산으로 제한한다. 성공한 결과에 맞춰 기준을 사후 조정하지 않는다.
- [ ] high100 전에 평가 슬롯 `ceil(6.7 × 1초 / 0.70)=10` 이상을 후보로 둔다. 동일 새 버전 worker 3개×4슬롯=12 등을 로컬 예산 안에서 시험한다. 모든 역할의 최대 replica+surge+draining, 실제 SDK 요청·재시도, RPM/TPM, 모든 DB engine의 pool+overflow와 관리 여유를 합산한다. 실제 계정 quota라고 주장하지 않는다.
- [ ] 같은 새 digest의 다중 worker로 동일 job claim, 긴 lease 갱신, SIGKILL 후 실제 만료, stale 결과 거절, raw 유일성·projection 순서를 검증한다. 구·신 worker 혼합 시험으로 바꾸지 않는다.
- [ ] 일반/높은 활동량 각 30분, 동시 논리 통화 1,000개, 일반100 2시간을 독립 profile로 실행한다. 실패는 그대로 보존하며 한 profile의 성공으로 상쇄하지 않는다. 첫 RSS 경고만으로 다른 필수 시험 전체를 중단하지 않는다.
- [ ] 2시간 profile은 첫10분을 warmup으로 제외한다. 이후 20분 구간별 backlog/oldest gap, RSS/CPU, event-loop, DB/HTTP/provider 대기를 비교한다. queue·cursor·oldest·timing coverage, manifest의 절대 메모리 예산, 완료 뒤 intent/슬롯 회수 기한은 계속 엄격한 판정 기준이다.
- [ ] RSS v2는 프로세스 512MiB, 소유 Python fleet 4GiB 상한을 유지한다. warmup 뒤 완전한 창 4개 이상에서 중앙값의 모든 쌍으로 계산한 강건한 중앙 기울기(MiB/시간), 순증가량, 완료 작업 1,000개당 MiB를 기록한다. worker 분모는 fleet assessment `DONE` 노출량이다.
- [ ] v1의 작은 연속 증가, 마지막 중앙값이 예산 80% 이상, 순증가가 예산 1% 이상, 또는 72시간 안에 80% 도달 투영은 경고다. 같은 제품·workload·topology의 독립 실행에서 양의 순증가가 재현되고 24시간 안에 80% 도달로 투영되면 출시 blocker다. 완료 객체의 무제한 보존은 hard blocker다.
- [x] 사용자 기준 변경 뒤의 추가 침습 메모리 분석을 총 20분으로 제한했다. 앞서 완료한 약 30분 계측 진단은 별도 증거로 보존한다. 그 진단에서 bounded heap·cache를 확인했고 확정 결함을 찾지 못했으므로 현재 추가 분석은 계획하지 않는다. 진단은 지연 기준을 넘은 비자격 실행이다.
- [ ] `normal100-30m-target-01`은 전역 `RunRecord` 보존을 발견해 약 314초에 중단을 결정한 `INCOMPLETE` 증거로 유지한다. 산출물 elapsed는 318.9초다. 객체 수명 수정 전 수치나 cleanup PASS를 30분 안정성 근거로 사용하지 않는다.
- [ ] 별도 faults에서429, disconnect+같은ID 재시도, worker kill, raw 저장 직후 kill, projection 실패, DB 일시 단절,20% 재접속,느린 SSE 소비를 검증한다. raw가 있으면 projector 복구 때문에 모델을 다시 호출하지 않는다. 첫 HTTP 실패는 후속 성공으로 분모에서 지우지 않는다.
- [ ] FREE_CHAT 12턴 회귀 외에도 장기 통화·선행 계보의 입력 길이를 고정한 시험을 실행하고 턴 수/byte/token을 보고한다. 시험 길이를 제품의 턴 상한으로 만들지 않는다.
- [ ] 데이터 유실·중복·재시도 불일치·복구·과부하 계약 실패는 출시 blocker로 보존한다. 하나의 실패나 RSS 경고가 생겨도 나머지 필수 증거는 계속 수집하되, 그래프·보고서 생성이나 다른 profile의 성공으로 출시 통과를 선언하지 않는다.

- [x] 백엔드 동시 논리 session/message 1,000개의 profile을 15턴/초, 300초, 평가 worker 7개×4슬롯, generation 16슬롯, API runner 4슬롯으로 구현했다. Chat harness `282e6e1`의 전체 Ruff와 capacity suite 366개가 통과했다. API runner 4슬롯과 기존 100명 profile의 2슬롯은 workload가 달라 인과 A/B로 해석하지 않는다.
- [x] `normal1000-v2-01`을 깨끗한 harness `e7596bc`, 제품 API `67c9dc2`/Chat `a8366a4`에서 실행했다. 예정 4,500, 시작 4,411, missed 89, message 4,354/성공 4,251/실패 103이었고 fatal audit로 `report.json`이 없어 **FAIL / integrity audit INCOMPLETE**다. cleanup은 통과했다.
- [x] 복원 snapshot의 추가 정본 감사가 51개 pre-admission 거절을 ID 생성 없이 분류해 COMPLETE/FAIL, unverifiable 0으로 끝났다. binding mismatch 39건, history gap/duplicate 40건, 미완료 end intent 49건, finalization·settlement·종료 run 위반 각 10건, global unfinished 10건과 orphan/unbound Chat run 10개를 확인했다. 원래 report 부재와 history response-content 미검증은 그대로다.
- [x] 원인 분류에서 binding mismatch 39건, history 누락 40건 중 39건과 orphan/unbound run 10개가 `/end` 503 뒤 이미 종료된 call에 message를 보낸 driver 상태 전이·검증 공백임을 확인했다. 이 수치를 자격 실패로 보존하되 모두 서비스 데이터 손상으로 세지 않는다. 정상 opening-first call 1건의 greeting history 유실은 당시 확인된 제품 정합성 blocker였으며, API `aadc44e`의 PostgreSQL 시각 admission과 PG 회귀에서 수정·검증됐다.
- [x] driver는 explicit opening/ready/ending 상태를 사용하고 `/end` HTTP 200과 동일한 양의 정수 `call_id`가 모두 확인된 경우에만 종료한다. 실패하면 pending call을 유지해 추가 message를 막고, 실패 opening을 건너뛰지 않으며 같은 call의 연속 attempt 증거만 재시도한다. call별 attempt 증거와 strict canonical·history 감사를 유지한다.
- [x] API admission은 pair lock 뒤 기존 `INSERT ... RETURNING`에서 PostgreSQL `clock_timestamp()`를 사용한다. 추가 roundtrip·migration 없이 ±6시간 host skew, 다른 session의 오래 열린 트랜잭션, delayed greeting 무손실과 exact replay를 회귀로 검증했다. 핵심 회귀는 RED 1→GREEN 1이고 SQLite 58개도 통과했다.
- [x] `normal1000-v2-02`는 예정 4,500/시작 4,455/missed 45, 실제 14.2766TPS로 기능·지연·전체 FAIL이다. message 4,283/성공 4,271/실패 12, opening/history/end 503은 각각 68/208/36건이고 서버 추가 p95 1,275.012ms다. 최종 cleanup end·history 각 1,000건은 모두 HTTP 200이다.
- [x] 같은 실행의 canonical 감사 accepted 5,571건·미등록 job 0, run/call 1,300/1,300·orphan 0, final credit·cursor 0과 strict telemetry·절대 자원은 통과했다. history 반환 항목 1,922페이지·33,706개는 통과했지만 latest 50 완전성·순서를 검사하지 않았으므로 public-history 전체 자격은 완료하지 않는다.
- [x] harness `282e6e1`에서 provider·assessment 직접 증거와 exact final/latest-page history 검사를 보강했다. FREE 12·fault·overload·reconciliation·FREE 100 재실행 5개와 Ruff·capacity 366개가 통과했으며 기존 report는 다시 쓰지 않았다.
- [ ] bounded history bulk/canonical fetch, lifecycle service 격리, binding 대기 중 scarce stream permit 비점유와 lane·observer 직접 계측을 설계·검증한다. observer 128·stream 100의 실제 점유는 측정되지 않았으므로 포화를 확정하거나 상한만 올리지 않는다.
- [ ] replica-aware harness에서 shared DB의 cross-replica 동일 키 retry·crash를 검증한다. 단순 2배 복제는 DB 73→96/상한 80, permit 48→68/상한 64, 합성 TPM 135M→200M/상한 160M으로 예산을 넘으므로 사용하지 않는다.
- [x] 첫 800개 provider admission의 8턴 cohort에서 output reserve 포함 call당 36,595→39,899 token을 측정했다. 15턴/초=900턴/분의 최대 예약 35.9091M/분과 70% 이용률 필요량 51.2987M TPM을 실행 전 계산 근거로 보존한다.
- [x] probe manifest는 Chat 55M TPM, assessment worker 7개×각 10M TPM, API 10M TPM, fleet 합계 135M/160M TPM, RPM 90,000/100,000, provider concurrency 48/64를 고정한다. profile·환경·fleet 검사가 모두 일치해야 하며 시험 중 결과에 맞춰 바꾸지 않는다. 기존 profile의 Chat 10M TPM은 이 probe에 재사용하지 않는다.
- [x] 첫 100개 synthetic completion token usage 16,018을 합성 계측으로 보존하고 실제 vendor 사용량·quota·비용으로 표현하지 않는다.
- [ ] 8턴보다 긴 FREE 전체 prompt의 길이·내용 다양성은 더 큰 예약을 만들 수 있으므로 실제 provider quota calibration을 별도 수행한다.

### 배포 준비와 한 번의 최종 확인

- [ ] 최종 API/Chat 커밋, 최신 main diff, migration/구 writer·reader 호환표, 역할별 예산, canary·중단 조건·복구 절차를 준비한다. 코드만 검토한 현재 시점에는 원격 실효 상태를 확정하지 않는다.
- [ ] 신규 통화 유입 중단과 기존 통화/실행 작업 drain을 배포 묶음에 포함한다. 구 API가 매번 새 session 키를 쓰고 새 API가 고정 키를 쓰는 구간에서 같은 통화를 양쪽으로 보내지 않는다. 별도 호환 reader 릴리스를 추가하기보다 작은 dev 환경에서는 이 통제된 전환을 기본으로 한다.
- [ ] migration 사전검사/백업→필요한 확장 migration→Chat의 session 원자성·취소 수정 및 커서 조회 호환 확인→새 API/runner 전환→구 assessment worker 신규 claim 중지/drain/모든 구 프로세스 실제0 확인→새 worker 시작 순서를 실제 CI 단계와 맞춘다. API/Chat 양쪽과 worker가 준비된 후 합성 canary를 실행하고 신규 통화를 재개한다. 기존1–5 migration `0010→0011→0012`, 재개 키의 `0013_session_aliases`와 이번 API migration을 누락하지 않는다.
- [ ] 구 코드가 새 스키마에 쓸 수 있어도 새 동작을 이해한다는 뜻은 아니다. 원본·projection이 남으면 호환 API와 새 projector를 계속 유지한다. 새 session/end 상태를 읽지 못하는 구 API로 단순 rollback하지 않고 forward fix 또는 검증된 호환 버전을 사용한다.
- [ ] **모든 자료와 로컬 결과를 준비한 뒤, main push→기존 CI의 dev 배포를 포함하는 최종 원격 변경에 대해 사용자 확인을 한 번 받는다.** 실제 유료 provider 소량 시험을 포함한다면 그 범위와 비용 한도도 이 자료에 넣는다. 원격 실행은 최종 확인 이후에만 한다.

### 추가 고부하 완료 조건

- [ ] `--profile high-100 --check`가 처리량을 계산하고 worker 수만 1개로 줄인 구성은 실행 전에 거부한다.
- [ ] 로컬 profile의 quota는 미확인 합성 수치로 표시하고 실제 provider quota 확인용 gate에서는 실패한다.
- [ ] 초당 20턴 `overload-100`에서 global 24/member 4 DB credit 상한, provider 슬롯, 실행 중 프로세스와 DB 연결 상한을 확인한다.
- [ ] 과부하의 429/503은 지정된 capacity 오류·retryable·Retry-After가 모두 맞을 때만 예상 거절로 구분한다. 실패 총수는 그대로 보존한다.
- [ ] 과부하를 내린 뒤 30초 이내 적체가 해소되고 이어지는 1.5턴/초 복구 구간에 오류가 없다.

## 이번 완료에 포함하지 않는 범위

다음 항목은 현재 로컬 백엔드 구현 단계에는 포함하지 않지만 실제 동시 통화 1,000개 출시 자격에서는 별도로 검증해야 한다.

- 실제 iOS, 무발화 WebRTC 연결, voice-service/gateway의 오디오 자원 검증.
- 실제 provider 품질·과금·quota를 포함한 production 용량 확정.
- 실제 동시 통화 1,000개의 iOS·오디오·gateway·유료 provider·원격 topology 통합 부하. 이번 로컬 백엔드 논리 session/message probe와 구분하지만 출시 자격에서는 반드시 검증한다.
- 새 broker, generation worker 재설계, 일괄적인 분산 permit 도입.

이번 완료는 발견한 결함을 수정하고 명시한 로컬 조건으로 재검증한 상태다. iOS 출시의 모든 품질·용량 검증을 완료한 것으로 표현하지 않는다.

## 계획 검토 기록

- 설계의 일반 확인/필수 장벽은 Task 1, 통화 연결/재시작/동일 키 경합은 Task 2, FREE_CHAT 무정산 종료는 Task 3, 취소 소유권은 Task 4에 연결했다.
- 소스 검토로 추가된 Chat session 경합과 실측한 실패를 구분했다. 취소의 정확한 중단 지점은 실제 재현 후 확정한다.
- Task 5–6에서 요청 분모·누락·다중 worker 계측·자원 상한·유한 drain을 판정에 포함했다. 실제 음성/iOS/provider 검증은 완료 범위에서 분리했다.
- 독립 검토에서 지적한 bind 전 복구, 고정 요청 본문, 오류 횟수 분리, 취소 5초의 시작점, 장시간 회수 기준과 배포 중 구·신 API 혼용을 반영했다.
- 위 계획은 로컬 구현 단계로 진행됐다. Task 1–5는 구현·회귀 검증을 마쳤으며 Task 6의 최종 부하/장시간 시험과 원격 전환 준비는 아래 실행 기록 및 별도 결과 보고서로 판정한다. 원격 상태는 변경하지 않았다.


## 구현 검토에서 추가한 항목

- [x] 기존 유한 run을 재개한 새 요청 키를 `0013_session_aliases`에 영속 저장한다. 응답 유실 후 run이 종료되더라도 같은 키가 다른 run을 만들지 않는지 실제 PG와 메모리에서 검증했다.
- [x] 종료보다 늦게 도착한 첫 pinned opening을 run 잠금 안에서 거부한다. 기존 READY 재생은 유지하며 실제 PG의 RESOLVING/ABANDONED 경합을 검증했다.
- [x] 실제 worker SIGKILL과 수정하지 않은 lease의 자연 만료, 실제 PG backend 연결 종료 시 정리 소유권과 READY 승자를 검증했다.
- [ ] 장시간 시험의 계측 파일은 서비스 예외를 바꾸지 않는 별도 sink에 기록하고 손상·누락을 실패로 처리한다. 최종 계측 후보의 통합 실행을 확인한다.

교체된 Chat `2c52ef6`와 API `67c9dc2`의 target 단기 시험은 역사적 근거로 보존한다. 그 조합은 API 전체 895 passed / 61 optional PG skipped, 실제 PostgreSQL·migration 80 passed / 0 skipped, Chat Ruff·serving canary 43 passed와 일반 2,906 passed / 412 optional PG skipped, Chat fresh PostgreSQL 415 passed / 0 skipped 및 필수 단기 시험 9개를 통과했다. 현재 API `aadc44e`는 실제 PostgreSQL·migration 전체 975 passed / 0 skipped이고 Chat harness `282e6e1`는 제품 `a8366a4`를 유지한 채 Ruff·capacity 366개를 통과했다. normal/high 30분 원본 FAIL과 별도 v2 memory warning 4/7개·blocker 0개를 보존한다. `normal1000-v2-01`은 예정 4,500 중 4,411 시작, missed 89, message 103개 실패와 fatal audit로 **원래 실행 FAIL / report 없음**이다. 복원본 정본 감사도 COMPLETE/FAIL로 오류 168건과 orphan/unbound run 10개를 확정했다. 다수는 invalid driver 흐름이지만 정상 opening-first history 유실 1건은 당시 확인된 제품 blocker였으며 API `aadc44e`에서 수정·검증됐다. 수정 후보의 `normal1000-v2-02`도 실제 14.2766TPS, 요청 오류와 서버 추가 p95 1,275.012ms로 FAIL했다. canonical·inventory 하위 감사가 통과했어도 latest-50 history와 직접 provider·assessment 증거가 없어 전체 자격이 아니다. 일반100 2시간과 실제 iOS·오디오·provider·다중 replica·원격 검증은 실행되지 않았다.

최종 `normal1000-v2-03`은 예정 4,500/시작 4,446/missed 54, 실제 14.28996TPS였고 message·opening·history·end 실패 21·58·198·43건, 서버 추가 p95 1,424.414ms로 **FAIL**했다. 실패 320건은 모두 retryable과 `Retry-After: 1`을 보존했다. strict canonical accepted 5,566건, exact final history 1,000페이지와 inflight 940페이지·총 34,269항목, provider·assessment·telemetry·resource·cleanup은 통과했지만 처리량·availability·지연 실패를 상쇄하지 않는다. 일반 100명 2시간과 독립 soak는 증거가 없으며, v2에서 material memory risk가 확인될 때 조건부 후속 위험 추적으로 수행한다. 실제 iOS·오디오·gateway·provider·다중 replica·원격 검증도 미완료다.
