# chat-svc deploy and rollback runbook

Priority: **P0 release blocker**. 이 절차와 DB 복구 절차를 검증하지 않은 image는 운영에 배포하지 않는다.

일곱 프로세스 역할(public API, private Admin API, assessment worker, generation worker,
migrate, Admin grant, content)은 항상 같은 image digest를 쓴다.

## 배포 전

1. backend test, PG contract, image build, Compose smoke, restore smoke가 모두 green인지 확인한다.
   게이트는 두 개 다 돌린다 — `scripts/gate_all.sh`(빠른 서빙·평가 레인)와
   `scripts/gate_postgres.sh`(실 PostgreSQL 계약. skip이 하나라도 있으면 실패로 본다).
   둘 다 green이어야 한다. **예외는 없다** — 어떤 red도, 이미 **알려진** 실패나 오래된
   stale expectation이라도 `P0 release blocker`이며 배포 전에 해소한다. "알던 것"이라는
   이유로 통과 처리하거나 필터링·skip하지 않는다. 둘 중 하나라도 red면 배포하지 않는다.

   `scripts/gate_postgres.sh`는 `RQC_PG_TEST_ADMIN_URL`이 **필수**다. 게이트가 그 DSN으로
   접속해 일회용 테스트 데이터베이스를 만들고 migrate/publish/verify와 `pg` 스위트를 돌린
   뒤 그 데이터베이스를 지운다. 값은 **일회용** 테스트 PostgreSQL의 admin DSN이어야 하며,
   대상은 별도 유지보수 DB(예 `postgres`)다. **운영 DSN을 쓰지 않는다** — canary나
   production DSN도 넣지 않는다. 게이트는 데이터베이스를 만들고 지운다.

   ```bash
   RQC_PG_TEST_ADMIN_URL='postgresql+psycopg://<user>:<password>@<disposable-host>:<port>/postgres' \
     scripts/gate_postgres.sh
   ```
2. git SHA image를 push하고 immutable digest를 배포 기록에 남긴다. public API / private
   Admin API / assessment-worker / generation-worker / migrate / Admin grant / content job 모두 같은 digest다.
3. managed PostgreSQL PITR 상태와 최근 복구 성공 시각을 확인하고 migration 직전 manual recovery
   point 또는 custom-format backup을 만든다.
4. runtime, migration, content, Admin credential이 서로 분리됐는지 확인한다. Admin
   프로세스만 `RQC_ADMIN_DATABASE_URL`, `RQC_CONTENT_DATABASE_URL`,
   `RQC_ADMIN_AUTH_TOKEN`을 받고 public API와 worker에는 주지 않는다. Admin token과
   `RQC_INTERNAL_AUTH_TOKEN`은 둘 다 비공백이어야 하고 서로 달라야 한다.
5. 현재/목표 Alembic revision, content release head, API / assessment / generation replica,
   DB pool 예산, generation `K`(`RQC_GENERATION_MAX_IN_FLIGHT`)를 기록한다. 권장:
   generation replica=2, K=8 → 동시 생성 ≈ 16. K를 올리려면 풀(≥ K+2)과
   generation 상자(기본 2 CPU / 1G / pids 256)를 같이 올린다.
   이 릴리스의 목표 head는 `0015_admin_control_plane`이다.

## 일회성 `0013` canary 리셋

`0013_binary_chapter_outcome`은 빈 `runtime.settlements`를 요구한다. 옛 3값 정산 행이
남아 있는 canary DB는 migrate가 부분 적용 대신 즉시 실패한다. 그 canary에 한해 배포
**앞에** 한 번 리셋한다. 이미 빈 DB면 이 절은 건너뛴다.

1. Platform→chat traffic을 멈추고 **assessment-worker와 generation-worker를 모두 정지**한다.
   대상 DB에 client session이 남아 있으면 리셋이 거부된다.
2. 리셋을 실행할 **호스트 체크아웃이 배포 image와 정확히 같은 revision**인지 확인한다.
   이 스크립트는 컨테이너가 아니라 호스트 트리에서 `alembic upgrade head`와
   `relationship-quest-content publish && verify`를 돌리므로, 체크아웃이 앞서거나 뒤처지면
   canary DB에 배포 image와 **다른** 스키마 head나 다른 콘텐츠가 들어간다. 배포 기록의 image
   digest에 대응하는 git SHA를 확인하고 그 SHA를 체크아웃한다. 같은 SHA의 `data/` content
   tree를 그대로 쓰고(로컬 수정 없음, `git status` 클린), 목표 head가
   `0015_admin_control_plane`인지 확인한다. 불일치하면 리셋하지 않는다.
3. 일곱 변수를 준다 — `RQC_DEPLOY_ENV=canary`(정확히 이 값),
   `RQC_CANARY_ADMIN_DATABASE_URL`(같은 서버의 별도 유지보수 DB),
   `RQC_DATABASE_URL`(runtime 역할), `RQC_MIGRATION_DATABASE_URL`(migration 역할),
   `RQC_CONTENT_DATABASE_URL`(content publish 역할), `RQC_ADMIN_DATABASE_URL`(Admin
   application 역할), `RQC_CANARY_DATABASE_OWNER`. 네 application DSN은 decoded
   **같은 host/port의 같은 대상 DB**를 가리켜야 하고, 별도 유지보수 DB를 쓰는 것은
   `RQC_CANARY_ADMIN_DATABASE_URL`뿐이다. Admin application username은 runtime·migration·
   content username과 다른 전용 role이어야 한다. 또한 `RQC_MIGRATION_DATABASE_URL의 username`이
   `RQC_CANARY_DATABASE_OWNER`와 **정확히 같아야** 한다. 재생성된 DB의
   owner가 곧 DDL을 수행할 역할이기 때문이며, 다르면 연결 전에 거부한다(파괴적 DROP
   이후 migrate가 권한 부족으로 실패하는 것을 구조적으로 막는다). runtime
   자격증명으로의 fallback은 없다.
4. 대상 DB 이름을 확인 인자로 명시해 실행한다.

   ```bash
   uv run python scripts/chat_canary_reset.py --confirm-destructive-reset "$DATABASE_NAME"
   ```

   drop → create → `alembic upgrade head` → **권한 부트스트랩** →
   `relationship-quest-content publish` → `relationship-quest-content verify` 순으로
   돌고, alembic head가 `0015_admin_control_plane`인지, `runtime.settlements`가
   비었는지, ACTIVE quest pointer가 있는지 검증한다. 어느 단계든 실패하면 traffic을
   멈춘 채로 둔다.

   migrate는 owner 역할로 도므로 새 schema·table·sequence가 모두 owner 소유가 된다.
   권한 부트스트랩 단계는 owner로 접속해 한 transaction에서 `GRANT`를 실행한다 — content 역할에는
   `content` schema USAGE와 DML, runtime 역할에는 `runtime` DML·`content` 읽기 전용·
   `public.alembic_version` SELECT, Admin application 역할에는 `admin` schema USAGE·table
   DML·sequence USAGE/SELECT를 주고, 각 역할의 향후 owner 객체를 위한
   `ALTER DEFAULT PRIVILEGES`까지 건다. CREATE나 소유권은 주지 않는다. 이 단계가
   없으면 publish, runtime 불변식, 최초 Admin metadata/bootstrap이 파괴적 DROP
   **이후에** 권한 부족으로 실패한다. runtime·migration·content 세 역할이 같은 role인
   구성은 지원하지만 Admin application 역할은 반드시 별도다.
5. API와 두 워커를 다시 올리고 `/ready`를 확인한 뒤 아래 일반 배포 절차로 간다.

**production에서 리셋은 자동으로 거부된다**(`RQC_DEPLOY_ENV`가 정확히 `canary`가
아니면 실패). 가드를 우회하지 않는다. production은 아래 추가 배포만 한다.

## 순서 (일반 추가 배포)

1. singleton `chat-migrate` job으로 `alembic upgrade head`를 실행한다.
2. migration 성공 뒤 같은 digest의 one-shot `chat-admin-grant`에서
   `relationship-quest-admin-grant`를 실행한다. runtime/migration/content/Admin 네 DSN이 decoded
   같은 host/port/database와 pairwise distinct role인지, migration caller가 실제 database
   owner인지 확인한 뒤 `admin` schema/table/sequence/default privilege를 한 transaction으로
   적용한다. alias/endpoint 검증 실패는 연결과 SQL 전에 끝나야 한다. bounded JSON
   audit를 배포 기록에 남기고 non-zero이면 즉시 중단한다. 일반 순서는
   **migration → grant → Admin**이다.
3. immutable Character Pack archive host root와 container UID `10001`의 read 권한을 확인하고
   `RQC_CONTENT_ARTIFACT_HOST_PATH`를 read-only mount로 준비한다. 변수는 비공백이어야 하며 경로가
   실제 존재해야 한다. Compose bind의 `create_host_path: false`를 바꾸거나 빈 디렉터리를 대신
   만들지 않는다.
4. 같은 digest의 `chat-admin-api`를 private `platform-chat` network에 시작한다. host port와
   Platform public proxy route를 만들지 않는다. 최초 빈 Admin DB에서만 bootstrap owner를
   설정하고, 이후 제거한다. Admin은 health endpoint가 없으므로 private operator runner에서
   인증된 `GET /admin/v1/drafts?limit=1`로 process/DB/auth 경계를 확인한다. 상세는
   [private Admin content API guide](../deployment/chat-svc-admin-content-api.md)를 따른다.
   Admin container는 `/tmp` 768 MiB/container 1 GiB다. 계산은
   **256 + 192 + 128 + 192 = 768 MiB**이며 publication
   `QueuePool(pool_size=1, max_overflow=0, timeout=30s)`이
   **프로세스당 promotion session은 최대 1개**로 직렬화한다. Draft validation과 Promotion은
   process-local `BoundedSemaphore(1)`을 validator context 전체에서 공유해 두 경로를 합친 동시
   materialization도 프로세스당 1개다. Promotion은 publication session → materialization slot
   순서만 사용하며 terminal replay는 둘 다 획득하지 않는다. replica/container마다 별도 slot과
   768 MiB tmpfs가 필요하다.
5. 같은 digest의 content job에서 `publish && verify`를 실행한다.
6. `/ready` 성공을 조건으로 chat-api를 점진 rollout한다.
7. API가 안정된 뒤 **기존 assessment-worker**(`chat-worker`) 전부에 SIGTERM을 보내 새 claim을
   멈추고, 현재 batch의 in-flight 작업을 끝낼 drain 시간(`stop_grace_period` 90s)을 준다.
   모든 기존 worker가 drain을 마치고 종료했으며 남은 기존 replica/process가 0인지 확인한 뒤에만
   새 digest의 assessment-worker를 시작한다. 이 전환은 겹치는 rolling update로 하지 않는다.
   **구/신 assessment-worker 혼합 버전은 fencing되지 않으며**, 하나라도 기존 worker가 남아 있으면
   새 assessment-worker를 시작하지 않는다.
8. 이어서 **generation-worker**(`chat-generation-worker`)를 rollout한다. 역시 SIGTERM drain
   시간 90s를 받아 in-flight job을 정리한다. 용량은 `replica × K`다.
9. catalog, journey, session idempotency, 기존 open run restore를 smoke한다. provider 실호출 smoke는
   별도 승인된 canary에서만 한다.
10. 5xx, readiness, DB pool, pending/failed assessment·generation, provider 429를 관찰하고 배포를
   종료한다.

## 중단 기준

- migration/Admin grant/content job non-zero
- 새 API `/ready` 실패
- error ratio 또는 DB pool timeout 급증
- assessment 또는 generation oldest pending가 허용 시간을 초과
- 기존 run/content pin을 resolve하지 못함

실패 job을 무한 재시작하지 않는다. 원인과 DB 상태를 확인한 뒤 동일 digest/job을 명시적으로 다시
실행한다. publish는 멱등이지만 immutable revision 충돌은 데이터 손상 신호이므로 우회하지 않는다.

## 애플리케이션 rollback

이전의 검증된 image digest로 API를 먼저 되돌리고 안정화를 확인한다. 그 다음 현재
assessment-worker 전부에 SIGTERM을 보내 새 claim을 멈추고 in-flight batch를 drain한 뒤, 모두
종료해 현재 버전 replica/process가 0인 것을 확인하고서만 이전 digest의 assessment-worker를
시작한다. rollback 방향도 구/신 assessment-worker를 겹쳐 실행하지 않는다. **혼합 버전은
fencing되지 않으며**, 이전 버전으로 돌아가면 assessment 처리는 다시 unfenced 동작이다. 그 다음
generation-worker를 기존과 같이 drain하며 되돌린다. 최종적으로 일곱 역할 모두 같은 digest로
맞춘다. migration downgrade는 기본 rollback 수단이 아니다. expand/backfill/switch 단계의 schema는
구 image와 호환돼야 한다. destructive contract migration은 구 image가 완전히 제거되고 rollback
window가 끝난 별도 release에서만 한다.

### Content rollback은 forward promotion

published content를 되돌릴 때 content head, definition, release snapshot, pointer를 수정·삭제하거나
옛 artifact bytes를 제자리에서 바꾸지 않는다. 이전에 승인된 immutable artifact를 선택하고 현재
target head를 새 `expectedReleaseId`로 읽어 **새 promotion**을 만든다. production이면 먼저 승인된
non-production source release lineage를 확인하고, 서로 다른 ACTIVE reviewer와
`PRODUCTION_PUBLISHER`가 다시 authorization을 만족해야 한다. 결과는 이전 revision을 가리키는
새 forward release다. stale-head conflict나 ambiguous `PENDING` 재시도 절차는
[private Admin content API guide](../deployment/chat-svc-admin-content-api.md)를 따른다.

`0013` 이전(`0012`) backup은 **그 시점 image와 content tree로만** 복원한다. 옛 3값
`settlements` 스키마이므로 `0013` 애플리케이션에 붙이지 않는다. 즉 이 릴리스에서
`0012` backup은 구 릴리스 전체로 돌아가는 선택지이지 현재 앱의 복구 경로가 아니다.

반대 방향도 안전하지 않다. `0013`은 additive가 아니라 `runtime.settlements`를 이름 바꾸고
좁히는 리비전이므로 `0013` 이전 image를 `0013` DB에 붙일 수 없다(없는 `hold_reason`을 읽고
`HOLD`가 체크 제약에 걸린다). `0013`에서 되돌린다면 image만이 아니라 **옛 릴리스 전체**를
되돌린다 — 그 시점 image digest, 같은 `data/` content tree, 그리고 `0012` backup을 함께
복원한다. migration downgrade는 이 경로에서도 rollback 수단이 아니다.

DB 쓰기 자체가 잘못된 경우 traffic/worker를 멈추고 DBA와 복구 시점을 정한 뒤
[chat DB backup/restore](chat-db-backup-restore.md)를 따른다. PITR은 chat DB만 복구하므로 Platform DB와
identity lifecycle 변화가 있었다면 별도 reconcile이 필요하다.
