# Assessment Worker 프로세스 내 동시성 설계

- 작성일: 2026-08-29
- 상태: 설계 초안, 구현 보류
- 관련 서비스: `relationship-quest-chat` (chat-worker)
- 선행 문서: `2026-08-27-chat-svc-scalable-realtime-target-design.md` (Phase 1),
  `2026-08-28-inline-sse-generation-design.md` §11, `2026-08-24-assessment-lease-fencing-design.md`

## 1. 목적

한 assessment worker 프로세스가 서로 다른 run의 assessment를 동시에 처리하게 한다.
같은 run 안에서는 여전히 한 번에 하나만 처리한다.

이 문서는 worker 프로세스 내부의 동시성만 다룬다. SSE, generation, 공개 HTTP 계약,
정산 규칙, assessor 프롬프트는 바꾸지 않는다.

## 2. 문제

### 2.1 현행 처리량

`run_once`는 batch를 claim한 뒤 `for job in jobs`로 순차 처리한다. provider 호출이
대기의 대부분이고 CPU는 거의 놀지만, 그 대기 동안 다음 잡을 시작하지 않는다.

2026-08-29 로컬 실측(gemini, 단일 worker):

| 항목 | 값 |
|---|---:|
| assessment 1건 latency 중앙값 | 3.5초 |
| 같은 표본 평균 / 최소 / 최대 | 3.2 / 1.7 / 5.1초 |
| worker 1대 처리량 | 약 17건/분 |

### 2.2 사용자에게 보이는 증상

`MAX_PENDING_ASSESSMENTS`(현재 3)를 넘기면 새 턴이 409 `ASSESSMENT_BACKLOG`로
거절된다. 사용자가 답을 읽고 짧게 답장하는 간격이 assessment latency와 비슷해서,
빠르게 입력하면 큐가 비워지지 않는다.

깊이를 2에서 3으로 올려 연타 8턴까지는 통과시켰지만 처리량은 그대로다. 깊이를 더
올리는 것은 relationship state staleness와 정산 대기를 늘리는 방향이라 여기서 멈춘다.

### 2.3 왜 프로세스 추가로 대체하지 않는가

`--scale chat-worker=N`은 코드 변경 없이 처리량을 N배로 만든다. 실제로 단기 대응은
이 방법을 쓴다. 다만 assessment는 provider 응답 대기가 대부분이라 프로세스당 배정된
CPU 1.0과 메모리 768M을 거의 쓰지 않는다. 동시성을 프로세스 수로만 사는 것은 같은
처리량을 몇 배의 자원으로 사는 것과 같다.

## 3. 불변식

구현이 깨뜨리면 안 되는 것들이다.

1. **run 직렬성** — 같은 `run_id`의 assessment는 동시에 실행하지 않는다. projector가
   `assessed_through_turn + 1`만 전진시키므로 순서가 어긋나면 커서가 멈춘다.
2. **claim fence** — `claim_version`과 lease 규칙(`2026-08-24-assessment-lease-fencing-design.md`)
   을 그대로 유지한다.
3. **멱등 키** — `(run_id, turn_no, assessor_version)`.
4. **우선순위** — RESOLVING run 우선, 그다음 `created_at` FIFO. 정산을 기다리는 run이
   일반 run 뒤에 서지 않아야 한다.
5. **graceful 종료** — stop 신호는 새 claim만 멈추고, 이미 집은 잡은 끝까지 처리한다.
6. **실패 격리** — 잡 하나의 실패가 다른 잡이나 루프를 멈추지 않는다.
7. **어댑터 동등성** — in-memory와 PostgreSQL 어댑터가 같은 claim 계약을 지킨다.

## 4. 설계

### 4.1 claim 단계에서 run 중복을 제거한다

현행 `_CLAIM_SQL`은 `(run_id, turn_no)` 기준으로만 잡는다. 한 run의 여러 턴이 한
batch에 들어올 수 있고, 순차 처리라 지금은 문제가 되지 않는다. 동시 실행으로 바꾸면
이것이 곧바로 §3.1 위반이다.

claim SQL에 run당 하나 제약을 넣는다.

- 후보를 `ORDER BY (r.status = 'RESOLVING') DESC, j.created_at`로 정렬한 뒤
  `DISTINCT ON (j.run_id)`로 run당 가장 앞선 턴 하나만 남긴다.
- 이미 `RUNNING`이고 lease가 살아 있는 잡을 가진 run은 후보에서 제외한다. 다른
  프로세스가 그 run을 처리 중이라는 뜻이다.
- `FOR UPDATE OF j SKIP LOCKED`는 유지한다.

이 제약은 프로세스 내 동시성과 프로세스 간 동시성 모두를 같은 규칙으로 덮는다.
`--scale`로 worker를 늘려도 같은 run이 두 프로세스에서 동시에 돌지 않는다.

### 4.2 배치를 동시에 실행한다

`run_once`의 순차 루프를 bounded 동시 실행으로 바꾼다.

- `RQC_WORKER_MAX_CONCURRENCY`(신규, 기본 4)가 프로세스 내 동시 provider 호출 상한이다.
- `batch_size`는 한 바퀴에 claim하는 최대 잡 수로 의미를 유지한다.
  `max_concurrency <= batch_size`를 설정 검증에서 강제한다.
- 실행 방식은 `concurrent.futures.ThreadPoolExecutor`를 쓴다. `_process`와 저장소
  호출이 모두 동기 코드이고, provider 대기가 GIL을 잡지 않으므로 스레드로 충분하다.
  asyncio 전환은 이 문서의 범위가 아니다.
- 잡 하나의 예외는 그 잡에서 끝난다(§3.6). `_process`가 이미 모든 실패를 내부에서
  분류·기록하므로 executor에는 예외가 올라오지 않아야 하고, 그럼에도 올라오면 로깅만
  하고 다음 배치로 넘어간다.

### 4.3 자원 상한을 함께 올린다

동시 실행 수만큼 DB 연결과 스레드가 필요하다.

- 설정 검증에 `db_pool_size + db_max_overflow >= worker_max_concurrency + 2`를 추가한다.
  `validate_generation`이 generation worker에 이미 같은 형태의 검증을 갖고 있다.
- compose의 chat-worker `x-runtime-box`는 K=1 기준으로 잡혀 있다. 기본 동시성 4에
  맞춰 pids와 memory를 올리고, generation box처럼 "K와 함께 올린다"는 주석을 남긴다.

### 4.4 계측

동시성이 실제로 쓰이는지, 어디서 막히는지 볼 수 있어야 한다.

- `assessment.claimed`의 `inFlight`가 실제 동시 실행 수를 반영하도록 한다.
- worker heartbeat에 동시성 상한과 현재 사용량을 함께 남긴다.
- claim이 run 제약 때문에 batch를 못 채운 경우를 구분해서 남긴다. 이 값이 크면
  동시성이 아니라 run 다양성이 병목이라는 뜻이다.

## 5. 하지 않는 것

- assessment의 asyncio 전환.
- generation worker나 presentation worker의 동시성 변경.
- provider 호출 예산·bulkhead 도입(확장 계획 Phase 0/1 항목).
- `MAX_PENDING_ASSESSMENTS` 재조정. 처리량 개선 후 실측으로 판단한다.
- 우선순위 정책 변경(RESOLVING 우선 + FIFO 유지).

## 6. 검증

### 6.1 단위·계약

- 같은 run의 두 턴이 한 batch에 들어오지 않는다(양 어댑터).
- lease가 살아 있는 run은 다른 claim에서 제외된다.
- RESOLVING 우선순위가 동시 실행에서도 유지된다.
- 잡 하나가 실패해도 같은 배치의 다른 잡이 완료된다.
- stop 신호 후 이미 집은 배치가 끝까지 처리된다.
- `worker_max_concurrency > batch_size`, DB 풀 부족이 설정 오류로 거부된다.

### 6.2 통합

- 서로 다른 run 8개의 assessment를 동시에 넣고 처리 시간이 순차 대비 줄어드는지 측정.
- 한 run에 5턴을 연속으로 넣고 `assessed_through_turn`이 건너뛰지 않는지 확인.
- 처리 중 worker를 죽이고 lease 회수 후 재처리되는지 확인.

### 6.3 성능 기준

fake provider로 측정한다. 실제 provider 측정은 quota 확인 이후 별도로 한다.

| 항목 | 현행 | 목표 |
|---|---:|---:|
| worker 1대 처리량 | 약 17건/분 | 약 60건/분 (동시성 4) |
| 연타 시 409 발생 | 8턴 이후 | 발생하지 않음 |

## 7. 위험

**순서 위반이 조용하다.** run 직렬성이 깨지면 relationship state가 잘못 반영되는데,
예외가 아니라 값의 문제로 나타나서 발견이 늦다. §6.1의 첫 두 항목이 이 위험을 직접
겨냥한다. 구현 시 claim SQL 변경을 가장 먼저, 테스트와 함께 넣는다.

**provider quota가 진짜 천장일 수 있다.** 처리량을 4배로 만들면 provider RPM/TPM에
먼저 부딪힐 수 있다. 이 경우 서버 동시성은 의미가 없다. 구현 착수 전 quota 확인을
선행 조건으로 둔다.

**staleness는 그대로다.** 이 작업은 큐가 비워지는 속도를 올릴 뿐,
`MAX_PENDING_ASSESSMENTS`가 허용하는 최대 staleness는 바꾸지 않는다.

## 8. 착수 조건

1. provider quota(RPM/TPM/동시 요청) 확인.
2. 베타에서 assessment 큐 깊이와 대기 시간 실측 — 실제로 병목인지 확인.

두 조건이 확인되기 전에는 `--scale chat-worker=N`을 단기 대응으로 쓴다.

