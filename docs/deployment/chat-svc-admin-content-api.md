# chat-svc private Admin content API and operator guide

`chat-admin-api`는 Character Pack 아티팩트를 Draft로 등록하고, 결정론적으로 검증하고,
사람의 승인을 받은 뒤 환경별 content DB에 발행하는 private control plane이다. public
`chat-api`와 같은 immutable image를 쓰지만 별도 프로세스와 포트 `8081`로 실행한다.
`compose.yaml`은 이 포트를 private `platform-chat` network에 `expose`만 하며 host port,
public proxy route, frontend를 만들지 않는다. Admin에는 health/metrics endpoint가 없다.

## 배포 계약

필수 설정은 다음과 같다.

| 변수 | 소유권과 용도 |
|---|---|
| `RQC_DATABASE_URL` | runtime DML credential. `chat-admin-grant`의 endpoint/role 분리 검증에만 전달하며 Admin API에는 전달하지 않는다. |
| `RQC_MIGRATION_DATABASE_URL` | migration owner credential. `chat-admin-grant`만 사용하며 Admin API에는 전달하지 않는다. |
| `RQC_ADMIN_DATABASE_URL` | Admin schema 전용 credential. Draft, RBAC, promotion, idempotency, audit를 읽고 쓴다. |
| `RQC_CONTENT_DATABASE_URL` | content publisher credential. `chat-admin-grant`가 분리를 검증하고 Admin promotion이 이 credential로 발행한다. |
| `RQC_ADMIN_AUTH_TOKEN` | trusted platform caller와 공유하는 Admin 전용 service token. |
| `RQC_INTERNAL_AUTH_TOKEN` | 필수 비공백 public runtime token. Admin token과 같거나 누락되면 engine 생성 전에 기동을 거부한다. |
| `RQC_CONTENT_ARTIFACT_HOST_PATH` | 필수인 기존 host immutable archive 디렉터리. Compose 전용 read-only bind이며 자동 생성하지 않는다. |
| `RQC_CONTENT_ARTIFACT_ROOT` | 컨테이너 내부 `/srv/relationship-quest/artifacts`로 고정된다. |
| `RQC_DEPLOY_ENV` | 이 프로세스가 발행할 단일 target 환경. 정확히 `production`일 때만 production 정책을 적용한다. |
| `RQC_ADMIN_BOOTSTRAP_OWNER_ID` | principal table이 완전히 비어 있는 최초 기동에만 쓰는 owner actor ID. |
| `RQC_ADMIN_API_HOST`, `RQC_ADMIN_API_PORT` | Compose에서는 `0.0.0.0:8081`. private network 안에서만 접근한다. |

Admin DSN은 runtime, migration, content와 다른 전용 최소권한 역할이어야 한다. 사용자 API와 두 worker에는
Admin DSN, content publisher DSN, Admin token을 주지 않는다. Admin 프로세스에는 provider,
LLM, TTS, VOD, assessment credential이 필요하지 않다. secret 값이나 완성된 DSN을 Compose
파일, image, 배포 로그에 기록하지 말고 배포 플랫폼의 secret reference로 주입한다.
가드된 canary reset과 일반 additive 배포는 같은 safe identifier/grant builder를 쓴다. 일반
배포에서는 migration 성공 뒤 one-shot `chat-admin-grant`가
`relationship-quest-admin-grant`를 실행한다. 이 비파괴 단계는 runtime, migration, content,
Admin 네 DSN의 decoded host/port/database가 모두 같고 네 role name이 모두 다른지 SQL 전에
확인하고, migration 연결의 `current_user`가 실제 database owner인지 확인한다. 그 뒤 Admin
역할에 `admin` schema USAGE, 모든 table의
SELECT/INSERT/UPDATE/DELETE, 모든 sequence의 USAGE/SELECT와 향후 owner 객체의 동일 default
privilege를 한 transaction에서 부여한다. 명령은 멱등이며 성공 시 database/role/statement count만
담은 JSON audit 한 줄을 출력한다. 실패하면 credential을 출력하지 않고 non-zero로 끝나
`chat-admin-api`를 시작하지 않는다. 기존 content publisher 권한은 content 역할에만 유지한다.
Admin 역할에 DDL/content write를, content 역할에 Admin table write를 교차 부여하지 않는다.
canary 절차와 검증 명령은
[deploy/rollback runbook](../runbooks/chat-svc-deploy-rollback.md)에 있다.

기동 순서는 다음과 같다.

```text
chat-migrate 성공
  -> chat-admin-grant 성공
     -> immutable artifact 디렉터리와 권한 확인
        -> read-only mount를 붙여 chat-admin-api 시작
```

즉 production 순서는 **migration → grant → Admin**이다. API의 Compose dependency는 grant의
`service_completed_successfully`를 요구하므로 grant 실패를 우회해 API만 시작하지 않는다.

Admin은 `chat-content-publish`나 provider worker에 의존하지 않는다.
`RQC_CONTENT_ARTIFACT_HOST_PATH`는 `:?` interpolation이라 unset/blank이면 Compose render부터
실패한다. long bind syntax의 `read_only: true`와 `bind.create_host_path: false` 때문에 경로가
없어도 Docker가 빈 디렉터리를 대신 만들지 않는다.

```yaml
read_only: true
bind:
  create_host_path: false
```

Compose는 archive의 완전성·host 권한·immutability까지 검증하지는 않는다. 운영자가 세 조건을
먼저 확인하고 하나라도 충족하지 않으면 Admin을 시작하지 않는다.
프로세스도 database engine이나 bootstrap을 만들기 전에 artifact root가 absolute이고 실제
directory이며 read/search 가능한지 검사한다. 각 archive의 descriptor 기반 경계 검사는
promotion 때 다시 수행한다.

```bash
export RQC_CONTENT_ARTIFACT_HOST_PATH=/srv/rqc/content-artifacts
docker compose config --quiet
docker compose up --abort-on-container-exit --exit-code-from chat-admin-grant chat-admin-grant
docker compose up -d chat-admin-api
```

첫 명령은 host path와 `RQC_INTERNAL_AUTH_TOKEN`, runtime/migration/content/Admin DSN이 모두
비공백이어야 render된다. grant 로그의 JSON audit를 배포 기록에 남기되 환경변수나 완성 DSN은
복사하지 않는다.

## Immutable artifact 만들기와 적재

하나의 아티팩트는 최상위 `data/` 디렉터리 전체를 담은 tar archive다.
`data/pointers/content-pointers-v1.json`을 포함한 완전한 P0 content tree여야 한다.

1. 승인 후보와 같은 git revision에서 별도 staging 디렉터리에 완전한 `data/`를 만든다.
2. regular file과 directory만 포함하도록 archive를 만든다. symlink, hard link, device,
   traversal path, absolute path, URL을 넣지 않는다.
3. 완성된 archive raw bytes의 SHA-256을 계산한다. Draft의 `artifactSha256`은 이 값이다.
4. digest를 포함한 새 key(예 `packs/<sha256>.tar`)로 artifact store에 한 번만 적재한다.
   같은 key의 bytes를 교체하지 않는다. storage versioning/WORM 정책을 켜고 host 파일을
   read-only로 둔다.
5. 컨테이너 UID/GID `10001`이 archive와 상위 디렉터리를 읽을 수 있는지 확인한 뒤 host
   root 전체를 read-only bind한다.

API에는 host path가 아니라 `artifact://packs/<sha256>.tar`처럼 mount root 기준의 논리
URI만 보낸다. Admin은 archive를 다시 hash하고 private digest-pinned copy만 materialize한다.
Draft, audit, idempotency table에는 raw persona/prompt/scenario 본문을 저장하지 않는다.

## Promotion staging과 DB capacity

한 Admin 프로세스의 artifact staging 상한은 보수적으로 raw/pinned archive 256 MiB,
decompressed tar span 192 MiB, extracted files 128 MiB, filesystem/library overhead 192 MiB를
모두 동시에 계산한 **256 + 192 + 128 + 192 = 768 MiB**다. 그래서 `chat-admin-api`만
`/tmp:size=768m`와 container memory 1 GiB를 사용한다. 다른 runtime 역할의 64 MiB tmpfs를
Admin에 상속시키지 않는다. 이 상한보다 큰 archive/member/total extraction은 materialization
전에 또는 bounded streaming 중 거부된다.

`CharacterPackArtifactValidator` 한 인스턴스가 `BoundedSemaphore(1)`을 소유하고 assembly가 그
인스턴스를 Draft validation과 Promotion에 함께 주입한다. semaphore는 materialize 진입부터
validator context를 caller가 닫을 때까지 유지되므로 **Admin 프로세스당 Draft/Promotion을 합쳐
동시 artifact materialization은 1개**다. 예외도 context unwind에서 slot을 반환한다. Promotion은
publication session을 먼저 얻고 그 안에서 materialization slot을 얻는 단일 순서를 사용한다.
Draft validation은 slot을 반환한 뒤 Admin write transaction을 열므로 역순 획득이 없고,
완료된 promotion replay는 publication session과 materialization slot 모두에 들어가기 전에
반환된다.

Admin repository는 일반 request pool과 공유하지 않는 publication `QueuePool`을 쓴다.
`pool_size=1`, `max_overflow=0`, checkout timeout 30초이므로 waiter마다 새 DB session을 만들지
않고 **프로세스당 promotion session은 최대 1개**다. 같은 session connection에서 짧은
transaction만 열고 artifact validation/content gateway 호출 중 Admin transaction은 열지 않는다.
semaphore는 process-local이므로 여러 Admin replica/container는 각각 materialization slot 하나,
publication session 하나, 768 MiB tmpfs를 가진다. 전체 promotion concurrency와 staging 예산은
replica 수에 선형으로 늘어나며 container 사이에 tmpfs나 semaphore를 공유하지 않는다.

## 최초 owner bootstrap

Alembic `0001_initial_schema` baseline/head `0005_release_playthrough_writes` 적용 뒤 principal table이 완전히 비어 있을 때만
`RQC_ADMIN_BOOTSTRAP_OWNER_ID`가 한 ACTIVE principal, 한 `OWNER` binding, 한 audit event를
같은 transaction에서 만든다.

1. 최초 owner ID를 설정하고 `chat-admin-api`를 한 번 시작한다.
2. 그 owner로 `GET /admin/v1/rbac/principals`를 호출해 principal을 확인한다.
3. role grant route로 author, reviewer, promoter/publisher를 등록한다. 존재하지 않는 actor에
   첫 role을 grant하면 ACTIVE principal도 함께 생긴다.
4. bootstrap 변수를 배포 설정에서 제거하고 재시작한다.

principal history가 하나라도 있으면 bootstrap은 다시 실행되지 않는다. 모든 owner를 revoke
또는 deactivate할 수도 없으며 마지막 ACTIVE owner 보호를 우회하지 않는다. table이 비었는데
bootstrap owner가 없으면 기동은 fail closed한다.

## 요청 identity와 headers

모든 `/admin/v1/*` 요청은 private network 안에서도 다음 headers를 사용한다.

| Header | 규칙 |
|---|---|
| `X-RQC-Admin-Token` | 필수. `RQC_ADMIN_AUTH_TOKEN`과 비교한다. |
| `X-Actor-Id` | 필수. trim 후 1–128자이며 ACTIVE principal이어야 한다. |
| `X-Request-Id` | 선택. 1–200자 correlation ID이며 없으면 서버가 생성한다. |
| `Idempotency-Key` | GET을 제외한 모든 mutation에 필수. trim 후 1–200자. |

role header나 query parameter로 권한을 주장할 수 없다. role은 Admin DB의 active binding에서만
읽는다. token/principal 인증 실패는 원인을 구분하지 않는 `401 ADMIN_AUTHENTICATION_FAILED`다.

private operator runner의 공통 예시는 다음과 같다.

```bash
ADMIN_ORIGIN=http://chat-admin-api:8081
curl -sS "$ADMIN_ORIGIN/admin/v1/drafts?limit=20" \
  -H "X-RQC-Admin-Token: $RQC_ADMIN_AUTH_TOKEN" \
  -H "X-Actor-Id: $ACTOR_ID" \
  -H "X-Request-Id: $REQUEST_ID"
```

## Role matrix

Role에는 암묵적 상속이 없다. 특히 `OWNER`는 content 작성, review, promotion 권한을 자동으로
갖지 않는다.

| Role | 허용 작업 |
|---|---|
| `AUTHOR` | Draft create/edit/validate/submit |
| `REVIEWER` | 제출된 현재 Draft version approve/reject |
| `PROMOTER` | non-production 환경에서 승인된 Draft promote |
| `PRODUCTION_PUBLISHER` | production 환경에서 승인된 Draft promote |
| `OWNER` | principal activate/deactivate, role grant/revoke, audit 조회 |

ACTIVE principal은 Draft와 promotion summary를 읽을 수 있다. content body는 어떤 응답에도
포함되지 않는다.

## Route summary

모든 JSON request는 camelCase이고 unknown field는 `422 ADMIN_INPUT_INVALID`로 거부된다.
목록은 `limit` 기본 20/최대 100과 opaque `before` cursor를 쓴다.

| Method | Route | 권한/의미 |
|---|---|---|
| `POST` | `/admin/v1/drafts` | `AUTHOR`: immutable artifact Draft 생성 |
| `GET` | `/admin/v1/drafts` | ACTIVE principal: Draft 목록 |
| `GET` | `/admin/v1/drafts/{draftId}` | ACTIVE principal: Draft 상세 summary |
| `PATCH` | `/admin/v1/drafts/{draftId}` | `AUTHOR`: `expectedDraftVersion` CAS edit |
| `POST` | `/admin/v1/drafts/{draftId}/validate` | `AUTHOR`: artifact hash 및 deterministic closure 검증 |
| `POST` | `/admin/v1/drafts/{draftId}/submit` | `AUTHOR`: 현재 version 제출 |
| `POST` | `/admin/v1/drafts/{draftId}/approve` | `REVIEWER`: 1–500자 reason과 terminal approval |
| `POST` | `/admin/v1/drafts/{draftId}/reject` | `REVIEWER`: 1–500자 reason과 terminal rejection |
| `POST` | `/admin/v1/drafts/{draftId}/promotions` | 환경에 따라 `PROMOTER` 또는 `PRODUCTION_PUBLISHER` |
| `GET` | `/admin/v1/promotions/{promotionId}` | ACTIVE principal: promotion 상세/상태 |
| `GET` | `/admin/v1/promotions` | ACTIVE principal: promotion 목록 |
| `GET` | `/admin/v1/rbac/principals` | `OWNER`: principal 목록 |
| `POST` | `/admin/v1/rbac/principals/{actorId}/roles` | `OWNER`: 명시적 role grant |
| `DELETE` | `/admin/v1/rbac/principals/{actorId}/roles/{role}` | `OWNER`: 명시적 role revoke |
| `POST` | `/admin/v1/rbac/principals/{actorId}/activate` | `OWNER`: principal activate |
| `POST` | `/admin/v1/rbac/principals/{actorId}/deactivate` | `OWNER`: principal deactivate |
| `GET` | `/admin/v1/audit` | `OWNER`: actor/action/targetType/targetId filter audit 목록 |

## Draft lifecycle

```text
DRAFT --validate--> VALIDATED --submit--> SUBMITTED --approve--> APPROVED
   ^                    ^                    |
   |                    |                    +--reject--> REJECTED
   +------ artifact 또는 metadata edit -----+--------------+
```

Edit는 `artifactUri`, `artifactSha256`, `questRevision`, `releaseNotes` 전체와
`expectedDraftVersion`을 보내며 version을 하나 올리고 Draft를 `DRAFT`로 되돌린다. validation
closure와 review eligibility는 무효가 된다. reject된 version은 먼저 edit해야 다시 validate할
수 있다. 한 `(draftId, draftVersion)`에는 terminal review가 하나뿐이다. Approval은 그 version의
artifact digest와 closure digest를 pin하며 content를 복사하거나 발행하지 않는다.

```bash
curl -sS -X POST "$ADMIN_ORIGIN/admin/v1/drafts" \
  -H "X-RQC-Admin-Token: $RQC_ADMIN_AUTH_TOKEN" \
  -H "X-Actor-Id: $AUTHOR_ID" \
  -H "X-Request-Id: $REQUEST_ID" \
  -H "Idempotency-Key: $IDEMPOTENCY_KEY" \
  -H 'Content-Type: application/json' \
  -d '{
    "artifactUri": "artifact://packs/aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa.tar",
    "artifactSha256": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
    "questRevision": "character-quest-r2",
    "releaseNotes": "candidate for canary"
  }'
```

Mutation을 재시도할 때 actor, route, validated body가 같으면 같은 `Idempotency-Key`를 사용한다.
같은 key에 다른 body를 보내면 `409 IDEMPOTENCY_KEY_REUSED`다.

완료된 promotion의 동일 key/body replay는 caller가 지금도 ACTIVE principal인지 인증한 직후,
현재 publisher/reviewer role이나 Draft state를 다시 요구하기 전에 저장된 성공 또는 terminal
error를 반환한다. 따라서 완료 뒤 role이 revoke돼도 이미 승인된 응답은 외부 artifact/content
작업 없이 동일하게 replay된다. INACTIVE/없는 principal은 key 존재 여부를 확인할 수 없고, 새
key preflight는 rollback되므로 authorization 실패가 idempotency row를 남기지 않는다.

## Promotion, lineage, conflict 처리

non-production에서도 승인과 `expectedReleaseId`가 필요하다. production은 추가로 다음 조건을
모두 만족해야 한다.

- 현재 Draft version과 approval fingerprint가 일치한다.
- approver가 지금도 ACTIVE `REVIEWER`다.
- caller가 ACTIVE `PRODUCTION_PUBLISHER`다.
- approver와 publisher가 서로 다른 두 사람이다.
- `sourceEnvironment`는 production이 아닌 이전 환경이고 `sourceReleaseId`와 함께 제공된다.
- `expectedReleaseId`가 publisher serialization point의 target head와 일치한다.

target environment는 request body에 없으며 `RQC_DEPLOY_ENV`가 유일한 정본이다. Admin은 다른
환경 DB를 조회하거나 자동으로 승격하지 않는다. 배포 플랫폼이 canary promotion의 실제
`targetReleaseId`를 production request의 `sourceReleaseId`로 전달하고 이 lineage를 배포 기록과
대조해야 한다.

```json
{
  "draftVersion": 3,
  "expectedReleaseId": "release-11111111111111111111111111111111",
  "sourceEnvironment": "canary",
  "sourceReleaseId": "release-22222222222222222222222222222222"
}
```

성공 응답에는 content body 없이 promotion/environment/release/digest/verify 상태만 온다.

```json
{
  "promotionId": "promotion_0123456789abcdef0123456789abcdef",
  "state": "PUBLISHED",
  "environment": "production",
  "sourceEnvironment": "canary",
  "sourceReleaseId": "release-22222222222222222222222222222222",
  "targetReleaseId": "release-33333333333333333333333333333333",
  "artifactSha256": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
  "closureDigest": "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
  "verifyStatus": "PASSED",
  "errorCode": null
}
```

stale head는 다음처럼 expected/current release ID만 노출한다.

```json
{
  "error": {
    "code": "CONTENT_RELEASE_HEAD_CONFLICT",
    "message": "admin conflict",
    "metadata": {
      "expectedReleaseId": "release-11111111111111111111111111111111",
      "currentReleaseId": "release-44444444444444444444444444444444"
    }
  }
}
```

이 `409`는 terminal이다. 같은 key를 반복하면 같은 conflict가 replay된다. target의 현재 head를
권위 있는 content DB/deployment record에서 다시 읽고, 다른 promotion이 맞는지 확인한 뒤,
업데이트한 `expectedReleaseId`와 **새** idempotency key로 새 요청을 만든다. stale 값을 무시하거나
현재 head를 예상값으로 기계적으로 복사하지 않는다.

### Ambiguous `PENDING` 재시도

publish/verify transport 중 `503 ADMIN_DEPENDENCY_UNAVAILABLE`가 오면 발행이 안 됐다고 가정하지
않는다. `PROMOTION_PUBLICATION_STARTED` audit가 있는 `PENDING`은 content transaction commit 뒤
응답만 유실된 상태일 수 있다.

1. 같은 actor, route, body, `X-Request-Id`, `Idempotency-Key`를 보존한다.
2. promotion ID를 받은 경우 `GET /admin/v1/promotions/{promotionId}`로 상태를 읽고, 아니면 최근
   promotion 목록과 owner audit에서 request/target을 대조한다.
3. 같은 요청을 같은 key로 재시도한다. 새 key로 경쟁 promotion을 만들지 않는다.
4. 서버는 read-only reconciliation을 먼저 한다. head가 원래 expected head면 publish를 다시
   시도할 수 있고, exact immutable successor가 current면 verify 후 기존 promotion을 완료한다.
   successor가 이미 supersede됐으면 `FAILED/VERIFY_SUPERSEDED_BEFORE_RECOVERY`, exact successor를
   식별할 수 없으면 `CONFLICT`로 끝내며 blind re-publish하지 않는다.
5. 다시 ambiguous dependency failure면 `PENDING`을 유지하고 같은 절차를 반복한다. terminal
   상태를 확인한 뒤에만 원인을 수정한 새 request/key를 고려한다.

## Audit와 privacy

모든 mutation은 actor, action, target, request/idempotency correlation과 allowlisted
identifier/digest/machine code만 audit한다. `OWNER`만 audit route를 읽는다. token, DSN,
credential, raw definition, prompt, scenario, transcript, archive body, validation content는 response,
log, idempotency snapshot, audit metadata에 남기지 않는다. 운영 ticket에도 safe API error와
bounded ID만 복사하고 request headers나 secret-bearing command output을 붙이지 않는다.

## Published content 불변성과 rollback

publisher/compiler는 승인된 저작 artifact를 immutable `character_versions`, `chapter_versions`,
`generation_profile_versions`로 컴파일한다. release는 `release_characters`와 `release_chapters`
membership으로 exact Aggregate version을 묶고, 성공한 publication만 `content_release_head`를
전진시킨다. Admin API에는 발행된 Aggregate version이나 release를 제자리에서 update/delete하는
route가 없다. content를 수정하려면 새 immutable artifact, 새 Draft version, 새
validation/review/promotion을 만든다.

run 생성 시 현재 release 선택은 `runtime.run_content_snapshots`에 완전한 typed bundle로
캡처된다. 기존 run은 head가 바뀌어도 그 typed snapshot을 계속 쓰며 legacy generic registry
lookup으로 재해석하지 않는다.

content rollback도 head row나 과거 release/Aggregate version을 수정·삭제하는 작업이 아니다.
이전에 승인된 immutable artifact를 다시 선택하고 현재 target head를 새 `expectedReleaseId`로
사용해 **새 forward promotion**을 만든다. production이면 그 artifact도 먼저 승인된
non-production 환경에서 확인하고 source environment/release lineage를 제공하며, active reviewer가
고정한 approval fingerprint와 새 production publisher의 두 사람 authorization을 다시 검사한다.
결과는 승인된 Aggregate version을 membership으로 묶는 새 release이고 과거 release history와
run snapshot은 그대로 남는다.

애플리케이션 image/schema rollback과 DB PITR은 별도 절차다. 각각
[deploy/rollback runbook](../runbooks/chat-svc-deploy-rollback.md)과
[backup/restore runbook](../runbooks/chat-db-backup-restore.md)을 따른다.
