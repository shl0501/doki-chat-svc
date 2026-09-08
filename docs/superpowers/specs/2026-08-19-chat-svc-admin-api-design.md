# chat-svc admin API 설계

- 대체됨(2026-09-07 인덱스 감사): 폐기 → `2026-08-24-character-pack-admin-control-plane-design.md` — 운영 조치 API 6개·`runtime.admin_actions`·migration 0012는 만들어지지 않음. 본문은 역사 기록으로 불변. 인덱스는 `README.md`.
- 작성일: 2026-08-19 (브레인스토밍), 스펙 작성 2026-08-20
- 상태: DRAFT — 사용자 리뷰 대기
- 선행 정본: `docs/deployment/chat-svc-internal-api.md`(사용자 API 계약),
  `docs/runbooks/chat-svc-incidents.md`(현행 수동 조치),
  `docs/evaluations/llm-service-architecture-session-20260812.md`
  (얇은 게이트웨이·기능별 수직 서비스·담당자 경계 = 서비스 경계)

## 배경과 목표

chat-svc에는 admin이 없다. 운영 관측은 SQL·로그·runbook 수동 절차뿐이고, runbook이
"승인된 절차로만"이라 부르는 조치(FAILED assessment 재큐, 좌초 run 해제)에 승인된
절차가 실제로는 없다. 멘토 피드백: admin은 필수다.

플랫폼에는 공용 admin(백오피스)이 있거나 생길 예정이다. 따라서 chat-svc의 몫은
**admin API 계약**이다 — 화면 없음, 공용 admin이 사설망에서 호출한다. 사용자 API
계약을 chat-svc가 소유한 OpenAPI로 발행하고 Platform이 맞추는 구조와 같다.

원칙: **꼭 필요한 것만.** v1은 "이게 없으면 admin이 제 역할을 못 하는가"를 통과한
것만 담는다 — 읽기 4개, 조치 2개. 잘라낸 후보는 §비목표에 남긴다.

## 사용자 결정 기록 (2026-08-19)

| 질문 | 결정 |
|---|---|
| admin 범위 | 운영 관측·운영 조치·콘텐츠/설정·사용자 데이터 검수 — 단 꼭 필요한 것만 |
| 호출자 | 플랫폼 공용 admin(있거나 생길 예정). chat-svc는 API만, 화면 없음 |
| 배포 형태 | **B: 같은 이미지, 별도 엔트리포인트**(자기 포트). 같은 이미지가 스키마 skew를 막고, 격리는 배포 단위·네트워크가 맡는다 |
| 과잉 설계 제거 | 1차 초안에서 events 재생·user overview·content/health/config 3분할·recover-leases·감사 json 컬럼을 잘라냄(§비목표) |

## 1. 아키텍처·배포

- **프로세스**: 같은 패키지·같은 이미지, 새 엔트리포인트
  `relationship-quest-admin-api`(`relationship_quest_chat.adapters.http.admin_main:main`,
  기본 포트 8081). compose 서비스 `chat-admin-api` 1개 추가 — assessment/generation
  워커와 같은 "command만 다른 컨테이너" 패턴. **Platform 공개 프록시는 이 포트를
  모른다.** 공용 admin만 사설망으로 붙는다.
- **hex 배치**:
  - 인바운드 어댑터 `adapters/http/admin_app.py` — FastAPI, admin 라우트만.
    `adapters/http/app.py`(사용자 API)는 admin의 존재를 모른다.
  - 애플리케이션 `application/admin/queries.py`(`AdminQueries`),
    `application/admin/actions.py`(`AdminActions`) — 포트만 본다.
  - 포트 `ports/admin_repository.py` — 교차 사용자 조회·조치·감사 기록.
    기존 `ChapterRunRepository`는 소유자 스코프(`user_id` 필수) 조회만 가지므로
    손대지 않는다. admin 전용 읽기를 **따로** 두는 이유: 사용자 API가 실수로
    교차 사용자 조회 능력을 얻지 못하게 하는 구조적 차단이다.
  - 어댑터 `adapters/storage/postgres/admin_repository.py` +
    `InMemoryAdminRepository`(`adapters/storage/in_memory.py` 옆,
    `InMemoryChapterRunRepository`와 같은 저장 위에서 동작).
- **DB**: `RQC_DATABASE_URL` runtime 롤 그대로(조치·감사 쓰기 필요). admin
  엔트리포인트는 워커처럼 **`RQC_DATABASE_URL` 필수**(없으면 기동 거부) —
  `InMemoryAdminRepository`는 테스트 전용이다. `application_name`으로 프로세스
  구분. 별도 DB 계정은 두지 않는다 — 권한 분리는 프로세스·네트워크 경계가 맡는다.
- **무거운 읽기**(전사 전체)는 사용자 API와 다른 프로세스라 사용자 지연에 섞이지
  않는다.

## 2. 인증·감사

- **헤더(전 라우트 필수)**:

| 헤더 | 필수 | 계약 |
|---|---:|---|
| `X-RQC-Admin-Token` | yes | 새 비밀 `RQC_ADMIN_AUTH_TOKEN`. `RQC_INTERNAL_AUTH_TOKEN`과 같은 값이면 **기동 거부** |
| `X-Actor-Id` | yes | 공용 admin이 인증한 운영자 id, trim 후 1–128자. 없으면 401 |
| `X-Request-Id` | no | 상관 id, 없으면 생성 |

- 인증 실패는 전부 401이고 본문에 어느 쪽이 틀렸는지 적지 않는다. 브라우저
  토큰·쿠키·CORS 없음. `/live`·`/ready`만 무인증.
- **감사**: 모든 조치(POST)는 `runtime.admin_actions`에 **조치와 같은 트랜잭션**으로
  1행. 읽기는 기록하지 않는다(액세스 로그로 충분). 감사 행은 append-only —
  수정·삭제 API 없음.
- **멱등**: 조치는 자연 멱등 — 이미 원하는 상태면 200 + `changed:false`.
  별도 idempotency key 헤더는 두지 않는다(감사 행이 중복 시도를 보여준다).
- **로그 규율**: 사용자 API와 동일 — 전사 본문·토큰·`ttsClientId`·DSN을 로그에
  남기지 않는다.

## 3. 읽기 API (4개)

공통: 최신순, `limit`(기본 20, 최대 100) + opaque `before` 커서. camelCase,
unknown field는 호출자가 무시. 존재 은닉 없음(404 = 진짜 없음 — 호출자가 이미
전권 admin이다).

### `GET /admin/v1/runs`

필터: `userId` · `characterId` · `status`(`ACTIVE|RESOLVING|COMPLETED|ABANDONED`).
run 요약 행: `runId` · `userId` · `playthroughId` · `playthroughStatus` ·
`characterId` · `chapterId` · `status` · `outcome`(null 가능) · `currentTurnNo` ·
`assessedThroughTurn` · `contentReleaseId` · `startedAt` · `completedAt`.
사용자 검수 진입점은 이 엔드포인트의 `userId` 필터다(별도 user 엔드포인트 없음).

### `GET /admin/v1/runs/{runId}`

사용자 API의 Run DTO(debug 포함)에 admin 추가분을 얹는다:

- `contentRevisions` pin 전체, `carryoverFromRunId`
- **전사 원문**: opening + 턴별 `{turnNo, userMessage, characterDialogue,
  assessmentStatus}` (검수 요건 — §6 프라이버시 참조. `assessmentStatus`는 그 턴
  assessment 잡의 `PENDING|RUNNING|DONE|FAILED`, 잡이 없으면 — 인라인 모드 등 —
  반영 여부에 따라 `DONE`/`null`)
- `settlement`(outcome · characterAct · digest), 최종 대사
- 이 run의 잡: `generationJobs[]`(jobId · status · attempts · errorCode ·
  leaseExpiresAt · 시각), `assessmentJobs[]`(turnNo · status · attempts ·
  nextRetryAt · leaseExpiresAt)

### `GET /admin/v1/jobs`

필터: `kind`(`generation|assessment`, 필수) · `status`(기본 `FAILED`).
행: `runId` · (`jobId` | `turnNo`) · `status` · `attempts` · `errorCode`(있으면) ·
`leaseExpiresAt` · `nextRetryAt` · `updatedAt`. 목적은 FAILED 발견이다 —
나이 계산·lease 만료 필터 같은 파생값은 v1에 없다.

### `GET /admin/v1/system`

한 화면이 볼 값 하나로 합친다:

```jsonc
{
  "queues": {
    "generation": { "PENDING": 0, "GENERATING_TEXT": 1, "…": 0, "FAILED": 2 },
    "assessment": { "PENDING": 3, "RUNNING": 1, "DONE": 118, "FAILED": 1,
                     "oldestPendingSeconds": 42.0 }
  },
  "contentReleaseId": "rel_…",
  "config": {                       // 비밀 제외 유효 설정
    "environment": "production",
    "assessmentMode": "enqueue",
    "ttsDispatchMode": "sentence",
    "ttsWired": true, "vodWired": false
  },
  "database": "ok"
}
```

## 4. 조치 API (2개)

공통: POST, 바디에 `reason`(필수, trim 후 1–500자 — 422), 성공 응답
`{ "changed": true|false, "target": { …현재 상태… }, "auditId": "adm_…" }`.
오류: 401 · 404 · 409(불가능한 전이) · 422.

### `POST /admin/v1/jobs/assessment/{runId}/{turnNo}/requeue`

`FAILED → PENDING`. `next_retry_at`을 클리어하고 `attempts`는 유지한다(이력).
runbook의 "재현 가능한 config 복구 후 선택 재queue"를 API로 만든 것 — 재큐 전에
원인(콘텐츠·프롬프트·provider)을 복구하는 판단은 여전히 운영자 몫이다.

- 이미 `PENDING`/`RUNNING` → 200 `changed:false`
- `DONE` → 409 (되돌릴 상태가 아님)

### `POST /admin/v1/runs/{runId}/close`

`ACTIVE|RESOLVING → ABANDONED`. 원자적 UPDATE 하나다 —
`WHERE status IN ('ACTIVE','RESOLVING')` + `state_version` 범프. 매치 0행이면
재조회해서 터미널 상태로 `changed:false`를 돌려준다(별도 CAS 입력·409 없음 —
어느 순서로 경합해도 "닫혔다" 아니면 "이미 끝나 있었다"로 수렴한다).

- 좌초 run 해제가 목적이다. playthrough는 그대로 `ACTIVE`로 남고, journey는
  ABANDONED run을 열린 run으로도 정산으로도 세지 않으므로 그 챕터는
  `AVAILABLE`로 돌아간다 — 사용자는 새 run을 시작할 수 있다(현행
  `application/journey.py` 상태 계산으로 확인, 코드 변경 없음).
- `state_version` 범프 때문에 진행 중 생성 잡·턴 커밋은 CAS 충돌
  (`ConcurrentRunUpdate`)로 stale 처리되어 닫힌 run에 commit하지 못한다.
- 이미 `COMPLETED`/`ABANDONED` → 200 `changed:false`

### generation 잡 재큐를 두지 않는 이유

같은 `clientMessageId` 재전송이 이미 사용자 계약의 복구 경로다(`502
GENERATION_FAILED` → 같은 키 재시도). admin이 뒤에서 재큐하면 SSE 이벤트
순서·correlationId 계약이 앱 몰래 움직인다. 두 번째 쓰기 경로를 만들지 않는다.

## 5. 데이터 모델·포트

### migration `0012_admin_actions`

`runtime.admin_actions` — append-only:

| 컬럼 | 타입 | 비고 |
|---|---|---|
| `id` | text pk | `adm_` + uuid |
| `actor_id` | text not null | `X-Actor-Id` |
| `action` | text not null | `REQUEUE_ASSESSMENT` \| `CLOSE_RUN` |
| `target_type` | text not null | `assessment_job` \| `chapter_run` |
| `target_id` | text not null | `{runId}:{turnNo}` \| `{runId}` |
| `reason` | text not null | 바디의 reason |
| `request_id` | text | 상관 id |
| + `created_at` | timestamptz | |

인덱스: `(target_type, target_id, created_at desc)`, `(actor_id, created_at desc)`.
기존 테이블 변경 없음 — `ABANDONED`는 이미 `ck_chapter_runs_status`에 있고 이번에
처음 쓰일 뿐이다.

### 포트 `ports/admin_repository.py`

`AdminRepository`(Protocol) 6메서드 + DTO(frozen dataclass):

```text
읽기: list_runs(filters, limit, before) / run_detail(run_id)
      / list_jobs(kind, status, limit, before) / system_overview()
조치: requeue_assessment(run_id, turn_no, *, audit: AuditEntry)
      close_run(run_id, *, audit: AuditEntry)
```

조치 메서드는 `AuditEntry(actor_id, action, target_type, target_id, reason,
request_id)`를 받아 **같은 트랜잭션**에서 감사 행을 쓴다 — 이것이 포트 계약이다.
pg·in-memory 두 구현이 같은 결과를 내는지 계약 테스트로 고정한다(pg는 `-m pg`).

## 6. 오류·보안·프라이버시

- 전사 원문 노출은 검수 요건이다. 운영자 인증·권한·화면 접근 통제는 공용 admin의
  책임이고, chat-svc는 actor id를 감사에 남기는 것까지 한다.
- 응답 로그·트레이스에 전사 본문 없음. `ttsClientId`는 admin 응답에도 싣지 않는다
  (capability — 아는 것 자체가 능력이다).
- rate limit 없음(사설망 + 단일 호출자). production에서 `RQC_ADMIN_AUTH_TOKEN`
  미설정이면 기동 거부.

## 7. 테스트·문서·게이트

- **테스트**(도커 없는 기본 스위트로 전부, pg는 marker):
  - 인증: 토큰/actor 401 매트릭스, 토큰 동일값·production 미설정 기동 거부
  - 읽기 4개: 응답 골격·필터·커서·404
  - 조치 2개: 전이·`changed:false` 멱등·requeue의 DONE 409·**감사 행이 같은
    트랜잭션에서 기록**·경합(닫는 중 턴 커밋) 수렴
  - close 후: journey `AVAILABLE`·새 run 생성 가능·진행 중 생성 잡 stale 처리
  - 계약: in-memory ↔ pg 동일 결과
  - hex: `admin_app`은 `application/admin`·ports만 import, `adapters/http/app.py`는
    admin을 import하지 않음(`tests/test_hexagonal_boundaries.py`에 추가)
- **문서**: `docs/deployment/chat-svc-admin-api.md`(계약 정본, 공용 admin 담당자
  대상 — OpenAPI는 admin 앱이 `/openapi.json`으로 자체 발행),
  `chat-svc-docker.md`(서비스·`RQC_ADMIN_AUTH_TOKEN`·포트), runbook의 "안전한 조치"
  열에서 재큐·run 해제를 admin 엔드포인트로 갱신, CLAUDE.md §2·§5 한 줄.
- **게이트**: `scripts/gate_serving.sh` 그대로(admin 코드는 서빙 레인).
  `compose.yaml`에 `chat-admin-api` 서비스 추가.

## 비목표 (v1에서 자른 것 — 후속 후보)

| 후보 | 자른 이유 |
|---|---|
| `GET /runs/{id}/events` 재생 | 디버깅 편의. 인시던트는 로그·SQL로 충분 |
| `GET /users/{id}` overview | `GET /runs?userId=`와 중복 |
| content pointer 표·drift 조회 | 서빙 이미지에 `data/`가 없어 drift는 CLI `verify` 몫. release id는 `/system`에 |
| `POST /jobs/recover-leases` | 워커가 매 폴링마다 이미 회수(`recover_expired_*`) |
| generation 잡 재큐 | §4 — 사용자 계약(`clientMessageId` 재전송)과 충돌 |
| content pointer 롤백 | "publish는 CLI·불변" 규율의 두 번째 쓰기 경로. 읽기부터 |
| settlement 강제 생성·status 임의 변경 | runbook 금지 사항 |
| 사용자 데이터 삭제·프로필 | Platform 소유·정책 합의 뒤 |
| 감사 `request_json`/`result_json` | 누가·무엇을·왜·언제면 충분 |
| 전사 본문 검색 | 인덱스·프라이버시 부담 대비 v1 불필요 |
| rate limit·별도 DB 계정 | 사설망 단일 호출자, 경계는 프로세스·네트워크가 맡음 |

## 열린 항목 (chat-svc 밖)

- 공용 admin의 실체·계약이 확정되면 헤더 이름(`X-Actor-Id`)과 운영자 id 형식을
  그쪽 규약에 맞춰 재확인한다. 그때까지 이 문서가 계약 정본이다.
- 사용자 표시 이름(프로필) 주입은 별건이다 — Platform이 소유하고 chat-svc는
  헤더로 받아 run에 pin하는 방향으로 별도 스펙.
