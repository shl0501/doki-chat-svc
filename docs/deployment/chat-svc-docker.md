# chat-svc Docker deployment

chat-svc는 Platform API 뒤에서만 호출되는 내부 서비스다. 하나의 immutable image를 빌드해
API, assessment worker, generation worker, migration job, content publish job 다섯 역할로
실행한다. 운영 DB는 Platform DB와 분리된 외부 PostgreSQL이어야 하며 `compose.yaml`은
PostgreSQL을 생성하지 않는다.

## 이미지 계약

```bash
RQC_CHAT_IMAGE=registry.example/rqc/chat-svc:${GIT_SHA}
docker build \
  --build-arg VCS_REF="${GIT_SHA}" \
  --build-arg SOURCE_URL="https://git.example/rqc/relationship-quest-chat" \
  -f docker/chat-svc.Dockerfile \
  -t "$RQC_CHAT_IMAGE" .
```

Python과 uv base image는 patch와 digest로 고정된다. 런타임은 UID/GID `10001`, read-only root,
`/tmp` tmpfs를 전제로 하며 source, Alembic migration, `alembic.ini`, publish용 `data/`만 포함한다.
API / assessment-worker / generation-worker / migrate / content 다섯 역할은 반드시 같은 image
digest를 사용한다. 배포와 rollback에는 `latest`가 아니라 registry digest를 기록한다.

지원 command는 다음과 같다.

```text
relationship-quest-poc-api
relationship-quest-assessment-worker [--once|--check]   # 구 relationship-quest-chat-worker는 같은 엔트리의 별칭
relationship-quest-generation-worker
alembic upgrade head
relationship-quest-content publish
relationship-quest-content verify
```

## 운영 Compose

`compose.yaml`은 `platform-chat` external network가 이미 있고 Platform API 및 외부 DB endpoint에
접근 가능하다고 가정한다. `chat-api`는 host port를 publish하지 않는다.

필수 secret/config:

- `RQC_CHAT_IMAGE`: git SHA 또는 digest로 고정한 image
- `RQC_DATABASE_URL`: runtime DML credential
- `RQC_MIGRATION_DATABASE_URL`: DDL credential
- `RQC_CONTENT_DATABASE_URL`: content publish credential
- `RQC_INTERNAL_AUTH_TOKEN`: Platform API와 공유하는 service credential
- 현재 release가 pin한 provider credential (`GEMINI_API_KEY` 등)
- `RQC_ENV=production`, `RQC_AUTH_MODE=trusted-header`, `RQC_ASSESSMENT_MODE=enqueue`
- generation-worker: `RQC_GENERATION_MAX_IN_FLIGHT`(K, 기본 8). 프로세스당 동시 generation job
- generation-worker DB 풀: `RQC_DB_POOL_SIZE + RQC_DB_MAX_OVERFLOW ≥ K + 2`
  (`validate_generation()`이 미달이면 기동 거절). compose 기본은 pool 10 / overflow 6
- generation 컨테이너는 기본 K=8 기준 2 CPU / 1G / pids 256. K를 올리면 상자와 풀을 같이 올린다
- `RQC_WORKER_BATCH_SIZE`는 assessment-worker 전용이다. generation-worker는 K만 본다

Compose가 값을 비운 채 렌더링되는 것은 CI의 구조 검사 편의를 위한 것이다. production process와
job은 typed config에서 누락된 값을 거부하므로 빈 값으로 서비스가 시작되지는 않는다.

```bash
docker network inspect platform-chat >/dev/null
docker compose config --quiet
docker compose up -d chat-api chat-worker chat-generation-worker
```

의존 순서는 Compose condition으로 고정된다.

```text
chat-migrate(success)
  -> chat-content-publish(publish && verify success)
     -> chat-api / chat-worker / chat-generation-worker
```

API/worker startup에서 migration이나 publish를 실행하면 안 된다. 여러 replica가 동시에 DDL 또는
pointer 전환을 시도할 수 있기 때문이다.

## 로컬 실행

로컬 override에만 PostgreSQL, host DB port, host API port가 있다.

```bash
export RQC_CHAT_IMAGE=relationship-quest-chat:local
export RQC_PLATFORM_CHAT_NETWORK=relationship-quest-chat-local
docker build -f docker/chat-svc.Dockerfile -t "$RQC_CHAT_IMAGE" .
docker compose -f compose.yaml -f compose.local.yaml up -d chat-api chat-worker chat-generation-worker
curl --fail http://127.0.0.1:8010/live
curl --fail http://127.0.0.1:8010/ready
```

`/live`는 process만, `/ready`는 DB 연결·Alembic head·content head·provider configuration을
확인하며 provider 호출은 하지 않는다. 두 probe는 internal network에서만 노출한다.

```bash
./scripts/chat_compose_smoke.sh
./scripts/chat_restore_smoke.sh
```

두 smoke는 가짜 provider key만 사용하며 메시지 생성/finalize를 호출하지 않는다.

## 용량 계산

역할별 DB 연결 합은 대략 다음과 같고, 값이 DB connection limit 아래여야 한다.

```text
API replica × (API pool + overflow)
+ assessment replica × (assessment pool + overflow)
+ generation replica × (generation pool + overflow)
+ one-shot job 여유
≤ Postgres max_connections − 운영 여유
```

generation-worker 한 프로세스의 풀 하한은 `RQC_DB_POOL_SIZE + RQC_DB_MAX_OVERFLOW ≥ K + 2`다
(K = `RQC_GENERATION_MAX_IN_FLIGHT`). 권장 배포는 **replica=2, K=8** → 동시 생성 상한
`replica × K = 16`이다. 큐 없이 서버 줄에 안 세우고 받을 동접 턴 수는 이 값 이하다.
더 받으려면 replica를 먼저 늘린다. K는 프로세스 상자(기본 2 CPU / 1G)에 맞춘 값이며,
측정 없이 32·200으로 올리지 않는다.

provider 동시 호출 상한은 대략

```text
API replica × RQC_PROVIDER_MAX_CONCURRENCY
+ assessment replica × RQC_WORKER_BATCH_SIZE
+ generation replica × RQC_GENERATION_MAX_IN_FLIGHT
```

이며 provider quota보다 낮게 둔다. `RQC_WORKER_BATCH_SIZE`는 assessment-only다. worker lease는
provider timeout보다 길어야 한다.

