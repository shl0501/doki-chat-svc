# chat-svc Docker deployment

chat-svc는 Platform API 뒤에서만 호출되는 내부 서비스다. 하나의 immutable image를 빌드해
public API(`GENERATION_EXECUTION_MODE=inline`), private Admin API, assessment worker,
turn-result-delivery worker, migration job, Admin grant job, content publish job 일곱 역할로 실행한다. 운영 DB는 Platform DB와 분리된 외부 PostgreSQL이어야 하며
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
public API / private Admin API / assessment-worker / turn-result-delivery-worker / migrate / Admin grant / content 일곱
역할은 반드시 같은 image digest를 사용한다. 배포와 rollback에는 `latest`가 아니라 registry
digest를 기록한다.

지원 command는 다음과 같다.

```text
relationship-quest-poc-api
relationship-quest-admin-api
relationship-quest-admin-grant
relationship-quest-assessment-worker [--once|--check]
relationship-quest-generation-worker [--once|--check]
relationship-quest-turn-result-delivery-worker [--once|--check]
alembic upgrade head
relationship-quest-content publish
relationship-quest-content verify
```

현재 `deploy/roles.yaml` 토폴로지는 API가 `GENERATION_EXECUTION_MODE=inline`으로 생성하며
generation-worker를 별도 배포하지 않는다. generation-worker command는 로컬 Compose와 대체
토폴로지 호환을 위해 image에 남아 있다.

## 운영 Compose

`compose.yaml`은 `platform-chat` external network가 이미 있고 Platform API 및 외부 DB endpoint에
접근 가능하다고 가정한다. `chat-api`는 host port를 publish하지 않는다.

필수 secret/config:

- `RQC_CHAT_IMAGE`: git SHA 또는 digest로 고정한 image
- `RQC_DATABASE_URL`: runtime DML credential
- `RQC_MIGRATION_DATABASE_URL`: DDL credential
- `RQC_CONTENT_DATABASE_URL`: content publish credential

각 역할의 DSN은 두 가지 방식으로 줄 수 있다. `RQC_<ROLE>_DATABASE_URL` 전체 문자열을 주면 그 값이
항상 우선한다(Compose·로컬·테스트·canary reset·`scripts/postgres_gate.py`는 이 형식만 쓴다). 주지
않으면 `CHAT_DB_HOST`/`CHAT_DB_PORT`/`CHAT_DB_NAME`과 역할별 `CHAT_DB_<ROLE>_USER`/`CHAT_DB_<ROLE>_PASSWORD`
(역할: RUNTIME/MIGRATION/CONTENT/ADMIN)로 chat-svc가 직접 `postgresql+psycopg://` DSN을 조립한다 — AWS
배포가 쓰는 형식이다. 그 다섯 조각은 provisioning 레포의 `provision-db`가 자기 스펙(`services/chat-svc.yaml`)대로 논리
DB·롤·비밀번호를 만들면서 `.env` 키와 같은 SSM 경로(`env/chat-svc/`)에 두고, CD가 secrets로 주입한다. 다섯 조각 중
일부만 있으면 그 역할은 설정되지 않은 것으로 취급되며(전체 DSN을 아예 안 준 것과 동일), 조립 단계는
에러를 내지 않고 각 프로세스의 시작 검증이 두 형식을 함께 이름 지어 누락을 알린다. RDS 엔드포인트
교체와 비밀번호 회전은 `provision-db` 재실행 + 재배포로 끝난다. 비밀번호는
원문 그대로 넣는다(percent-encoding하면 이중 인코딩된다).
- `RQC_INTERNAL_AUTH_TOKEN`: Platform API와 공유하는 service credential
- Generation Profile Aggregate가 참조하고 worker dependency check가 검증하는 provider credential
  (`GEMINI_API_KEY` 등)
- `RQC_ENV=production`, `RQC_AUTH_MODE=trusted-header`
- `GENERATION_EXECUTION_MODE=worker|inline`과 inline admission 제한값. 미지정 시 worker가 기본이다
- `RQC_TEXT_ONLY_BETA=true`: production limited beta 필수. base Compose는 fail-safe로 `true`를
  기본 전달하고 local override는 non-beta 동작을 유지하도록 `false`를 기본 전달한다. API가 `ttsClientId`를 거절하고
  generation-worker의 외부 TTS dispatch를 막는다. 외부 media는 아래처럼 별도로 제외한다
- rollback compatibility generation-worker: `RQC_GENERATION_MAX_IN_FLIGHT`(K, 기본 8).
  프로세스당 동시 generation job
- rollback compatibility generation-worker DB 풀:
  `RQC_DB_POOL_SIZE + RQC_DB_MAX_OVERFLOW ≥ K + 2`
  (`validate_generation()`이 미달이면 기동 거절). compose 기본은 pool 10 / overflow 6
- generation 컨테이너는 기본 K=8 기준 2 CPU / 1G / pids 256. K를 올리면 상자와 풀을 같이 올린다
- assessment-worker는 `RQC_ASSESSMENT_BATCH_SIZE`만큼 claim하고 run별로 묶은 뒤,
  서로 다른 run을 `RQC_ASSESSMENT_MAX_IN_FLIGHT`(K, 기본 4)개까지 동시에 처리한다.
  같은 run 안에서는 turn 번호 순으로 처리한다
- assessment-worker DB 풀: `RQC_DB_POOL_SIZE + RQC_DB_MAX_OVERFLOW ≥ K + 2`
  (`validate_worker()`가 미달이면 기동을 거절한다)
- turn-result-delivery-worker DB 풀:
  `RQC_DB_POOL_SIZE + RQC_DB_MAX_OVERFLOW ≥ RQC_TERMINAL_DELIVERY_MAX_IN_FLIGHT + 2`
  (기본 K=4). API timeout보다 lease가 길어야 하며 최대 retry backoff 기본/상한은 60초다
- turn-result-delivery-worker는 outbox를 api-svc로 밀 뿐 provider를 호출하지 않는다. DB와
  api-svc 주소·토큰만 요구하며, `--check`도 provider credential을 요구하지 않는다
  (`check_worker_dependencies(..., require_provider_credentials=False)`) — 자격을 요구하는 쪽은
  그 자격을 쓰는 워커뿐이다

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

### limited beta의 TTS/media 제외

이 beta는 text/API만 배포한다. TTS와 media가 일반적으로 완성됐다는 뜻이 아니며, beta release
evidence에도 포함하지 않는다. production beta에는 `RQC_TTS_BASE_URL`, `RQC_VOD_BASE_URL`을
설정하지 않고 `RQC_TEXT_ONLY_BETA=true`를 API와 두 worker에 동일하게 준다. `ttsClientId`를
보내서 fence를 우회하지 않는다. 음성/media 채널을 여는 것은 별도 설계·검증·승인 대상이다.
Compose에는 기존 non-beta 통합을 위한 `RQC_TTS_DISPATCH_MODE`(`sentence` 또는 `utterance`)가
남아 있지만, 이 값은 text-only beta에서 TTS를 허용하거나 readiness evidence가 되지 않는다.

### Draft streaming의 PostgreSQL NOTIFY 계약

신규 `POST /v1/runs/{runId}/messages:stream`의 draft data plane은 현재 PostgreSQL
`LISTEN/NOTIFY`를 사용한다. 확정 상태와 최종 결과의 `accepted`, `sentence`,
`output_ready`, `failed`는 기존 durable generation event 저장소를 계속 사용하고,
`draft_delta`와 `draft_reset`은 DB row로 INSERT하지 않는다.

- chat-api replica마다 SQLAlchemy application pool과 별개인 LISTEN 전용 PostgreSQL connection을
  정확히 하나 추가한다. 모든 API replica는 같은 channel을 listen하지만 각 replica의 local SSE
  subscriber에게만 전달한다. 한 replica의 queue를 다른 replica가 공유하거나 draft를 다른 instance로
  재방송하지 않는다.
- production의 inline chat-api는 기존 engine pool의 짧은 transaction에서 `pg_notify()`를 실행하고
  즉시 commit한다. rollback compatibility generation-worker도 held listener connection을 만들지
  않고 같은 방식과 `RQC_DATABASE_URL`을 사용한다.
- 직렬화된 UTF-8 NOTIFY payload는 7,000 bytes 이하로 제한한다. emitter가 제한을 넘는 text를
  Unicode 경계를 보존해 나누고 연속 `seq`를 부여한다. API local subscriber queue는 최대 128개
  event를 보관하며 overflow는 `draft_reset(reasonCode=STREAM_GAP)`으로 전환한다.
- DB connection budget은 기존 API/worker pool 총합에 `API replicas × 1` LISTEN connection을
  더해 계산한다. 별도 Redis service와 Redis migration은 이 rollout에 필요하지 않다.
- `/internal/operations`의 bounded snapshot은 `draftStreaming.transport=postgres-notify`,
  `draftStreaming.listenerReady`, `draftStreaming.notificationQueueUsage`를 함께 제공한다.
  `listenerReady=false`이면 신규 draft stream admission만 중단하고 기존 `POST /messages`와
  `GET /events`는 유지한다.

Proxy는 POST stream의 response buffering, compression/transformation, body aggregation을 끄고
각 SSE frame을 즉시 flush해야 한다. upstream read/idle timeout은 provider generation부터
`output_ready` 또는 `failed` text terminal 전달까지 포함한다. GET `/events`는 durable text
event 복구 route다. `: keepalive`는 최대 10초 간격으로 전송되므로 proxy idle timeout은 이
keepalive와 전체 generation 시간을 허용해야 한다.

## 내부 콘텐츠 제어 API

`RQC_CONTENT_CONTROL_TOKEN`이 설정된 chat-api 프로세스는 `/internal/content/v1`
(head·validate·publish·reconcile)을 노출한다. 이 라우트는 admin 제어 평면 전용이며
다음 요구를 지킨다.

- 토큰 미설정 시 라우트가 마운트되지 않는다(fail-closed).
- 토큰은 `RQC_INTERNAL_AUTH_TOKEN`과 달라야 하며, 사설 네트워크 밖으로 이 경로를
  노출하지 않는다. 공개 프록시에 `/internal/` 라우팅을 추가하지 않는다.
- publish는 콘텐츠 DB 쓰기 자격(`RQC_CONTENT_DATABASE_URL`)과 읽기 전용 아티팩트
  마운트(`RQC_CONTENT_ARTIFACT_ROOT`)를 요구한다.
- 발행 직렬화는 기존 발행기의 advisory lock + `expectedReleaseId` 비교 그대로다.

## Platform 및 operations network 계약

Platform gateway는 invite된 18세 이상 사용자만 인증하고 user-level rate limit을 적용한다.
client가 보낸 `X-User-Id`, `X-RQC-Internal-Token`을 제거한 뒤 trusted `X-User-Id`와 service
token을 주입한다. chat-svc는 login, age, invite, rate-limit state를 중복 저장하지 않는다.

`GET /internal/operations`는 public gateway routing table에 넣지 않는다. private operations
network에서 `X-RQC-Internal-Token`으로만 호출하고 synthetic `X-User-Id`는 보내지 않는다.
응답은 bounded queue aggregate, migration/content head, 그리고 `draftStreaming` listener/notification
상태만 포함한다. 사용자 text, draft body, credential, DSN은 포함하지 않는다.

```bash
curl --fail --silent \
  -H "X-RQC-Internal-Token: $RQC_INTERNAL_AUTH_TOKEN" \
  https://chat-svc.internal/internal/operations
```

gateway의 adults-only/invite/rate-limit/header-stripping 설정과 operations-route network policy는
repository test가 증명할 수 없는 production release evidence다. 없으면 배포하지 않는다.

배포된 두 worker의 non-mutating dependency check는 DB, migration head, content와 provider
credential/configuration을 검사하지만 provider 호출이나 job claim을 하지 않는다.

```bash
relationship-quest-assessment-worker --check
relationship-quest-turn-result-delivery-worker --check
```

`relationship-quest-generation-worker --check`는 legacy worker topology로 rollback할 때만 추가로
실행한다.

Admin grant의 runtime/migration/content/Admin DSN, Admin API의 runtime token과 artifact host
path는 Compose render 단계에서 비공백을 강제한다. 나머지 production process/job 값은 typed
config에서 누락을 거부하므로 빈 값으로 서비스가 시작되지는 않는다.

```bash
docker network inspect platform-chat >/dev/null
docker compose config --quiet
docker compose up -d chat-admin-api
docker compose up -d chat-api chat-worker chat-turn-result-delivery-worker
```

이 변경이 포함된 첫 배포에서는 구 `chat-presentation-worker` 컨테이너를 위 명령과 함께 곧바로
내리지 않는다. 먼저 inline generation을 수행하는 chat-api와 chat-worker,
chat-turn-result-delivery-worker를 새 image로 rollout한 뒤 다음 소진
게이트가 0을 반환할 때까지 기다린다 — 남은 PENDING/RUNNING presentation 작업을 소비하는
프로세스는 구 컨테이너뿐이기 때문이다.

```sql
SELECT count(*) FROM runtime.presentation_jobs WHERE status IN ('PENDING','RUNNING');
```

0이 확인되면 `chat-presentation-worker` 컨테이너를 중지·제거한다. `presentation_jobs`와
`turn_outputs`는 이번 릴리스에서 유지하며 다음 릴리스에서 별도 migration으로 drop한다.
이후 배포는 위의 compose 서비스 목록을 그대로 쓴다.

의존 순서는 Compose condition으로 고정된다.

```text
chat-migrate(success)
  +-> chat-admin-grant(success) -> read-only artifact mount -> chat-admin-api
  +-> chat-content-publish(publish && verify success)
      -> chat-api / chat-worker / chat-turn-result-delivery-worker
```

API/worker startup에서 migration이나 publish를 실행하면 안 된다. 여러 replica가 동시에 DDL 또는
release publication을 시도할 수 있기 때문이다.

Admin의 일반 production 순서는 **migration → grant → Admin**이다. `chat-admin-grant`는
`relationship-quest-admin-grant`를 migration owner DSN으로 실행하고 decoded endpoint/database,
database ownership, runtime/migration/content/Admin 네 role의 pairwise 분리를 확인한 뒤 `admin`
schema/table/sequence/default privilege 다섯 문장을 한 transaction으로 적용한다. 멱등 실행이며
non-zero 또는 owner 불일치이면 Admin
API dependency가 닫힌다. 로그에는 bounded JSON audit만 남고 DSN/credential은 남지 않는다.

**새 image를 올리기 전에 `alembic upgrade head`가 반드시 끝나 있어야 한다.** 현재 direct
cutover의 Alembic baseline은 `0001_initial_schema`, head는 `0005_release_playthrough_writes`다. 기존 번호별 migration에서 이 baseline으로
이어 올리는 in-place upgrade는 지원하지 않으며, 기존 DB는 승인된 환경별 reset/PITR 절차를 따른다.

application rollback은 schema downgrade가 아니다. Aggregate schema와 호환되는 검증된 image
digest로만 전환하고, 데이터 복구가 필요하면 같은 schema의 recovery point를 새 DB에 복원한다.
자세한 것은
[deploy/rollback runbook](../runbooks/chat-svc-deploy-rollback.md)과
[backup/restore runbook](../runbooks/chat-db-backup-restore.md)이다.

## 로컬 실행

로컬 override에만 PostgreSQL, host DB port, host API port가 있다.

```bash
export RQC_CHAT_IMAGE=relationship-quest-chat:local
export RQC_PLATFORM_CHAT_NETWORK=relationship-quest-chat-local
docker build -f docker/chat-svc.Dockerfile -t "${RQC_CHAT_IMAGE:-relationship-quest-chat:local}" .
docker compose --env-file .env --env-file compose.inline.env \
  -f compose.yaml -f compose.local.yaml up -d \
  chat-api chat-worker chat-turn-result-delivery-worker
curl --fail http://127.0.0.1:8010/live
curl --fail http://127.0.0.1:8010/ready
```

로컬 Compose에서 legacy worker rollback compatibility를 확인할 때만 별도로
`chat-generation-worker`를 올린다.

`/live`는 process만 확인한다. `/ready`는 DB 연결, Alembic `0001_initial_schema` baseline/head `0005_release_playthrough_writes`,
현재 release의 비어 있지 않은 `release_characters`·`release_chapters` membership을 확인하며
provider를 호출하지 않는다. model credential/provider configuration은 각 worker의 non-mutating
dependency check가 소유한다. 두 probe는 internal network에서만 노출한다.

```bash
./scripts/chat_compose_smoke.sh
./scripts/chat_restore_smoke.sh
```

Compose smoke는 `compose.inline.env`를 사용하고 `POST /messages:stream`의 inline 생성부터 durable
text terminal까지 검증하므로 유효한 provider credential이 필요하다. Restore smoke는 provider를
호출하지 않는다. Production provider canary는 두 deployed worker를 0으로 만든 dedicated canary에서
명시 승인할 때만 실행한다. `scripts/gate_all.sh`는 live provider를 호출하지 않는다.

Track B Admin은 이 limited beta의 runtime dependency가 아니다. Track B 승인 전 content 운영은
같은 image의 `relationship-quest-content publish`와 `relationship-quest-content verify` CLI를
사용한다. 별도 publish/verify 경로를 만들지 않는다.

## 데이터베이스 리셋

리셋 절차는 환경마다 다르다. 세 가지는 서로 대체할 수 없다.

### 로컬 리셋 (강제, 확인 없음)

지금 체크아웃을 `RQC_CHAT_IMAGE` 태그로 빌드한 뒤 Compose를 `down -v`로 내리고
다시 올린다. `down -v`는 로컬 Compose 데이터베이스 볼륨을 지운다 — 그 안의 run,
정산, 발행 콘텐츠는 복구되지 않는다. 로컬 override 전용이므로 확인 절차가 없다.
빌드를 건너뛰면 새 빈 DB에 옛 이미지의 migrate 잡이 붙어 현재
`0001_initial_schema` baseline/head `0005_release_playthrough_writes`와 맞지 않는다.

```bash
export RQC_CHAT_IMAGE=relationship-quest-chat:local
docker build -f docker/chat-svc.Dockerfile -t "${RQC_CHAT_IMAGE:-relationship-quest-chat:local}" .
docker compose --env-file .env --env-file compose.inline.env \
  -f compose.yaml -f compose.local.yaml down -v
docker compose --env-file .env --env-file compose.inline.env \
  -f compose.yaml -f compose.local.yaml up -d \
  chat-api chat-worker chat-turn-result-delivery-worker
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
없다. 리셋은 Alembic head가 `0005_release_playthrough_writes`(baseline `0001_initial_schema`)이고, publisher/compiler가 immutable
`character_versions`·`chapter_versions`·`generation_profile_versions`를 만든 뒤 현재 release에
비어 있지 않은 `release_characters`·`release_chapters` membership이 있으며
`content_release_head`가 그 release를 가리키는지 검증한다. open run마다 완전한
`run_content_snapshots`가 있어야 하고 `open_runs_without_snapshot=0`이어야 한다. 끝난 뒤
API/워커를 다시 올리고 `/ready`를 확인한다.

### production (리셋 금지)

**production에서 리셋은 자동으로 거부된다** — `RQC_DEPLOY_ENV`가 정확히 `canary`가
아니면 연결을 열기도 전에 실패한다. 이 가드를 우회하지 않는다. production은 평소의
추가(additive) 배포만 한다.

```text
chat-migrate (alembic upgrade head)
  +-> chat-admin-grant -> chat-admin-api
  +-> chat-content-publish (publish && verify)
      -> chat-api (inline generation) / chat-worker / chat-turn-result-delivery-worker (/ready)
```

production 데이터를 되돌려야 하면 리셋이 아니라
[chat DB backup/restore](../runbooks/chat-db-backup-restore.md)의 PITR 절차다.

## 용량 계산

역할별 DB 연결 합은 대략 다음과 같고, 값이 DB connection limit 아래여야 한다.

```text
API replica × (API pool + overflow)
+ API replica × 1 LISTEN connection
+ assessment replica × (assessment pool + overflow)
+ turn-result-delivery replica × (delivery pool + overflow)
+ Admin replica × ((Admin general pool + overflow) + 1 publication + 1 content promotion)
+ one-shot job 여유
≤ Postgres max_connections − 운영 여유
```

production inline generation 동시성은 API replica마다
`RQC_INLINE_GENERATION_MAX_IN_FLIGHT`로 제한하며 위 API pool 예산에 포함한다.
turn-result-delivery-worker는 K=`RQC_TERMINAL_DELIVERY_MAX_IN_FLIGHT`(기본 4)에 대해
`RQC_DB_POOL_SIZE + RQC_DB_MAX_OVERFLOW ≥ K + 2`를 만족해야 한다.

rollback compatibility generation-worker를 실제로 활성화할 때만 별도로
`generation replica × (generation pool + overflow)`를 더한다. 이때 한 프로세스의 풀 하한은
`RQC_DB_POOL_SIZE + RQC_DB_MAX_OVERFLOW ≥ K + 2`이고 K는
`RQC_GENERATION_MAX_IN_FLIGHT`다. 권장 호환 구성은 replica=2, K=8이며 측정 없이 K를
32·200으로 올리지 않는다.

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
+ assessment replica × RQC_ASSESSMENT_MAX_IN_FLIGHT
```

이며 provider quota보다 낮게 둔다. `RQC_ASSESSMENT_BATCH_SIZE`는 한 sweep의 claim 크기일 뿐
동시 호출 상한이 아니다. rollback compatibility generation-worker를 활성화하면
`generation replica × RQC_GENERATION_MAX_IN_FLIGHT`도 이 합에 추가한다. worker lease는
provider timeout보다 길어야 한다.
