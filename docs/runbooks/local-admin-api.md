# 로컬 Admin API 기동

로컬 라이브 chat 스택 위에 private Admin control plane(`chat-admin-grant` + `chat-admin-api`)을 붙이는 절차다. 코드 변경은 없고 배선만 한다. 아티팩트 업로드 API는 없다(B-1) — 호스트 디렉터리에 tar를 파일로 반입한다.

대상 포트·헤더는 Task C 계약의 정본이다.

- origin: `http://localhost:8081`
- 라우트 prefix: `/admin/v1` (코드 정본. `/drafts` 는 404)
- headers: `X-RQC-Admin-Token`, `X-Actor-Id`; mutation은 `Idempotency-Key` 필수

## 전제 (라이브 스택)

건드리면 안 되는 컨테이너:

- `relationship-quest-chat-postgres-1` — host `54329`, user/password `rqc` / `rqc-local-only`, db `rqc`
- `relationship-quest-chat-chat-api-1` — host `8010`, image `relationship-quest-chat:local`

확인:

```bash
docker inspect relationship-quest-chat-chat-api-1 --format '{{index .Config.Labels "com.docker.compose.project.config_files"}}'
docker inspect relationship-quest-chat-postgres-1 --format '{{index .Config.Labels "com.docker.compose.project.config_files"}}'
```

2026-08-26 실측:

- postgres / workers 는 `compose.yaml` + `compose.local.yaml` 병합으로 기동됐다(당시 working_dir는 worktree).
- chat-api 는 이후 `relationship-quest-chat:local` 로 재기동돼 compose 라벨이 비어 있다.
- 네트워크는 `relationship-quest-chat-local`, postgres alias 는 `postgres`.

따라서 admin 서비스는 self-contained 복사가 아니라 **compose.yaml 정의 + compose.local.yaml 오버레이**로 붙인다. image는 `relationship-quest-chat:local` 을 쓴다.

워커 이미지는 구버전(Aug 21, `3a941ee9936a`)이다. `0015` 는 admin 스키마만 추가하므로 런타임 경로를 바꾸지 않는다. 워커 이상 동작이 보이면 이 시점을 의심한다.

## Step 1. 로컬 4-role

admin grant는 runtime / migration / content / admin DSN이 같은 DB·서로 다른 role일 것을 강제한다. 로컬은 기존 `rqc` 를 migration owner로 두고 셋을 추가한다.

```bash
cd /Users/johnhuh619/projects/relationship-quest-chat
docker exec -i relationship-quest-chat-postgres-1 psql -U rqc -d rqc < scripts/local-admin-roles.sql
docker exec relationship-quest-chat-postgres-1 psql -U rqc -d rqc -c "SELECT rolname FROM pg_roles WHERE rolname LIKE 'rqc%' ORDER BY 1"
```

기대: `rqc`, `rqc_admin`, `rqc_content`, `rqc_runtime`. SQL은 멱등.

이 SQL은 `public` 스키마만 넓게 준다. `chat-admin-grant` 는 `admin` 스키마 DML을 `rqc_admin`에만 부여한다. draft/validate는 그것으로 통과하지만, promotion은 `rqc_content`가 `content` 스키마에 쓴다 — `USAGE`와 테이블/시퀀스 DML(및 `rqc` owner의 default privileges)을 `content`에 추가로 주지 않으면 여기서 막힌다.

라이브 chat-api / worker DSN은 계속 `rqc` 다. 새 role로 바꾸지 않는다.

## Step 2. `0015_admin_control_plane` 마이그레이션

라이브 DB alembic revision이 main 그래프에 없으면 `uv run alembic upgrade head` 가 바로 실패한다. 2026-08-26 실측은 `0014_relationship_signal_events`(`codex/relationship-evidence-v3` 쪽 0014)였고, main 의 0014는 `0014_assessment_lease_fencing`(`runtime.assessment_jobs.claim_version`)이다. 두 0014는 서로 다른 additive 변경이다.

```bash
cd /Users/johnhuh619/projects/relationship-quest-chat
docker exec relationship-quest-chat-postgres-1 psql -U rqc -d rqc -c "SELECT version_num FROM alembic_version"
```

main 그래프에 없는 revision이면, 스키마를 main 0014와 맞춘 뒤 version row만 옮기고 head로 올린다.

```bash
# main 0014 컬럼이 없을 때만. additive, default 0.
docker exec relationship-quest-chat-postgres-1 psql -U rqc -d rqc -c \
  "ALTER TABLE runtime.assessment_jobs ADD COLUMN IF NOT EXISTS claim_version integer NOT NULL DEFAULT 0"

docker exec relationship-quest-chat-postgres-1 psql -U rqc -d rqc -c \
  "UPDATE alembic_version SET version_num = '0014_assessment_lease_fencing'"

RQC_ENV=development \
RQC_DATABASE_URL=postgresql+psycopg://rqc:rqc-local-only@localhost:54329/rqc \
RQC_MIGRATION_DATABASE_URL=postgresql+psycopg://rqc:rqc-local-only@localhost:54329/rqc \
  uv run alembic upgrade head

docker exec relationship-quest-chat-postgres-1 psql -U rqc -d rqc -c "SELECT version_num FROM alembic_version"
```

기대: `0015_admin_control_plane`. `admin` 스키마와 principals / role_bindings / content_drafts 등이 생긴다.

relationship-evidence 쪽 SIGNAL/`strains` 변경은 그대로 둔다. stamp는 alembic 그래프를 main에 맞추기 위한 것이지 그 테이블을 되돌리지 않는다.

## Step 3. compose overlay

`compose.local.yaml` 에 `chat-admin-grant` / `chat-admin-api` 환경·포트를 추가한다. image / command / networks / artifact bind는 `compose.yaml` 정의를 그대로 쓴다.

로컬에서 꼭 덮어쓰는 값:

- 4개 DSN (role 분리)
- `RQC_ADMIN_AUTH_TOKEN=local-admin-token` ≠ `RQC_INTERNAL_AUTH_TOKEN=local-chat-token`
- `RQC_ADMIN_BOOTSTRAP_OWNER_ID=local-owner`
- `RQC_DEPLOY_ENV=local` — `validate_admin()` 가 필수. overlay `${RQC_DEPLOY_ENV:-local}` 는 unset/빈 문자열에도 `local`을 넣는다
- host port `8081`

`compose.yaml` 의 `:?` interpolation은 **파일 병합 전에** 평가된다. 아래 host env를 안 주면 `docker compose config` 부터 실패한다. overlay가 컨테이너 env를 다시 덮어쓰므로, host 값과 overlay 값은 같게 둔다.

## Step 4. 기동

```bash
cd /Users/johnhuh619/projects/relationship-quest-chat
mkdir -p _workspace/artifacts

export RQC_CONTENT_ARTIFACT_HOST_PATH=./_workspace/artifacts
export RQC_INTERNAL_AUTH_TOKEN=local-chat-token
export RQC_ADMIN_AUTH_TOKEN=local-admin-token
export RQC_DEPLOY_ENV=local
export RQC_DATABASE_URL=postgresql+psycopg://rqc_runtime:rqc-local-only@postgres:5432/rqc
export RQC_MIGRATION_DATABASE_URL=postgresql+psycopg://rqc:rqc-local-only@postgres:5432/rqc
export RQC_CONTENT_DATABASE_URL=postgresql+psycopg://rqc_content:rqc-local-only@postgres:5432/rqc
export RQC_ADMIN_DATABASE_URL=postgresql+psycopg://rqc_admin:rqc-local-only@postgres:5432/rqc

docker compose -f compose.yaml -f compose.local.yaml config --quiet

# 라이브 postgres/chat-api/worker 를 recreate 하지 않는다.
docker compose -f compose.yaml -f compose.local.yaml up -d --no-recreate --no-deps chat-admin-grant
docker logs relationship-quest-chat-chat-admin-grant-1 --tail 20

docker compose -f compose.yaml -f compose.local.yaml up -d --no-recreate --no-deps chat-admin-api
docker logs relationship-quest-chat-chat-admin-api-1 --tail 20
```

`--no-recreate` 는 이미 있는 컨테이너를 그대로 둔다. grant/api가 SettingsError로 한 번 실패해 멈춰 있으면 그 실패한 one-shot이 남으므로, 설정을 고친 뒤엔 `--force-recreate` 로 다시 만들어야 한다.

기대:

- grant: `{"event":"admin_privileges_granted",...}` 후 exit 0
- admin-api: `Uvicorn running on http://0.0.0.0:8081`

`--no-deps` 를 쓰는 이유: grant 는 compose.yaml 에서 `chat-migrate` 완료에 의존한다. 라이브 `chat-migrate` 가 구이미지면 `0015` 를 몰라 exit 255가 나고, compose 가 그 컨테이너를 다시 시작한다. 마이그레이션은 Step 2에서 이미 적용했으므로 grant/api 만 올린다.

구 `chat-migrate` 를 현재 이미지로 맞춰 두고 싶으면 라이브 서비스를 건드리지 않게 이렇게 한 번만 재생성한다.

```bash
docker compose -f compose.yaml -f compose.local.yaml up -d --no-deps --force-recreate chat-migrate
```

이미 head면 alembic은 no-op, exit 0이어야 한다.

실패 시 로그의 `SettingsError` 가 원인을 말한다.

## Step 5. 스모크

OWNER 는 AUTHOR 를 상속하지 않는다. bootstrap owner에게 AUTHOR 를 한 번 grant 한다. mutation 은 `Idempotency-Key` 가 없으면 422 `ADMIN_INPUT_INVALID` 다.

아티팩트 tar 는 **저장소 루트의 `data/` 를 prefix로 포함**해야 한다. `tar -C data -cf pack.tar .` 는 member 가 `quests/...` 가 되어 artifact store 가 422 `ADMIN_INPUT_INVALID` 로 거절한다.

```bash
# 인증 없이 → 401
curl -sS -o /dev/null -w '%{http_code}\n' http://localhost:8081/admin/v1/drafts

# 인증 → 200 (빈 목록이거나 이전 smoke draft)
curl -sS -H 'X-RQC-Admin-Token: local-admin-token' -H 'X-Actor-Id: local-owner' \
  http://localhost:8081/admin/v1/drafts

# AUTHOR grant. 같은 Idempotency-Key면 replay. 새 키인데 이미 AUTHOR면 409.
curl -sS -X POST \
  -H 'X-RQC-Admin-Token: local-admin-token' -H 'X-Actor-Id: local-owner' \
  -H 'Idempotency-Key: local-grant-author-1' \
  -H 'Content-Type: application/json' \
  -d '{"role":"AUTHOR","reason":"local admin-api smoke"}' \
  http://localhost:8081/admin/v1/rbac/principals/local-owner/roles

# 아티팩트 파일 반입 (B-1). macOS AppleDouble을 넣지 않는다.
mkdir -p _workspace/artifacts
COPYFILE_DISABLE=1 tar --format=ustar -cf _workspace/artifacts/smoke-pack.tar data
SHA=$(shasum -a 256 _workspace/artifacts/smoke-pack.tar | cut -d' ' -f1)

export SHA
python3 -c 'import json,os,pathlib; pathlib.Path("/tmp/rqc-admin-draft.json").write_text(json.dumps({"artifactUri":"artifact://smoke-pack.tar","artifactSha256":os.environ["SHA"],"questRevision":"han-seoyun-quest-v8"}))'
curl -sS -X POST \
  -H 'X-RQC-Admin-Token: local-admin-token' -H 'X-Actor-Id: local-owner' \
  -H 'Idempotency-Key: local-create-draft-1' \
  -H 'Content-Type: application/json' \
  --data-binary @/tmp/rqc-admin-draft.json \
  http://localhost:8081/admin/v1/drafts
```

JSON 파일로 보낸다. 셸 `-d` 안에 `$SHA` 를 직접 넣으면 이스케이프가 깨지기 쉽다.

고정 키(`local-create-draft-1`, `local-validate-draft-1`)는 재실행 시 이전 응답을 replay한다. 새 draft를 만들려면 키를 바꾼다.

validate:

```bash
curl -sS -X POST \
  -H 'X-RQC-Admin-Token: local-admin-token' -H 'X-Actor-Id: local-owner' \
  -H 'Idempotency-Key: local-validate-draft-1' \
  -H 'Content-Type: application/json' \
  -d '{"expectedDraftVersion":1}' \
  http://localhost:8081/admin/v1/drafts/<draftId>/validate
```

2026-08-26 실측:

| 호출 | 결과 |
|---|---|
| `GET /drafts` (brief 경로, 무인증) | 404 `Not Found` |
| `GET /admin/v1/drafts` 무인증 | 401 `ADMIN_AUTHENTICATION_FAILED` |
| `GET /admin/v1/drafts` + token/actor | 200 `{"items":[],...}` |
| `POST /admin/v1/drafts` Idempotency-Key 없음 | 422 `ADMIN_INPUT_INVALID` |
| AUTHOR grant 후 `artifact://smoke-pack.tar` create | 201 `draftId` |
| `tar -C data` 아카이브 validate | 422 `ADMIN_INPUT_INVALID` (member 가 `data/` prefix가 아님) |
| `tar cf pack.tar data` validate | 200 `state=VALIDATED`, closureDigest 반환 |

라이브 chat-api `GET /ready` 는 계속 200, postgres/chat-api 컨테이너 ID 불변.

## SettingsError 3종

기동 실패 로그가 아래 중 하나면 배선 문제다. 코드를 고치지 않는다.

1. **토큰 동일** — `RQC_ADMIN_AUTH_TOKEN and RQC_INTERNAL_AUTH_TOKEN must differ`
   - admin 토큰을 `local-admin-token`, internal 을 `local-chat-token` 으로 둔다. 둘 다 비공백.
2. **role 중복** — `runtime, migration, content, and Admin DSNs must use distinct PostgreSQL roles` 또는 `Admin database role must differ from content database role`
   - 네 DSN username이 `rqc_runtime` / `rqc` / `rqc_content` / `rqc_admin` 인지 확인. Step 1 SQL을 다시 적용해도 안전하다.
3. **artifact root 부재** — `RQC_CONTENT_ARTIFACT_ROOT must be an existing readable, searchable directory` 또는 compose interpolation `RQC_CONTENT_ARTIFACT_HOST_PATH is required`
   - `mkdir -p _workspace/artifacts` 후 `RQC_CONTENT_ARTIFACT_HOST_PATH=./_workspace/artifacts` 를 주고 기동. compose.yaml bind는 `create_host_path: false` 라 디렉터리를 만들어 주지 않는다.

추가로 로컬에서 자주 나는 것:

- `RQC_DEPLOY_ENV is required for Admin` — overlay `${RQC_DEPLOY_ENV:-local}` 는 unset/빈 문자열에도 `local`로 치환된다. overlay에서 이 키를 빼면 compose.yaml의 `${RQC_DEPLOY_ENV:-}` 가 빈 값이 되어 기동 실패한다.
- `RQC_ADMIN_BOOTSTRAP_OWNER_ID is required when Admin has no principals` — 최초 기동에만 필요. principal이 생긴 뒤에는 빼도 된다.

## 라이브 스택 보호

- `docker compose up` 에 서비스 이름을 안 주면 chat-api/postgres 를 recreate 할 수 있다. 항상 `chat-admin-grant` / `chat-admin-api` 만 지정한다.
- host 에 `RQC_DATABASE_URL=...rqc_runtime...` 를 준 채로 chat-api 가 recreate 되면 overlay가 다시 `rqc` 로 덮지만, 확인 전에는 `--no-recreate` 를 유지한다.
- chat-api `/ready` 가 200이 아니면 즉시 중단하고 postgres/chat-api ID·시작 시각을 비교한다.
