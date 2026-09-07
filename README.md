# Relationship Quest Chat

## Inline dialogue generation rollout

`GENERATION_EXECUTION_MODE=worker` remains the code and Compose compatibility default, while
production `deploy/roles.yaml` pins `GENERATION_EXECUTION_MODE=inline` and deploys no generation-worker.
`inline` couples new normal-dialogue attempts to the POST SSE request with process-local defaults of
8 active generations, 16 waiters, and a 250 ms wait. `output_ready` means validated text plus the
assessment outbox committed atomically. 확정 텍스트는 커밋 직후 voice-service로 발화되고, 음성은
streaming-gateway 회선으로 앱에 직접 전달된다. Keep the generation worker and PostgreSQL draft path
for rollback. This phase makes no load-capacity claim.

Inline controls are `RQC_INLINE_GENERATION_MAX_IN_FLIGHT=8`,
`RQC_INLINE_GENERATION_MAX_WAITERS=16`,
`RQC_INLINE_GENERATION_WAIT_TIMEOUT_SECONDS=0.25`, and
`RQC_INLINE_DB_MAX_CONCURRENCY=8`. `RQC_WORKER_LEASE_SECONDS` must exceed
`RQC_PROVIDER_TIMEOUT_SECONDS`. Voice live-channel dispatch uses
`RQC_VOICE_LIVE_CHANNEL_TTL_SECONDS=30`. Activate only after the
`0001_initial_schema` Aggregate baseline(head `0009_assessment_projection`), worker-mode claim fencing,
and focused canary checks. Roll back by
setting `GENERATION_EXECUTION_MODE=worker`; already-started attempts retain their stored mode.
Provider failures use stable codes: `PROVIDER_UNCONFIGURED` and
`PROVIDER_REQUEST_REJECTED` are permanent; `PROVIDER_TIMEOUT`,
`PROVIDER_RATE_LIMITED`, and `PROVIDER_UNAVAILABLE` are retryable. Voice dispatch is
best-effort after commit and never changes the text terminal. Operations expose
`assessmentBacklogDepth` as every assessment job beyond the contiguous assessed cursor,
including `RUNNING`, `FAILED`, and `DONE` results awaiting projection.

```dotenv
GENERATION_EXECUTION_MODE=inline
RQC_INLINE_GENERATION_MAX_IN_FLIGHT=8
RQC_INLINE_GENERATION_MAX_WAITERS=16
RQC_INLINE_GENERATION_WAIT_TIMEOUT_SECONDS=0.25
```

```text
PROVIDER_UNCONFIGURED retryable=false
PROVIDER_REQUEST_REJECTED retryable=false
PROVIDER_TIMEOUT retryable=true
PROVIDER_RATE_LIMITED retryable=true
PROVIDER_UNAVAILABLE retryable=true
CLIENT_DISCONNECTED retryable=true
INLINE_LEASE_EXPIRED retryable=true
```

브라우저가 부르는 API가 아니다. Platform이 OAuth를 끝낸 뒤 뒤에서 도는
**내부 chat-svc**다. 챕터 대화의 대사, 관계 정산, 턴 출력을 여기서 조립한다.

일반 턴은 dialogue writer가 캐릭터 대사만 만들고, assessor가 관계·topic·blocker
evidence를 비동기로 쌓는다. 챕터를 닫는 호출은 `/finalize`다. 일반 턴 예산은
챕터당 10턴이고, 10턴을 다 써도 챕터는 스스로 정산하지 않는다 — 입력만 닫힌
`RESOLVING`으로 남아 `/finalize`를 기다린다. `/finalize`는 필요한 assessment를
기다린 뒤 결정론적 정산만 반환한다. 종단 대사도, 그 대사의 TTS도 만들지 않는다.
`/finalize`를 부르는 쪽은 api-server다.

캐릭터 1명 = 퀘스트 1개 = 챕터 3장. 슬롯은 항상 **친해지기 → 썸타기 → 고백하기**다.
장소와 활동만 캐릭터 것이다. 한서윤 본명 ID는 `FIRST_MEETING_CAFE` /
`FIRST_DATE_MUSICAL` / `SOME_DATE_YAJANG`. 왕다경은
`WANG_FIRST_MEETING_NIGHT_STORE` / `WANG_FIRST_DATE_PHOTO_BOOTH` /
`WANG_SOME_DATE_POJANG`. 서빙 경로는 split runtime이다. Golden v1~v4와
결합형 writer는 회귀 자료일 뿐, 지금 제품 동작이 아니다. 박세라는 예외로 4번째
챕터 `PARK_SERA_VIDEO_CALL`(연인 단계 자유 통화, 턴 예산·게이트 없음)을 갖는다 —
선행 챕터의 PASS 전사를 이어받아 열리고 배경 3종(CLUB/HOTEL_CAFE/HOTEL_LOUNGE) 중 하나를
고른다.

## 타 팀이 먼저 볼 문서

| 팀 | 정본 | 이 README에서 |
|---|---|---|
| Platform / 앱 | [`docs/deployment/chat-svc-internal-api.md`](docs/deployment/chat-svc-internal-api.md), 요약 [`platform-api-chat-contract.md`](docs/deployment/platform-api-chat-contract.md) | 호출 순서, 헤더, 202 + SSE |
| TTS / media | 아래 **TTS·media 시임** + 워커 포트 `ports/turn_output.py` | 이벤트와 갈아끼울 함수 시그니처 |
| 배포 / SRE | [`docs/deployment/chat-svc-docker.md`](docs/deployment/chat-svc-docker.md), [`docs/runbooks/`](docs/runbooks/), 스키마 이유 [`chat-svc-schema.md`](docs/deployment/chat-svc-schema.md) | 네 운영 역할/잡, migrate → API/워커, 아래 **배포 판정** |
| 콘텐츠 | [`docs/runbooks/agent-character-onboarding.md`](docs/runbooks/agent-character-onboarding.md) | backoffice 저작·review·promotion |
| 이 저장소 작업 | [`CLAUDE.md`](CLAUDE.md), [`docs/product/relationship-quest-character-chat-prd.md`](docs/product/relationship-quest-character-chat-prd.md) | 제품 규칙, 평가, 알려진 함정 |

HTML: [`docs/deployment/chat-svc-internal-api.html`](docs/deployment/chat-svc-internal-api.html),
스키마 [`chat-svc-schema.html`](docs/deployment/chat-svc-schema.html). 어긋나면 **md가 정본**이다.
api는 swagger 로 보면 됩니다. 그게 현행이에요.

## 프로세스

이미지 하나, 운영 역할과 잡 넷. 같은 digest를 쓴다.

| 역할 | 커맨드 | 하는 일 |
|---|---|---|
| migrate | `alembic upgrade head` | DDL만. baseline은 `0001_initial_schema`, 지금 head는 `0009_assessment_projection` |
| API | `relationship-quest-chat-api` | 카탈로그·세션·202 접수·inline generation·SSE replay·동기 finalize |
| assessment-worker | `relationship-quest-assessment-worker` | `assessment_jobs` outbox |
| turn-result-delivery-worker | `relationship-quest-turn-result-delivery-worker` | `terminal_delivery_jobs` outbox → Platform API 내부 endpoint로 terminal event push |

`relationship-quest-generation-worker` executable과 `chat-generation-worker` Compose service는
남아 있지만 generation-worker는 rollback compatibility 전용이며
production `deploy/roles.yaml` 역할이 아니다. 운영 배포는 외부 PostgreSQL과 `platform-chat` 네트워크를 전제로 하고 API host
port를 열지 않는다. 로컬 DB/포트는 `compose.local.yaml`에만 있다.

production 동시 생성은 API replica마다 `RQC_INLINE_GENERATION_MAX_IN_FLIGHT`로 제한한다.
rollback compatibility generation-worker를 사용할 때만 용량을 `replica × K`로 계산하고,
K를 올리면 DB 풀(`≥ K+2`)과 worker 상자를 같이 올린다.

assessment-worker는 빈 실행 슬롯만큼 claim하고, 작업이 끝나면 그 슬롯에 다음 작업을
채운다. 같은 run의 평가 추론도 병렬로 실행한다. 검증된 결과는 `assessment_results`에
저장하고, inference job의 DONE 전이와 `assessment_projection_jobs`의 반영 요청을 같은
트랜잭션에서 확정한다. 별도 실행 슬롯 하나가 DB 작업을 조회해 run별 순서대로 관계 상태를
반영하므로, 결과 저장 후 worker가 재시작돼도 모델을 다시 호출하지 않는다. 실행 상한은 프로세스당
`RQC_ASSESSMENT_MAX_IN_FLIGHT`이고 기본값은 4다. `RQC_ASSESSMENT_BATCH_SIZE`는
claim 크기의 상한이자 `--once`의 총 처리 상한이며 기본값은 4다.

lease는 별도 executor에서 기간의 1/3마다 갱신한다. 취소·SIGTERM은 새 claim을 멈추고,
실제 호출이 끝날 때까지 슬롯과 갱신을 유지한다. Compose의 종료 유예는 90초이며,
그 이후 강제 종료된 작업은 lease 만료 뒤 복구된다. DB 설정의 기존 최소값은 `K+2`다.
순서 반영 executor도 같은 DB 풀을 공유하며, 평가 슬롯·lease executor와 별도로 실행된다.
이 검사는 fleet 전체 DB·provider 용량 검증을 대신하지 않으므로 K나 replica 증설 전에는
동시 연결·quota·종료 중 replica까지 포함해 측정해야 한다.

순서 반영은 앞선 턴이 없으면 커서를 전진시키지 않는다. gap이나 반영 오류가 생긴 run은
DB에 재시도 시각을 남기고, 새 결과가 저장되거나 재시도 시각이 지나면 다시 조회한다.
run이 `ABANDONED`면 저장된 raw result는 감사·복구 근거로 유지하되 projection work만 처리 완료로
ack하고 관계 상태나 assessed cursor는 바꾸지 않는다. 이미 abandoned인 job은 provider 호출 전에
permanent failure로 끝낸다.
기존 턴별 적체 제한은 실제 커서까지 반영된 뒤에만 줄어들며, `/finalize`도 같은 커서를 기다린다.
`assessment.completed`는 원본 결과 저장 완료이고, `assessment.projected`가 상태 반영을 나타낸다.
후자의 `projectionLagTurns`와 `assessment.projection_retry`로 반영 지연을 구분한다.

C2 적용 전 현재 baseline `0008_run_voice_id`의 DB에 additive `0009_assessment_projection`
마이그레이션을 먼저 적용해 기존 데이터를 보존하고 API의 커서 기준 적체 계산을 배포한다. 그 뒤
기존 assessment worker의 새 claim을 멈추고 in-flight를 drain한 다음
새 worker를 시작한다. 미반영 원본 결과가 남아 있으면 구형 inference-only worker로만 되돌리지
말고, 새 projector와 호환 API를 계속 실행해 순서 반영을 끝낸다.

로컬 평가 실행기 검증은 `python scripts/assessment_capacity_probe.py --jobs 100
--max-in-flight 4`로 실행한다. 이 시험은 가짜 모델과 메모리 저장소를 사용하며,
음성 통화의 동시 사용자 수나 실제 모델 처리량을 측정하지 않는다.

turn-result-delivery-worker는 서로 다른 사용자 lane을
`RQC_TERMINAL_DELIVERY_MAX_IN_FLIGHT=4`까지 병렬 전달하고, retry backoff는
`RQC_TERMINAL_DELIVERY_MAX_BACKOFF_SECONDS=60`을 넘지 않는다. DB 풀은 K+2 이상이어야
하며 `RQC_WORKER_LEASE_SECONDS`는 `RQC_API_SVC_TIMEOUT_SECONDS`보다 길어야 한다.

## Platform 계약

`/v1/*`는 Platform이 OAuth를 끝낸 뒤 호출한다. 브라우저 토큰은 받지 않는다.

필수 헤더: `X-User-Id`, `X-RQC-Internal-Token`. `X-User-Id`는 Platform이 앱
토큰/JWT를 검증한 뒤 전달하는 member ID이며 토큰 자체가 아니다. 세션 POST는
`Idempotency-Key`.
SSE replay는 `Last-Event-ID`. `/live` `/ready` `/health`는 프로브라 인증을 우회한다.

Path, query, body의 `characterUid`와 `chapterUid`는 canonical lowercase-hyphenated UUID
문자열만 받는다. 대문자·하이픈 없는 값·중괄호 표기·비문자열·slug는 `422`이며 fallback은 없다.

```text
GET  /v1/characters/{characterUid}
GET  /v1/me/characters/{characterUid}/journey
POST /v1/me/characters/{characterUid}/chapters/{chapterUid}/session
GET  /v1/runs/{runId}
POST /v1/runs/{runId}/messages    → 202
GET  /v1/runs/{runId}/events      + Last-Event-ID
POST /v1/runs/{runId}/finalize    → 동기 Turn result
```

- 챕터 선택(카드 3장): `GET /v1/characters/{characterUid}`의 `chapters[].goal`.
  전체 `GET /v1/characters`는 남아 있으나 챕터 선택 계약이 아니다.
- 세션 안 목표: `chapter.goalSummary` (같은 문구, 다른 이름). journey는 잠금·진행만.
- 새 run `messages[0]`: 챕터 정의의 저작 `opening.text`가 있으면
  `{ "turnNo": 0, "role": "character", "text": "<저작 문장>" }`, 없으면 `[]`(오프닝은 생성).
  `turn.used`는 0. 카탈로그에는 오프닝이 없다.
- `POST /messages`는 **항상 JSON 202**다. 그 POST에 `Accept: text/event-stream`을 붙이지 않는다.
- `clientMessageId`는 필수(없으면 422). 202 `status`는 `GENERATING | READY | FAILED`.
  같은 키 재요청은 같은 job의 **현재** 공개 상태다.
- inline POST SSE: `accepted` → `draft_delta*` → `draft_reset?` → `sentence*` →
  `output_ready` | `failed`. terminal 직후 닫힌다. 음성은 커밋 직후 gateway 회선으로 전달되며
  SSE는 텍스트 event만 나른다. 프록시는 버퍼링·압축을 끄고 `: keepalive`를 즉시 flush한다.
- `output_ready`/`failed`를 이미 봤으면 재구독하지 말고 `GET /run`으로 맞춘다.
- `/finalize`만 동기다. 긴 타임아웃은 finalize와 `GET /events`에만 둔다.
- **일반 채팅으로 챕터는 안 끝난다.** `POST /messages`에 신청·고백·애프터를 쳐도
  writer는 일반 턴으로 받아 준다. 정산은 타지 않는다. `/finalize` 이전에는
  자유 텍스트 라우터가 명시 패턴을 정산으로 넘겼다. 지금은 `POST /finalize`를
  쳐야 끝난다. 앱 종료 CTA는 여기로 보낸다.

로컬 스모크(헤더와 토큰은 환경에 맞게):

```bash
# 한 캐릭터의 챕터 3장
curl -s -H "X-User-Id: dev" -H "X-RQC-Internal-Token: $TOKEN" \
  localhost:8010/v1/characters/c6fca6ba-406f-4ec2-a3dd-9677f7215dfe

# 세션 — characterUid와 그 캐릭터에 속한 chapterUid를 함께 쓴다.
curl -s -H "X-User-Id: dev" -H "X-RQC-Internal-Token: $TOKEN" \
  -H "Idempotency-Key: session-1" -H "Content-Type: application/json" \
  -d '{"meetingContext":"CHANCE_ENCOUNTER"}' \
  localhost:8010/v1/me/characters/c6fca6ba-406f-4ec2-a3dd-9677f7215dfe/chapters/74d2ca6b-83b0-4cc4-94c2-5d61e0962166/session

# 턴 접수 — 202. 대사 본문 없음
curl -s -H "X-User-Id: dev" -H "X-RQC-Internal-Token: $TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"userMessage":"안녕하세요","clientMessageId":"msg-1"}' \
  localhost:8010/v1/runs/$RUN_ID/messages

# 출력 구독
curl -N -H "X-User-Id: dev" -H "X-RQC-Internal-Token: $TOKEN" \
  localhost:8010/v1/runs/$RUN_ID/events

# 챕터 종료
curl -s -H "X-User-Id: dev" -H "X-RQC-Internal-Token: $TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"clientActionId":"final-1"}' \
  localhost:8010/v1/runs/$RUN_ID/finalize
```

`meetingContext`는 `CHANCE_ENCOUNTER | ARRANGED_INTRODUCTION`이고 의미가 있는 장은
챕터 1뿐이다. `BLIND_DATE`는 400이다.

## 배포 판정 (2026-08-25)

**제품 오픈은 아직 아니다.** Track A의 deterministic safety, redacted structured events,
bounded internal operations snapshot, restore smoke, canary/load 도구와 alert response runbook은
저장소에 구현됐다. 그러나 repository test는 managed PITR, production gateway policy,
실제 canary/provider와 immutable image를 대신 증명하지 않는다.
빈 Postgres의 repository-owned smoke 기동 순서는 migrate → disposable fixture seed/verify → `/ready`다.
production authoring/review/promotion은 독립 backoffice deployment가 소유한다.

한 줄: repository-owned Track A 계약은 검증할 수 있는 상태지만 external/operator evidence가
모이기 전에는 deployable이 아니다. TTS/media는 이 text/API beta에서 명시적으로 제외되며,
일반적으로 완료됐다고 판정하지 않는다.

### 파이프라인이 하는 일 (됨)

| 단계 | 상태 |
|---|---|
| 이미지 한 digest, 네 운영 역할/잡 | `deploy/roles.yaml`에 고정 |
| 빈 DB → `alembic upgrade head` | `0001_initial_schema` baseline → head `0009_assessment_projection`. 손 DDL 없음 |
| backoffice promotion 결과 읽기 | UID-key ACTIVE Quest 5개: 이서연 `lee-seoyeon-quest-v24` · 이하은 `lee-haeun-quest-v25` · 한소민 `han-somin-quest-v25` · 박세라 `park-sera-quest-v28` · 서지안 `seo-jian-quest-v25` |
| API는 기동 때 migrate/promotion 안 함 | replica 동시 DDL/write 방지 |
| `/live` vs `/ready` | ready는 DB·`0001_initial_schema` baseline/head `0009_assessment_projection`·비어 있지 않은 release character/chapter membership. model credential은 worker check 소유 |
| 프로덕션 config 거부 | DB, trusted-header, internal token, enqueue, provider 키, `RQC_TEXT_ONLY_BETA=true` |
| local safety | input enqueue 전과 generated output commit 전 deterministic policy. 추가 provider call 없음 |
| 운영 관측 | redacted `rqc-ops-event-v1`, internal-auth `GET /internal/operations`, alert runbook |
| 복구 계약 | local restore run snapshot fingerprint + open-run snapshot completeness + content verify; managed PITR은 별도 operator 증거 필수 |
| 용량 | production API inline K=8. 측정된 한도가 아님 |
| 롤백 runbook | digest 고정, PITR, 정확한 rollout 중단 threshold |

한 사람 로컬 DB의 fixture seed는 운영 DB로 가지 않는다. 운영 콘텐츠 변경은 해당 환경의
backoffice review/promotion으로만 수행한다.

### 지금 올릴 수 있는 제품 표면

- 내부 계약: 202 + `GET /events`, `clientMessageId` 필수, 공개 상태 3개
- 대화하기: `GET /v1/characters/{characterUid}` → 챕터 3장
- 팩: 친해지기 / 썸타기 / 고백하기. release membership과 runtime 정체성은 canonical character UID와 chapter UID다.
  character/chapter slug 누락·중복·변경은 조회·정렬·prompt·gate에 영향을 주지 않는다
- 세션 오프닝 `turnNo: 0` 고정 인사
- 첫 만남 `meetingContext`: 소개/우연 전제는 각 ACTIVE 챕터 정의의 authored
  `meetingContexts`가 소유한다. 캐릭터 이름이나 slug에서 추론하지 않는다
- 챕터 종료: `POST /finalize`만. 일반 채팅 문장으로는 안 닫힘
- run snapshot: publish/head 변경 뒤에도 진행 중 대화는 `runtime.run_content_snapshots`의 typed bundle을 계속 사용

플랫폼이 헤더만 맞추면 카탈로그·세션·턴 접수는 시험할 수 있다.

### 운영 오픈을 막는 것

1. **외부 release evidence 없음** — 실제 managed PostgreSQL PITR drill(30일 이내),
   invite된 18세 이상 사용자 인증·rate limit·trusted header stripping gateway 설정,
   dedicated canary의 bounded live-provider 결과가 아직 repository evidence로 존재하지 않는다.
   없는 증거를 PASS로 간주하지 않는다.
2. **immutable image/load evidence 없음** — clean commit에서 빌드한 digest와 네 역할/잡의 digest 일치,
   disposable deployed environment의 deterministic 20-run load timing을 배포
   기록에 남겨야 한다.
3. **TTS/media는 beta 제외** — `RQC_TEXT_ONLY_BETA=true`가 production 필수이고
   `ttsClientId`를 거절한다. TTS/media를 이 beta에서 시험하거나 완료로 판정하지 않으며,
   `audioRef`/`videoRef`를 playable production URL로 약속하지 않는다.
4. **사람 리뷰·Golden** — 한서윤 구세대 Golden 이력, 2026-08-25 승격된 왕다경
   r2(quest-v9)·한서윤 r6(quest-v8)의 반복 라이브 게이트
   (`outputs/bundle-live-cycle-20260825.md`), 문해원의 friendly 3회 반복
   (2 PASS / 1 결정론 FAIL — 게이트 정상)은 보존된 과거 증거다. 현재 ACTIVE UID 팩
   이서연 `lee-seoyeon-quest-v24`, 이하은 `lee-haeun-quest-v25`,
   한소민 `han-somin-quest-v25`, 박세라 `park-sera-quest-v28`,
   서지안 `seo-jian-quest-v25` 다섯 체인의 Golden 저작·사람 리뷰가 잔여 작업이다.
5. **챕터 종료는 `/finalize`만** — `POST /messages`에 신청·고백·애프터 같은
   종료 대사를 쳐도 writer는 받아 주고 정산은 안 탄다. `/finalize` 이전에는
   자유 텍스트 라우터가 명시 한국어 패턴만 정산으로 넘겼다(생략·대명사
   recall은 낮음). 지금은 공개 경로에서 그 라우터로 챕터가 닫히지 않는다.
   앱 종료 CTA는 `/finalize`로 보내면 이 한계를 우회한다.
6. **observability 배선** — repository에는 structured event, bounded snapshot, threshold와
   response가 있다. Slack/PagerDuty/Prometheus/Datadog 수집·paging·dashboard는 deployment
   platform 작업이며 아직 존재한다고 가정하지 않는다.
7. **runbook 전제** — local restore smoke는 managed PITR가 아니다. PITR·canary·gateway
   증거가 없으면 gate가 green이어도 production beta를 승인하지 않는다.
8. **원격/CI** — 이미지 빌드·digest 푸시는 배포 팀이 한다. 로컬 publish가
   운영을 채우지 않는다.

### 판정

| 질문 | 답 |
|---|---|
| 빈 disposable DB에 스키마+fixture를 올릴 수 있나 | 예. migrate → repository seed/verify |
| 플랫폼이 붙여 내부 시험하나 | 예. 계약 md가 정본 |
| 사용자에게 열까 | 아니오 |
| 타 팀이 TTS/media를 붙이나 | 이 beta에서는 아니오. 별도 설계·검증·승인이 필요 |

canary 한 줄: 같은 digest로 migrate → `/ready`, backoffice 승인 release 확인 → 이서연 팩
(`lee-seoyeon-quest-v24`) `GET /v1/characters/c6fca6ba-406f-4ec2-a3dd-9677f7215dfe`
→ 세션 1턴 → 끝낼 때는 `/finalize`.
실 TTS/media는 기대하지 말 것.

## TTS·media 시임

> Limited-beta boundary: production은 `RQC_TEXT_ONLY_BETA=true`이고 `ttsClientId`를 거절한다.
> 아래 포트는 기존 통합 surface의 설명이지, 이 beta의 지원·검증·완료 범위가 아니다.
> `RQC_TTS_BASE_URL`을 설정해 beta fence를 우회하지 않는다.

확정 텍스트는 커밋 직후 voice-service로 발화되고, 음성은 streaming-gateway 회선으로 앱에
직접 전달된다. SSE는 `audio`/`video` event를 내보내지 않는다. 발화 수락 표시
`tts:<idempotencyKey>`는 URL이 아니며 fetchable하지 않고, SSE payload도 아니다.

호출 포트(`src/relationship_quest_chat/ports/turn_output.py`):

```text
TtsClient.speak(TtsUtterance{channel: VoiceChannel(client_id, character_uid, user_id), run_id, turn_ref, seq, text, idempotency_key}) -> audio_ref
```

- TTS는 `RQC_TTS_DISPATCH_MODE`에 따라 문장 단위(`sentence`) 또는 커밋 후 대사 전체(`utterance`)다.
- 발화는 커밋 트랜잭션이 끝난 뒤 fire-and-forget이며 텍스트 terminal을 바꾸지 않는다.
  **TTS 발송은 문장당 1회 시도이며 재시도하지 않는다.**
- outbound 계약은 `adapters/outbound/catalog.py`와
  `docs/deployment/chat-svc-outbound-internal-api.md`다.
  `RQC_TTS_BASE_URL`이 있으면 voice-svc(8787)의
  `POST /api/v1/tts/delivery/clients/{client_id}/utterances`로 문장 `text` + pin된
  `set` + `trace.character_uid`/`trace.user_id` + `idempotency_key`를
  Bearer 인증으로 보내고 202를 수락으로 본다. `RQC_TTS_DISPATCH_MODE`가 발송 단위를
  정한다 — `sentence`(기본, 스트림 중 문장마다) / `utterance`(commit 후 대사 전체를 요청
  1회). chat-svc는 게이트웨이를 직접 부르지 않는다. URL이 없으면 local stub.
- HTTP 공개 API·정산·assessor는 바꾸지 않는다.
- `/finalize`는 정산만 하므로 발송할 종단 대사가 없고 `ttsClientId`는 wire 호환으로
  받기만 하고 무시한다. 새로 커밋된 대사만 `application/voice_dispatch.py`가 발화한다.

## 클론 후 셋업

왕다경·한서윤 팩은 git `data/`에 있다. 클론하면 파일이 온다. JSON을 다시 손으로
넣지 않는다. **남의 빈 Postgres에는 자동으로 안 올라간다.** 그 DB에 `publish`를
한 번 해야 한다. 같은 원격 DB를 같이 쓰면 누가 한 번 발행한 뒤에는 다시 안 해도
된다. 각자 로컬 Postgres면 각자 publish다.

### 도커 없이 (파일 콘텐츠)

```bash
git clone <remote>
cd relationship-quest-chat
uv sync
scripts/gate_all.sh   # 서빙 게이트 + 평가 레인
```

배포 게이트만 보려면 `scripts/gate_serving.sh`(= `uv run pytest -q`는 서빙 `tests/`만 돈다).

`RQC_DATABASE_URL`이 없으면 API는 `data/`를 직접 읽고 run은 메모리다. publish는
필요 없다. 재시작하면 run이 사라진다. (AWS 배포는 통째 DSN 대신 프로비저닝(provisioning 레포 provision-db → SSM)이 주는
`CHAT_DB_HOST/PORT/NAME`과 `CHAT_DB_<ROLE>_USER/PASSWORD`로 앱이 DSN을 조립한다 —
`docs/deployment/chat-svc-docker.md` 참조. 로컬은 아래처럼 통째 DSN이면 된다.) 실제 대사는 provider 키
(`GEMINI_API_KEY` 등)가 필요하다. 기본 스위트는 도커 없이 통과한다. DB 게이트는
marker `pg`이고 URL이 없으면 skip한다.

### DB처럼 (로컬 Postgres)

```bash
env \
  RQC_INTERNAL_AUTH_TOKEN=local-compose-render-only \
  RQC_CONTENT_ARTIFACT_HOST_PATH="${TMPDIR:-/tmp}" \
  RQC_DATABASE_URL=postgresql+psycopg://runtime:runtime-local-only@postgres:5432/rqc \
  RQC_MIGRATION_DATABASE_URL=postgresql+psycopg://migration:migration-local-only@postgres:5432/rqc \
  RQC_CONTENT_DATABASE_URL=postgresql+psycopg://content:content-local-only@postgres:5432/rqc \
  RQC_ADMIN_DATABASE_URL=postgresql+psycopg://admin:admin-local-only@postgres:5432/rqc \
  docker compose -f compose.yaml -f compose.local.yaml up -d postgres
export RQC_DATABASE_URL=postgresql+psycopg://rqc:rqc-local-only@localhost:54329/rqc
uv run alembic upgrade head
uv run python -m scripts.db_ops.content_release publish
uv run python -m scripts.db_ops.content_release verify
```

위 두 명령은 local/disposable smoke fixture를 채우는 repository operation이며 production
authoring 또는 publication interface가 아니다.

평가는 항상 outbox 워커가 처리한다(인라인 평가 모드는 없다). 일반 로컬 실행도 production과
같이 inline generation을 명시하며 generation-worker를 띄우지 않는다.

```bash
export RQC_AUTH_MODE=local
export GENERATION_EXECUTION_MODE=inline
uv run relationship-quest-chat-api
uv run relationship-quest-assessment-worker
uv run relationship-quest-turn-result-delivery-worker
```

`relationship-quest-generation-worker` executable과 Compose service는 rollback compatibility를
위해 남아 있지만, legacy worker topology를 명시적으로 검증할 때만 별도로 실행한다.

`RQC_DATABASE_URL`이 없으면 API는 프로세스 내 in-memory 저장소로 뜬다(경고 로그) —
워커가 붙을 수 없으므로 정산은 배리어 타임아웃으로 끝난다. 실제 플레이는 DB + 워커가 필요하다.

URL이 있으면 API와 worker는 PostgreSQL의 Aggregate release와 run snapshot만 읽는다.
`publish`는 git `data/` 전체를 세 불변 version과 release membership으로 컴파일한다.
왕다경만 따로 INSERT하지 않는다. 이미 발행된 version payload를 고치면 전체 중단한다.
내용을 바꾸려면 새 revision을 저작해 새 release를 발행한다. 새 head는 카탈로그와
**이후 새 run**에만 적용되고 진행 중 run은 `runtime.run_content_snapshots`를 유지한다.

재기동 가능한 로컬 inline 구성은 비밀값이 없는 `compose.inline.env`에
`GENERATION_EXECUTION_MODE=inline`로 고정되어 있다. 실제 provider 키가 든 `.env`를 먼저 읽고
inline 프로필을 나중에 읽어 값을 확정한다. 현재 inline 기동에서는 rollback compatibility
service인 `chat-generation-worker`를 시작하지 않는다.

```bash
docker build -f docker/chat-svc.Dockerfile -t relationship-quest-chat:local .
docker compose --env-file .env --env-file compose.inline.env \
  -f compose.yaml -f compose.local.yaml up -d \
  chat-api chat-worker chat-turn-result-delivery-worker
docker compose --env-file .env --env-file compose.inline.env \
  -f compose.yaml -f compose.local.yaml restart \
  chat-api chat-worker chat-turn-result-delivery-worker
```

상시 서비스와 로컬 PostgreSQL은 모두 `restart: unless-stopped`를 사용하므로 Docker daemon이
재기동되어도 같은 컨테이너 설정으로 복구된다. `down`은 컨테이너만 내리고, `down -v`만 DB
볼륨을 삭제한다.

운영 `deploy/roles.yaml` 순서는 `migrate` → API/워커다. authoring/review/promotion은 별도
backoffice deployment에서 수행하며 chat runtime에 writer credential을 주지 않는다.

### 로컬 DB 리셋 (파괴적)

로컬 override에서만 쓴다. `down -v`가 로컬 Compose DB 볼륨을 지우므로 그 안의 run,
정산, 발행 콘텐츠는 전부 사라진다. 확인 절차도 유예도 없다 — 로컬 전용이라 그렇다.
**먼저 지금 체크아웃을 `RQC_CHAT_IMAGE` 태그로 빌드한다.** 안 그러면 새 빈 DB에 옛 이미지의
`alembic upgrade head`가 붙어 head가 `0009_assessment_projection`(baseline `0001_initial_schema`)에 닿지 않는다.

이 리셋 뒤 정상 기동도 `GENERATION_EXECUTION_MODE=inline`이며 rollback compatibility service는
시작하지 않는다.

```bash
docker build -f docker/chat-svc.Dockerfile -t relationship-quest-chat:local .
docker compose --env-file .env --env-file compose.inline.env \
  -f compose.yaml -f compose.local.yaml down -v
docker compose --env-file .env --env-file compose.inline.env \
  -f compose.yaml -f compose.local.yaml up -d \
  chat-api chat-worker chat-turn-result-delivery-worker
curl --fail --silent http://127.0.0.1:8010/ready
```

canary는 이 명령이 아니다. `RQC_DEPLOY_ENV=canary`와 일곱 변수, 명시적 확인,
API/워커 정지를 요구하는 `scripts/chat_canary_reset.py`를 쓴다. production에서는
리셋이 **자동으로 거부**되고 평소의 migrate → `/ready` 추가 배포만 한다.
자세한 것은 [`docs/deployment/chat-svc-docker.md`](docs/deployment/chat-svc-docker.md).

## 콘텐츠

현재 저작 정본은 backoffice authoring workspace의 immutable revision이다. api-svc가 캐릭터와
챕터 UID의 authoritative ledger이며 chat-svc는 승인 release를 그 UID로 읽는다. git `data/`의
이름 붙은 JSON revision은 importer/fixture 및 과거 release evidence용 source다.

배포에서 `RQC_DATABASE_URL`이 있으면 API와 worker는 `data/`를 열지 않는다. backoffice
promotion이 Character, Chapter, Generation Profile의 불변 Aggregate version과 release
membership/head를 원자적으로 저장한다. 파일 source와 resolver는 import, fixture,
golden/unit-test 경계에만 남는다.

```text
backoffice approved immutable revision
  → promotion with expectedReleaseId
  → content.{character,chapter,generation_profile}_versions
  → content.release_characters / content.release_chapters
  → content.content_release_head

POST 세션
  → 릴리스는 조상에서 물려받고, 조상이 없으면 current head
  → runtime.run_content_snapshots 한 행에 세 version ID 고정
```

이미 열린 run과 worker는 current release head를 다시 보지 않는다. promotion은 카탈로그와
**이후 새 run**만 바꾼다. 같은 version key의 payload를 제자리 수정하면 publish가 전체
transaction을 중단한다. 고치려면 새 revision을 발행한다.

runtime 배포 순서는 **migrate → serve**다. 콘텐츠 변경은 독립 backoffice review/promotion이다.
첫 배포 전 직접 전환이므로 기존 DB는
in-place upgrade 대상이 아니라 reset 대상이다. 실제 개발·스테이징 reset과 최초 publish는
대상 환경을 확인하고 별도 승인 후 수행한다. 역할별 model-config revision은 애플리케이션의
generation policy가 소유한다. publish는 그 정책을 Generation Profile에 고정하며, 변경은
새 애플리케이션 릴리스로 발행한 이후의 새 run부터 적용된다.

| kind | 디렉터리 | 파일명 = revision |
|---|---|---|
| persona | `data/personas/` | `wang-dagyeong-r1.json` |
| relationship_profile | `data/relationship_profiles/` | 챕터마다 하나 |
| chapter_definition | `data/chapter_definitions/` | 게이트·장면·번들 pin |
| chapter_asset | `data/chapters/` | 장면 사실. `chapterAssetId`가 revision |
| split_prompt_bundle | `data/split_prompt_bundles/` | writer/assessor/final 문안 |
| activity | `data/activities/` | 지금 `musical-v1`, `photo-v1` |
| quest | `data/quests/` | 캐릭터 = 챕터 3장의 순서 |
| authoring selection manifest | `data/pointers/content-pointers-v1.json` | compiler가 포함할 ACTIVE quest를 UID로 선택 |

복제 뼈대는 왕다경 팩(`wang-dagyeong-quest-v4`와 `data/chapter_definitions/wang-*.json`)과
[`docs/character-authoring/r5-templates/`](docs/character-authoring/r5-templates/)다.

슬롯은 항상 **친해지기 → 썸타기 → 고백하기**다. 런타임 정체성은 전역 고유
`chapterUid`이고, definition 안의 authored chapter key는 프롬프트 콘텐츠에만 쓰인다.

### 캐릭터 만들기

코드에 캐릭터를 등록하지 않는다. JSON과 authoring selection manifest를 갱신한 뒤 새
Aggregate release를 발행한다.

1. **persona** — r5 스키마. 템플릿
   `docs/character-authoring/r5-templates/personas/authoring-template-r1.json`을
   복사해 `data/personas/<id>-r1.json`. 파일 stem = `revision`.
2. **활동** — 터미널이 뮤지컬/즉석사진이면 기존 `musical-v1` / `photo-v1`을 쓴다.
   새 활동 ID는 `data/activities/`만으로는 부족하다. `ObjectiveActivity` /
   `TopicActivity` enum이 아직 `MUSICAL`·`PHOTO`만 받는다.
3. **챕터 3장** — 아래 **챕터 넣기**대로 definition + asset + bundle + profile.
   슬롯별 터미널:
   | 슬롯 | `entryStage` | `terminalAction.type` | `routerStrategy` |
   |---|---|---|---|
   | 친해지기 | `STRANGER` | `USER_PROPOSE_ACTIVITY` | `ACTIVITY_INVITATION` |
   | 썸타기 | `ACQUAINTANCE` | `USER_CONFIRM_MUTUAL_INTEREST` | `MUTUAL_INTEREST_CONFIRMATION` |
   | 고백하기 | `FLIRTING` | `USER_CONFESS` | `CONFESSION` |
4. **quest-v4** — `data/quests/<id>-quest-vN.json`에
   `schemaVersion: character-quest-v4`, `characterUid`, `personaRevision`,
   `chapters[]`의 `chapterUid` + `chapterRevision` + `profileRevision`을 쓴다.
   배열 순서가 선행 챕터다.
5. **authoring selection manifest** — `data/pointers/content-pointers-v1.json`에
   `{ "kind": "quest", "key": "<characterUid>", "state": "ACTIVE", "revision": "<questRevision>" }`.
   이 파일은 compiler 입력을 고르는 Git 저작 manifest이며 runtime DB pointer가 아니다.
   `chapter_asset` 항목은 넣지 않는다. 자산 revision은 definition이 직접 참조한다.
6. **검증/승격** — git pack은 backoffice importer dry-run/apply로 workspace에 넣는다.
   immutable revision을 만든 뒤 Draft bridge, validation, evidence, independent review,
   promotion과 platform sync를 수행한다. 요청 예시는
   [`agent-character-onboarding.md`](docs/runbooks/agent-character-onboarding.md)가 정본이다.
   promotion이 새 release membership/head를 만든 뒤 이후 새 세션이
   그 release를 선택한다. 이미 열린 run은 기존 release의 세 Aggregate version ID가 담긴
   snapshot을 그대로 유지한다. 현재 backoffice publisher가 지원하는
   스키마·관계 단계·terminal action 범위 안의 팩은 이 순서로 승격하지만, 그 범위를
   확장하려면 먼저 코드를 배포해야 한다.

`module_registry.py`나 `first_meeting_contract()`에 항목을 추가하지 않는다.
새 `TerminalActionType` / 라우터 전략 / 관계 단계가 필요하면 그건 코드 배포다.

### 챕터 넣기 (기존 캐릭터에 장면을 바꾸거나 한 장을 고칠 때)

한 챕터는 네 JSON이 한 세트다. 제자리 수정 금지, 새 revision.

1. **asset** — `data/chapters/<scene>-context-vN.json`. `chapterAssetId`, `chapterId`,
   `sceneFacts`, 필요하면 `relationshipCanon` / `activityCandidates`.
2. **bundle** — `data/split_prompt_bundles/<name>-rN.json`. dialogue / assessment /
   final 문안과 `modelConfigRevision`. 왕다경 초면은
   `wang-first-meeting-night-store-r2.json`을 복사해 장소·활동 문장만 바꾼다.
3. **definition** — `data/chapter_definitions/<name>-vN.json`.
   `chapterAssetRevision`, `splitPromptBundleRevision`, 게이트
   (`minPositiveMeaningful`, prerequisite, `passAct`), `terminalAction`.
   `chapterId`는 그 캐릭터 전용이어야 한다.
4. **profile** — `data/relationship_profiles/<id>-<slot>-rN.json`. persona revision·
   `chapterId`·`appliesToStage`가 definition과 맞아야 `validate_for`를 통과한다.
5. **quest를 새 revision으로** — `chapters[i].chapterRevision` /
   `profileRevision`만 바꾼 파일을 하나 더 만들고 authoring selection manifest가 그
   revision을 선택하게 한다. publish는 새 Aggregate release를 만들며 진행 중 run은 기존
   `run_content_snapshots`를 유지한다.

한서윤 게이트 숫자(meaningful 4 등)를 바꾸려면
`data/chapter_definitions/first-meeting-cafe-han-musical-v2.json`을 고치지 말고
`…-v3`를 만든 뒤 `han-seoyun-quest-v4`가 그걸 pin하게 한다.
일반 턴 예산은 발행본이 아니라 코드가 소유한다 —
`domain/chapter/limits.py`의 `CHAPTER_TURN_LIMIT`(현재 10)이 정본이고, 정의 파일의
값이 이를 바꾸지 못한다.

## 프론트 (POC)

`characterSlug`와 `chapterSlug`는 nullable 표시 메타데이터다. 생략·중복·변경돼도
정렬, 검색, 프롬프트, 게이트, 세션, 캐시 동작에 어떤 영향도 주지 않는다. 경로,
query, body에는 UUID만 사용하며 slug fallback이나 UID 매핑표를 두지 않는다.

`apps/poc-web`은 챕터 카드를 `GET /v1/characters/{characterUid}`에서 받는다.
게이트는 `npm run build`다.

```bash
cd apps/poc-web
npm install
npm run build
VITE_API_BASE_URL=http://127.0.0.1:8010 npm run dev
```

운영에서 API는 `RQC_CORS_ORIGINS`가 없거나 `*`이면 기동을 거부한다. 로컬 기본은
`http://127.0.0.1:5173,http://localhost:5173`이다.

POC의 `sendMessageStream`은 옛 POST SSE를 아직 탄다. 현행 계약은 202 + `GET /events`다.
새 연동은 POC가 아니라 내부 API md를 구현한다.

## 평가

현재 제품 검증은 split Golden이다. 명령은 기본 dry-run이고 `--execute`와 provider 키가
있어야 실호출한다.

평가 하네스는 별도 distribution `relationship-quest-eval`(`packages/relationship-quest-eval`,
import `relationship_quest_eval`)이며 `uv sync`가 함께 설치한다. 명령 이름은 그대로다. 평가
실행 환경은 `.env.eval`(`docs/evaluations/evaluation-environment-policy.md`).

```bash
relationship-quest-eval validate-split-chapter-dataset \
  --dataset data/evaluation/core-split-chapter-golden-v5.3.1

relationship-quest-eval run-split-chapter-live \
  --dataset data/evaluation/core-split-chapter-golden-v5.3.1 \
  --scenario-id split_arranged_early_proposal_hold_07
```

결합형 Golden v1~v4, `run-chapter-live`, 옛 Langfuse bundle 동기화는 회귀 자료다.
신규 제품 경로의 동작이나 배포 게이트가 아니다. 평가 운영은
[`docs/evaluations/evaluation-criteria-and-langfuse-runbook.md`](docs/evaluations/evaluation-criteria-and-langfuse-runbook.md).

## 그 외 문서

- 제품 SSOT: `docs/product/relationship-quest-character-chat-prd.md`
- split SDD: `docs/specs/06-split-dialogue-async-assessment-final-settlement-sdd-v1.md`
- 챕터 계약 일반화: `docs/specs/07-chapter-contract-generalization-first-date-runtime-sdd-v1.md`
- SDD 인덱스: `docs/specs/core-development-sdd-index.md`
- DB 스키마 이유: `docs/deployment/chat-svc-schema.md` (HTML: `docs/deployment/chat-svc-schema.html`)
- 기술 부채 대장: `docs/tech-debt.md` (2026-09-05 전수 조사; 안전 삭제·문서 드리프트·구조 개선·제품 판단 4개 묶음)
