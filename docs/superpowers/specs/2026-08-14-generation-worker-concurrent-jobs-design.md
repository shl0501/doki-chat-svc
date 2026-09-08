# generation-worker 동시 job 처리 설계

- 대체됨(2026-09-07 인덱스 감사): → `2026-08-28-inline-sse-generation-design.md`(API 프로세스가 LLM 스트림을 연다), `2026-09-04-generation-pipeline-simplification-design.md`(generation-worker 제거 결정, 미구현). 본문은 역사 기록으로 불변. 인덱스는 `README.md`.
- 작성일: 2026-08-14
- 상태: APPROVED — 2026-08-14 사용자 승인. 구현 플랜
  `docs/superpowers/plans/2026-08-14-generation-worker-concurrent-jobs.md`
- 선행:
  `docs/superpowers/specs/2026-08-14-chat-svc-async-turn-output-design.md`,
  `docs/superpowers/specs/2026-08-10-llm-service-production-architecture-design.md` §7·결정 15
- 전제 코드: 문장 스트림 `generate_dialogue(on_sentence=)`, `TEXT_COMMITTED` 후
  assessment enqueue, TTS/media는 assessor와 무관, lease가 있는 `TEXT_COMMITTED`는
  claim하지 않음

## 1. 목표

동접 사용자가 같은 순간에 턴을 보낼 때, **서버가 앞 사람 LLM이 끝나기를 기다려
다음 사람의 요청을 provider에 넣지 못하게 막지 않는다.** 각 사용자는 자기 LLM·TTS
시간만 기다린다. 접수 `202`는 이미 즉시이고, 이 스펙이 고치는 것은 generation
job이 `PENDING`에서 줄 서는 구간이다.

한 줄: `동시 생성 시작 수 = replica × K`이며, K는 프로세스 안 in-flight job 상한이다.

## 2. 범위

### 포함

- `chat-generation-worker` 루프를 asyncio로 바꾼다. job 하나 = Task 하나.
- 동시에 최대 K개 Task. claim은 `K - in_flight`개만 집는다.
- 블로킹 `generate_dialogue` / TTS / media / 동기 SQLAlchemy repository 호출은
  `asyncio.to_thread`로 같은 전용 executor에 올린다.
- 엔트리포인트가 `RuntimeSettings`의 poll·lease·K·DB 풀을 실제로 읽는다.
- SIGTERM은 새 claim만 멈추고, 이미 집은 Task가 현재 단계를 끝낼 시간을 준다.
- 배포 권고 replica 2. compose에 기본 replica를 강제하지 않고 문서와 런북에 적는다.
- 동시성·lease·배치 claim 회귀 테스트.

### 제외

- PostgreSQL adapter / `SplitRunRepository`의 native async(`AsyncEngine`) 전환.
  chat-svc 핫패스 대기는 DB가 아니라 provider다. 짧은 TX는 지금 `engine.begin()`
  계약을 유지한다.
- `LISTEN/NOTIFY` 또는 Redis wake-up. poll은 남긴다. 정본은 계속
  `generation_jobs` + `SKIP LOCKED`다.
- API 프로세스가 LLM 스트림을 연다. `POST /messages`는 202 + job INSERT만 한다.
- assessment-worker 동시성 개편. 출력 경로와 무관하고 기존 순차 배치를 유지한다.
- tts-svc / media-svc HTTP adapter. 포트와 로컬 stub은 그대로다.
- finalize를 generation-worker로 옮기는 작업.
- `SCORE_CATALOG`·Langfuse·콘텐츠 스키마 변경.

제외 항목을 나중에 여는 조건은 §8이다.

## 3. 유즈케이스와 정합 이유

일반 턴 N명이 동시에 보내면 겹쳐야 하는 것은 Gemini/TTS 소켓이다. DB는 claim,
문장 이벤트 INSERT, heartbeat UPDATE만 짧게 친다. 저장소를 async로 바꿔도 첫
문장 시각은 거의 안 줄어든다.

08-10 결정 15와 같다. asyncio가 주력(여러 job을 루프에서 겹침), 멀티프로세스는
격리·코어용으로 소수, 스레드는 blocking SDK 탈출구다. 지금 writer와 SQLAlchemy가
동기이므로 탈출구가 `to_thread`다.

## 4. 아키텍처

```text
POST /messages
  → INSERT generation_jobs (PENDING) → 202

chat-generation-worker (asyncio, replica ≈ 2)
  loop:
    recover expired leases          # to_thread
    slots = K - len(in_flight)
    if slots > 0:
      claim(batch=slots)            # to_thread, SKIP LOCKED
      for job in claimed:
        in_flight.add(create_task(process(job)))
    if idle: await sleep(poll)

  process(job):
    heartbeat task (주기적 renew, to_thread)
    generate_dialogue(on_sentence)  # to_thread
      on_sentence → append sentence event + TTS task (to_thread)
    project_generation_text         # to_thread, assessment enqueue
    media.render_turn(full text)    # to_thread, assessor 무관
    append audio/video, complete    # to_thread

chat-worker (기존)
  TEXT_COMMITTED 이후 assessment_jobs만 소비
```

불변식:

1. run당 활성 generation job은 1개. 기존 부분 유니크 인덱스가 지킨다.
2. provider 호출은 DB 트랜잭션 밖에 있다.
3. 문장이 닫히면 TTS가 시작되고, 전체 텍스트가 끝나면 assessment와 media가
   서로 기다리지 않는다.
4. 살아있는 lease의 `TEXT_COMMITTED`는 claim되지 않는다.
5. 한 프로세스의 in-flight Task 수는 K를 넘지 않는다.
6. 정본은 PostgreSQL이다. 루프는 스케줄러일 뿐 job 상태를 프로세스 메모리에만
   두지 않는다.

## 5. 동시성 손잡이

새 설정 `RQC_GENERATION_MAX_IN_FLIGHT`(이하 K).

| 이름 | 기본 | 의미 |
|---|---|---|
| `RQC_GENERATION_MAX_IN_FLIGHT` | 8 | 프로세스당 동시 generation job |
| `RQC_WORKER_POLL_SECONDS` | 0.5 | 유휴일 때만 sleep. generation-worker가 읽는다 |
| `RQC_WORKER_LEASE_SECONDS` | 120 | job lease. provider timeout보다 커야 함 |
| `RQC_DB_POOL_SIZE` / `MAX_OVERFLOW` | 아래 공식 | 런타임 풀 |

용량:

```text
동시 LLM 스트림 ≈ replica × K
권장 배포: replica 2, K=8 → 동시 생성 16
큐 없는 동접 턴 ≤ 그 값
```

기본 K=8은 한 generation 상자(2 CPU / 1G / pids 256, 풀 ≥ K+2)에 들어가는
값이다. 동접을 더 받으려면 replica를 먼저 늘린다. K를 올리면 메모리·pids·풀을
같이 올린다. 기본값을 32나 200으로 두지 않는다.

### DB 풀

generation-worker 한 프로세스가 동시에 열 수 있는 연결 예산:

```text
필요 상한 ≈ K + 2
  K  = in-flight job의 짧은 TX (event/heartbeat는 job당 직렬에 가깝다)
  +2 = claim/recover 루프
```

heartbeat와 event append가 같은 job Task에서 `await to_thread`로 직렬이면 job당
연결 1이면 된다. 구현은 repository 호출을 job Task 안에서 한 번에 하나만
실행해 이 가정을 지킨다.

배포 시 `RQC_DB_POOL_SIZE + RQC_DB_MAX_OVERFLOW ≥ K + 2`가 아니면
generation-worker 엔트리포인트의 `validate_generation()`이 거절한다.
`validate_worker()`는 assessment-worker 공용이라 이 공식을 넣지 않는다.
같은 compose env를 쓰더라도 API·assessment는 각자 작은 풀로 기동할 수 있다.
generation-worker만 풀을 K에 맞게 올린다.

전역 DB 한도:

```text
API replica × API 풀
+ assessment replica × assessment 풀
+ generation replica × generation 풀
≤ Postgres max_connections − 여유
```

### claim

`claim_generation_jobs(batch=slots)`에서 `slots = K - len(in_flight)`이다.
`batch_size`와 K를 다른 값으로 두지 않는다. 기존
`RQC_WORKER_BATCH_SIZE`는 assessment-worker 전용으로 남기고, generation은
K만 본다.

## 6. 루프와 블로킹 탈출구

프로세스에 asyncio 루프가 하나다.

- 스케줄·취소·in-flight 집합은 루프가 소유한다.
- `PipelineTextGenerator.generate`, `TtsClient.synthesize`,
  `MediaClient.render_turn`, `SplitRunRepository`의 모든 메서드는 동기 계약을
  유지하고 `asyncio.to_thread(fn, ...)`로만 호출한다.
- 프로세스 전용 `ThreadPoolExecutor`를 default executor로 둔다.
  `max_workers = K + 8`. +8은 한 job 안에서 문장 TTS가 generate와 겹칠 여유다.
- job마다 `ThreadPoolExecutor(max_workers=8)`를 만들지 않는다. 지금
  `_process`의 로컬 풀은 제거하고 공유 executor를 쓴다.

`on_sentence`는 generate가 돌아가는 워커 스레드에서 호출된다. 거기서
repository/TTS를 직접 치지 않고, 루프에 코루틴을 스케줄한다
(`loop.call_soon_threadsafe`로 Task 생성). 문장 이벤트와 TTS 제출이 generate
스레드를 막지 않게 한다. generate 스레드가 다음 토큰을 읽는 동안 TTS Task가
진행된다.

## 7. 수명과 실패

**SIGTERM / SIGINT:** stop 플래그를 세운다. 루프는 새 claim을 하지 않는다.
`in_flight`를 `asyncio.gather(..., return_exceptions=True)`로 기다린다.
compose `stop_grace_period: 90s`를 유지한다. 90초 안에 안 끝나면 커널이
죽이고, 남은 job은 lease 만료 후 다른 replica가 회수한다.

**한 Task 실패:** 그 job만 `fail_generation` 또는 기존 fallback. 루프와 다른
Task는 계속한다.

**프로세스 크래시:** in-flight K개가 한꺼번에 끊긴다. lease 회수 후
`TEXT_COMMITTED`는 대사·assessment를 다시 만들지 않고 presentation만 재개한다.
`GENERATING_TEXT`는 대사를 다시 생성한다. 이 반경이 replica를 2로 두는
이유다. replica를 1로 두면 그 프로세스의 K개가 동시에 끊긴다.

**K 포화:** 추가 POST는 여전히 202 + `PENDING`이다. 거절하지 않는다. 서버 줄은
“즉시 LLM에 못 넣음”이지 접수 거부가 아니다. 포화 시 503은 이 스펙에 넣지
않는다. 관측은 in-flight=K인 시간과 pending age로 한다.

## 8. 나중에 여는 조건

| 미포함 | 여는 조건 |
|---|---|
| `LISTEN/NOTIFY` | replica가 늘고, poll을 줄였더니 빈 claim이 DB에 찍히거나, pending인데 워커가 sleep이라 평균 시작 대기가 눈에 띔 |
| native async repository | writer·TTS 클라이언트가 네이티브 async이고, SSE를 LISTEN으로 바꾸며, 짧은 TX가 루프를 실제로 막을 때 |
| API가 LLM 스트림 | 하지 않음. 202 + 워커 경계를 유지 |
| assessment 동시성 | finalize barrier 대기가 출력과 무관하게 운영 문제가 될 때 |

## 9. 테스트

기존 lease·문장 TTS·media 독립·assessor 미호출 테스트를 유지한다. 추가:

1. `K=2`일 때 두 job의 `generate`가 겹친다. 두 번째 generate 시작이 첫 번째
   종료보다 앞선다 (게이트/이벤트).
2. 세 번째 job은 앞의 둘이 끝날 때까지 claim되지 않는다.
3. 한 Task가 실패해도 다른 Task는 `output_ready`에 도달한다.
4. `validate_generation()`은 `pool_size + max_overflow < K + 2`이면 거절한다.
5. 엔트리포인트가 K·poll을 settings에서 읽는다. 기본값 `batch_size=1`로
   무시하지 않는다.

in-memory repository와 동기 FakeText로 검증한다. live provider는 이 스펙의
완료 조건이 아니다.

## 10. 완료 정의

1. generation-worker 한 프로세스가 K개 job을 동시에 provider에 넣는다.
2. 같은 run의 두 번째 메시지는 여전히 `409 GENERATION_IN_PROGRESS`다.
3. assessment는 텍스트 커밋 후에만 돌고, TTS/media는 그것을 기다리지 않는다.
4. repository 공개 계약은 동기로 남고, 테스트는 `to_thread` 없이 기존처럼
   직접 호출할 수 있다.
5. replica 2와 K 공식이 배포 문서에 있다. `latest`가 아니라 같은 image
   digest를 API/worker/generation-worker가 쓴다.
