# Local backoffice authoring control plane

이 문서는 이름을 보존한 migration 안내다. chat-svc의 로컬 Compose에는 Admin API가 없다.
authoring, validation, evidence, review, promotion과 platform sync는 backoffice 저장소의
`chat-svc` 앱을 별도로 실행해 검증한다. 실행 계약의 정본은 backoffice
`docs/runbooks/character-onboarding.md`, `docs/contracts/character-apis.md`,
`chat-svc/docs/release-runbook.md`다.

## 경계

- chat runtime은 `RQC_DATABASE_URL`, migration job은 `RQC_MIGRATION_DATABASE_URL`만 받는다.
- backoffice는 같은 PostgreSQL database를 가리키는 별도 `rqc_admin`/`rqc_content` 자격을
  `ADMIN_DATABASE_URL`/`CONTENT_DATABASE_URL`로 받는다. TLS query parameter는
  backoffice의 구현 allowlist만 허용한다.
- 내부 호출은 `Authorization: Bearer $JWT_SECRET`과
  `X-Admin-Actor-Id`를 모두 보낸다. bearer는 asserted actor를 암호학적으로 묶는 사용자
  로그인/OAuth가 아니므로 trusted operator/service caller만 직접 호출한다.
- migration owner가 `admin`/`content` 권한 부트스트랩과 default privilege를 별도 repository
  operation으로 적용한다. application role에 CREATE/ownership을 주지 않는다.
- 최초 OWNER bootstrap 뒤에는 DB role assignment를 사용하고 bootstrap setting을 제거한다.

현재 chat database contract는 baseline `0001_initial_schema`, head
`0010_generation_terminal_index`다. authoring workspace tables는 앞선 authoring migration에서
추가됐으며 C2 `0009_assessment_projection`이 만든 것이 아니다. backoffice를 시작하기 전에 exact schema fence와
`content.character_versions`, `content.chapter_versions`,
`content.generation_profile_versions`, `content.release_characters`,
`content.release_chapters`, `content.content_release_head`,
`runtime.run_content_snapshots`를 확인한다.

## 로컬/일회용 실행

기존 shared Compose나 RDS를 대상으로 삼지 않는다. 고유 이름의 disposable PostgreSQL database를
만들고 `RQC_ALLOW_DESTRUCTIVE_TEST_DB=1`과 repository guard가 configured/live database name을
모두 승인한 경우에만 destructive PG test를 실행한다. 고유 포트와 고유 container/project 이름을
사용하고 테스트 뒤 자기 container/volume만 제거한다.

backoffice `chat-svc`에서:

최초 실행은 다음 순서를 지킨다. 먼저 migration owner로 migration과 role grant를 적용하고
`0010_generation_terminal_index` fence를 확인한다. 이어 migration owner의 read-only query로
`admin.principals`가 비었는지 확인한다. `principal table이 비어 있을 때만` 아래 bootstrap export를
사용하고 factory를 시작한다. ACTIVE OWNER/binding/audit를 확인한 뒤
`unset RQC_ADMIN_BOOTSTRAP_OWNER_ID`하고 재시작한다. OWNER는 AUTHOR 등을 포함하지 않으므로 각
role을 별도 grant한다.

```bash
export ADMIN_DATABASE_URL='postgresql+asyncpg://rqc_admin:<password>@127.0.0.1:<port>/<disposable_db>'
export CONTENT_DATABASE_URL='postgresql+asyncpg://rqc_content:<password>@127.0.0.1:<port>/<disposable_db>'
export CONTENT_ENVIRONMENT=staging
export API_SVC_BASE_URL='http://127.0.0.1:8000'
export API_SVC_ADMIN_TOKEN='local-platform-admin-service-token'
export JWT_SECRET='local-backoffice-bearer-at-least-32-characters'
export DEBUG=true
export ALLOWED_HOSTS='localhost,127.0.0.1'
# 아래 한 줄은 admin.principals count가 0으로 확인된 최초 기동에만 설정한다.
export RQC_ADMIN_BOOTSTRAP_OWNER_ID='local-bootstrap-owner'
uv run uvicorn app.main:create_app --factory --host 127.0.0.1 --port 8081
```

`DEBUG=true`는 이 격리된 일회용 local 개발 절차에만 사용한다. production deployment는 반드시
`DEBUG=false`와 nonempty `ALLOWED_HOSTS`를 사용한다.

bootstrap setting 없이 빈 table을 시작하면 fail closed한다. 반대로 과거 principal이 하나라도 있으면
다른 bootstrap ID가 새 OWNER를 만들거나 사라진 ACTIVE OWNER role을 자동 복구하지 않는다.
ACTIVE OWNER가 없는 historical-principal 상태는 시작 설정으로 덮지 말고 승인된 DB/PITR 또는
governance recovery로 복구한다.

요청은 `POST /admin/v1/authoring/projects`로 시작한다. immutable revision을 만든 다음
`POST /admin/v1/drafts`에 `{"authoringRevisionId":"..."}`만 보내 review 대상 Draft를 만든다.
caller supplied artifact URI/hash는 422다. 실제 revision author가 Draft author로 유지되므로 다른
actor가 wrapper를 만들어 self-review separation을 우회할 수 없다. 이후 validate, evidence,
submit, review, promotion, platform-sync 순서는 canonical onboarding을 따른다.

## 복구

외부 ledger timeout/503 같은 일반 validation dependency 실패는 exact claim을 지운 뒤 같은 key로
재시도한다. cancellation/process death면 idempotency claim이 `IDEMPOTENCY_IN_PROGRESS`, platform
sync가 죽으면 attempt가 `PENDING`에 남을 수 있다. 자동 lease/takeover는 없다. 기존 process가 죽었는지 확인한
뒤 audit/idempotency/Content/platform state를 대조하고 runbook의 bounded reconcile/retry만 한다.
Content rollback은 이전 승인 workspace를 복원해 새 revision/review/new forward release로 수행한다.
`content_release_head`를 직접 UPDATE하지 않는다.
