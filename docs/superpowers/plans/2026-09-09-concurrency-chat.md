# Chat Concurrency Redesign Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox syntax. 이 문서는 실행 승인을 다시 묻기 위한 문서가 아니며, 기존 사용자 승인 범위에서 로컬 구현을 진행한다.

**Goal:** Chat의 요청당 제어 비용과 전역 잠금 범위를 줄이고 영속 결과를 유한 자원으로 전달한다.

**Architecture:** PostgreSQL·inline generation을 유지한다. 최소 상태·전사·실행 상태를 분리하고, 수락·run 실행·전달을 별도 트랜잭션으로 나눈다.

**Tech Stack:** Python, FastAPI, SQLAlchemy, PostgreSQL, pytest, uv를 사용한다.

**Spec:** [재설계](../specs/2026-09-09-concurrency-redesign.md)를 따른다.

## Global Constraints

- 공개 create201/openingSSE/end200과 FREE_CHAT의 전체 이력·전체 문맥 계약을 유지한다.
- 레거시 generation worker를 되살리지 않는다.
- 원격 push·CI·배포·Terraform은 구체적인 검증 결과 후 사용자 최종 확인을 한 번 받는다.
- 수락 generation의 종료 장벽, 연속 평가 cursor, 멱등 반영과 ACK를 유지한다.
- 먼저 [검증 계획 V0](2026-09-09-concurrency-verification.md)의 격리 통합 기준을 준비한다.

아래 새 파일·함수·테스트는 **구현할 인터페이스**이며 현재 존재한다고 가정하지 않는다. `src/relationship_quest_chat/`를 `src/`로 줄여 표기한다. 각 묶음은 실패 테스트 → 최소 구현 → 대상 회귀 → diff 검토 → 해당 묶음만 commit 순으로 끝낸다.

## C1. 준비 전 유한 대기와 lifecycle 접수 분리

**Files:** `src/adapters/http/app.py`, `src/config.py`, `src/adapters/storage/postgres/lifecycle.py`를 수정한다. `tests/test_lifecycle_commands_postgres.py`, `tests/test_lifecycle_commands_http.py`에 회귀를 추가하고 `tests/test_inline_preparation_capacity.py`를 만든다.

**Interfaces:** 기존 `BoundedCallRunner(max_workers, max_waiters, wait_timeout)`와 `accept(command)->LifecycleCommandStatus`를 유지한다. accept는 새 명령을 PENDING으로 저장하고 진행은 `run_ready()`만 소유한다.

- [ ] `max_workers=1, max_waiters=2, wait_timeout=0.05`인 runner에서 첫 작업을 event로 막고 두 waiter를 만든 뒤 네 번째 호출이 즉시 capacity 오류가 되는 테스트를 작성한다. waiter cancel 후 waiting 수가 복구되고, 실행 future는 observer cancel 뒤에도 실제 종료까지 남았다가 0이 되는지 검사한다.
- [ ] real-PG 테스트에서 `_advance_locked`가 호출되면 실패하도록 교체하고 accept가 성공하는지 검사한다. 별도 store의 `run_ready()`가 같은 operation을 완료하는지 검사한다. 기존 코드에서는 첫 검사가 실패해야 한다.
- [ ] 설정에 inline DB waiter 8·timeout 0.25초를 추가하고 기존 worker 수를 유지한다. accept의 inline advance를 제거하며 기존 due query와 wakeup을 사용한다.
- [ ] 신규 접수 응답을 잃은 뒤 같은 키 재요청, end/admission 동시 실행, provider 활동 중 accept, process 재생성 후 완료, 10,000 cap에서 replay 성공을 검증한다.
- [ ] 아래 대상 테스트를 실행하고 단독 commit한다.

```bash
uv run pytest tests/test_inline_preparation_capacity.py tests/test_lifecycle_commands_postgres.py tests/test_lifecycle_commands_http.py -q
git diff --check
```

## C2. 최소 상태와 콘텐츠 중복 읽기 제거

**Files:** `src/adapters/storage/postgres/run_control_read.py`, `src/domain/run_control.py`를 만든다. `repository.py`, `adapters/content/aggregate_repository.py`, `application/run_query.py`, `adapters/http/app.py`를 수정한다. `tests/test_run_control_postgres.py`를 만든다.

**Interfaces:** `read_run_control(run_id: str, user_id: str) -> RunControlState`는 spec §6.1의 scalar 필드만 반환한다. 기존 lifecycle-status 응답에는 필드를 추가하지 않는다. versioned 내부 read와 receipt에만 새 필드를 사용한다.

- [ ] 동일 run의 전사를 10/100/1,000턴으로 늘린 synthetic fixture에서 상태 read의 SELECT 수가 1이며 결과와 읽은 row 수가 동일한 테스트를 작성한다. 다른 owner는 unknown, FREE remainingTurns는 null이어야 한다.
- [ ] SQL listener로 transcript·assessment/events·content payload table 접근 시 실패시킨다. projector와 read를 동시에 실행해 서로 다른 version의 cursor/aggregate가 섞이지 않는지 검사한다.
- [ ] 현재 필드만 JOIN하는 단일 SELECT를 구현하고 `_header`/`_persisted`에서 이미 가져온 content를 전달하도록 중복 조회를 제거한다. content cache는 spec의 entry·byte cap과 version key를 사용한다.
- [ ] release 변경, cache miss, 큰 content 미캐시, owner mismatch를 검사하고 다음 명령으로 검증한다.

```bash
uv run pytest tests/test_run_control_postgres.py tests/test_aggregate_content_repository.py tests/test_lifecycle_commands_http.py -q
git diff --check
```

## C3. 세션 head와 계보 metadata

**Files:** 새 `src/adapters/storage/postgres/session_heads.py`, `src/domain/session_selection.py`, `tests/test_session_heads_postgres.py`를 만든다. `repository.py:create_session`, `application/journey.py`와 additive migration을 수정한다. migration 번호는 통합 후 head 다음 값을 사용하고 이미 적용된 0014는 편집하지 않는다.

**Interfaces:** `SessionSelection`은 `active_run_id, lineage_tail_id, eligible_predecessor_ids, version`을 가진다. `select_session(conn, owner, character_uid, chapter_uid, release_id)->SessionSelection`은 본문을 읽지 않는다. `create_session`의 외부 idempotency 규약은 유지한다.

- [ ] 과거 통화 0/10/100/1,000개, PASS/FAIL, FREE, 명시 predecessor, 잘못된 owner/character, 같은 key resume를 조합해 기존 planner와 선택 결과를 대조한다. 계보의 원문 hash와 순서까지 비교한다.
- [ ] 같은 owner의 동시 create 두 개가 하나의 적법한 선택만 만드는 real-PG 시험을 작성한다. 다른 owner는 서로 진행해야 한다. FREE 종료 직전 수락 generation을 넣어 cutoff 누락을 검출한다.
- [ ] indexed metadata 선택, head CAS, alias·run·head 원자 기록을 구현한다. 전체 전사 로드는 트랜잭션 밖으로 옮긴다. 초기 head 미구축 계정은 기존 경로를 유지하면서 shadow 결과를 기록한다.
- [ ] keyset backfill을 중간에 종료·재시작하고 누락·중복이 없는지 확인한다. 여러 active run fixture는 자동 정리하지 않고 불일치로 반환한다.
- [ ] 검증 후 feature flag는 꺼둔 상태로 commit한다.

```bash
uv run pytest tests/test_session_heads_postgres.py tests/test_session_opening_repository.py tests/test_cross_chapter_carryover.py -q
git diff --check
```

## C4. 실행 상태·증분 저장·projector

**Files:** 새 `src/domain/run_execution.py`, `src/adapters/storage/postgres/run_execution.py`, `src/adapters/storage/postgres/dialogue_source.py`, `tests/test_run_execution_postgres.py`를 만든다. `application/inline_generation.py`, `application/assessment_input.py`, `repository.py`의 commit/projection 경로와 port를 수정한다.

**Interfaces:** `load_execution(run_id,user_id)->RunExecutionState`, `read_dialogue_pages(run_id,through_turn,page_size=100)`, `commit_turn(job_id,attempt,expected_version,dialogue_delta)->CommittedGeneration`를 만든다. `CommittedGeneration`은 기존 sentence events·output_ready와 새 receipt 생성에 필요한 immutable ref를 반환한다. provider 호출은 이 메서드들 내부에서 하지 않는다.

- [ ] 같은 시작 snapshot과 assessment 입력을 기존 runtime과 새 경로에 넣어 transcript·axes·reason·cursor·settlement를 대조한다. `n+1` raw 완료 후 `n` raw 완료 순서에서도 cursor gap을 건너뛰지 않아야 한다.
- [ ] 오래된 stateVersion/attempt가 commit을 거절하고 현재 attempt만 성공하는 PG 테스트를 작성한다. committed turn의 retry는 중복 transcript를 만들면 안 된다.
- [ ] scalar aggregate와 신규 행만 쓰는 구현을 추가한다. 전체 prompt history는 별도 source에서 순서대로 읽고 기존 prompt bytes와 비교한다. 모델 문맥을 줄여 통과시키지 않는다.
- [ ] 실행 제어 read와 prompt read의 SQL·bytes·직렬화 시간을 별도 계측한다. gate chapter와 1,000턴 FREE fixture 모두 검증한다.

```bash
uv run pytest tests/test_run_execution_postgres.py tests/test_inline_connection_loss_postgres.py tests/test_assessment_durable_worker.py tests/test_cross_chapter_carryover.py -q
git diff --check
```

## C5. 용량 카운터와 활성 운영 집합

**Files:** 새 `src/adapters/storage/postgres/capacity_accounting.py`, `tests/test_capacity_counters_postgres.py`, additive migration을 만든다. `repository.py`, `lifecycle.py`, `schema.py`, assessment admission DB 함수·trigger를 교체한다. 과거 migration SQL은 편집하지 않는다.

**Interfaces:** `reserve(conn,scope,identity,member_id=None)->Reservation`, `release(conn,reservation_id,expected_state)->bool`을 DB 함수에 연결한다. 모든 DB 변경은 caller transaction에 참여한다. `Reservation`은 scope·identity·state·policy version을 포함한다.

- [ ] cap=1에 20개 동시 신규 접수를 보내 정확히 1개만 예약되는 시험을 작성한다. 동일 키 20회는 한 예약이어야 한다. member cap, global cap, rollback, ACK 중복, FAILED 반복 release도 검사한다.
- [ ] generation commit 후 projection 전 crash에서 credit가 살아 있는지, stale generation failure가 새 attempt credit를 반환하지 못하는지 검사한다. policy 축소 때 debt를 기록하고 신규만 거절하는지 확인한다.
- [ ] spec §7의 잠금 순서와 최초 상태 전이에만 증가/감소하는 DB 함수를 구현한다. legacy trigger·직접 commit 경로도 같은 함수를 사용한다.
- [ ] DONE 0/10만/100만 행에서 active stats가 동일 active set만 읽도록 partial index·query를 바꾼다. EXPLAIN과 결과 동등성을 함께 저장한다.
- [ ] admission pause·drain·backfill·counter 재계산을 시험하고 아래 검증 후 commit한다.

```bash
uv run pytest tests/test_capacity_counters_postgres.py tests/test_lifecycle_commands_postgres.py -q
git diff --check
```

## C6. 영속 receipt와 feed

**Files:** 새 `src/domain/run_event.py`, `src/adapters/storage/postgres/run_events.py`, `src/adapters/http/run_events.py`, `tests/test_run_events_postgres.py`, `tests/test_run_events_http.py`와 migration을 만든다. generation commit/fail, projector, inline SSE, schema·설정을 수정한다.

**Interfaces:** `RunEventV1`은 spec §8.1을 그대로 따른다. `claim(limit)->tuple[ClaimedRunEvent,...]`, `ack(refs)->tuple[str,...]`, `release(refs,retry_at)->tuple[str,...]`를 제공한다. `ClaimedRunEvent`는 event·claimToken·claimUntil을 포함한다.

- [ ] 정본 commit 직전 rollback이면 outbox도 0개, commit 직후 process loss이면 새 consumer가 정확한 이벤트를 읽는 테스트를 작성한다.
- [ ] 두 claimer, 오래된 token ACK, ACK 응답 소실, 늦게 commit한 낮은 ID, 잘못된 owner/digest, 16KiB 초과, backlog cap을 검사한다. claim된 상태 snapshot을 덮어쓰지 않고 successor를 생성하는지 검사한다.
- [ ] generation admission 시 terminal 공간을 예약하고 정본·event를 함께 저장한다. 수락 후 backlog 포화라도 예약한 terminal은 기록되어야 한다. 미수락 요청만 거절한다.
- [ ] authenticated feed·정확한 ACK/release·SSE receipt를 구현한다. API A2가 준비되기 전 새 receipt 소비 flag는 켜지 않는다.
- [ ] ACK 후 active payload·예약을 제거하고 tombstone replay가 정본과 일치하는지 확인한다.

```bash
uv run pytest tests/test_run_events_postgres.py tests/test_run_events_http.py tests/test_lifecycle_commands_postgres.py tests/test_canonical_generation_batch_http.py -q
git diff --check
```

## C7. permit 단계 분리와 정리 수명

**Files:** `application/inline_generation.py`, HTTP bounded runner·stream hub·설정을 수정하고 `tests/test_generation_stage_capacity.py`를 만든다.

**Interfaces:** 수락 작업 owner는 기존 inline 객체다. 모델 permit·DB permit·output observer·cleanup 상태를 분리하되 실제 실행 종료 전 반환하지 않는다. 결과 replay가 새 generation을 시작하지 않는다.

- [ ] 느린 provider, 막힌 commit, 느린 TCP reader를 각각 독립 주입한다. 어느 단계의 permit이 보유되어야 하는지 assert하고 fleet 상한 초과를 검출한다.
- [ ] 모델 close 확인 후 정본 commit과 bounded output이 각자 진행하도록 분리한다. close 불확실성은 provider permit을 유지하고 신규 admission을 제한한다.
- [ ] observer 취소·shutdown 뒤 retained future/task·last event 참조가 실제 종료 후 0인지 검사한다. 3회 동일 코드 soak는 V3에서 실행한다.

```bash
uv run pytest tests/test_generation_stage_capacity.py tests/test_pipeline_stream_close.py tests/test_inline_connection_loss_postgres.py -q
git diff --check
```

## 완료 조건

C1·C2는 첫 독립 개선 묶음이다. C3·C4는 과거 이력 비용을, C5·C6는 예약·전달 구조를, C7은 실제 자원 점유를 바꾼다. 각 묶음의 테스트 통과와 전체 출시 판정은 별개로 기록한다. 제품·test·schema pin이 확정된 후 [검증 계획](2026-09-09-concurrency-verification.md)을 실행한다.
