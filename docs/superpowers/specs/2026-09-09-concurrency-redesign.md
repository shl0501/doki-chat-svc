# API·Chat 동시성·확장성 재설계

작성일: 2026-09-09. 개정: v3, 실행·전달 수명 분리와 프로세스·fleet 수용량 설계를 함께 다룬다. 상태: 코드 대조를 마친 설계안이다. 이 문서의 새 구조는 아직 구현하거나 부하 검증하지 않았다.

## 1. 결정과 범위

**수락한 작업의 실행·정본 확정·사용자 전달을 독립된 수명으로 관리한다.** PostgreSQL을 정본으로 유지하고, 짧은 접수 후 Chat 프로세스가 소유한 유한 실행 작업이 생성을 완료한다. SSE는 그 작업의 구독자이며 생성 루프를 구동하거나 취소할 권한이 없다. API는 call·제품 진행·권한·영속 의도를, Chat은 run·생성·평가·정산을 소유한다.

기존 inline 생성 알고리즘·정본·attempt fencing은 재사용하지만, **HTTP 응답 iterator가 생성 실행을 소유하는 구조는 변경한다.** 새 실행 작업은 접수 프로세스에서 즉시 시작하며 영속 generation 대기열을 소비하는 레거시 worker를 도입하지 않는다. 외부 worker 플랫폼·브로커 도입은 별도 대안이다.

초기 100명 제품 검증과 1,000명 확장 검증은 별도 단계다. PG 결제 연동은 범위에 없다. 공개 create 201, opening SSE, 완료된 `/end` 200, FREE_CHAT의 무제한 전체 이력 보존과 현재 전체 문맥 전달 계약을 유지한다. 워커 수나 timeout 증가는 구조 개선의 대체물이 아니다.

산출물은 이 설계, [기준 대조 보고서](../reports/2026-09-09-concurrency-redesign-baseline.md), [Chat 구현 계획](../plans/2026-09-09-concurrency-chat.md), [API 구현 계획](../plans/2026-09-09-concurrency-api.md), [검증·전환 계획](../plans/2026-09-09-concurrency-verification.md)으로 나눈다. 계획은 실행 순서이며 완료 표시가 아니다.

```mermaid
flowchart TD
    Client[iOS 명령] --> API[API 영속 turn·call 의도]
    API --> Admission[Chat 짧은 admission·실행 자리 예약]
    Admission --> Owner[Chat 프로세스 소유 실행 작업]
    Owner --> Provider[모델·독립 lease 갱신]
    Provider --> Commit[정본·terminal receipt 원자 확정]
    Owner -. 대기 없는 draft 게시 .-> Hub[유한 구독 버퍼]
    Commit --> Feed[영속 feed·ACK]
    Commit -. 결과 참조 알림 .-> Hub
    Feed --> Apply[API 멱등 반영]
    Hub --> Relay[API 유한 relay]
    Relay --> IOS[iOS SSE 관찰자]
    Apply --> End[history·end 완료]
    Replay[인증된 정본 재조회] --> Commit
```

### 1.1 새 문제 정의와 성공 조건

문제는 두 축으로 정의한다. **프로세스별 수용 상한과 연결 분산·증설 계획이 목표 부하를 감당하는지 검증되지 않았고, 요청이 오래 자리를 점유하는 실행 구조가 용량 부족을 악화할 수 있다.** 설정 상한 도달은 실제 CPU·메모리 포화와 다르다. SSE 수명 분리만 완료하거나 프로세스 수만 늘려 전체 문제를 해결했다고 보고하지 않는다.

현재 구조는 생성 실행·결과 확정·사용자 전달의 수명이 긴밀하게 연결되어 있다. DB 처리, 느린 수신자, 연결 중단과 정리 지연이 실행 자원 점유를 늘리고 다른 통화의 대기로 전파될 수 있다. 반복 상태 조회와 넓은 잠금 범위는 이를 증폭시킨다.

확인된 구조는 terminal 전 reconciliation, 출력까지 포함하는 generation permit, `InlineGenerationSession.events()`의 종료 시 `aclose()`, `_events()`가 draft를 yield한 뒤 다음 소비를 기다리는 구조다. lease 갱신도 이 생성 iterator의 heartbeat 분기에 있다. 실제 TCP 역압이 어느 단계까지 도달했는지, 기존 FAIL에서 차지한 비율은 미확인이다. 느린 SSE가 반드시 모든 generation을 직렬화한다는 주장은 하지 않는다.

성공 조건은 같은 생성 부하에서 일부 수신자가 느리거나 사라져도 정상 사용자의 생성 처리량·지연이 유지되고, 수락된 정본 확정이 SSE 읽기에 의존하지 않는 것이다. 동시에 전체 메모리·출력 버퍼·실행 작업 수가 유한해야 한다. DB·모델 자체의 지연은 해당 자원에 역압을 걸어 제한하며 제거 가능한 지연으로 가장하지 않는다.


## 2. 근거와 전제

감사 구현은 Chat `24fb459`(제품 `675e56d`), API `d5c5260`(제품 `4873632`)이다. 원격 main 조회 결과는 Chat `be000200f471a3c7dcd36e5e174dda8b9d247dc4`, API `e06f8674e874c5a52e0af62d3cf4b4afc5cbffa6`이다. 최초 문서 작성 당시 worktree의 제품 기준 `4b3a84e`에는 감사 구현이 없다. 이후 문서 commit도 제품 기준을 바꾸지 않는다. 따라서 현재 폴더에서 곧바로 새 기능을 작성하지 않고, 계획의 통합 단계를 먼저 실행한다.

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

### 2.1 연결 상한의 코드 근거

감사 API `app/config.py` 기본값은 스트림 request-owner 100, binding waiter 32, stream HTTP connections 120, 종료 observer 128이다. `StreamCapacity`는 프로세스 로컬이며 준비 요청이 stream으로 승격될 때도 request-owner 자리를 유지한다. 따라서 100은 실제 송신 중인 SSE만 세는 값이 아니다. 종료 observer는 별도 자원이다. 이 값들을 OS·Python·SSE의 기술적 한계라고 표현하지 않는다.

기존 시험의 실제 환경 설정은 이 기본값과 별도로 manifest에서 확인한다. API 한도 거절 271건에는 준비·관찰자 제한이 함께 들어 있으므로 모두 SSE 연결 초과로 합산하지 않는다. 어떤 cap이 언제 찼고 무엇이 점유했는지 process별 gauge와 rejection reason으로 구분한다.

## 3. 대안 비교

| 대안 | 효과와 비용 | 선택 |
|---|---|---|
| A. 현재 iterator에 timeout·버퍼만 추가한다. | 일부 느린 연결을 끊을 수 있지만 생성 진행·lease 갱신·request 취소가 여전히 소비자 수명에 묶인다. | 최종 구조로 채택하지 않는다. |
| B. 프로세스 소유 생성 실행과 bounded SSE 구독을 분리하고 정본 feed로 반영한다. | 기존 생성 알고리즘·DB·재시도 계약을 재사용한다. 구독자 없이도 실행되며 crash·수락 직후 handoff·buffer overflow를 새로 검증해야 한다. | 추천한다. 실행 수명 분리를 첫 구조 변경으로 적용한다. |
| C. 영속 작업 큐와 별도 generation 실행 서비스를 도입한다. | 실행 배치·독립 확장이 가능하지만 queue 지연·소유권 이전·중복 모델 호출·배포/복구 복잡도가 늘어난다. | 요청 분리만으로 필요성이 입증되지는 않았다. 레거시 worker는 복원하지 않는다. |

SSE·WebSocket 등 전송 형식을 바꾸어도 producer가 socket write를 기다리면 같은 결합이 남는다. 우선 전달 경계에서 느린 관찰자를 분리한다. full run hydration·전역 잠금·반복 check 개선은 이 실행 모델을 지원하는 다음 묶음이다.

정본과 outbox는 같은 트랜잭션에 기록하고 API는 중복 전달을 멱등 반영한다. [AWS transactional outbox 설명](https://docs.aws.amazon.com/prescriptive-guidance/latest/cloud-design-patterns/transactional-outbox.html)을 따른다. 실행 작업은 강한 참조로 관리하고 완료 때 제거하며 예외를 회수한다. [Python task 문서](https://docs.python.org/3/library/asyncio-task.html#creating-tasks)의 수명 관리 원칙을 적용한다. 단순 `create_task()` 호출만으로 설계가 충족되지는 않는다.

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
2. HTTP 연결 해제는 구독만 해제한다. 수락 후 생성은 구독자가 0명이어도 정본 성공 또는 실제 실행 오류·영속 fencing까지 진행한다. observer 해제로 producer를 취소하거나 실행 예약을 반환하지 않는다.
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

SSE 구독 경로는 정본 commit 후의 동일 receipt를 내부 metadata로 전달한다. producer는 이 전달이나 API 반영을 기다리지 않는다. API는 feed와 SSE에서 같은 `apply_run_event()`를 호출한다. 로컬 트랜잭션이 성공한 후 기존 public terminal을 전달한다. feed와 경쟁해도 효과는 한 번이다. 로컬 반영 실패 시 영속 feed가 복구하며 현재 계약에서 허용하는 스트림 오류·재시도 동작을 유지한다. 정본 조회가 없는 성공 경로에서도 원본 시각·history 정합성을 유지해야 한다.

completion이 generation event보다 먼저 오면 call을 완료하지 않는다. completion을 영속 defer하고 누락된 정확한 generation 참조만 batch 복구한다. 해당 결과가 반영된 뒤 제품 효과와 ACK를 커밋한다. 사용자 `/end` 관찰자는 자원 상한 안에서 이 상태를 기다리며 worker 실행 슬롯을 붙잡지 않는다.

unknown owner/run/command·다른 digest는 효과 없이 격리한다. 격리된 미ACK는 삭제하지 않고 capacity를 소비하며 경고한다. 필요하면 운영자가 정본을 대조해 재전달하고, 잘못된 데이터를 성공 ACK로 덮지 않는다.

### 8.4 정상 경로와 복구 경로

정상 turn 등록·accepted 때마다 check 작업을 만들지 않는다. 대신 API 수락 원장에 해당 turn의 복구 due를 한 번 설정하고 receipt 반영으로 해제한다. 영속 이벤트 지연이 정해진 복구 due를 넘은 turn, 만료된 lease, 진행 누락만 bounded batch로 재조회한다. SSE disconnect 자체는 생성 실패나 즉시 복구 storm의 근거가 아니다. history GET은 읽기 전 reconciliation을 수행하지 않으며 이미 반영된 참조를 읽는다. terminal 성공 응답을 받은 turn은 이미 로컬 반영되므로 즉시 history 조회에서 빠지지 않아야 한다.

기존 lifecycle 4개 슬롯은 session/end/completion 중심으로 사용한다. 복구는 같은 총 DB 예산 안에서 별도 유한 몫으로 제한하고, ACK·completion에 최소 진행 기회를 보장한다. API 프로세스마다 모든 worker를 자동 복제하지 않고 HTTP 역할과 control 역할을 설정으로 분리한다. 프로세스 분리 자체를 성능 개선으로 판정하지 않는다.

## 9. 실행·전달 수명과 역압 경계

### 9.1 실행 소유권과 수락의 원자성

`GenerationExecutionOwner`를 Chat app lifespan이 소유한다. 키는 `(job_id, attempt)`이며 수락 전에 실행 자리와 정본/terminal 전달 예약을 확보한다. generation coroutine은 request task의 자식 취소 범위나 SSE iterator 안에서 실행하지 않는다. 한 job의 여러 구독자가 새 producer를 만들 수 없다.

접수 순서는 유한 pre-admission 자리 확보 → 영속 job·attempt·run admission·결과 공간 예약 commit → owner registry에 producer 등록·시작 → accepted 응답이다. admission commit부터 owner 등록까지는 request 취소로 중단되지 않는 추적된 handoff 작업이 소유한다. request가 사라져도 결과를 확인하고 등록 또는 영속 실패로 끝낸다. ACK나 SSE flush를 기다리지 않는다. handoff task 수도 실행 예약 총량 안에 포함한다.

commit 직후 process crash로 producer가 시작되지 않으면 영속 lease 회수가 정확한 attempt를 fencing하고 retryable 실패로 정리한다. 임의로 모델 호출을 자동 재생하지 않는다. 기존 target-attempt 재시도로 새 실행을 시작한다. 수락은 반드시 성공한다는 뜻이 아니며, 결과나 추적 가능한 실패가 남는다는 뜻이다. 프로세스가 살아 있는 단순 observer disconnect는 실패 사유가 아니다.

### 9.2 모델·lease·commit

producer만 provider iterator를 소비한다. provider 읽기 사이의 draft 게시에는 `await socket.send`나 `await queue.put`이 없다. 구독 버퍼 `offer()`는 즉시 반환하고, 넘친 구독자를 분리한다. generation 진행·독립 lease 갱신·commit은 subscriber drain 여부를 읽지 않는다.

lease 갱신은 실행 owner의 독립된 timer task로 관리하고 job/attempt당 하나만 둔다. 갱신 주기는 lease 기간의 1/3 이하로 하고 DB 실행 대기도 갱신 여유 안에서 끝나도록 검사한다. DB executor에는 renewal·commit·cleanup의 유한 진행 몫을 예약한다. 모델·역압 동안 lease가 만료되지 않아야 하며, 실제 갱신 불능이면 새 commit은 fencing 검사로 차단한다. prompt 구성처럼 event loop를 오래 점유하는 CPU 작업도 측정하고 필요하면 유한 executor로 이동한다.

모델 permit은 실제 SDK 종료 확인까지 보유한다. SDK 종료가 불확실하면 새 provider 호출을 추가하지 않는다. 실행 owner 자리는 정본 terminal 확인과 실제 cleanup 종료까지 보유한다. **READY 후 느린 SSE가 남아 있다는 이유로 실행 자리를 유지하지 않는다.** lease 만료는 실제 원격 provider 종료 증명이 아니므로, 재시도에 앞서 기존 provider timeout·격리 규칙과 fleet budget을 적용한다.

DB 장애로 commit이 불확실하면 같은 job/attempt 정본을 확인한다. 유한 재시도와 기존 fencing을 사용하며 새 모델 호출로 대체하지 않는다. DB/모델의 역압은 admission을 줄이는 정상 보호 경로로 남는다.

### 9.3 실시간 구독과 정본 replay

accepted·정본 sentence·terminal은 기존 durable event ID로 복구할 수 있다. draft는 미확정 임시 표현이며 full transcript와 다르다. 구독자가 없으면 draft 전달 사본은 만들지 않는다. 이미 시작된 구독의 delta 중간만 조용히 버리지 않는다. 큐가 넘치면 그 연결을 닫고, 재연결은 정확한 durable cursor와 정본 결과로 복구한다. 임시 draft를 지우고 정본을 표시하는 기존 reset/terminal 동작을 iOS에서 검증한다.

기본 후보는 구독당 **32 frames 또는 64KiB 중 먼저 도달하는 한도**, 가장 오래된 미전달 frame **10초**, 개별 socket write **5초**다. 이 값은 합격 수치가 아니라 최초 시험 설정이다. 최대 frame이 64KiB를 넘는 기존 합법 payload는 잘라 보내지 않고 정본 조회·호환 프레이밍 검증으로 처리한다. 기존 API max-frame 규약과 동등성을 확인하기 전 flag를 켜지 않는다.

producer는 terminal event가 구독 큐에 들어갔는지를 성공 기준으로 삼지 않는다. 큐 초과·socket 중단이어도 정본과 feed가 결과를 보존한다. heartbeat도 output 작업이며 lease 갱신을 대신하지 않는다. 초과한 구독자를 닫을 때 generation의 `aclose()`를 호출하지 않는다.

재연결 시 cursor는 owner/run/job/attempt로 검증한다. 아직 실행 중이면 같은 작업의 durable accepted 사실을 재생하고 이후 구독하며 새 모델 호출을 만들지 않는다. 다른 Chat replica에 도착해 live draft를 제공할 수 없으면 정본 event tail만 유한 batch로 제공한다. 전체 fleet에 draft fanout을 추가하지 않는다. 정본 tail poll은 observer 전용 DB/HTTP budget 안에서 합치고 제한한다. 프로세스별 같은 job 구독은 하나의 tail 조회를 공유한다. terminal 이후 observer는 정본 저장소에서 replay하며 완료 owner 객체를 보존하지 않는다.

### 9.4 API relay와 제품 반영

API upstream pump와 downstream writer를 유한 observer task group으로 나눈다. upstream을 읽고 protocol 검증한 frame을 bounded queue에 넣되 큐 초과 시 양쪽 관찰 연결만 닫는다. Chat producer는 계속 실행한다. 이 task group은 request 종료 때 정리해도 되지만 Chat 실행 owner는 이 그룹에 속하지 않는다.

API의 generation receipt 반영은 feed가 독립적으로 수행한다. 정상 SSE fast path도 같은 `apply_run_event()`를 사용할 수 있으나 bounded DB 대기만 허용한다. 반영이 지연되면 public terminal 성공을 먼저 보내지 않고 해당 observer를 종료해 재조회로 복구한다. 그 대기가 Chat generation permit을 보유시키면 안 된다. ACK는 API 반영 commit의 확인이며 iOS가 마지막 byte를 받았다는 확인이 아니다.

`/end`는 기존처럼 수락 generation·평가·API 제품 효과 반영을 기다린다. 클라이언트가 모든 SSE byte를 읽는 것은 종료 장벽에 포함하지 않는다. end observer가 끊겨도 영속 종료 의도는 계속 실행된다. 재접속한 iOS는 동일 의도의 완료 상태를 확인한다.

### 9.5 연결 중단 의미와 취소

이번 추천은 **수락 후 transport disconnect를 generation 취소로 사용하지 않는다는 동작 변경**을 포함한다. 공개 endpoint·SSE event shape·end200은 유지하지만 기존 `CLIENT_DISCONNECTED` 실패 처리와는 다르다. 불필요한 추가 모델 비용은 이미 수락한 최대 한 작업과 기존 provider deadline으로 제한한다. 명시적인 사용자 생성 취소 endpoint는 이번 범위에 추가하지 않는다.

iOS가 연결 중단을 실패로 추정해 새 message ID로 재전송한다면 중복 사용자 턴이 생길 수 있다. 같은 immutable key·target attempt·정본 조회를 사용하도록 실제 iOS 계약을 검증해야 한다. 검증되지 않으면 새 동작 활성화를 차단한다. `/end`로 이미 수락한 generation을 버리지 않는 기존 장벽은 유지한다.

음성 dispatch는 별도 자원·채널 수명이다. SSE disconnect만으로 음성 채널의 생존을 추정하지 않는다. 기존 voice channel·TTL·중복 방지 규약을 대조하고 end 이후 잘못된 재생이 없는지 검증한다. 본 설계는 이미 종료된 음성 채널에 계속 송신할 권한을 추가하지 않는다.

### 9.6 총량과 완료 수명

| 자원 | 상한·반환 조건 |
|---|---|
| 준비 전 DB | 기존 workers와 초기 waiters 8·250ms를 사용한다. 수락 전 초과는 capacity 오류다. |
| handoff·실행 owner | 기존 generation 실행 cap 안에서 합산한다. 완료·예외를 회수하고 실제 종료 callback에서 제거한다. |
| provider | 모델 실행부터 SDK 종료 확인까지 보유한다. 불확실성은 기존 격리·drain 규칙을 적용한다. |
| 구독 queue | 구독당 32 frames/64KiB, job당 최대 2개 관찰자를 초기 후보로 둔다. 초기 process queue byte cap은 hop별 8MiB로 두고 기존 observer 수 상한과 함께 적용한다. 초과 구독만 거절한다. |
| API pump/writer | 구독 수에 비례하는 고정 2개 task와 queue를 포함해 budget을 계산한다. 종료 시 upstream·queue·task를 회수한다. |
| fleet 연결 | API–Chat과 API–iOS socket·FD·HTTP pool·kernel buffer·listener·surge를 각각 계산한다. 1,000 logical call을 1,000 상시 SSE로 간주하지 않는다. |
| 영속 feed | claim 최대 20, 이벤트 16KiB, batch 384KiB와 유한 concurrency를 사용한다. 미ACK를 삭제해 공간을 만들지 않는다. |

메모리 상한식은 `실행 cap × 실행당 최대 사용량 + 구독 cap × (queue byte cap + frame/HTTP overhead) + cache cap + control budget`이다. 전체 prompt의 일시 메모리는 실행당 사용량에 포함하며 FREE 이력을 자르지 않는다. 1,000개 동시 구독이면 64KiB queue만 각 hop에서 약 62.5MiB이므로 총량을 먼저 계산한다. Python 객체·socket buffer는 그 밖의 비용이며 RSS 실측이 필요하다. 기존 observer 128 등 한도를 조용히 올려 동일 예산 개선이라고 보고하지 않는다.

동일 예산 비교는 fleet DB 73/80·provider 48/64 계획 총량을 늘리지 않는다. 실제 1,000 SSE 목표의 observer/FD/memory 예산 증설은 별도 실험으로 표시한다. 모든 큐에 bytes·count·oldest_age·detach_reason, 모든 실행에 subscriber_count와 무관한 진행 시각을 기록한다.

generation feed의 미ACK 공간은 admission 때 별도로 예약한다. 초기 `generation_delivery` cap은 10,000 receipts이며 attempt당 terminal 한 자리를 확보한다. run 상태는 claim된 불변 snapshot과 최신 successor 두 자리까지 예약한다. ACK 때 정확히 한 번 반환한다. 완료 시 outbox 부족으로 이미 수락한 정본 commit을 거절하지 않는다.

### 9.7 프로세스 수용량과 fleet 확장

수명 격리와 **독립적인 필수 설계 축**이다. 비동기 SSE에 세션당 전용 thread가 필요하다고 가정하지 않는다. 반대로 async라는 이유로 무제한 연결을 수락하지 않는다. [Uvicorn concurrency 설정](https://www.uvicorn.org/settings/#resource-limits)·애플리케이션 cap·HTTP pool·OS FD·CPU·RSS를 각각 측정한다.

**수요 단위를 분리한다.** `logical_calls`, `active_sse_observers`, `generation_in_flight`, `new_generations_per_second`, `opening_requests_per_second`, `end_observers`, `reconnects_per_second`를 따로 기록한다. 한 통화가 메시지마다 SSE를 여는 현재 경로에서는 logical call 1,000개가 상시 SSE 1,000개를 뜻하지 않는다. 별도로 SSE 1,000개를 실제 동시에 여는 시험도 수행한다.

안정 구간 평균 동시 SSE의 초기 추정은 `stream 시작률 × 평균 stream 점유시간`으로 계산한다. 예를 들어 50 starts/s·평균 2초면 평균 약 100개지만, 이는 계획 예시이며 burst·tail·재연결 용량을 보장하지 않는다. 평균 대신 p95를 곱해 p95 동시성을 구하지 않는다. 실제 overlap 시계열의 최대값·분포와 synchronized opening/end를 측정한다.

**프로세스별 측정:** 한 프로세스에서 연결 25/50/100/200/400/800/1,000개를 단계적으로 시험한다. 애플리케이션 cap을 유지하는 시험과 disposable 환경에서 cap·FD·pool을 명시적으로 조정하는 기술 한계 시험을 분리한다. 조정한 자원과 이전 cap에서의 거절을 보존한다. idle/heartbeat, 실제 속도 streaming, 정상 모델 혼합을 별도 수행하며 idle SSE 결과를 생성 용량으로 사용하지 않는다.

`C_validated`는 해당 코드·worker 수·CPU/memory 제한·출력률·모델 부하·이력 크기에서 모든 gate를 통과한 최대 연결 수다. 하나의 보편적 숫자가 아니다. 초기 운영 후보 `C_operating=floor(0.7*C_validated)`로 30% 여유를 두되 그 운용점도 검증한다. 동일 pod 안 P개 worker의 CPU/RSS·pool 경쟁을 측정하기 전 1-worker 결과를 P배하지 않는다. 각 프로세스 cap과 pod 총량 cap을 함께 사용한다.

**fleet 산정:** replica R, replica당 검증한 worker P, process 운용 cap C, 실제 분산 편차 계수 k(최대 점유/평균, 최소 1)를 기록한다. 한 replica 손실에도 목표 연결 S를 수용할 필요조건은 `(R-1)*P*C/k >= S`다. 실제 불균형·공유 자원 때문에 이 식만으로 통과를 선언하지 않는다. 최초에는 replica 하나 손실을 검증하고 rollout surge/drain 중 남는 최소 용량으로 다시 계산한다. 숫자는 V-CAP 측정 후 정하며 지금 임의 replica 수를 확정하지 않는다.

**분산과 재접속:** 기존 장기 연결은 scale-out으로 새 replica에 자동 이동하지 않는다. LB의 실제 분산 단위(연결/요청/HTTP2 stream), keepalive·backend connection 재사용, process별 배정을 확인한다. 지속 SSE 분포가 편향되면 지원되는 least-connections 계열 또는 동등한 배정을 비교하되 인프라가 지원한다고 가정하지 않는다. 인증·멱등성은 affinity에 의존하지 않는다. 다른 Chat replica에 재연결하면 기존 정본 replay를 사용하며 live draft의 무조건 연속 전달을 보장하지 않는다.

새 요청의 프로세스 cap 거절은 기존 retryable 오류로 반환한다. proxy가 생성 POST를 다른 replica에 무조건 재시도하게 만들지 않는다. unknown acceptance는 같은 immutable identity로 조회·재시도하고 중복 producer를 막는다. 재연결은 client별 jitter·상한을 두고 storm을 검증한다. 새 pod가 준비돼도 이미 포화된 pod의 연결이 재분산되지 않는 시간을 용량 계획에 포함한다.

**확장 단위:** API HTTP/relay와 API control 역할은 분리한다. HTTP worker 증설이 completion poller·ACK flush·DB pool을 기본값만큼 자동 증식시키지 않도록 총량 검사를 둔다. Chat HTTP/생성은 첫 단계에서 같은 replica의 프로세스 소유 실행 모델을 유지하므로 Chat replica 증설은 generation/provider 예약도 합산한다. Chat SSE만 독립 증설할 수 있다고 주장하지 않는다. 별도 relay tier는 측정 결과 연결 비용이 지배적일 때 추가 설계 대상으로 둔다. assessment·projector는 별도 예산이다.

**자원 산정과 증설 신호:** 각 hop의 active/idle socket, FD, connection pool, parser 최대 frame, queue, task, event-loop lag, CPU, RSS, network bandwidth와 연결당 증가량을 기록한다. replica 증가 때 최소 DB pool·overflow·listener·surge·provider 상한을 모두 합산한다. SSE가 열려 있는 내내 DB connection을 보유하지 않도록 검증한다. CPU만으로 증설하지 않고 active/preparing 비율·점유 나이·cap 거절·새 stream 도착률을 함께 사용한다. 초기 후보는 운용 cap의 70% 지속 30초 또는 예측 burst 도달 전 증설이며 실제 기동시간으로 검증한다. 순간 burst는 prewarm·여유 용량으로 처리하며 autoscale 반응을 기다려 통과시키지 않는다.

**drain:** 새 admission을 닫고 기존 SSE와 수락 producer는 별도로 drain한다. 모든 연결이 끝날 때까지 무기한 기다리지 않으며 기한 뒤 observer는 재연결시키고 실행은 정본/lease 복구 규칙을 따른다. local cap 포화와 pod 비정상을 동일한 readiness 실패로 처리해 전체 pod를 불필요하게 제외하지 않는다. 실제 drain 기한·LB idle timeout은 현재 설정 대조 후 manifest에 고정하고 fault 시험한다.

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

1. 최신 main과 감사 구현을 격리 통합하고, V-CAP의 설정 상한·단일 프로세스 수용량 조사와 V-BP 역압 기준 시험을 먼저 기록한다. ASGI send 중단·읽기 중단·TCP backpressure를 구분한다.
2. C1의 유한 admission과 C7의 실행 owner·구독 분리, API A0의 bounded relay를 첫 구조 묶음으로 구현한다. 기존 정본/reconciliation을 복구 기준으로 사용한다. zero-subscriber·accept handoff·lease·crash 시험을 통과하기 전 활성화하지 않는다.
3. C5·C6 및 API A2·A3의 결과 공간 예약·영속 receipt·독립 반영을 구현한다. dual-write를 비교한 뒤 정상 terminal 재조회·check를 A4에서 제거한다.
4. C2·A1의 얇은 조회, C3·C4의 session/execution 증분 모델을 적용한다. read-only 최적화는 앞당길 수 있으나 역압 격리 통과를 대신하지 않는다.
5. A5·A6·C8로 자원별 확장 단위·연결 분산·총량 검사를 구현하고 V-CAP의 multi-process·replica 손실·surge/drain 시험을 수행한다. hot/cold 이동을 별도 검증한다. 동일 코드·동일 부하에 느린 수신자 비율을 바꾸어 정상 사용자 지연과 실행 점유가 유지되는지 판정한다.
6. iOS disconnect/retry·draft reset·음성 채널 의미를 확인하고 호환 버전 전체를 배치한 뒤 새 disconnect 의미를 켠다. 실제 1,000 활동 사용자·음성 연결은 별도 출시 gate다.

backfill 중 online writer는 동일 트랜잭션에서 신·구 표현을 갱신한다. counter 초기화는 신규 admission을 잠깐 닫고 기존 수락 작업을 drain한 뒤 정확한 예약 수를 저장한다. 허용 상한을 이미 넘은 경우 debt로 시작해 신규 수락만 막는다. 정책 trigger 교체 중 구 writer가 새 예약을 우회하지 못하게 capability/version gate를 둔다.

run/attempt에 execution ownership version을 pin한다. rollback 중 기존 SSE iterator가 새 owner의 작업을 중복 실행하거나 cancel하지 못하게 한다. 신규 연결도 pin된 version의 관찰 경로를 사용한다. 롤백은 신규 기능 admission flag를 끄되 이미 수락한 command/event의 실행·소비·ACK를 유지한다. 새 타입을 모르는 구 바이너리로 되돌리지 않고 직전 호환 바이너리로 되돌린다. counters·outbox에 미완료가 있으면 schema downgrade를 차단한다. dual-write divergence가 있으면 새 admission을 멈추고 정본을 대조한다. rollback으로 과거 결과나 tombstone을 삭제하지 않는다.

원격 push·CI 실행·배포·Terraform 변경은 여기서 수행하지 않는다. 실제 변경·검증·drain/rollback 절차가 준비된 뒤 사용자 최종 확인을 한 번 받는다.

## 12. 출시 판정과 미확인 위험

목표 연결 수에서 운용 여유·분산·replica 손실 조건이 미검증이면 해당 규모 출시를 차단한다. 모든 수락 결과 유실·중복 효과·잘못된 owner/attempt·cutoff·cursor·stale ACK·미회수 완료 객체는 출시 차단 사유다. 정상 부하 실패·예정 시작 누락 0과 요청별 server-added p95 ≤250ms라는 기존 기준을 유지한다. overload의 의도적 거절 성공은 정상 용량 PASS로 사용하지 않는다.

100명은 high100 조건과 장시간·장애·실제 iOS 통합을 통과해야 제한 출시 후보가 된다. 1,000명은 기존 logical 1,000/active 300/15 TPS 회귀에 더해 active 1,000/50 TPS 후보와 실제 음성 연결·발화·시작/종료 부하를 별도 검증해야 한다. 50 TPS는 1인당 20초에 한 번이라는 가정이며 확정 제품 수요가 아니다.

`/end` 202로 조기 반환하는 대안은 채택하지 않는다. 도입하려면 iOS에 정산 대기 화면·재접속 조회·다음 통화 차단·실패 표시 계약을 추가해야 한다. 현재 설계는 이 제품 결정을 요구하지 않는다.

미확인 위험은 실제 SQL/lock 병목 비율, full-context의 provider 한계, session planner의 모든 계보 선택 동등성, 원격 multi-replica·provider quota, 실제 iOS/음성 연결, 장기간 RSS다. 구 API ADR-0003에는 통화를 WebRTC가 아닌 영상 재생으로 설명하는 역사 문구가 있다. 이를 현재 음성 연결 검증의 근거로 쓰지 않으며 실제 gateway/iOS 계약을 출시 검증에서 확인한다.
