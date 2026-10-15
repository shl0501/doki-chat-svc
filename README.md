# Relationship Quest Chat (chat-svc)

캐릭터와 챕터 단위로 관계를 쌓아 가는 대화 게임의 대화 엔진이다. Platform API(api-svc)가 사용자 인증을
끝낸 뒤 내부에서 호출하는 서비스로, 캐릭터 대사 생성, 발화마다의 관계 평가, 챕터 종료 시의 결정론적
정산을 맡는다. 브라우저나 앱이 직접 부르는 API가 아니다.

## 이 서비스가 푸는 문제

LLM에게 "대사도 쓰고 관계도 판정하라"고 한 번에 맡기면 응답이 느리고, 같은 대화를 다시 돌려도 판정이
달라지며, 장애 뒤에 점수가 이중 계상된다. chat-svc는 이 셋을 구조로 분리한다.

- **대사와 평가의 분리.** 일반 턴은 dialogue writer가 캐릭터 대사만 스트리밍하고, assessor는 별도
  worker가 outbox 잡으로 비동기 처리한다. 사용자는 평가를 기다리지 않는다.
- **결정론적 정산.** 평가는 LLM이 뽑은 이유 코드(evidence)만 남기고, 공략도(0~100)와 PASS/FAIL 판정은
  코드가 규칙표로 재계산한다. 같은 원장이면 언제나 같은 점수가 나온다.
- **순서 보장 반영.** 평가 결과는 도착 순서와 무관하게 불변 행으로 저장하고, projector가 턴 순서대로만
  관계 상태에 반영한다. worker가 재시작돼도 모델을 다시 부르지 않는다.
- **콘텐츠 스냅샷.** 페르소나·챕터·프롬프트는 불변 revision으로 발행되고, 열린 run은 시작 시점의
  version을 고정해 쓴다. 새 릴리스는 이후 새 run에만 적용된다.

## 핵심 기능

1. **챕터 대화 생성** — 캐릭터 1명당 게이트 챕터 3장(친해지기 → 썸타기 → 고백하기)과 영상통화
   FREE_CHAT 1장. 일반 턴은 inline SSE(`draft_delta` → `sentence` → `output_ready`)로 스트리밍하고
   확정 대사는 voice-service로 발화를 위임한다.
2. **비동기 관계 평가와 공략도** — assessment-worker가 턴마다 이유 코드를 뽑고, 카테고리 5종
   (`INTEREST`/`CARE`/`CHARM`/`SINCERITY`/`CERTAINTY`) 가중치로 공략도를 재계산한다. 점수 원장은
   api-svc가 소유하고 chat-svc는 판정과 산출만 한다.
3. **결정론적 챕터 정산** — 게이트 챕터는 사용자 턴 10회(`CHAPTER_TURN_LIMIT`)에서 입력이 닫히고,
   api-svc가 부르는 `POST /v1/runs/{id}/finalize`가 pending 평가를 barrier로 기다린 뒤 PASS/FAIL만
   반환한다. 일반 채팅 문장으로는 챕터가 끝나지 않는다.
4. **챕터 계보(carryover)** — PASS한 챕터의 대화가 다음 챕터 프롬프트에 그대로 이어진다.
5. **운영 표면** — `/live` `/ready` `/health` 프로브, redacted 구조화 이벤트, internal-auth
   `GET /internal/operations`, 결정론 canary와 부하 probe 스크립트.

## 기술 스택

| 역할 | 기술 |
|---|---|
| 언어·런타임 | Python 3.12, `uv` |
| HTTP·SSE | FastAPI + uvicorn |
| 저장소 | PostgreSQL 16, SQLAlchemy 2, psycopg 3, Alembic(head `0025_release_chapter_locale`) |
| LLM | Gemini(`google-genai`, 기본 writer/assessor), OpenAI(명시 model config 선택 시) |
| 관측 | Langfuse 트레이싱(키가 있을 때만) |
| 품질 게이트 | ruff, pytest, GitHub Actions(`.github/workflows/backend.yml`) |
| 배포 | 단일 Docker 이미지, Compose, `deploy/roles.yaml`(migrate → api → assessment-worker) |

프로세스는 세 역할이다. `alembic upgrade head`(migrate), `relationship-quest-chat-api`(API),
`relationship-quest-assessment-worker`(평가·projection worker). 생성 전용 worker는 없고 API 프로세스가
생성을 직접 수행한다. 소스는 `src/relationship_quest_chat/` 아래에 `domain` / `application` /
`ports` / `adapters` 헥사고날 구조이고, 콘텐츠 revision은 `data/`, 마이그레이션은 `migrations/`에 있다.

## 빠른 시작

사전 조건: Python 3.12, `uv`, Docker(로컬 PostgreSQL을 쓸 때), 실제 대사를 보려면 `GEMINI_API_KEY`.

### 1. 설치와 게이트

```bash
git clone <remote>
cd relationship-quest-chat
uv sync
scripts/gate_all.sh      # ruff + 결정론 canary + 비-PG 테스트. 도커·DB 없이 통과한다
```

### 2. 환경 변수

`.env.example`을 `.env`로 복사해 provider 키(`GEMINI_API_KEY`)와 선택적 Langfuse 키를 채운다.
production 모양의 전체 변수 목록과 설명은 `.env.chat.example`에 있다. 비밀값은 커밋하지 않는다.

`RQC_DATABASE_URL`이 없으면 API는 `data/`를 직접 읽고 run을 메모리에 둔다. 빠른 확인용으로는 충분하지만
worker가 붙을 수 없어 정산은 barrier timeout으로 끝난다. 실제 플레이는 DB + worker가 필요하다.

### 3. 로컬 PostgreSQL로 실행

로컬 DB를 띄우고 스키마와 콘텐츠를 올린다. `publish`/`verify`는 git `data/`를 disposable fixture로
컴파일하는 저장소 작업이며, 운영 콘텐츠 승격은 별도 backoffice가 담당한다.

```bash
docker compose --env-file .env --env-file compose.inline.env \
  -f compose.yaml -f compose.local.yaml up -d postgres
export RQC_DATABASE_URL=postgresql+psycopg://dokilabs:dokilabs-local@localhost:54329/chat_svc
uv run alembic upgrade head
uv run python -m scripts.db_ops.content_release publish
uv run python -m scripts.db_ops.content_release verify

export RQC_AUTH_MODE=local
uv run relationship-quest-chat-api                 # http://127.0.0.1:8010
uv run relationship-quest-assessment-worker
```

전체 스택을 컨테이너로 올리려면 이미지를 빌드한 뒤 `chat-api`·`chat-worker`를 같은 compose 파일 조합으로
`up -d` 하고 `curl --fail http://127.0.0.1:8010/ready`로 확인한다. 상세 절차와 로컬 DB 리셋은
`docs/deployment/chat-svc-docker.md`를 따른다.

```bash
docker build -f docker/chat-svc.Dockerfile -t relationship-quest-chat:local .
```

### 4. 호출해 보기

`/v1/*`는 `X-User-Id`와 `X-RQC-Internal-Token` 헤더를 요구하고, 세션 생성은 `Idempotency-Key`,
턴 접수는 `clientMessageId`가 필수다. 경로의 `characterUid`/`chapterUid`는 소문자 하이픈 UUID만 받는다.
엔드포인트 목록과 SSE 이벤트 계약은 `docs/deployment/chat-svc-internal-api.md`가 정본이고, 실행 중인
서버의 Swagger에서도 볼 수 있다.

### PostgreSQL 게이트

트랜잭션·락·역할이 관여하는 `pg` 테스트는 `CREATEDB` 권한이 있는 disposable 서버에서만 돈다.

```bash
RQC_PG_TEST_ADMIN_URL=<disposable admin DSN> scripts/gate_postgres.sh
```

## 작업 규칙

- 발행된 versioned asset(persona·prompt frame·bundle·챕터 정의·model config·rule set)은 제자리에서
  고치지 않고 새 revision을 만든다. 체인 재발급은 `uv run python -m scripts.db_ops.content_release bump`.
- 서빙 프롬프트 wire를 바꾸는 변경은 `uv run python scripts/freeze_served_wire.py` 재생성 diff를 함께 낸다.
- 릴리스 순서는 migrate → serve다. API는 기동 시 migrate나 promotion을 하지 않는다.
- `RQC_ENV`는 `prod`·`dev`·`local` 셋만 받고 기본값이 없다. prod와 dev는 같은 배포 환경 규칙(필수 입력
  검사, trusted-header 인증, 브라우저 CORS 없음, job DSN 폴백 없음)을 따르고 local만 느슨하다.
  `RQC_ENV`는 코드의 동작을 고를 뿐 다른 환경변수의 값을 강제하지 않는다 — `RQC_TEXT_ONLY_BETA`는
  기본 false인 독립 스위치이고, `RQC_AUTH_MODE`는 local에서만 읽는 override다.
- 평가·judge·Golden 데이터셋은 Backoffice `eval-svc` 소유이며 이 저장소에 없다.

## 관련 문서

| 알고 싶은 것 | 문서 |
|---|---|
| 지금 코드가 실제로 어떻게 도는지, 함정 목록 | [docs/agents/current-state.md](docs/agents/current-state.md) |
| 내부 API 계약 (Platform 연동) | [docs/deployment/chat-svc-internal-api.md](docs/deployment/chat-svc-internal-api.md), 요약 [platform-api-chat-contract.md](docs/deployment/platform-api-chat-contract.md) |
| 제품 SSOT | [docs/product/relationship-quest-character-chat-prd.md](docs/product/relationship-quest-character-chat-prd.md) |
| 공략도 산식과 이유 코드 | [docs/affinity.md](docs/affinity.md) |
| 설계 결정 인덱스(무엇이 정본이고 무엇이 대체됐는지) | [docs/superpowers/specs/README.md](docs/superpowers/specs/README.md) |
| 동시성·용량 개선의 근거와 트레이드오프 | [docs/engineering-evolution.md](docs/engineering-evolution.md), [docs/engineering-evolution-2-end-path.md](docs/engineering-evolution-2-end-path.md), [docs/high-load-readiness.md](docs/high-load-readiness.md) |
| Docker·배포·롤백 | [docs/deployment/chat-svc-docker.md](docs/deployment/chat-svc-docker.md), [docs/runbooks/](docs/runbooks/) |
| DB 스키마 이유 | [docs/deployment/chat-svc-schema.md](docs/deployment/chat-svc-schema.md) |
| 프롬프트·캐릭터 저작 | [docs/content/prompt-authoring-guide.md](docs/content/prompt-authoring-guide.md), [docs/runbooks/agent-character-onboarding.md](docs/runbooks/agent-character-onboarding.md) |
| 테스트 배치·게이트 규칙 | [tests/README.md](tests/README.md) |
| 기술 부채 대장 | [docs/tech-debt.md](docs/tech-debt.md) |
| 에이전트 작업 진입점 | [AGENTS.md](AGENTS.md) / [CLAUDE.md](CLAUDE.md) |
