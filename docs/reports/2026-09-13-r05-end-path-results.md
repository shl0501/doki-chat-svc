# R05 종료 경로 재구성: end100 재측정과 판정

작성일 2026-09-13. **전체 판정: FAIL(목표 3,000ms 미달), 개선은 확인.** R04가 "API dispatch를
겨냥하라"고 남긴 결론을 원시 기록으로 다시 분해한 뒤, 종료 경로의 구조를 바꾸고 end100을 다시
쟀다. 같은 하네스와 같은 상한에서 revised p95는 3,461ms와 3,561ms, baseline은 5,085ms와
5,311ms다. 두 번 반복해 같은 방향과 같은 폭(약 33%)이 나왔다.

## R04 기록을 다시 읽어 찾은 실제 원인

R04의 `session_due` 84%는 "큐에서 claim되기까지 기다린 시간"이고, 그 큐를 비우는 쪽의 처리량이
원인이었다. 종료 한 건은 durable 큐 세 개(API intent → API 소비자 → Chat 접수 → Chat 실행 소비자
→ Chat 완료 → API 완료 소비자 1초 polling)와 observer를 지났고, 한가할 때도 1.1초가 걸렸다.
end100에서는 API 소비자 4개가 Chat의 lifecycle 스레드 2개에 맞춰 초당 25건으로 직렬화됐다.

이번 사이클에서 그 25건/초의 실체를 세 겹으로 벗겼다.

1. Chat lifecycle runner 스레드 2개(실행 바닥 1개). 6개로 늘려도 처리량이 같았다.
2. `lifecycle_commands` BEFORE INSERT 트리거가 `capacity_counters`의 'lifecycle' 단일 행을
   UPDATE하고, 그 행 잠금이 commit까지 유지돼 모든 접수가 전역 직렬화됐다. 6스레드에서 접수
   하나가 78ms→236ms로 늘어난 채 처리량이 그대로인 것이 증거였다. 마이그레이션 0022로 카운터
   갱신을 deferred constraint trigger(commit 시점)로 옮겼다. 그래도 처리량은 같았다.
3. 접수 한 건이 SQL 문 78개를 실행하고 Python CPU 25ms를 썼다. 그중 3분의 1이 pinned 콘텐츠를
   트랜잭션마다 4번 다시 읽고 파싱하는 비용이었는데, 콘텐츠 캐시는 있었지만 그것을 채우는
   `pinned_run_content`를 부르는 곳이 없었다. run이 가리키는 ref는 발행된 불변 버전이므로
   `_pinned_content`가 캐시를 읽고 채우도록 했다. 단일 스레드 28→33건/초, 6스레드 70→113건/초.

## 바꾼 것

| 항목 | 저장소 | 커밋 | 내용 |
|---|---|---|---|
| 하네스 | Chat | 158a94fb | COMMAND_STAGE_LOG 보존, control lane 없는 빌드의 게이지, 요구 소스 완화, lifecycle 스레드 수 프로필화, 보류 finding 2건 |
| 하네스 | API | 52375eb | collector join 시간 제한 |
| 1번 | Chat | b4dc3be8 | 접수 트랜잭션 안에서 `_advance_locked`를 시도하고 SUCCEEDED면 completion을 lease해 200으로 응답 |
| 1번 | API | 7738b0d | 200 응답의 completion을 기존 receive·claim·apply 경로로 즉시 적용 |
| 2번 | API | cf3eace | intent를 commit한 요청이 `run_one_due(run_id=)`/`call_id=`로 자기 명령을 직접 dispatch |
| 3번 | Chat | e748fcae | runner 기본 4스레드, end 프로필 6스레드와 API finalization lane 8 |
| 3번 | Chat | 78229f2f | 마이그레이션 0022: lifecycle 카운터를 commit 시점에 정산 |
| 4번 | Chat | 787f4129 | pinned 콘텐츠 캐시 사용, 정산 시 run state를 한 번만 publish |
| 4번 | Chat | cbcc54e7 | API 풀을 프로필에서 지정하고 fleet 예산으로만 제한 |
| 하네스 | Chat | 1e98f0b8 | `--profile-override KEY=INT`: 양쪽에 같은 상한을 적용하고 manifest로 비교 |

## 실행

모두 같은 하네스, 같은 저장 워크로드(100건 동시 종료), 같은 상한이다. 원시 자료는
`/private/tmp/rqc-r05-end100-{baseline,revised}-{A..G}`에 있고 커밋하지 않았다.

| 실행 | 상한(양쪽 동일) | revised 상태 | baseline p95 | revised p95 |
|---|---|---|---|---|
| A | R04 그대로(Chat 2스레드, lane 4) | 1·2번 | 5,265 | 4,752 |
| B/C | Chat 6스레드, lane 8, Chat 풀 8+4 | 1·2·3번(runner) | 5,229 / 5,273 | 4,687 / 4,876 |
| D | 위와 같음 | + 0022 deferred 카운터 | 5,115 | 4,597 |
| **E** | 위와 같음 | + 콘텐츠 캐시, publish 1회 | **5,085** | **3,461** |
| F | E + API 풀 10+30 | E와 같음 | 5,778 | 3,729 |
| **G** | E와 같음(재현) | E와 같음 | **5,311** | **3,561** |

F가 보여 주듯 API 풀을 키우면 양쪽 모두 느려진다. Chat, API, PostgreSQL이 한 호스트의 CPU를
나눠 쓰므로 동시 DB 작업을 늘리면 경합만 는다. E 조건이 기준이다.

## E에서 남은 시간의 분포(revised, API command-stage 기준)

| 구간 | p50 | p95 |
|---|---|---|
| intent commit | 27 ms | 83 ms |
| intent 끝 → Chat POST 시작 (API claim 트랜잭션의 풀 대기) | 499 ms | 1,575 ms |
| POST (Chat runner 대기 + accept_and_execute) | 1,258 ms | 1,935 ms |
| POST 끝 → observer 종료 (mark, receive, apply) | 109 ms | 416 ms |
| 합계 | 1,881 ms | 3,174 ms |

Chat 접수 한 건은 벤치에서 50ms인데 서버 안에서는 154ms다. 100개의 HTTP 핸들러와 telemetry,
실행 소비자가 같은 GIL을 나누기 때문이다. API 쪽은 요청 하나가 연결을 12번 꺼내 쓴다(claim,
character 읽기, prepare, request 읽기, mark_dispatched, receive, claim_completion,
apply_run_event, closed_reconciliation, apply, 상태 읽기 2회).

## 다음에 손댈 곳

- Chat: 접수 트랜잭션의 SQL 78개 중 콘텐츠 캐시로 줄인 뒤에도 `_persisted`·`_persist_transition`
  이 각각 두 번씩 실행된다(begin_finalization과 complete). 한 번으로 합치면 Python CPU가 더 준다.
- API: mark_dispatched·receive·claim_completion을 한 트랜잭션으로 묶으면 종료당 commit 두 번이
  준다. POST 전의 `read_control` GET도 Chat의 canonical read runner(2스레드)를 거친다.
- 세션 생성(opening) 경로에는 같은 유형의 전역 잠금이 하나 더 있다. 채널을 처음 만들 때
  `run_state_delivery` 카운터 행을 잠근다. mixed의 opening p95에는 이것이 남아 있다.
- 배포 형태: Chat 프로세스 하나의 GIL이 상한이므로 uvicorn worker를 늘리는 것이 스레드를 늘리는
  것보다 효과가 크다. 이 측정은 단일 프로세스였다.

## 검증하지 않은 것

- mixed(normal1000)는 이번에 다시 재지 않았다. 종료 경로의 변화가 opening·message에 미치는
  영향은 측정하지 않았다.
- 배포 CPU·메모리 제한, 1,000명 동시 SSE, 백만 행 plan은 여전히 검증하지 않았다.
- 호스트는 측정 내내 다른 docker-compose 개발 스택과 PostgreSQL 컨테이너 여섯 개를 함께
  돌렸다. 순차 A/B의 양쪽이 같은 부하를 나눈다.

## 시험

Chat: 비PG 3,532 통과(환경 의존 실패 2건은 이전과 동일한 `test_reconciliation_fault`), PG 레인
lifecycle·delivery·counters·contract·content 관련 143+164 통과, 0022 마이그레이션은 barrier
시험으로 구 트리거에서 RED, 새 트리거에서 GREEN 확인. API: 1,710 통과, PG 레인 86 통과.
push와 배포는 하지 않았다.

