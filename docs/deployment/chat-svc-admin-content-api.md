# Backoffice chat-authoring API deployment boundary

chat content의 유일한 HTTP mutation surface는 backoffice `chat-authoring-api`다. chat runtime
deployment에는 Admin API, grant job, publisher job, Admin/content writer credential이 없다.

## Database와 startup fence

| 변수 | 계약 |
| --- | --- |
| `ADMIN_DATABASE_URL` | 같은 chat PostgreSQL의 exact `rqc_admin` application role |
| `CONTENT_DATABASE_URL` | 같은 DB의 distinct `rqc_content` writer role |
| `CONTENT_ENVIRONMENT` | promotion path와 일치하는 canonical environment |
| `API_SVC_BASE_URL` | platform authoritative ledger/Admin API origin |
| `API_SVC_ADMIN_TOKEN` | platform Admin service credential |
| `EXPECTED_ALEMBIC_REVISION` | `0010_generation_terminal_index` |
| `RQC_ADMIN_BOOTSTRAP_OWNER_ID` | principal table이 비었을 때만 사용하는 최초 OWNER |
| `JWT_SECRET` | trusted internal bearer shared secret |
| `DEBUG` | production에서는 반드시 `false` |
| `ALLOWED_HOSTS` | production Admin API의 nonempty Host allowlist |

두 database URL은 설치된 `asyncpg` driver에 맞춰 `postgresql+asyncpg://`를 사용한다. 지원 URL
query는 `ssl=require`, `ssl=verify-ca`, `ssl=verify-full`뿐이다. query에서 identity를
덮어쓸 수 없다. migration owner grant는 별도 infrastructure/repository operation이며 API에
migration credential을 주지 않는다. 두 application DSN은 같은 host/port/database와 서로 다른
username을 가져야 한다.

최종 schema owner head는 platform api-svc의 `058_file_store_service_prefix`와 chat-svc의
`0010_generation_terminal_index`다. backoffice가 사용하는 authoring workspace tables는 앞선
authoring migration에서 추가됐으며 C2 `0009_assessment_projection`이 만든 것이 아니다. backoffice는 chat schema
consumer/writer이지 새 migration owner가 아니다. 운영자는 각 live schema head와 authoring
schema의 미배포 전제를 rollout 직전에 확인한다. local PostgreSQL gate는 live schema를
인증하지 않으며, 선행 platform
`057_drop_stage_opening_columns` downgrade는 삭제된
opening 값을 복구하지 못한다.

ASGI entrypoint는 factory인 `app.main:create_app`이며 Uvicorn은 `--factory`로 시작한다.
production은 `DEBUG=false`와 nonempty `ALLOWED_HOSTS`로 fail-safe validation과
`TrustedHostMiddleware`를 활성화한다.

## 인증 경계

`/admin/v1/*` 보호 route는 다음 두 header를 사용한다.

```http
Authorization: Bearer <trusted internal bearer>
X-Admin-Actor-Id: <asserted actor>
```

Draft 생성/validate/evidence 생성·삭제/submit/approve/reject, promotion 생성과 platform-sync,
principal role/status mutation은 추가로 필수 `Idempotency-Key`와 선택적 `X-Request-Id`를 사용한다.
authoring project/document/bundle/revision route 및 promotion reconcile에는 이 mutation header가 없다.

bearer는 actor와 암호학적으로 bind되지 않는다. private network의 trusted operator/service
caller만 직접 호출한다. 서버는 매 요청 ACTIVE principal과 role을 DB에서 읽는다. OAuth/login 및
future frontend gateway는 범위 밖이다. OWNER/AUTHOR/REVIEWER/PROMOTER/PRODUCTION_PUBLISHER는
비계층적이다.

빈 principal table은 `RQC_ADMIN_BOOTSTRAP_OWNER_ID`가 없으면 fail closed한다. bootstrap OWNER가
두 번째 OWNER를 먼저 확보한 뒤 역할을 부여하고 bootstrap 값을 제거한다. 마지막 ACTIVE OWNER
revoke/deactivate는 거부된다.

## Route와 immutable storage

- project 생성과 revision 생성에는 `Idempotency-Key`가 없다. 둘 다 CAS도 없다. 응답을 잃은 revision
  POST는 idempotent retry가 아니므로 조회/diff로 결과를 먼저 확인한다.
- document PUT/DELETE와 bundle PUT에는 `Idempotency-Key`가 없고 body의
  `expectedWorkspaceVersion` CAS를 사용한다.
- `/admin/v1/authoring/projects/{id}/revisions`: complete immutable snapshot/digest/scope.
- `POST /admin/v1/drafts`: stored `authoringRevisionId` 전용 bridge. actual revision author만 호출하고
  URI/hash/Quest identity를 서버가 파생한다. arbitrary artifact input은 없다.
- `/admin/v1/drafts/{id}/validate|evidence|submit|approve|reject`: canonical closure, transcript-bound
  evidence, separation of duties.
- `/admin/v1/environments/{environment}/promotions`: expected head와 approved pins로 immutable
  `character_versions`, `chapter_versions`, `generation_profile_versions`, `release_characters`,
  `release_chapters`를 만들고 `content_release_head`를 CAS 전진.
- `/admin/v1/promotions/{id}/reconcile|platform-sync`: publication recovery와 platform sync를 분리.
  reconcile에는 `Idempotency-Key`가 없다. platform-sync에는 필수다.

기존 run은 `run_content_snapshots`를 유지하고 새 run만 새 head를 pin한다. 기존 release/version을
수정하지 않는다.

## Cutover

순서는 platform `058_file_store_service_prefix`와 chat `0010_generation_terminal_index` migration/schema
fence → importer dry-run/apply → disposable
PostgreSQL four-scenario rehearsal → old writer quiesce/mutation block → backoffice writer secrets →
smoke → old surface/secret 제거다. importer는 Content를 read-only 검증하고 Admin만 쓴다.

chat runtime production은 migrate job, chat API, assessment worker, turn-result-delivery worker 네
역할/잡만 같은 runtime image digest로 배포한다. backoffice는 독립 image/deployment다. local
Compose의 repository-only role grants와 fixture publish/verify는 production role이 아니다.

## Recovery와 rollback

외부 ledger timeout/503 같은 일반 validation dependency 실패는 side effect 전에 exact claim을
삭제하므로 같은 key로 재시도한다. cancellation/process death 뒤에는
`IDEMPOTENCY_IN_PROGRESS`, platform sync claim 뒤 death에는 `PENDING`이 남을 수 있다. 자동
lease/takeover는 없다. 이전 attempt가 죽었음을 확인하고 audit,
idempotency, draft/revision digest, Content HEAD/release, platform ledger/sync를 read-only로 대조한
뒤 한 담당자가 bounded recovery한다.

promotion `PENDING`은 pinned expected head, authoring revision, planned manifest와 successor를
`/reconcile`로 확인한다. blind re-publish나 Content HEAD SQL UPDATE를 하지 않는다. platform sync
실패는 Content rollback 없이 sync만 새 key로 재시도한다. activation은 별도 operator action이다.

Content rollback은 이전 승인 내용을 workspace에 복원해 새 revision/evidence/review와 새 release를
만드는 forward-only 작업이다. application rollback, DB PITR, content rollback은 별도이며 PITR은
격리 target에서 검증한다.

## Disposable safety

PG suites는 configured/live database가 같은 `rqc_test_*`이고
`RQC_ALLOW_DESTRUCTIVE_TEST_DB=1`일 때만 schema를 recreate한다. restore smoke는 inherited DB URL을
무시하고 free localhost ports, unique Compose project/image, local-only credentials를 사용하며
repository fixture publish/verify 뒤 readiness를 확인한다. 운영 RDS URL/provider credential을
사용하지 않는다.

dated release evidence는 당시의 schema/result를 보존하는 retired history다. 현재 runbook과
README/CLAUDE/Markdown/HTML mirrors는 `0010_generation_terminal_index`와 현재 네 runtime roles를 따른다.
