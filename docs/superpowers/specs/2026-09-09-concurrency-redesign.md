# API·Chat 동시성·확장성 재설계

작성일: 2026-09-09. 상태: 코드 대조를 마친 설계안이다. 이 문서의 새 구조는 아직 구현하거나 부하 검증하지 않았다.

## 1. 결정과 범위

PostgreSQL을 정본으로 유지하고, **짧은 접수 → run 단위 실행 → 영속 결과의 증분 반영**으로 전환한다. API는 call·제품 진행·권한·영속 의도를, Chat은 run·생성·평가·정산을 소유한다. 기존 inline generation을 유지하며 레거시 generation worker를 되살리지 않는다.

초기 100명 제품 검증과 1,000명 확장 검증은 별도 단계다. PG 결제 연동은 범위에 없다. 공개 create 201, opening SSE, 완료된 `/end` 200, FREE_CHAT의 무제한 전체 이력 보존과 현재 전체 문맥 전달 계약을 유지한다. 워커 수나 timeout 증가는 구조 개선의 대체물이 아니다.

산출물은 이 설계, [기준 대조 보고서](../reports/2026-09-09-concurrency-redesign-baseline.md), [Chat 구현 계획](../plans/2026-09-09-concurrency-chat.md), [API 구현 계획](../plans/2026-09-09-concurrency-api.md), [검증·전환 계획](../plans/2026-09-09-concurrency-verification.md)으로 나눈다. 계획은 실행 순서이며 완료 표시가 아니다.

```mermaid
flowchart LR
    Client[iOS] --> API[API call·의도·권한]
    API --> Admission[Chat 짧은 admission]
    Admission --> Run[run 단위 inline 실행]
    Run --> Canon[(정본·receipt 원자 저장)]
    Canon --> Feed[유한 claim·ACK feed]
    Canon --> SSE[정본 receipt SSE]
    Feed --> Apply[API 멱등 반영]
    SSE --> Apply
    Apply --> History[이력 참조·call 완료]
    Apply --> Client
    Recovery[유한 due 복구] --> Canon
```

## 2. 근거와 전제

감사 구현은 Chat `24fb459`(제품 `675e56d`), API `d5c5260`(제품 `4873632`)이다. 원격 main 조회 결과는 Chat `be000200f471a3c7dcd36e5e174dda8b9d247dc4`, API `e06f8674e874c5a52e0af62d3cf4b4afc5cbffa6`이다. 이 문서를 쓰는 worktree HEAD `4b3a84e`에는 감사 구현이 없다. 따라서 현재 폴더에서 곧바로 새 기능을 작성하지 않고, 계획의 통합 단계를 먼저 실행한다.

감사 코드에서 다음 경로를 재확인했다.

| 코드 경로 | 재설계에 반영할 사실 |
|---|---|
| API `ensure_run_for_call()` → `_is_usable()` | 연결된 run에도 원격 GET이 발생한다. 로컬 연결 정보와 Chat의 최종 admission 판정을 사용한다. |
| API `conversation_stream._relay_frames()`의 terminal reconciliation | 정본 재조회가 terminal 전달을 지연시킨다. 정본 receipt를 직접 반영한다. |
| API `finalization_lifecycle.process_if_enabled()` | check가 status·캐릭터·미완료 turn을 다시 읽는다. 정상 결과와 복구 검사를 분리한다. |
| Chat `repository.load_run()`·`create_session()` | 전체 상태 재구성과 과거 run 재구성이 있다. 제어 상태·실행 상태·전사 조회를 분리한다. |
| Chat `lifecycle.accept()` | 전역 admission 잠금 이후 `_advance_locked()`를 실행한다. 접수 커밋 이후로 옮긴다. |
| Chat `0011_assessment_admission.sql` | trigger도 정책 잠금·credit 수 집계를 수행한다. Python 경로만 바꾸어서는 해결되지 않는다. |
| Chat HTTP `_inline_calls` | worker 상한만 있고 waiter 상한·timeout은 없다. 준비 전부터 유한하게 제한한다. |
| Chat `pending_assessment_stats()` | DONE도 입력에 포함된다. 활성 집합으로 제한한다. |

`normal1000-03`은 열린 logical call 1,000개, 활동 actor 300명, 15 TPS, 300초다. 요청 시도 실패 292건, 예정 시작 누락 32건이 있으므로 FAIL을 유지한다. check의 약 747 슬롯·초/4슬롯·300초는 실행 슬롯 시간의 약 62%이며 CPU 사용률이 아니다. 특정 SQL·잠금·DB CPU/I/O가 지연의 주원인이라는 결론은 내리지 않는다. 원본 수치와 집계 방법은 [감사](</Users/johnhuh619/.codex/artifacts/durable-lifecycle-20260909/architecture-audit-20260909.md>)와 [집계 JSON](</Users/johnhuh619/.codex/artifacts/durable-lifecycle-20260909/architecture-audit-evidence.json>)에 보존되어 있다.

## 3. 대안 비교

| 대안 | 효과와 비용 | 선택 |
|---|---|---|
| A. 얇은 조회·짧은 잠금만 적용하고 check 중심 구조를 유지한다. | 변경 위험은 작다. 그러나 정상 메시지마다 추가 확인·복구 작업을 유발하고 replica별 poll도 남는다. | 1차 독립 배포 묶음으로 사용하며 최종 구조로 삼지 않는다. |
| B. PostgreSQL 영속 이벤트와 API 멱등 반영을 추가한다. | 기존 명령·lease·ACK를 재사용한다. 정상 재조회를 제거할 수 있지만 이벤트 유실 방지, 수명, 구·신 호환성 검증이 필요하다. | 추천한다. A를 먼저 검증한 뒤 단계적으로 적용한다. |
| C. 브로커와 외부 실행 플랫폼 또는 DB 교체를 도입한다. | 소비자 분리·전달 기능을 얻지만 DB와 발행의 원자성, 중복 처리, 운영 자원, 복구 경계가 추가된다. 전체 이력 재구성은 그대로 남을 수 있다. | DB 기반 전달의 실제 처리 한계가 측정되거나 독립 소비자가 늘어날 때 재검토한다. |

DB 쓰기와 발행을 따로 수행하지 않고 정본과 outbox를 같은 트랜잭션에 기록한다. 전달은 중복될 수 있으므로 API 반영도 멱등하게 만든다. 이는 [AWS transactional outbox 설명](https://docs.aws.amazon.com/prescriptive-guidance/latest/cloud-design-patterns/transactional-outbox.html)에 근거한 설계 선택이다.

## 4. 소유권과 불변식

| 상태·데이터 | 정본 및 변경 권한 |
|---|---|
| 회원 권한, 캐릭터·단계 UID, call, 다음 단계 | API가 소유한다. Chat 이벤트만으로 미등록 call이나 제품 진행을 만들지 않는다. |
| 세션·종료 요청 | API가 전송 전에 불변 요청·operation ID를 저장한다. 동일 키의 다른 요청은 충돌이다. |
| run admission, generation attempt, transcript, assessment, settlement | Chat이 소유한다. API가 캐시된 상태로 Chat admission을 우회하지 않는다. |
| 이력 표시 순서·call marker·제품 효과 | API가 정본 generation 참조와 원본 시각으로 투영한다. 본문 정본은 Chat에 남는다. |
| 전달 lease·ACK | Chat이 lease를 소유하고 API는 로컬 반영과 ACK 의도를 함께 저장한다. |

핵심 불변식은 다음과 같다.

1. end와 generation admission은 같은 run 경계에서 순서를 결정한다. 먼저 수락된 generation은 종료 cutoff 계산에서 누락되지 않는다.
2. HTTP 연결 해제와 실행 취소는 다르다. 수락 후 작업은 정본 성공 또는 영속 실패·fencing으로 끝나며, observer 해제만으로 예약을 반환하지 않는다.
3. cutoff는 모든 수락 attempt가 terminal 또는 영속 fencing된 뒤 한 번만 고정한다. committed turn을 가진 실패 attempt는 해당 턴을 제외하지 않는다.
4. 평가 raw 결과가 역순으로 완료되어도 연속 projected cursor가 cutoff에 도달해야 정산한다. inference와 projector는 독립 용량이다.
5. 자연 소진은 API에 대한 사실 통지다. 정산은 기존 정책에 따른 API의 명시적 FINALIZE 의도가 있어야 한다.
6. 정본·terminal event는 원자적으로 저장한다. API 효과·중복 방지·ACK 의도 역시 하나의 로컬 트랜잭션에 저장한다.
7. 완료 future/task는 실제 실행 종료 후 registry에서 제거한다. 전체 사용자 이력 보존이 완료 실행 객체 보존을 정당화하지 않는다.

## 5. 상태 전이

아래 이름은 개념 상태다. 기존 wire enum과 달라지는 항목은 새 내부 테이블에만 사용하며, 기존 lifecycle PENDING/WAITING_ASSESSMENT/SUCCEEDED/FAILED는 유지한다.

| 대상 | 전이와 커밋 조건 |
|---|---|
| generation | 미수락 → 수락: idempotency·run admission·예약을 같은 트랜잭션에서 확정한다. 수락 → 실행 → READY 또는 영속 FAILED는 attempt fencing을 요구한다. 재시도는 기존 attempt 규약대로 새 epoch를 사용한다. |
| lifecycle | 미접수 → PENDING: 용량 예약·명령 저장·신규 generation 차단을 원자적으로 확정한다. PENDING은 활성 generation이 있으면 자원을 반환한다. 없으면 cutoff를 고정하고 WAITING_ASSESSMENT로 이동한다. |
| settlement | cursor=cutoff일 때만 결정론적 결과와 SUCCEEDED completion을 함께 저장한다. FREE는 평가 없이 기존 CLOSED 결과로 끝난다. |
| API call | 종료 의도 → Chat 명령 전송 → 결과 대기 → 수락 generation 반영 완료 → 제품 효과·call end marker·ACK 의도 커밋 → 공개 end200을 반환한다. |
| 전달 이벤트 | pending → lease claim → 로컬 반영 → ACK 후 active outbox에서 제거한다. crash는 lease 만료 후 재전달하며, stale token은 ACK·release할 수 없다. |

평가 불가능·영구 오류는 명시적인 운영 복구 대상으로 남긴다. 대기시간 경과를 성공이나 임의 PASS로 바꾸지 않는다. FAILED 명령을 무조건 자동 재생하지 않으며, 수정된 정책·모델이 필요한 복구는 별도 감사 가능한 조작으로 기록한다.

## 6. 조회와 실행 모델 분리

### 6.1 최소 상태

기존 `/lifecycle-status`는 호환성을 위해 그대로 둔다. 내부 v2 상태 모델은 `runId, ownerId, characterUid, chapterUid, stateVersion, admissionClosed, status, turnLimit, usedTurns, assessedThroughTurn, cutoffTurn, contentRef`만 가진다. 단일 SQL snapshot에서 읽으며 transcript·평가 목록·이벤트·전체 content를 로드하지 않는다. 소유자가 다른 run은 존재 여부를 노출하지 않는다.

API는 이미 pin된 call/run/character/stage를 검증하고 정상 generation을 바로 요청한다. 최종 소유자·종료·turn budget 판정은 Chat admission 트랜잭션이 한다. 로컬 상태가 뒤처져도 추가 generation이 잘못 수락되지 않는다. run 미연결·정본 충돌·누락 이벤트 복구에만 얇은 상태 조회를 사용한다. 상태 event에는 version이 있어 역순 전달로 admission을 다시 열지 않는다.

### 6.2 실행 상태와 전사

`RunExecutionState`는 현재 aggregate·cursor·고정 content 참조를 포함하고, 대화·평가·이벤트 전체를 포함하지 않는다. generation 준비는 이 상태와 별도의 `DialogueSource`에서 전체 전사를 읽는다. 커밋은 `expected_state_version`, 정확한 attempt, 신규 dialogue/segments, 바뀐 scalar 상태만 저장한다. assessment projector는 다음 연속 결과와 현재 aggregate를 읽고 증분 적용한다. 기존 deterministic runtime과 동일한 결과인지 shadow 비교한다.

전체 문맥 요청의 읽은 바이트·토큰은 이력 길이에 따라 증가한다. 이 비용을 O(1)이라고 주장하지 않는다. FREE_CHAT의 전체 전사를 페이지 단위로 순서대로 읽어 불필요한 평가·이벤트 hydration과 이중 복사를 줄이되, prompt에서 원문을 누락·요약·절단하지 않는다. SDK가 전체 문자열을 요구하면 그 일시 메모리 비용도 계측한다. 모델의 유한 context 한계를 넘는 경우에는 명시적 오류로 처리하고 제품 결정을 다시 제시한다. 임의 문맥 절단은 이 설계에 포함되지 않는다.

고정 콘텐츠 캐시는 release·character/chapter/generation version ID 조합으로 키를 만든다. 초기 후보는 프로세스당 128개와 총 32MiB 중 먼저 도달하는 상한을 사용하고, 큰 항목은 캐시하지 않는다. 단일 조회에서도 `_header()`·`_persisted()`의 중복 content 조회를 없앤다. 캐시는 권한이나 상태 정본이 아니다.

### 6.3 세션 선택

새 `session_heads`는 `(user_id, character_uid)`별 활성 run, 최신 계보 tail, version만 저장한다. 챕터별 성공 predecessor는 `(user_id, character_uid, chapter_uid, release_id)` 인덱스로 찾는다. 이름이 비슷한 API 제품 진행 데이터를 Chat에 복제하지 않는다. 이 정보는 기존 session planner의 선택을 빠르게 하는 내부 참조다.

owner pair를 잠그고 head·필요한 predecessor metadata만 확인한 뒤 새 run·alias·head를 함께 기록한다. 전체 과거 run이나 transcript를 잠그지 않는다. 초기 backfill은 기존 planner가 선택하는 run·lineage·resume 결과와 전수 대조한다. 여러 활성 run이 있는 기존 이상 데이터는 임의 선택하지 않고 이관 대상으로 표시한다. 기존 자동 FREE close 시점에 수락 generation이 남아 있으면 기존 종료 장벽을 거쳐 닫고 다음 세션을 진행한다.

전사 계보는 immutable predecessor 참조로 유지한다. 전체 문맥 로드는 세션 선택 트랜잭션 밖에서 수행하고 pin된 version·lineage 경계를 사용한다. 세션 선택의 메타데이터 비용과 실제 전체 전사 읽기 비용을 따로 보고한다.

## 7. 짧고 원자적인 admission과 잠금

### 7.1 lifecycle

1차 변경은 기존 aggregate → run 순서와 재검증을 유지하면서 `_advance_locked()`를 접수 트랜잭션에서 제거한다. 소유자·command 충돌 검사 후 capacity를 예약하고 명령을 저장해 커밋한다. worker가 별도 트랜잭션에서 진행한다. 접수 후 신호가 사라져도 indexed due query가 명령을 찾는다.

전체 미ACK COUNT 대신 `capacity_counters(scope PRIMARY KEY, used, hard_limit, version)`의 `lifecycle` 한 행을 조건부 UPDATE한다. 명령과 예약의 unique 참조를 같은 트랜잭션에 저장한다. 기존 상한 10,000을 유지한다. 정확한 ACK 처리에서 최초 ACK일 때만 감소한다. 실패·미ACK는 예약을 유지한다. rollback은 증가와 명령을 함께 취소한다.

```sql
UPDATE runtime.capacity_counters
SET used = used + 1
WHERE scope = 'lifecycle' AND used < hard_limit
RETURNING used;
-- 행이 없으면 신규 접수를 거절한다. 명령 INSERT와 같은 트랜잭션이다.
```

전역 카운터를 잡은 뒤 run·generation·content·외부 자원을 기다리지 않는다. 카운터는 트랜잭션 마지막 단계에서 잠그며 그 뒤에는 예약/명령 INSERT와 commit만 한다. claim은 짧게 커밋한 뒤 실행하며, command lease를 잡고 run을 기다리는 역방향 잠금을 만들지 않는다. 기존 명령 replay는 run을 추가로 잠그지 않고 반환한다.

### 7.2 assessment

기존 정책 행은 설정 version의 정본으로 남기고, credit 집계를 전역·회원 카운터로 바꾼다. admission은 generation job → aggregate가 필요하면 aggregate → run → 기존 credit → 전역 capacity → 회원 capacity 순서로 처리한다. 여러 회원을 다루는 회수 batch는 한 credit씩 커밋한다. global/member 상한 중 하나라도 부족하면 전체 예약 트랜잭션을 rollback한다. 설정 변경도 같은 전역 capacity 경계를 사용해 version을 직렬화한다.

`RESERVED → ASSESSMENT`는 새 용량을 추가하지 않는다. `RESERVED/ASSESSMENT → RELEASED`의 최초 전이만 카운터를 감소시킨다. generation 실패는 정확한 job·attempt와 미커밋 조건이 일치할 때만 반환한다. assessment credit는 contiguous projection 또는 적법한 abandon 처리까지 유지한다. lease 시간만으로 committed assessment credit를 회수하지 않는다.

실제 준비와 모델 실행 전에 admission을 커밋한다. 기존 SQL trigger와 Python 검사에서 중복 집계가 생기지 않도록 **DB 함수 한 곳**이 예약 변경을 소유하도록 바꾼다. 구 writer가 남아 있는 동안 trigger를 제거하지 않는다. 이미 수락한 작업을 저장할 때는 새 상한으로 거절하지 않고 capacity debt로 기록해 신규 admission만 멈춘다.

짧은 단일 카운터도 직렬화 지점이다. 우선 보유시간과 처리량을 측정한다. 부족할 때만 replica가 고정 개수 토큰을 임대하는 대안을 검토하며, 분할로 인한 용량 유휴·crash 회수·엄격한 총량 보장을 별도 검증한다.

### 7.3 공통 금지와 복구

run을 보유한 채 generation-job 잠금을 새로 얻지 않는다. 실제 생성 writer의 job-first 순서를 유지한다. lifecycle worker는 활성 generation 존재를 확인할 뿐 job을 잠그지 않는다. projector의 다음 평가 결과는 run 직렬화 후 검증하며, 긴 inference 중에는 run/aggregate를 잡지 않는다. API의 기존 pair → call → intent → run 순서를 유지한다.

claim·ACK·capacity 반환은 같은 reservation/event를 두 번 처리해도 값이 음수가 되지 않아야 한다. 실제 DB deadlock 시험에 모든 trigger 경로를 포함한다. SQL lock timeout과 statement timeout은 영속 재시도로 이어지며 성공으로 바꾸지 않는다. [PostgreSQL 잠금 문서](https://www.postgresql.org/docs/17/explicit-locking.html)에 따라 행·transaction advisory 잠금의 보유 범위를 commit까지로 계산한다.

## 8. 영속 결과 전달과 API 반영

### 8.1 이벤트 계약

기존 lifecycle completion v1은 유지한다. generation 성공·실패와 run 상태 변화에는 새 내부 `run-events` feed를 사용한다. 브로커와 callback URL은 추가하지 않는다.

`RunEventV1`의 공통 필드는 `eventId, eventKind, schemaVersion=1, ownerId, runId, characterUid, chapterUid, stateVersion, committedAt, digest`다. generation receipt는 `jobId, attempt, turnNo, terminalEventId, outcome, canonicalResultRef, segmentCount`를 가진다. 실패는 공개 가능한 errorCode·retryable·committedTurnNo를 가진다. 상태 사실은 최소 상태의 전체 scalar 값을 가진다. 대사·요청 본문은 포함하지 않는다. digest는 sorted-key compact UTF-8 JSON으로 계산한다.

`eventKind`는 `GENERATION_TERMINAL` 또는 `RUN_STATE`다. eventId·terminalEventId는 불변 식별자 문자열이고 attempt·stateVersion·turnNo·segmentCount는 음수가 아닌 정수다. timestamp는 UTC RFC3339로 전달한다. generation outcome은 READY/FAILED다. 정본이 없는 실패의 canonicalResultRef는 null이며, committedTurnNo가 있는 실패는 실제 commit된 정본 참조도 제공해야 한다. digest 계산에서는 digest 자체와 claim token/deadline을 제외한다.

generation 정본·terminal event와 delivery 행을 **같은 commit**에 만든다. projector는 cursor 변경과 상태 event를 같은 commit에 만든다. 고유 제약은 generation의 `(job_id, attempt, terminal_event_id)`와 상태의 `(run_id, state_version, event_kind)`다. 이 이벤트는 문서상 신규 계약이며 기존 SSE 필드와 혼동하지 않는다.

receipt의 `canonicalResultRef`는 정확한 owner/run/job/attempt/terminalEventId를 가리킨다. API는 한 turn의 이력 참조·원본 시각·수락 결과를 직접 기록한다. 기존 public history hydration은 canonical batch로 본문을 읽는다. 이벤트에 모든 segment를 넣어 크기 제한을 넘기지 않는다. segment별 행이 필요한 기존 모델은 receipt의 개수·정확한 정본 참조를 바탕으로 bounded batch manifest 조회를 한 번 수행한다. 이 경우 해당 조회를 정상 경로 비용으로 기록하며, “추가 GET 0” 완료 조건은 manifest 직접 반영이 가능한 경로에만 적용한다.

### 8.2 전송

새 endpoint는 `POST /internal/run-events:claim`, `:ack`, `:release`다. 내부 token을 필수로 검증한다. claim은 최대 20개·전체 384KiB·항목 16KiB이고 lease는 기존 completion과 같은 120초다. ACK/release는 event ID·claim token·schema version·digest를 요구한다. 성공 ACK 재전송은 compact tombstone으로 확인한다. release의 최소 지연은 1초이며 API가 저장한 next_due보다 이르게 반복 claim하지 않도록 제한된 retry 시각을 함께 전달한다.

신규 release의 retry 시각은 Chat DB 시각 기준 1~60초 범위로 제한한다. API는 같은 범위로 next_due를 저장한다. 더 긴 운영 지연은 정상 retry와 분리된 격리 상태로 표시한다. 클라이언트 시계 차이 때문에 lease를 만료시키지 않으며 만료·claim 유효성은 Chat DB 시각으로 판단한다.

전역 증가 ID를 소비 완료 high-water로 사용하지 않는다. 각 미ACK 이벤트를 lease로 claim하므로 나중에 commit한 낮은 ID도 누락되지 않는다. NOTIFY는 최적화 신호만 보낸다. 신호 소실·중복에 관계없이 due query로 회복한다. payload에는 식별자나 본문을 넣지 않고 소비자는 인증된 claim API를 이용한다. [PostgreSQL NOTIFY 문서](https://www.postgresql.org/docs/17/sql-notify.html)의 transaction 전달 특성을 고려한 선택이다.

### 8.3 순서·중복·terminal

이벤트는 모든 run을 전역 순서로 처리하지 않는다. generation별 정본 receipt는 독립 멱등 반영한다. 상태 event는 완전한 scalar snapshot이므로 낮은 stateVersion은 상태를 되돌리지 않으며, 빠진 중간 버전을 단순 counter 증가로 복원하지 않는다. turn 반영 완료 cursor는 모든 필요한 참조가 존재하는 연속 구간까지만 증가한다. terminal failure도 수락 원장에 기록하여 영원히 pending으로 남지 않게 한다.

SSE는 정본 commit 후의 동일 receipt를 내부 metadata로 전달한다. API는 feed와 SSE에서 같은 `apply_run_event()`를 호출한다. 로컬 트랜잭션이 성공한 후 기존 public terminal을 전달한다. feed와 경쟁해도 효과는 한 번이다. 로컬 반영 실패 시 영속 feed가 복구하며 현재 계약에서 허용하는 스트림 오류·재시도 동작을 유지한다. 정본 조회가 없는 성공 경로에서도 원본 시각·history 정합성을 유지해야 한다.

completion이 generation event보다 먼저 오면 call을 완료하지 않는다. completion을 영속 defer하고 누락된 정확한 generation 참조만 batch 복구한다. 해당 결과가 반영된 뒤 제품 효과와 ACK를 커밋한다. 사용자 `/end` 관찰자는 자원 상한 안에서 이 상태를 기다리며 worker 실행 슬롯을 붙잡지 않는다.

unknown owner/run/command·다른 digest는 효과 없이 격리한다. 격리된 미ACK는 삭제하지 않고 capacity를 소비하며 경고한다. 필요하면 운영자가 정본을 대조해 재전달하고, 잘못된 데이터를 성공 ACK로 덮지 않는다.

### 8.4 정상 경로와 복구 경로

정상 turn 등록·accepted 때마다 check 작업을 만들지 않는다. 대신 API 수락 원장에 해당 turn의 복구 due를 한 번 설정하고 receipt 반영으로 해제한다. SSE/이벤트가 끊긴 turn, 만료된 lease, 진행 누락만 bounded batch로 재조회한다. history GET은 읽기 전 reconciliation을 수행하지 않으며 이미 반영된 참조를 읽는다. terminal 성공 응답을 받은 turn은 이미 로컬 반영되므로 즉시 history 조회에서 빠지지 않아야 한다.

기존 lifecycle 4개 슬롯은 session/end/completion 중심으로 사용한다. 복구는 같은 총 DB 예산 안에서 별도 유한 몫으로 제한하고, ACK·completion에 최소 진행 기회를 보장한다. API 프로세스마다 모든 worker를 자동 복제하지 않고 HTTP 역할과 control 역할을 설정으로 분리한다. 프로세스 분리 자체를 성능 개선으로 판정하지 않는다.

## 9. 자원 상한과 실행 수명

| 경계 | 규칙 |
|---|---|
| HTTP·준비 전 | Chat `_inline_calls`의 초기 waiter 후보는 8개·250ms이며 worker 수는 기존 값이다. body size와 observer 총량도 제한한다. 수락 전 초과는 기존 capacity 오류로 반환한다. |
| 수락된 generation | DB 예약과 프로세스 실행 상한을 함께 유지한다. 동일 run의 새 turn은 현재 순서 계약에 따라 대기 또는 충돌하며 무한 큐에 넣지 않는다. |
| 모델 | 모델 호출 전부터 SDK 종료 확인까지 provider permit을 보유한다. timeout·취소만으로 종료를 확정하지 않는다. |
| 준비·commit | DB executor별 running/waiting·timeout을 명시한다. 모델 실행 중 DB 연결을 보유하지 않는다. |
| 출력 | bounded buffer와 느린 observer 해제 기한을 둔다. 정본 READY 후 출력 replay는 generation 실행 permit과 분리한다. observer가 사라져도 정본은 남는다. |
| cleanup | 실제 provider/thread 종료가 불확실하면 permit을 보유한다. 별도 cleanup 상한을 넘으면 신규 admission을 닫고 기존 작업을 drain한다. |
| feed·복구 | batch 20, 유한 concurrency, indexed due query를 사용한다. 복구 예약과 신규 수락 예산을 구분해 과부하 중에도 완료·ACK가 진행되게 한다. |

모든 큐에 실행 수·waiter 수·최고 나이·거절 수·실제 보유시간을 기록한다. 8개/250ms·캐시 크기는 설계 초기값이며 성능 통과 증거가 아니다. 기존 동일 예산 비교에서는 fleet DB 73/80(관리 여유 포함), provider 48/64라는 계획 총량을 늘리지 않는다. startup 검사는 replica·surge·drain 중 중복 프로세스·listener 연결까지 합산한다.

generation feed의 영속 미ACK 공간도 admission 때 예약해야 한다. `generation_delivery` capacity를 별도로 두고 초기 cap은 10,000 receipts로 한다. attempt당 terminal receipt 한 자리를 미리 확보하고 성공·실패 중 하나만 사용한다. run 상태 통지는 run당 현재 미전달 snapshot 한 자리로 합칠 수 있으나, 이미 claim한 snapshot은 불변으로 유지하고 successor를 원자적으로 기록한다. 그 두 자리까지 예약한다. 완료 시 outbox 부족으로 수락 작업의 commit을 거절하는 구현은 금지한다. 저장 장애는 재시도와 fencing으로 처리하며 작업을 성공 처리하지 않는다.

## 10. 운영 데이터와 보존 데이터 수명

| 데이터 | 수명과 정리 조건 |
|---|---|
| transcript·canonical result·세션 계보 | 전체 제품 이력과 함께 유지한다. FREE 턴 상한·임의 TTL을 두지 않는다. |
| 활성 generation·assessment scheduling 행 | 미완료·미반영 상태만 hot query에 포함한다. DONE은 정본 참조를 남긴 뒤 cold 영역으로 옮긴다. |
| 미ACK 이벤트·completion | ACK 전에는 삭제하지 않는다. 수·바이트·최고 나이를 관측하고 신규 admission에 역압을 건다. |
| ACK한 payload | 기존 lifecycle 규칙대로 compact한다. 새 feed도 ACK와 active 제거·예약 반환을 원자적으로 처리한다. |
| 멱등 tombstone | ID·fingerprint·version·digest·canonical 참조를 run/result와 함께 보존한다. 활성 큐 스캔에는 포함하지 않는다. 늦은 retry는 같은 결과를 반환한다. |
| Python task/future·decoded result | 실제 실행 종료 callback/finally에서 즉시 참조를 제거한다. idle loop 마지막 event 변수도 비운다. |

영속 tombstone 총량은 사용자 이력과 함께 늘 수 있다. 이것을 유한 메모리 큐와 혼동하지 않는다. archive도 무제한 무료 저장소가 아니므로 저장 바이트·인덱스 크기·백업/복원 시간을 용량 계획에 넣는다. FK·canonical 조회·late retry를 보존하는 cold 이동을 사용하며, 단순 DONE DELETE는 금지한다.

정리 작업은 초기 batch 200개, 한 batch 최대 1초 트랜잭션을 목표로 하고 짧게 commit한다. 먼저 partial index와 active-only stats를 적용한 뒤 실제 계획을 보고 물리 분리를 진행한다. 소유권·본문·멱등 참조를 검증하기 전에는 원본을 삭제하지 않는다.

## 11. 적용 순서·전환·롤백

1. 최신 main과 감사 구현을 격리 사본에 통합하고 기존 정합성 기준을 재현한다. Chat main의 schema snapshot 정리를 살리면서 lifecycle 0014와 batch 테스트를 복원한다.
2. 최소 조회·중복 content 제거·준비 전 유한 대기·lifecycle 접수/실행 분리를 먼저 적용한다. 공개 계약과 기존 event 경로는 유지한다.
3. session head·증분 execution state·active stats를 shadow 계산해 기존 결과와 대조한다. backfill은 keyset batch와 재시작 cursor를 사용한다.
4. 새 예약 counter·outbox·API receipt 저장을 additive migration으로 추가한다. 모든 호환 writer/consumer를 배치한 뒤 dual-write를 켠다. 이 단계에서는 기존 reconciliation이 기준 경로다.
5. 기존 결과와 receipt의 owner·attempt·시각·digest·history·cutoff를 대조한 후 새 API 반영을 켠다. 정상 check·terminal GET·history 전 reconciliation을 제거한다.
6. 동등성·정합성·동일 예산 성능이 통과하면 hot/cold 이동과 독립 역할 배치를 적용하고 replica 실험을 한다.

backfill 중 online writer는 동일 트랜잭션에서 신·구 표현을 갱신한다. counter 초기화는 신규 admission을 잠깐 닫고 기존 수락 작업을 drain한 뒤 정확한 예약 수를 저장한다. 허용 상한을 이미 넘은 경우 debt로 시작해 신규 수락만 막는다. 정책 trigger 교체 중 구 writer가 새 예약을 우회하지 못하게 capability/version gate를 둔다.

롤백은 신규 기능 admission flag를 끄되 이미 수락한 command/event의 실행·소비·ACK를 유지한다. 새 타입을 모르는 구 바이너리로 되돌리지 않고 직전 호환 바이너리로 되돌린다. counters·outbox에 미완료가 있으면 schema downgrade를 차단한다. dual-write divergence가 있으면 새 admission을 멈추고 정본을 대조한다. rollback으로 과거 결과나 tombstone을 삭제하지 않는다.

원격 push·CI 실행·배포·Terraform 변경은 여기서 수행하지 않는다. 실제 변경·검증·drain/rollback 절차가 준비된 뒤 사용자 최종 확인을 한 번 받는다.

## 12. 출시 판정과 미확인 위험

모든 수락 결과 유실·중복 효과·잘못된 owner/attempt·cutoff·cursor·stale ACK·미회수 완료 객체는 출시 차단 사유다. 정상 부하 실패·예정 시작 누락 0과 요청별 server-added p95 ≤250ms라는 기존 기준을 유지한다. overload의 의도적 거절 성공은 정상 용량 PASS로 사용하지 않는다.

100명은 high100 조건과 장시간·장애·실제 iOS 통합을 통과해야 제한 출시 후보가 된다. 1,000명은 기존 logical 1,000/active 300/15 TPS 회귀에 더해 active 1,000/50 TPS 후보와 실제 음성 연결·발화·시작/종료 부하를 별도 검증해야 한다. 50 TPS는 1인당 20초에 한 번이라는 가정이며 확정 제품 수요가 아니다.

`/end` 202로 조기 반환하는 대안은 채택하지 않는다. 도입하려면 iOS에 정산 대기 화면·재접속 조회·다음 통화 차단·실패 표시 계약을 추가해야 한다. 현재 설계는 이 제품 결정을 요구하지 않는다.

미확인 위험은 실제 SQL/lock 병목 비율, full-context의 provider 한계, session planner의 모든 계보 선택 동등성, 원격 multi-replica·provider quota, 실제 iOS/음성 연결, 장기간 RSS다. 구 API ADR-0003에는 통화를 WebRTC가 아닌 영상 재생으로 설명하는 역사 문구가 있다. 이를 현재 음성 연결 검증의 근거로 쓰지 않으며 실제 gateway/iOS 계약을 출시 검증에서 확인한다.
