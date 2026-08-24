# chat-svc Docker deployment

chat-svc는 Platform API 뒤에서만 호출되는 내부 서비스다. 하나의 immutable image를 빌드해
public API, private Admin API, assessment worker, generation worker, migration job, Admin grant
job, content publish job 일곱 역할로 실행한다. 운영 DB는 Platform DB와 분리된 외부 PostgreSQL이어야 하며
`compose.yaml`은 PostgreSQL을 생성하지 않는다.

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
public API / private Admin API / assessment-worker / generation-worker / migrate / Admin grant / content 일곱
역할은 반드시 같은 image digest를 사용한다. 배포와 rollback에는 `latest`가 아니라 registry
digest를 기록한다.

지원 command는 다음과 같다.

```text
relationship-quest-poc-api
relationship-quest-admin-api
relationship-quest-admin-grant
relationship-quest-assessment-worker [--once|--check]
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

private Admin control plane은 runtime 환경 anchor를 공유하지 않는다. 별도
`RQC_ADMIN_DATABASE_URL`, `RQC_CONTENT_DATABASE_URL`, `RQC_ADMIN_AUTH_TOKEN`, 필수 비공백이며
Admin token과 다른 `RQC_INTERNAL_AUTH_TOKEN`,
`RQC_DEPLOY_ENV`, 최초 1회의 `RQC_ADMIN_BOOTSTRAP_OWNER_ID`, host artifact root
`RQC_CONTENT_ARTIFACT_HOST_PATH`가 필요하다. runtime, migration, content, Admin 네 DSN은
`chat-admin-grant`에 전달되어 decoded endpoint/database 일치와 네 role의 pairwise 분리를
검증한다. Compose는 host root를 컨테이너
`/srv/relationship-quest/artifacts`에 read-only로 mount하고 `8081`을 private network에만
`expose`한다. `:?` interpolation과 `create_host_path: false` 때문에 누락되거나 존재하지 않는
host path를 빈 디렉터리로 대체하지 않는다. host port나 Platform public proxy route는 없다. credential 분리, artifact
packaging, bootstrap, headers/routes, promotion/rollback 절차는
[private Admin content API guide](chat-svc-admin-content-api.md)를 따른다.

선택 config — 음성 채널(tts-svc). **`chat-api`와 `chat-generation-worker` 양쪽**에 필요하다.
일반 턴은 generation-worker가, finalize 최종 대사는 API 프로세스가 직접 발송하기 때문이다
(`application/voice_dispatch.py`). `compose.yaml`은 이 값들을 공용 `x-runtime-environment`
anchor에 둔다.

- `RQC_TTS_BASE_URL`: tts-svc(voice-service, fish-audio-server) origin — `/api/v1` 없이 host까지만
  (예 `http://voice-service:8787`). **없으면** API와 generation-worker 모두 in-process
  stub으로 떨어져 tts-svc로 나가는 요청이 없다 — 사용자에게 도달하는 오디오가 없는데도
  SSE `audio.audioRef`는 stub이 만든 `tts:<idempotencyKey>` 표시를 그대로 실어 보낸다
  (수락처럼 보이므로 production에서 비워 두면 안 된다). API는 기동 시 경고 한 줄을 남긴다
- `RQC_TTS_INTERNAL_TOKEN`: voice-service `API_TOKEN` 값. `Authorization: Bearer`로 나간다.
  없으면 `RQC_INTERNAL_AUTH_TOKEN`로 폴백(같은 값이 아니면 401 → 자막 폴백)
- `RQC_TTS_TIMEOUT_SECONDS`: 요청당 timeout, 기본 `10`
- `RQC_TTS_DISPATCH_MODE`: `sentence`(기본) 또는 `utterance`. `sentence`는 writer 스트림에서
  문장이 닫힐 때마다 문장 하나씩 순서대로 보내고(첫 오디오가 가장 빠름, repair로 버려진
  프리픽스는 그대로 재생됨), `utterance`는 대사 전체가 검증·commit된 뒤 **요청 하나**에
  전체 대사를 실어 보낸다(commit되지 않은 문장은 절대 재생되지 않음, 첫 오디오는 전체 생성을
  기다림). **`chat-api`와 `chat-generation-worker`에 같은 값**을 준다 — finalize 최종 대사도
  같은 모드를 따르므로 둘이 다르면 일반 턴과 최종 대사가 다르게 발송된다. 다른 값은 기동 실패
- `RQC_VOD_*`는 generation-worker 전용이다

Admin grant의 runtime/migration/content/Admin DSN, Admin API의 runtime token과 artifact host
path는 Compose render 단계에서 비공백을 강제한다. 나머지 production process/job 값은 typed
config에서 누락을 거부하므로 빈 값으로 서비스가 시작되지는 않는다.

```bash
docker network inspect platform-chat >/dev/null
docker compose config --quiet
docker compose up -d chat-admin-api
docker compose up -d chat-api chat-worker chat-generation-worker
```

의존 순서는 Compose condition으로 고정된다.

```text
chat-migrate(success)
  +-> chat-admin-grant(success) -> read-only artifact mount -> chat-admin-api
  +-> chat-content-publish(publish && verify success)
      -> chat-api / chat-worker / chat-generation-worker
```

API/worker startup에서 migration이나 publish를 실행하면 안 된다. 여러 replica가 동시에 DDL 또는
pointer 전환을 시도할 수 있기 때문이다.

Admin의 일반 production 순서는 **migration → grant → Admin**이다. `chat-admin-grant`는
`relationship-quest-admin-grant`를 migration owner DSN으로 실행하고 decoded endpoint/database,
database ownership, runtime/migration/content/Admin 네 role의 pairwise 분리를 확인한 뒤 `admin`
schema/table/sequence/default privilege 다섯 문장을 한 transaction으로 적용한다. 멱등 실행이며
non-zero 또는 owner 불일치이면 Admin
API dependency가 닫힌다. 로그에는 bounded JSON audit만 남고 DSN/credential은 남지 않는다.

**새 image를 올리기 전에 `alembic upgrade head`가 반드시 끝나 있어야 한다.** generation-worker의
claim 질의가 `generation_jobs.tts_client_id`를 RETURNING 한다
(`adapters/storage/postgres/repository.py`의 `_CLAIM_GENERATION_SQL`). 마이그레이션이 안 된 DB에
새 worker를 붙이면 모든 claim이 실패한다.

**`0013_binary_chapter_outcome`에서는 반대 방향이 안전하지 않다.** `0011`의 additive 컬럼
추가와 달리 `0013`은 `runtime.settlements`를 이름 바꾸고 좁힌다 — `hold_reason` →
`failure_reason`, 체크 제약 `outcome IN ('PASS','FAIL')`. `0013` 이전 image는 아직
`hold_reason`과 `HOLD` 결과를 쓰므로 `0013` 스키마에 붙이면 없는 컬럼을 읽고 제약이 거부하는
값을 쓴다. 즉 **구 image + `0013` DB 조합은 호환되지 않는다.**

따라서 이 릴리스의 rollback은 image만 되돌리는 것이 아니라 **옛 릴리스 전체**를 되돌리는
것이다 — 그 시점 image digest와 같은 content tree(`data/`), 그리고 `0012` 시점 backup을
함께 복원한다. migration downgrade는 rollback 수단이 아니다(`0013`의 downgrade도 빈
`runtime.settlements`를 요구하며 운영 데이터를 되돌리지 못한다). 자세한 것은
[deploy/rollback runbook](../runbooks/chat-svc-deploy-rollback.md)과
[backup/restore runbook](../runbooks/chat-db-backup-restore.md)이다.

## 로컬 실행

로컬 override에만 PostgreSQL, host DB port, host API port가 있다.

```bash
export RQC_CHAT_IMAGE=relationship-quest-chat:local
export RQC_PLATFORM_CHAT_NETWORK=relationship-quest-chat-local
docker build -f docker/chat-svc.Dockerfile -t "${RQC_CHAT_IMAGE:-relationship-quest-chat:local}" .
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

## 데이터베이스 리셋

리셋 절차는 환경마다 다르다. 세 가지는 서로 대체할 수 없다.

### 로컬 리셋 (강제, 확인 없음)

지금 체크아웃을 `RQC_CHAT_IMAGE` 태그로 빌드한 뒤 Compose를 `down -v`로 내리고
다시 올린다. `down -v`는 로컬 Compose 데이터베이스 볼륨을 지운다 — 그 안의 run,
정산, 발행 콘텐츠는 복구되지 않는다. 로컬 override 전용이므로 확인 절차가 없다.
빌드를 건너뛰면 새 빈 DB에 옛 이미지의 migrate 잡이 붙어 head가
`0013_binary_chapter_outcome`에 닿지 않는다.

```bash
export RQC_CHAT_IMAGE=relationship-quest-chat:local
docker build -f docker/chat-svc.Dockerfile -t "${RQC_CHAT_IMAGE:-relationship-quest-chat:local}" .
docker compose -f compose.yaml -f compose.local.yaml down -v
docker compose -f compose.yaml -f compose.local.yaml up -d chat-api chat-worker chat-generation-worker
curl --fail --silent http://127.0.0.1:8010/ready
```

### canary 리셋 (가드됨)

로컬 명령을 canary에 쓰지 않는다. canary는 외부 관리형 PostgreSQL이라 지울 Compose
볼륨이 없고, 대신 데이터베이스를 drop/create한 뒤 migrate → publish → verify로 다시
부트스트랩한다. 실행 전에 Platform→chat traffic과 **두 워커를 모두 정지**한다.
대상 데이터베이스에 client session이 남아 있으면 리셋이 거부된다.

일곱 변수가 모두 필요하다.

- `RQC_DEPLOY_ENV=canary` — 정확히 이 값. 다른 값이면 즉시 거부
- `RQC_CANARY_ADMIN_DATABASE_URL` — 같은 서버의 별도 유지보수 DB(예 `postgres`)
- `RQC_DATABASE_URL` — drop/create 대상 canary DB(runtime 역할)
- `RQC_MIGRATION_DATABASE_URL` — 같은 대상 DB, migration 역할
- `RQC_CONTENT_DATABASE_URL` — 같은 대상 DB, content publish 역할
- `RQC_ADMIN_DATABASE_URL` — 같은 대상 DB, 전용 Admin application 역할
- `RQC_CANARY_DATABASE_OWNER` — 새 DB의 owner role

runtime·migration·content·Admin application DSN은 decoded **같은 host/port의 같은 대상
DB**를 가리켜야 하고, 별도 유지보수 DB를 쓰는 것은 `RQC_CANARY_ADMIN_DATABASE_URL`뿐이다.
Admin application username은 runtime·migration·content와 다른 전용 role이어야 한다.
`RQC_MIGRATION_DATABASE_URL의 username`은 `RQC_CANARY_DATABASE_OWNER`와 **정확히
같아야** 하며, 다르면 연결 전에 거부된다.

drop/create 직후의 migrate는 owner 역할로 돌기 때문에 새 schema·table·sequence는
모두 owner 소유다. 그래서 migrate 다음, publish **앞에** 한 번 **권한 부트스트랩**
단계가 owner로 접속해 `GRANT`를 실행한다. content 역할은 `content` schema에 USAGE와
DML을, runtime 역할은 `runtime`에 DML·`content`에 읽기 전용·`public.alembic_version`에
SELECT를 받고, Admin application 역할은 `admin` schema USAGE·table DML·sequence
USAGE/SELECT를 받는다. 향후 owner 객체를 위한 `ALTER DEFAULT PRIVILEGES`도 같은
transaction에서 설정하며 CREATE나 소유권은 주지 않는다. 이 단계가 없으면 publish,
runtime 불변식, Admin metadata/bootstrap이 파괴적 DROP **이후에** 권한 부족으로 실패한다.
runtime·migration·content가 같은 role인 구성은 지원하지만 Admin application role은 별도다.

```bash
export RQC_DEPLOY_ENV=canary
uv run python scripts/chat_canary_reset.py --confirm-destructive-reset "$DATABASE_NAME"
```

`--confirm-destructive-reset` 값은 `RQC_DATABASE_URL`의 데이터베이스 이름과 정확히
같아야 한다. 다르면 리셋하지 않는다. PostgreSQL 시스템 데이터베이스는 대상이 될 수
없다. 리셋은 alembic head가 `0015_admin_control_plane`이고,
`runtime.settlements`가 비었고, ACTIVE quest pointer가 있다는 불변식을 스스로
검증한다. 끝난 뒤 API/워커를 다시 올리고 `/ready`를 확인한다.

### production (리셋 금지)

**production에서 리셋은 자동으로 거부된다** — `RQC_DEPLOY_ENV`가 정확히 `canary`가
아니면 연결을 열기도 전에 실패한다. 이 가드를 우회하지 않는다. production은 평소의
추가(additive) 배포만 한다.

```text
chat-migrate (alembic upgrade head)
  +-> chat-admin-grant -> chat-admin-api
  +-> chat-content-publish (publish && verify)
      -> chat-api / chat-worker / chat-generation-worker (/ready)
```

production 데이터를 되돌려야 하면 리셋이 아니라
[chat DB backup/restore](../runbooks/chat-db-backup-restore.md)의 PITR 절차다.

## 용량 계산

역할별 DB 연결 합은 대략 다음과 같고, 값이 DB connection limit 아래여야 한다.

```text
API replica × (API pool + overflow)
+ assessment replica × (assessment pool + overflow)
+ generation replica × (generation pool + overflow)
+ Admin replica × ((Admin general pool + overflow) + 1 publication + 1 content promotion)
+ one-shot job 여유
≤ Postgres max_connections − 운영 여유
```

generation-worker 한 프로세스의 풀 하한은 `RQC_DB_POOL_SIZE + RQC_DB_MAX_OVERFLOW ≥ K + 2`다
(K = `RQC_GENERATION_MAX_IN_FLIGHT`). 권장 배포는 **replica=2, K=8** → 동시 생성 상한
`replica × K = 16`이다. 큐 없이 서버 줄에 안 세우고 받을 동접 턴 수는 이 값 이하다.
더 받으려면 replica를 먼저 늘린다. K는 프로세스 상자(기본 2 CPU / 1G)에 맞춘 값이며,
측정 없이 32·200으로 올리지 않는다.

Admin의 `+1 publication`은 일반 pool과 분리된 `QueuePool(pool_size=1, max_overflow=0,
timeout=30s)`이다. waiter가 별도 session을 만들지 않아 **프로세스당 promotion session은 최대
1개**이고 content promotion 연결도 그 직렬 구간에서 최대 1개다. artifact 임시공간은
**256 + 192 + 128 + 192 = 768 MiB**(raw/pinned + decompressed span + extracted + overhead)로
계산하며 Admin `/tmp` 768 MiB/container 1 GiB가 이를 담는다. Draft validation과 Promotion은
같은 process-local `BoundedSemaphore(1)`을 validator context 전체에서 공유하므로 두 경로를 합쳐
동시 materialization은 프로세스당 1개다. Promotion의 획득 순서는 publication session →
materialization slot이고 terminal replay는 둘 다 건너뛴다. Admin replica를 늘리면 DB의
publication/content session 예산, materialization slot, 768 MiB tmpfs 예산을 container마다
더한다. semaphore와 tmpfs는 container 사이에서 공유되지 않는다.

provider 동시 호출 상한은 대략

```text
API replica × RQC_PROVIDER_MAX_CONCURRENCY
+ assessment replica × RQC_WORKER_BATCH_SIZE
+ generation replica × RQC_GENERATION_MAX_IN_FLIGHT
```

이며 provider quota보다 낮게 둔다. `RQC_WORKER_BATCH_SIZE`는 assessment-only다. worker lease는
provider timeout보다 길어야 한다.
