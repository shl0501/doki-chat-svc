# chat-svc Docker 프로덕션 베이스라인 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use
> `superpowers:subagent-driven-development` (recommended) or
> `superpowers:executing-plans` to implement this plan task-by-task. Every task follows
> RED → GREEN → REFACTOR → verification, and uses checkbox (`- [ ]`) tracking.

**Goal:** OAuth 로그인과 외부 세션을 완료한 Platform API가 호출하는 내부 서비스로
`chat-svc`를 패키징한다. 현재 구현된 캐릭터 journey, 챕터 채팅, 재접속 복원, assessment worker,
PostgreSQL 무결성을 보존하면서 migration·content publish·API·worker가 안전한 순서로 배포되는
Docker 프로덕션 기준선을 만든다.

**Deployment unit:** 이 계획의 배포 대상은 **chat-svc만**이다. chat-svc는 하나의 backend image와
그 image에서 실행되는 네 역할로 구성한다.

1. `chat-api`: Platform API가 호출하는 내부 HTTP/SSE API
2. `chat-worker`: PostgreSQL assessment outbox 소비자
3. `chat-migrate`: Alembic one-shot job
4. `chat-content-publish`: versioned content publish + verify one-shot job

Platform API, OAuth provider, browser frontend, edge load balancer, Platform API의 DB는 구현 범위 밖이다.
다만 chat-svc가 안정적으로 붙을 수 있도록 서비스 간 입력·인증·SSE 계약은 이 계획에서 고정한다.

**Architecture:**

```text
Browser
  │ OAuth/session
  ▼
Platform API                           별도 서비스·별도 DB·별도 배포
  │ authenticated internal request
  │ X-User-Id + X-Request-Id + X-RQC-Internal-Token
  │ REST / proxied SSE
  ▼
┌──────────────────── chat-svc boundary ─────────────────────┐
│                                                            │
│  chat-api ───────────────────────────────────────────┐      │
│    │ journey/session/message/finalize                │      │
│    │                                                 ▼      │
│    └──────────────────────────────▶ chat PostgreSQL         │
│                                      ▲       │              │
│  chat-worker ─── LLM providers ◀─────┘       │ outbox       │
│                                              │              │
│  chat-migrate ───────── schema ──────────────┤              │
│  chat-content-publish ─ content release ─────┘              │
│                                                            │
└────────────────────────────────────────────────────────────┘
```

**Ownership boundary:**

- Platform API owns OAuth, login session, user lifecycle, external authorization, rate limit, public API DTO,
  and browser-facing CORS/cookie policy.
- chat-svc owns chat PostgreSQL의 `runtime`/`content` schema, playthrough/run/transcript/settlement,
  content releases/pins, assessment outbox, LLM calls, internal chat DTO and idempotency.
- chat-svc stores only Platform API가 발급한 opaque stable `user_id`. OAuth token, email, profile,
  refresh token은 저장하지 않는다.
- Platform DB와 chat DB 사이에 FK를 만들지 않는다. user 존재성은 Platform API가 요청 전에
  보장하고, 삭제/익명화 동기화는 이후 별도 lifecycle API 또는 event 계약으로 추가한다.

**Tech Stack:** Python 3.12, FastAPI/Uvicorn, SQLAlchemy Core + psycopg 3, Alembic,
PostgreSQL 17, Docker/Compose, pytest, ruff, structured JSON logs, Prometheus-compatible metrics.

**정본:**

- 서비스 설계:
  `docs/superpowers/specs/2026-08-10-llm-service-production-architecture-design.md`
- 콘텐츠 DB 설계:
  `docs/superpowers/specs/2026-08-13-content-schema-v2-design.md`
- 구현 기준: commit `8fd7fe4`의 resumable journey와
  `0007_canonical_active_playthrough`
- 계획 작성 시 HEAD: `a8bada9`

## 구현 상태 (2026-08-14)

- 완료: Task 1~8의 P0 범위와 Task 10 runbook/restore 실증
- 검증: backend `1566 passed, 142 skipped`; PostgreSQL `144 passed`; image build,
  Compose restart/idempotency smoke, 새 DB backup/restore smoke 통과
- 다음 단계: Task 9의 구조화 metrics 확장과 Task 11의 GitHub Actions 자동화
- 의도적 잔여 제한: 실제 자유 채팅 endpoint, SSE `Last-Event-ID` durable replay,
  Platform API OAuth/proxy 구현은 이 저장소 범위 밖

## 완료 정의

아래가 모두 충족돼야 완료다.

1. backend image 하나를 git SHA로 빌드하고, 같은 digest로 API/worker/migrate/content job을 실행한다.
2. 빈 chat DB에서 `alembic upgrade head` → content `publish` → `verify`가 성공한 뒤에만 API와
   worker가 ready가 된다.
3. production에서 DB URL, Platform API service credential, provider 설정이 빠지면 즉시 실패한다.
   in-memory repository로 조용히 강등하지 않는다.
4. chat-api는 public port를 직접 publish하지 않고 Platform API가 붙은 internal network에서만
   접근 가능하다.
5. Platform API가 인증한 user id로 journey 조회, session resume/create, message, finalize를 호출할
   수 있고 다른 user의 run에는 접근할 수 없다.
6. API restart와 worker lease recovery 뒤에도 같은 session/transcript와 정확히 한 번의 정산 결과가
   유지된다.
7. `/live`와 `/ready`가 분리되고, readiness는 DB·migration head·content release를 실제 확인한다.
8. chat DB backup을 새 DB에 복원해 journey/transcript/outbox가 보존됨을 자동 smoke로 증명한다.
9. full backend test, PG contract, image build, Compose smoke가 모두 0 failure다.

## 범위

### 포함

- chat-svc typed runtime config와 production fail-closed
- 공용 PostgreSQL engine/pool 정책
- internal service authentication과 opaque user identity 검증
- chat-api liveness/readiness/error/input contract
- worker 운영 설정, graceful shutdown, non-mutating health check
- backend immutable image와 `.dockerignore`
- migration/content/API/worker 배포 DAG
- Platform API 연동 및 SSE proxy 계약
- 구조화 로그, 최소 metrics, alert 기준
- chat DB backup/restore, deploy/rollback/incident runbook
- chat-svc CI/release gate
- 현재 구현과 어긋난 프로덕션 스펙의 API/DB 예시 정정

### 제외

- Platform API/OAuth/session 구현
- browser frontend 빌드·배포·CORS 구성
- Platform DB schema와 user table
- 실제 자유 채팅 endpoint. 현재는
  `capabilities.freeChat.unlocked/unlockedAt` signal까지만 제공
- Kubernetes/ECS/Terraform 및 cloud vendor 선정
- TTS/video 서비스, MQ/event bus, 전체 async 전환
- 기존 text id의 UUID 전환 또는 runtime/content schema 재설계

## 현재 구현에서 유지할 불변식

- 캐릭터별 canonical `ACTIVE` playthrough는 user당 최대 1개다.
- playthrough당 open chapter run은 최대 1개다.
- 카드 상태는 `LOCKED/AVAILABLE/IN_PROGRESS/PASSED/FAILED`; HOLD/FAIL은 latest outcome으로
  구별된다.
- `POST /v1/me/characters/{character_id}/chapters/{chapter_id}/session`은
  `Idempotency-Key`가 필수이며 open run을 복원하거나 새 run을 만든다.
- `clientMessageId`와 `clientActionId`는 retry idempotency key다.
- 마지막 챕터 PASS는 run settlement와 playthrough `ACTIVE → COMPLETED`를 한 트랜잭션에서 처리한다.
- free-chat unlock은 completed playthrough history에서 파생되며 새 ACTIVE journey와 공존한다.
- 콘텐츠 저작 정본은 git `data/`, serving 정본은 chat DB의 `content` schema다. run은 release와
  revision을 pin하므로 publish 이후에도 진행 중 대화가 변하지 않는다.
- `runtime`과 `content` schema 경계는 현재 적절하다. `0007`은 수정하지 않고, 새 persistence
  요구가 나오지 않는 한 `0008`을 만들지 않는다.

## Platform API → chat-svc 내부 호출 계약

### Required headers

| Header | Owner | Meaning |
|---|---|---|
| `X-User-Id` | Platform API | OAuth identity를 매핑한 opaque stable id. trim 후 1~128자 |
| `X-Request-Id` | Platform API 또는 chat-svc | 서비스 간 correlation id. 없으면 chat-svc가 생성 |
| `X-RQC-Internal-Token` | deployment secret | Platform API service credential. browser에 전달 금지 |
| `Idempotency-Key` | Platform API/client orchestration | session resume/create retry key |

### Rules

1. Platform API는 외부에서 받은 위 헤더를 전부 제거한 뒤 자기 값으로 재작성한다.
2. user OAuth access/refresh token은 chat-svc로 전달하지 않는다.
3. chat-svc는 production에서 valid internal token과 `X-User-Id`를 둘 다 요구한다.
4. token 비교는 constant-time이며 token/user id를 로그에 남기지 않는다.
5. browser-facing endpoint path/DTO는 Platform API가 소유한다. chat-svc `/v1/*`는 internal API다.
6. SSE는 Platform API가 streaming proxy하고 buffering/compression을 끈다.
7. Platform API timeout은 chat-svc provider timeout + finalization buffer보다 길어야 한다.

## 배포 불변식

1. API replica가 startup에서 migration/publish를 실행하지 않는다.
2. migration은 one-shot singleton job이고 성공 종료 후 content job이 실행된다.
3. content job은 `publish` 후 `verify` drift 0을 확인한다.
4. API와 worker는 동일 backend image digest와 동일 content/migration code를 사용한다.
5. production chat DB는 Platform DB와 별도 database/credential을 사용한다.
6. chat DB user는 runtime DML 권한과 migration DDL 권한을 분리한다. 최소한 production에서는
   API/worker credential로 schema 변경이 불가능해야 한다.
7. 이후 migration은 expand → backfill → switch → contract 순서로 작성한다.
8. secret과 `.env`는 image layer, source control, structured log에 포함하지 않는다.
9. 한 컨테이너는 Uvicorn 1 process가 기본이다. 확장은 replica 단위로 하고 DB pool/provider
   concurrency 예산을 replica 수와 함께 계산한다.
10. chat-api, metrics, PostgreSQL은 public network에 노출하지 않는다.

## 목표 파일 구조

```text
.dockerignore
.env.chat.example
compose.yaml                              # chat-svc production-like reference
compose.local.yaml                        # local PostgreSQL + port override
docker/chat-svc.Dockerfile
.github/workflows/chat-svc-ci.yml
scripts/chat_compose_smoke.sh
scripts/chat_restore_smoke.sh

src/relationship_quest_chat/config.py
src/relationship_quest_chat/adapters/storage/postgres/engine.py
src/relationship_quest_chat/observability.py
src/relationship_quest_chat/poc_api/__main__.py
src/relationship_quest_chat/poc_api/app.py
src/relationship_quest_chat/chat_worker/__main__.py
src/relationship_quest_chat/chat_worker/loop.py

tests/test_runtime_config.py
tests/test_postgres_engine.py
tests/test_poc_api_health.py
tests/test_poc_api_internal_auth.py
tests/test_chat_worker_main.py
tests/test_observability.py

docs/deployment/chat-svc-docker.md
docs/deployment/platform-api-chat-contract.md
docs/runbooks/chat-svc-deploy-rollback.md
docs/runbooks/chat-db-backup-restore.md
docs/runbooks/chat-svc-incidents.md
```

---

### Task 1: chat-svc 설정을 typed fail-closed boundary로 수렴

**Files:**

- Create: `src/relationship_quest_chat/config.py`
- Create: `tests/test_runtime_config.py`
- Create: `.env.chat.example`
- Modify: `.env.example`

**Interfaces:**

- `RuntimeSettings.from_env() -> RuntimeSettings`
- `validate_api()`, `validate_worker()`, `validate_job(role)`
- production 필수: `RQC_ENV=production`, `RQC_DATABASE_URL`,
  `RQC_AUTH_MODE=trusted-header`, `RQC_INTERNAL_AUTH_TOKEN`, provider key,
  `RQC_ASSESSMENT_MODE=enqueue`
- API: `RQC_API_HOST=0.0.0.0`, `RQC_API_PORT=8010`,
  `RQC_PROVIDER_MAX_CONCURRENCY`
- DB: `RQC_DB_POOL_SIZE`, `RQC_DB_MAX_OVERFLOW`, `RQC_DB_POOL_TIMEOUT_SECONDS`,
  `RQC_DB_POOL_RECYCLE_SECONDS`, `RQC_DB_CONNECT_TIMEOUT_SECONDS`,
  `RQC_DB_STATEMENT_TIMEOUT_MS`
- worker: `RQC_WORKER_POLL_SECONDS`, `RQC_WORKER_BATCH_SIZE`,
  `RQC_WORKER_LEASE_SECONDS`, `RQC_WORKER_MAX_ATTEMPTS`,
  `RQC_WORKER_BACKOFF_BASE_SECONDS`

- [ ] **Step 1: RED tests**

  production 필수 env를 하나씩 제거하는 parametrized test를 작성한다. production에서 DB URL이
  없을 때 in-memory로 내려가는 현행 경로가 실패하는 테스트를 반드시 포함한다. development에서만
  명시적 local/in-memory가 가능한 양성 테스트를 둔다.

- [ ] **Step 2: 실패 확인**

  Run: `uv run pytest tests/test_runtime_config.py tests/test_poc_api_app.py -v`

- [ ] **Step 3: parser 구현**

  frozen dataclass로 bool/int/float/enum parsing과 범위를 중앙화한다. worker lease는 provider의 최대
  timeout보다 길어야 하고, pool/concurrency/batch는 양수여야 한다. production의 중요한 값은
  암묵적 fallback을 두지 않는다.

- [ ] **Step 4: env examples 작성**

  실제 secret은 넣지 않는다. Platform API가 호출하므로 chat-api CORS는 production에서 disabled가
  기본이며, 기존 `RQC_CORS_ORIGINS`는 local direct test용 선택값으로만 남긴다.

- [ ] **Step 5: 검증·커밋**

  Run: `uv run pytest tests/test_runtime_config.py -q && uv run ruff check src/relationship_quest_chat/config.py tests/test_runtime_config.py`

  Commit: `feat(chat-svc): 프로덕션 설정을 fail-closed로 검증한다`

---

### Task 2: PostgreSQL engine과 권한 경계를 단일화

**Files:**

- Create: `src/relationship_quest_chat/adapters/storage/postgres/engine.py`
- Create: `tests/test_postgres_engine.py`
- Modify: `src/relationship_quest_chat/poc_api/app.py`
- Modify: `src/relationship_quest_chat/chat_worker/__main__.py`
- Modify: `src/relationship_quest_chat/content_cli/__main__.py`
- Modify: `migrations/env.py`

**Interfaces:**

- `build_postgres_engine(settings, *, role) -> sa.Engine`
- `check_database(engine) -> None`
- runtime engine: `pool_pre_ping=True`, bounded pool, connect/statement timeout,
  `application_name`, explicit dispose
- migration/content role은 별도 DB URL을 선택 가능:
  `RQC_MIGRATION_DATABASE_URL`, `RQC_CONTENT_DATABASE_URL`; 없으면 local에서만 runtime URL fallback

- [ ] **Step 1: RED tests**

  engine 옵션과 application name을 검증한다. production에서 migration role이 runtime-only
  credential을 쓰도록 조용히 fallback하지 않는 테스트를 둔다.

- [ ] **Step 2: 공용 factory 구현**

  API/worker/content/Alembic이 같은 timeout 의미를 사용하게 한다. FastAPI lifespan에서 engine을
  생성·dispose하되 module import가 DB/network에 접근하지 않는 기존 불변식은 유지한다.

- [ ] **Step 3: 최소 권한 문서/SQL 예시**

  migration owner, content publisher, runtime API/worker role의 권한을 분리한다. Platform DB에는
  어떤 권한도 부여하지 않는다.

- [ ] **Step 4: 검증·커밋**

  Run: `uv run pytest tests/test_postgres_engine.py tests/test_poc_api_app.py tests/test_chat_worker.py tests/test_content_cli_main.py -q`

  Commit: `refactor(chat-db): 연결과 실행 역할을 단일화한다`

---

### Task 3: Platform API 전용 internal auth와 API 경계 강화

**Files:**

- Modify: `src/relationship_quest_chat/poc_api/app.py`
- Create: `tests/test_poc_api_internal_auth.py`
- Modify: `tests/test_poc_api_app.py`
- Modify: `tests/test_poc_journey.py`

**Behavior:**

- production `trusted-header`는 `X-User-Id`와 `X-RQC-Internal-Token` 모두 필수
- token은 `hmac.compare_digest`로 검증
- `X-Request-Id`가 없으면 UUID/ULID를 발급하고 response/SSE event context에 전파
- `X-User-Id`는 opaque string으로만 취급, trim 후 1~128자, format 의미 추측 금지
- response에서 internal token/provider 설정/DB DSN 비노출

- [ ] **Step 1: spoof/auth RED tests**

  token 없음, 틀린 token, 빈 user, 너무 긴 user, 정상 Platform request, local mode를 각각 검증한다.
  user A가 user B의 run을 조회/전송/finalize하지 못하는 기존 ownership test도 이 auth path로 실행한다.

- [ ] **Step 2: dependency/middleware 구현**

  각 route에서 반복하지 말고 request-scoped identity dependency로 수렴한다. `/live`와 `/ready`는
  container/orchestrator가 secret을 command line에 싣지 않고 loopback probe할 수 있도록 인증에서
  제외하되 최소 정보만 반환하고 public network에는 노출하지 않는다. metrics/catalog/business
  route는 service token을 요구한다.

- [ ] **Step 3: 입력·오류 계약 고정**

  `userMessage` 최대 4,000자, id/client key 최대 128자, meeting context 최대 128자를 검증한다.
  `ConcurrentRunUpdate`는 `409 RUN_CONCURRENTLY_MODIFIED`, locked/already passed/open run은 각각
  안정적인 machine code를 유지한다. production response의 `debug` payload는 제거한다.

- [ ] **Step 4: 검증·커밋**

  Run: `uv run pytest tests/test_poc_api_internal_auth.py tests/test_poc_api_app.py tests/test_poc_journey.py tests/test_poc_identity_idempotency.py -q`

  Commit: `feat(chat-api): Platform API 내부 인증을 강제한다`

---

### Task 4: liveness/readiness와 API process lifecycle 구현

**Files:**

- Modify: `src/relationship_quest_chat/poc_api/__main__.py`
- Modify: `src/relationship_quest_chat/poc_api/app.py`
- Create: `tests/test_poc_api_health.py`

**Interfaces:**

- `GET /live`: dependency 접근 없는 process liveness
- `GET /ready`: DB `SELECT 1`, Alembic DB revision == code head, active content release head 존재,
  전체 quest catalog resolve 성공, provider key/config local validation
- 기존 `/health`: 한 release 동안 `/live` alias 후 제거 예정 표시
- Uvicorn host/port는 settings 사용; container host 기본 `0.0.0.0:8010`
- `relationship-quest-poc-api --help`는 설정/DB 접근 없이 사용법을 출력하고 종료

- [ ] **Step 1: RED tests**

  healthy, DB down, migration behind/ahead, content head 없음, invalid content reference, provider key 없음을
  독립적으로 주입한다. readiness failure는 `503`과 component code만 반환하고 DSN/secret을 숨긴다.

- [ ] **Step 2: app factory + lifespan 구현**

  global store를 테스트 주입 가능한 assembly로 바꾸되 import-time network access는 만들지 않는다.
  provider readiness는 외부 네트워크를 호출하지 않는다.

- [ ] **Step 3: shutdown 검증**

  새 요청을 받지 않은 뒤 진행 중 request의 grace 내 완료, engine dispose를 검증한다. SSE disconnect와
  shutdown의 현재 동작을 기록한다.

- [ ] **Step 4: 검증·커밋**

  Run: `uv run pytest tests/test_poc_api_health.py tests/test_poc_api_app.py -q`

  Commit: `feat(chat-api): 배포 probe와 lifecycle을 추가한다`

---

### Task 5: worker를 설정 가능하고 non-mutating probe 가능하게 만든다

**Files:**

- Modify: `src/relationship_quest_chat/chat_worker/__main__.py`
- Modify: `src/relationship_quest_chat/chat_worker/loop.py`
- Create: `tests/test_chat_worker_main.py`
- Modify: `tests/test_chat_worker.py`

**Interfaces:**

- `WorkerConfig.from_settings(settings)`
- `relationship-quest-chat-worker --check`: DB/schema/content/provider 설정만 검사하고 exit 0/1/2,
  assessment job을 claim하지 않음
- `--once`: 실제 한 batch를 처리하는 mutation command이므로 healthcheck에 사용 금지

- [ ] **Step 1: RED tests**

  worker env mapping, lease/provider timeout 관계, `--check`가 claim/recover를 호출하지 않음을 검증한다.

- [ ] **Step 2: 구현**

  기존 SIGTERM 의미인 “새 claim 중단 + 현재 batch 완료”를 유지한다. Docker stop grace는 lease와
  batch의 최악 시간을 고려해 설정한다.

- [ ] **Step 3: lease recovery test 확장**

  worker 강제 종료 → lease expiry → 다른 worker 회수 → 동일 assessment idempotency key가 중복
  projection을 막는지 PostgreSQL contract로 검증한다.

- [ ] **Step 4: 검증·커밋**

  Run: `uv run pytest tests/test_chat_worker.py tests/test_chat_worker_main.py tests/test_split_run_repository_contract.py tests/test_split_run_repository_postgres.py -q`

  Commit: `feat(chat-worker): 운영 설정과 상태 점검을 추가한다`

---

### Task 6: chat-svc immutable image 구현

**Files:**

- Create: `.dockerignore`
- Create: `docker/chat-svc.Dockerfile`
- Modify: `README.md`

**Image contract:**

- Python 3.12 slim과 uv는 구현 시점의 patch + digest로 pin
- `uv.lock` 기반 `uv sync --frozen --no-dev`
- source, `migrations/`, `alembic.ini`, publish용 `data/` 포함
- non-root UID/GID, writable path `/tmp`, read-only root filesystem에서 실행 가능
- API/worker/migrate/content CLI 네 command가 모두 동일 image에서 동작
- OCI label에 git SHA, source, version 기록

- [ ] **Step 1: `.dockerignore` 작성**

  `.env*`는 제외하되 example만 포함하고 `.git`, `.venv`, node_modules, outputs, evaluation-runs,
  tmp, `.claude`, `.superpowers/sdd`, caches를 제외한다.

- [ ] **Step 2: multi-stage Dockerfile 작성**

  build stage에서 locked environment를 만들고 runtime에는 compiler/dev dependency를 넣지 않는다.
  `data/`는 content publish job에 필요하므로 포함하되 evaluation outputs와 secret은 제외한다.

- [ ] **Step 3: image contract 검증**

  Run:

  ```bash
  docker build -f docker/chat-svc.Dockerfile -t rqc-chat-svc:test .
  docker run --rm rqc-chat-svc:test relationship-quest-poc-api --help
  docker run --rm rqc-chat-svc:test relationship-quest-chat-worker --help
  docker run --rm rqc-chat-svc:test relationship-quest-content --help
  docker run --rm rqc-chat-svc:test alembic --help
  ```

  Expected: non-root로 command가 실행되고 image history/filesystem에 `.env`와 secret이 없음.

- [ ] **Step 4: 커밋**

  Commit: `build(chat-svc): immutable backend 이미지를 추가한다`

---

### Task 7: migration → content → API/worker 배포 DAG 구성

**Files:**

- Modify: `compose.yaml`
- Create: `compose.local.yaml`
- Create: `scripts/chat_compose_smoke.sh`
- Create: `docs/deployment/chat-svc-docker.md`

**Production-like Compose services:**

```text
chat-migrate completed successfully
  └─ chat-content-publish completed successfully (publish + verify)
       ├─ chat-api ready
       └─ chat-worker healthy (--check)
```

- [ ] **Step 1: base Compose 작성**

  네 서비스가 같은 `${RQC_CHAT_IMAGE}`를 사용한다. migration command는
  `alembic upgrade head`, content command는 `relationship-quest-content publish` 성공 뒤 같은
  process/job에서 `verify`를 수행한다. `chat-api`는 public port를 publish하지 않고
  external internal network `platform-chat`에만 붙는다. production DB는 external URL을 받으며
  Compose가 PostgreSQL을 같이 띄운다고 가정하지 않는다.

- [ ] **Step 2: local override 작성**

  기존 `postgres:17-alpine`은 `compose.local.yaml`로 옮기고 named volume과 healthcheck를 둔다.
  local에서만 DB 54329와 chat-api 8010을 host에 공개하고 `RQC_ENV=development`를 사용한다.

- [ ] **Step 3: resource/health policy**

  API/worker restart policy, read-only FS, `/tmp` tmpfs, no-new-privileges, cap drop, log rotation,
  stop grace, memory/CPU reservation을 둔다. API pool × replica와 worker batch × replica 계산을 문서화한다.

- [ ] **Step 4: smoke script**

  임의 project name과 전용 local volume로 빈 DB부터 다음을 검증한다.

  1. migration current == head
  2. content verify drift 0
  3. `/live`, authenticated `/ready`, catalog
  4. API와 DB는 허용한 local override 외에는 host 공개 없음
  5. API restart 후 open session/transcript 복원
  6. 동일 idempotency key replay가 같은 persisted result

  cleanup은 trap에서 해당 project/volume만 정확히 제거한다.

- [ ] **Step 5: 검증·커밋**

  Run:

  ```bash
  docker compose -f compose.yaml config --quiet
  docker compose -f compose.yaml -f compose.local.yaml config --quiet
  ./scripts/chat_compose_smoke.sh
  ```

  Commit: `build(chat-svc): 선행 job 배포 그래프를 추가한다`

---

### Task 8: Platform API 연동과 SSE 전달 계약 검증

**Files:**

- Create: `docs/deployment/platform-api-chat-contract.md`
- Create: integration tests under `tests/test_platform_api_contract.py`
- Modify: `tests/test_poc_api_internal_auth.py`

**Contract coverage:**

- internal endpoint mapping과 request/response/error DTO
- identity/service token/request id header
- session/message/finalize idempotency retry 규칙
- `text/event-stream` event 순서와 terminal event
- Platform API가 client disconnect/retry를 처리할 때 같은 `clientMessageId`를 재사용
- proxy buffering/compression off, read timeout, keepalive 10초 전달
- chat-svc는 `Last-Event-ID` durable replay를 아직 지원하지 않는다는 제한

- [ ] **Step 1: 문서 작성**

  Platform API가 OAuth 인증을 끝낸 뒤 호출한다는 precondition을 첫 줄에 둔다. public DTO와 chat
  internal DTO가 달라도 되며 adapter 책임은 Platform API에 있음을 명시한다.

- [ ] **Step 2: contract test 작성**

  fake Platform caller로 정상/위조 identity, request id propagation, idempotency replay, ownership,
  409/422/502/503 error envelope를 고정한다.

- [ ] **Step 3: SSE timing test**

  첫 keepalive 또는 sentence event가 completion 전체 종료 전에 도착하고 `turn_result`가 마지막에
  정확히 한 번 오는지 측정한다. 실제 Platform API repo의 proxy test는 그 repo CI가 소유하며,
  여기서는 chat-svc upstream contract까지만 검증한다.

- [ ] **Step 4: 검증·커밋**

  Run: `uv run pytest tests/test_platform_api_contract.py tests/test_poc_api_internal_auth.py tests/test_poc_live_generation.py -q`

  Commit: `test(chat-api): Platform API 내부 계약을 고정한다`

---

### Task 9: chat-svc 관측성과 운영 한계 추가

**Files:**

- Create: `src/relationship_quest_chat/observability.py`
- Create: `tests/test_observability.py`
- Modify: `src/relationship_quest_chat/poc_api/app.py`
- Modify: `src/relationship_quest_chat/chat_worker/__main__.py`
- Modify: `src/relationship_quest_chat/chat_worker/loop.py`
- Modify: `pyproject.toml`, `uv.lock` if a metrics dependency is selected

**Signals:**

- JSON log: timestamp, level, service, event, request_id, run_id, character_id, chapter_id,
  latency_ms, outcome/error_code
- 금지: raw user message/transcript, OAuth data, internal token, provider key, DB DSN, 원문 user id
- metrics: HTTP count/latency/status, active SSE, provider role latency/failure, pool utilization,
  assessment pending/failed/oldest age, lease recovery, final barrier timeout
- `/metrics`는 internal scrape network에서만 접근

- [ ] **Step 1: redaction/correlation RED tests**

  정상 로그와 exception traceback 양쪽에 secret/raw message가 없는지, Platform request id가 worker
  correlation까지 이어지는지 가능한 범위에서 검증한다.

- [ ] **Step 2: middleware/instrumentation 구현**

  요청 body를 기본 로그에 남기지 않는다. user별 분석이 필요하면 deployment salt 기반 one-way hash를
  사용한다. Langfuse evaluation trace와 production service metric을 구분한다.

- [ ] **Step 3: 초기 alert 기준**

  readiness failure, failed assessment > 0, oldest pending > 2분, 5xx ratio > 2%, DB pool timeout,
  provider 429 burst, final barrier timeout을 정의한다. 실제 traffic 1주 후 threshold를 재조정한다.

- [ ] **Step 4: 검증·커밋**

  Run: `uv run pytest tests/test_observability.py tests/test_poc_api_app.py tests/test_chat_worker.py -q`

  Commit: `feat(chat-svc): 운영 로그와 메트릭을 추가한다`

---

### Task 10: chat DB 배포·롤백·복구 runbook 작성 및 실증

**Priority: P0 release blocker. Runbook 작성과 restore 실증 없이는 production 출시 불가.**

**Files:**

- Modify: `docs/superpowers/specs/2026-08-10-llm-service-production-architecture-design.md`
- Create: `docs/runbooks/chat-svc-deploy-rollback.md`
- Create: `docs/runbooks/chat-db-backup-restore.md`
- Create: `docs/runbooks/chat-svc-incidents.md`
- Create: `scripts/chat_restore_smoke.sh`
- Modify: `README.md`

- [ ] **Step 1: stale spec 정정**

  `quest_sessions`/UUID 예시를 실제 `runtime.quest_playthroughs`, text id, content release/run pins,
  journey/session API로 정정한다. Platform API와 chat-svc의 소유권을 별도 표로 둔다.

- [ ] **Step 2: deploy/rollback runbook**

  image digest 확정 → backup/PITR 확인 → migration job → content publish/verify → API rollout → worker
  rollout → smoke 순서다. app rollback은 이전 digest를 사용하며 migration downgrade를 기본 복구로
  삼지 않는다. contract migration은 구 image가 완전히 제거된 다음 별도 배포에서 수행한다.

- [ ] **Step 3: backup/restore 실증**

  local은 `pg_dump --format=custom`; production은 managed PostgreSQL PITR을 요구한다. restore script는
  새 임시 DB에 복원하고 Alembic revision, content release head, active/completed playthrough,
  transcript, assessment jobs를 비교한다. Platform DB는 대상이 아니다.

- [ ] **Step 4: incident runbook**

  DB down, migration mismatch, content drift, provider timeout/429, stuck barrier, failed job, identity
  rejection, SSE disconnect의 진단과 안전한 복구 절차를 적는다.

- [ ] **Step 5: 커밋**

  Commit: `docs(chat-svc): 배포와 chat DB 복구 절차를 추가한다`

---

### Task 11: chat-svc CI와 최종 acceptance gate

**Files:**

- Create: `.github/workflows/chat-svc-ci.yml`
- Modify: `scripts/chat_compose_smoke.sh`
- Modify: `scripts/chat_restore_smoke.sh`
- Modify: `docs/deployment/chat-svc-docker.md`

**CI jobs:**

1. Python 3.12 + `uv sync --frozen` + full backend pytest + ruff
2. PostgreSQL 17 service + fresh migration + content publish/verify + PG tests
3. chat-svc image BuildKit build + non-root/secret check
4. Compose restart/idempotency smoke
5. chat DB backup/restore smoke

Frontend build/test와 Platform API CI는 각 서비스 파이프라인 소유이며 이 release gate에 포함하지 않는다.

- [ ] **Step 1: green baseline 확보**

  전체 backend suite의 기존 실패를 skip/숨김 처리하지 않는다. production 변경과 무관한 실패라도
  소유 변경과 reconcile하여 green HEAD에서 CI를 시작한다.

- [ ] **Step 2: fresh deploy acceptance**

  빈 DB에서 migration `0007`, content drift 0, API ready, worker check를 검증한다.

- [ ] **Step 3: user journey acceptance**

  fake Platform identity로 다음을 검증한다.

  1. journey `AVAILABLE/LOCKED/LOCKED`
  2. chapter 대화 후 API restart와 재진입 시 같은 run/transcript
  3. HOLD/FAIL 뒤 동일 playthrough에서 retry
  4. PASS sticky + 다음 chapter AVAILABLE
  5. chapter 3 PASS 시 playthrough COMPLETED + free-chat unlocked signal
  6. user A/B history와 idempotency key 격리

- [ ] **Step 4: failure injection**

  API restart, worker kill -9 + lease expiry, short DB restart, duplicate message/action, concurrent session
  create를 주입한다. 데이터 유실·중복 turn·중복 settlement가 없어야 한다.

- [ ] **Step 5: final gate**

  Run:

  ```bash
  uv run pytest -q
  uv run ruff check .
  RQC_DATABASE_URL="$RQC_TEST_DATABASE_URL" uv run pytest -q -m pg
  docker build -f docker/chat-svc.Dockerfile -t rqc-chat-svc:test .
  ./scripts/chat_compose_smoke.sh
  ./scripts/chat_restore_smoke.sh
  ```

  Expected: 전부 exit 0, provider 실호출 없음, unrelated untracked 파일이 image/commit에 없음.

- [ ] **Step 6: release artifact**

  image는 git SHA와 immutable digest로 식별한다. registry/vendor 배포 workflow는 플랫폼이 정해진 뒤
  추가하며 `latest`만으로 rollback하지 않는다.

  Commit: `ci(chat-svc): Docker release gate를 완성한다`

## 실행 순서

```text
Task 1 → Task 2 ─┬→ Task 3 ─┐
                 ├→ Task 4 ─┤
                 └→ Task 5 ─┼→ Task 7 → Task 8 ─┐
Task 1 ───────────→ Task 6 ─┘                   ├→ Task 11
                               Task 9 ──────────┤
                               Task 10 ─────────┘
```

- Task 1~2는 설정/DB 정본이므로 먼저 직렬 수행한다.
- Task 3~5는 Task 2 뒤 병렬 가능하다.
- Task 6은 Task 1의 env/command 계약 확정 뒤 병렬 가능하다.
- Task 7은 image와 probe가 준비된 뒤 수행한다.
- Task 8~10은 Task 7 뒤 병렬 가능하다.
- 각 Task는 자기 파일만 stage한다. `git add -A` 금지.

## 출시 판정

배포/롤백, DB backup/restore, incident runbook과 restore smoke는 모두 **P0 release gate**다.
문서만 존재하고 실제 복구 실증이 실패하는 상태도 출시 불가로 판정한다.

| 영역 | 현재 | 이 계획 완료 후 |
|---|---|---|
| journey/session/재개 | 구현됨 | 회귀·restart smoke로 고정 |
| runtime/content DB 경계 | 적절함, migration 0007 | 유지 + 권한/복구 정책 추가 |
| Platform user identity | trusted header 기반 | service credential을 함께 검증 |
| API/worker image | 없음 | 동일 digest immutable image |
| migration/content ordering | 수동 | one-shot 배포 DAG |
| readiness | static `/health` | DB/schema/content/provider-aware |
| chat DB 복구 | 문서·실증 없음 | backup/restore smoke |
| 관측 | 부분 로그 | 구조화 로그 + metrics + alert |
| 자유 채팅 | unlock signal만 구현 | 동일, 실제 기능은 별도 계획 |

최종 판단은 명확하다. **현재 application/DB 구조는 Platform API 뒤의 chat-svc로 쓰기에 적절하다.**
특히 opaque user id, service-owned DB, canonical playthrough, run idempotency, atomic completion은 그대로
유지해야 한다. 부족한 것은 schema 재설계가 아니라 배포 경계다. 이 계획은 frontend나 Platform API를
chat-svc에 끌어들이지 않고, internal authentication·image·선행 job·probe·복구를 채워 독립 배포 가능한
서비스로 만든다.
