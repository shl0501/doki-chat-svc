# Chat Concurrency Redesign Implementation Plan

> 실행 상태(2026-09-10): [통합 상태와 최신 검증 근거](../reports/2026-09-10-concurrency-integration-status.md)를 따른다. 아래 체크리스트는 전체 gate 기준이며, 구현 일부가 통합됐다는 이유로 미실행 부하·출시 검증을 완료로 표시하지 않는다.


> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox syntax. 이 문서는 실행 승인을 다시 묻기 위한 문서가 아니며, 기존 사용자 승인 범위에서 로컬 구현을 진행한다.

**Goal:** SSE 소비 속도·연결 해제와 무관하게 수락된 생성·lease·정본 저장을 진행하고, 전달 자원은 유한하게 격리한다.

**Architecture:** 기존 inline 생성 로직을 프로세스 소유 실행 작업으로 옮기고 SSE는 bounded subscription으로 제공한다. PostgreSQL·attempt fencing을 유지하며 영속 generation 큐 worker는 도입하지 않는다.

**Tech Stack:** Python, FastAPI, SQLAlchemy, PostgreSQL, pytest, uv를 사용한다.

**Spec:** [재설계](../specs/2026-09-09-concurrency-redesign.md)를 따른다.

## Global Constraints

- 공개 create201/openingSSE/end200과 FREE_CHAT의 전체 이력·전체 문맥 계약을 유지한다.
- 레거시 generation worker를 되살리지 않는다.
- 원격 push·CI·배포·Terraform은 구체적인 검증 결과 후 사용자 최종 확인을 한 번 받는다.
- 수락 generation의 종료 장벽, 연속 평가 cursor, 멱등 반영과 ACK를 유지한다.
- 먼저 [검증 계획 V0](2026-09-09-concurrency-verification.md)의 격리 통합 기준을 준비한다.

아래 새 파일·함수·테스트는 **구현할 인터페이스**이며 현재 존재한다고 가정하지 않는다. `src/relationship_quest_chat/`를 `src/`로 줄여 표기한다. 각 묶음은 실패 테스트 → 최소 구현 → 대상 회귀 → diff 검토 → 해당 묶음만 commit 순으로 끝낸다.

## v2 실행 순서

V0 → V-CAP·V-BP 기준 계측 → C1 → **C7(첫 구조 변경)** + API A0 → C5·C6 + API A2·A3 → C2·API A1·A4 → C3·C4 → API A5·A6·Chat C8·전체 검증 순으로 진행한다. C 번호는 기존 문서 참조를 보존하며 번호순 실행을 뜻하지 않는다. C2의 read-only 개선은 독립적으로 앞당길 수 있다. C7은 C6 없이 기존 영속 accepted/result를 이용해 검증 가능해야 한다.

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

## C7. 프로세스 소유 실행과 SSE 구독 분리: 첫 구조 변경

**Files:** 새 `src/application/generation_execution_owner.py`, `src/application/generation_subscription.py`, `tests/test_generation_execution_owner.py`, `tests/test_generation_subscription.py`, `tests/test_generation_owner_postgres.py`를 만든다. `application/inline_generation.py`, `adapters/http/app.py`, 기존 stream response·hub·설정·shutdown을 수정한다. 정확한 response 클래스는 import를 따라 확인한다.

**Interfaces:** `GenerationExecutionOwner.start(admitted)->ExecutionHandle`은 이미 확보한 실행 자리와 `(job_id,attempt)`로 한 producer를 등록한다. `subscribe(identity,cursor)->GenerationSubscription`은 producer를 시작하지 않는다. `offer(frame)->bool`은 await 없이 byte/count cap을 검사하고 실패하면 그 구독만 분리한다. `detach(reason)`는 실행 취소 권한이 없다. `drain(deadline)`은 새 접수를 닫고 실제 진행 작업을 정리한다.

`ExecutionHandle`은 identity와 정본 완료 관찰용 future를 가진다. 이 future를 observer가 기다릴 때 cancellation을 전파하지 않는다. 완료된 handle은 registry에서 제거하고 replay는 DB에서 읽는다. `finished`는 정본 terminal 확인·cleanup·registry 제거 후 resolve하므로 완료 관찰과 반환 순서가 일치해야 한다. renewal task는 execution에 속하고 subscriber writer와 무관하다. 한 producer의 예외가 전체 실행 owner 그룹을 취소하지 않도록 예외를 task별로 회수한다.

- [ ] 기존 생성기를 첫 accepted 또는 draft에서 멈추는 테스트로 소비 의존성을 재현한다. observer의 다음 `anext()` 없이 provider·정본 작업이 어디까지 진행되는지 기록한다. 새 테스트의 성공을 기존 코드의 성공으로 보고하지 않는다.
- [ ] 프로세스 소유 producer를 구현한 후 아래 행위 oracle을 시험한다. `admitted_job`, `owner`, `repository`는 실제 admission·소유권을 사용하는 새 테스트 fixture로 만든다.

```python
import asyncio

async def test_detach_does_not_cancel_accepted_execution(owner, admitted_job, repository):
    execution = owner.start(admitted_job)
    observer = owner.subscribe(execution.identity, cursor=None)
    observer.detach(reason="client_disconnected")
    terminal = await asyncio.wait_for(asyncio.shield(execution.finished), timeout=2)
    assert terminal.outcome == "READY"
    assert repository.canonical_count(execution.identity) == 1
    assert owner.active_count == 0
```

- [ ] 위 경계 테스트는 admission commit 전, commit 후 owner 등록 전, owner 등록 후 accepted 전송 전의 세 지점을 다룬다. request 취소와 process SIGKILL을 각각 주입한다. 살아 있는 handoff는 계속되고 process 소실은 lease fencing으로 추적 가능한 실패가 되어야 한다.
- [ ] provider iterator 소비를 owner로 옮기고 draft `yield`를 non-blocking `offer()`로 대체한다. producer의 await graph에 socket send·subscriber queue put·subscriber drain·API ACK가 없음을 검토한다.
- [ ] byte/count/age 초과·write timeout은 구독을 닫고 producer를 유지하도록 구현한다. 동일 job 구독 2개 중 하나만 느릴 때 다른 구독이 계속 받는지 검사한다. draft delta를 중간만 삭제하지 않는다.
- [ ] lease 갱신을 독립 실행 task로 옮기고 send가 lease 기간보다 오래 막혀도 갱신이 계속되는지 확인한다. DB 갱신 불능·실제 모델 timeout은 별도 실패·fencing 경로로 시험한다.
- [ ] 같은 immutable key로 재연결하면 같은 producer/정본만 읽는지 검사한다. 다른 replica의 정본 replay, 오래된 cursor·다른 owner·다른 attempt 거절을 포함한다.
- [ ] `SDK_CLOSED`, `CANONICAL_TERMINAL`, `EXECUTION_RELEASED`, `OBSERVER_DETACHED`를 별도 계측한다. terminal이 구독에 도착하기 전 실행 자리가 반환될 수 있고, 실제 SDK 미종료 때는 provider 자리가 반환되지 않아야 한다.
- [ ] shutdown은 신규 admission을 닫고 handoff·producer·renewal·cleanup을 drain한다. deadline 초과 시 영속 상태를 남겨 복구하며 성공으로 표시하지 않는다. 완료 exception/future·queue·frame·handle 참조가 제거되는지 검사한다.
- [ ] 연결 해제 이후 음성 dispatch의 기존 channel/TTL 규약을 검증한다. end 이후 잘못된 재생이나 중복 TTS가 생기면 통과시키지 않는다.

```bash
uv run pytest tests/test_generation_execution_owner.py tests/test_generation_subscription.py tests/test_generation_owner_postgres.py tests/test_pipeline_stream_close.py tests/test_inline_connection_loss_postgres.py -q
git diff --check
```

## C8. Chat replica별 실행·관찰·provider 총량

**Files:** `src/config.py`, `src/application/generation_execution_owner.py`, `src/adapters/http/app.py`, `docs/deployment/provider-budgets.md`, 새 `tests/test_generation_replica_budget.py`를 수정한다. HTTP pool·DB pool 생성 위치를 함께 대조한다.

**Interfaces:** replica budget은 `replicas, workers_per_replica, surge, execution_slots, observer_slots, db_pool, provider_slots, queue_bytes`를 입력으로 받는다. 실제 process별 cap과 fleet 합계를 보고한다. generation은 접수 프로세스 소유 모델을 유지하고 새 worker queue를 도입하지 않는다.

- [ ] 같은 replica 내 worker 1/2/4개에서 공유 CPU/RSS·DB·provider 제약을 측정한다. per-process 1개 결과를 단순 곱해 용량으로 쓰지 않는다.
- [ ] Chat HTTP replica를 늘릴 때 실행 owner cap·provider cap도 늘어난다는 사실을 budget test로 고정한다. 동일 총량 비교에서는 각 process 할당을 재분배하고, 정수 최소 pool 때문에 불가능하면 해당 topology를 불가로 보고한다.
- [ ] 관찰자만 많은 idle/heartbeat 부하와 실제 generation 혼합 부하를 분리한다. 추가 observer가 generation 슬롯을 예약하지 않는지, 정본 tail/replay가 DB 연결을 장기 점유하지 않는지 확인한다.
- [ ] 다른 replica 재연결·동일 attempt concurrent 관찰·원 producer replica 소실에서 새 모델 호출 중복이 없고 lease/fencing 복구가 일어나는지 시험한다. live draft의 다른 replica fanout을 새 보장으로 추가하지 않는다.
- [ ] surge와 drain 중 수락된 실행이 남아 있을 때 총 provider 상한을 계산한다. pod readiness off를 실제 provider 종료 증명으로 사용하지 않는다.

```bash
uv run pytest tests/test_generation_replica_budget.py tests/test_generation_owner_postgres.py tests/test_generation_subscription.py -q
git diff --check
```

## 완료 조건

C7의 실행 독립성·V-BP 역압 격리와 V-CAP의 목표 연결 수용량은 함께 필요한 핵심 gate다. C1·C2의 조회/입장 개선만으로 이를 통과했다고 보고하지 않는다. C3·C4의 이력 비용, C5·C6의 예약·전달, API 통합과 최종 출시 gate는 별도로 기록한다. 수락 후 disconnect가 더 이상 generation 실패를 뜻하지 않는다는 iOS 동작 검증 전 새 flag를 켜지 않는다.
