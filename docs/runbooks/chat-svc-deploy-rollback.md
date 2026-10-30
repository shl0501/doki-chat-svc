# chat-svc deploy and rollback runbook

Priority: **P0 release blocker**. 이 절차와 DB 복구 절차를 검증하지 않은 image는 운영에 배포하지 않는다.

세 프로세스 역할/잡(public API의 inline generation, assessment worker,
migrate)은 항상 같은 image digest를 쓴다. Admin authoring은
backoffice의 별도 deployment와 credential boundary다.

이번 통합 후보의 schema owner head는 platform api-svc `064_call_session_intent`와 chat-svc
`0014_lifecycle_commands`다. authoring workspace tables는 앞선 authoring migration에서
추가됐으며 C2 `0009_assessment_projection`이 만든 것이 아니다. backoffice는 chat schema consumer/writer이지 migration
owner가 아니다. 배포 직전에 각 live schema head와 authoring schema의 미배포 전제를 확인하고,
다르면 중단한다.
현재 baseline의 `0008_run_voice_id`에서 C2 `0009_assessment_projection`로 가는 schema 변경은
additive in-place upgrade이며 기존 authoring/runtime 데이터를 보존한다. `0008_run_voice_id`는
`voice_set`을 `voice_id`로 한 번에 바꾸므로 migrate와 serve 사이에 옛 태스크가 일시적으로
5xx를 반환할 수 있다. 이 허용은 production 이전 dev 전환에만 적용한다. reset 절은 baseline
이전 legacy migration DB 또는 명시된 canary 절차에만 적용한다.
`0010_generation_terminal_index`는 기존 행을 바꾸지 않고 partial index를 추가한다. terminal
status(`output_ready`, `failed`)에 한정한 `(job_id, event_id DESC)` index를 만들며 payload cast는
없다. 일반 transactional `CREATE INDEX`이므로 적용 중 generation-event write를 잠시 막을 수
있다. 큰 테이블은 이 시간을 포함한 maintenance window를 잡는다. application rollback은 이
additive index를 그대로 둔다.

`0013_session_aliases`는 `runtime.session_run_aliases`를 추가한다. 새 session key로
기존 finite run을 재개할 때 요청 ID와 반환한 run ID를 같은 transaction에 저장하므로, 그 run이
닫힌 뒤에도 같은 key는 원래 run을 반환한다. 기존 runtime 테이블 DML grant와 migration owner의
default privilege가 이 테이블에도 적용된다. 새 privilege 정책은 필요하지 않으며, 실제 PostgreSQL
role gate에서 runtime의 SELECT/INSERT 성공과 content/Admin의 SELECT/INSERT 거부를 확인한다.
과거 resume key는 DB에 기록되지 않았으므로 현재 active run이나 시각으로 alias를 추측해 backfill하지
않는다. 과거 요청의 반환 run이 불명확하면 해당 요청을 격리하고 확정된 기록으로 복구 범위를 정한다.
creator key는 기존 `chapter_runs.id`로 직접 복구할 수 있다.

현재 head `0014_lifecycle_commands`는 `runtime.lifecycle_commands`를 추가한다. API가 명시한
종료 명령, 고정 cutoff, work/completion lease, compact result와 ACK 상태를 저장한다. 새 명령을
막아도 이미 접수된 행의 drain과 completion claim/ACK는 계속해야 하며, ACK되지 않은 행이 있으면
downgrade가 거부된다.

alias를 쓰기 시작한 뒤에는 alias를 보존하는 image로 forward recovery한다. alias table을
downgrade로 지우거나 alias를 모르는 image로 요청을 재생하지 않는다. 이 문서의
Legacy rollback compatibility 절은 과거 전환 기록이며 현재 head의 실행
절차가 아니다. 현재 배포와 복구에서는 퇴역한 생성·전달 워커를 다시 시작하지 않는다.

local gate는 live schema를 인증하지 않는다. 선행 platform `057_drop_stage_opening_columns`
downgrade는 retired opening column을
다시 만들지만 삭제된 값은 복구하지 못한다.

## 배포 전

1. backend test, PG contract, image build, Compose smoke, restore smoke가 모두 green인지 확인한다.
   게이트는 두 개 다 돌린다 — `scripts/gate_all.sh`(빠른 서빙·평가 레인)와
   `scripts/gate_postgres.sh`(실 PostgreSQL 계약. skip이 하나라도 있으면 실패로 본다).
   둘 다 green이어야 한다. **예외는 없다** — 어떤 red도, 이미 **알려진** 실패나 오래된
   stale expectation이라도 `P0 release blocker`이며 배포 전에 해소한다. "알던 것"이라는
   이유로 통과 처리하거나 필터링·skip하지 않는다. 둘 중 하나라도 red면 배포하지 않는다.

   `scripts/gate_postgres.sh`는 `RQC_PG_TEST_ADMIN_URL`이 **필수**다. 게이트가 그 DSN으로
   접속해 일회용 테스트 데이터베이스를 만들고 migrate/repository fixture seed/verify와 `pg` 스위트를 돌린
   뒤 그 데이터베이스를 지운다. 값은 **일회용** 테스트 PostgreSQL의 admin DSN이어야 하며,
   대상은 별도 유지보수 DB(예 `postgres`)다. **운영 DSN을 쓰지 않는다** — canary나
   production DSN도 넣지 않는다. 게이트는 데이터베이스를 만들고 지운다.

   ```bash
   RQC_PG_TEST_ADMIN_URL='postgresql+psycopg://<user>:<password>@<disposable-host>:<port>/postgres' \
     scripts/gate_postgres.sh
   ```
2. `scripts/chat_restore_smoke.sh`의 source/restore run snapshot fingerprint 일치와 content `verify` PASS를
   배포 기록에 남긴다. 이것은 local custom-format restore 증거일 뿐 managed PITR 증거를
   대신하지 않는다.
3. git SHA image를 push하고 immutable digest를 배포 기록에 남긴다. public API /
   assessment-worker / migrate 모두 같은 digest다.
4. production beta 승인 전, 배포일 기준 **30일 이내**에 실제 managed PostgreSQL 분기 복구가
   성공한 `PASS` 증거를 [PITR 증거 템플릿](chat-svc-pitr-evidence.md)으로 확인하고 배포 기록에
   링크한다. migration 직전에는 provider recovery point 또는 custom-format backup을 만든다.
   증거가 누락됐거나 30일보다 오래됐거나 `FAIL`이면 production beta를 승인하지 않는다.
5. canary에서 deployed assessment-worker를 먼저 0으로 만든 뒤 명시 승인된
   `scripts/chat_provider_canary.py --confirm-live-provider`의 PASS와 redacted JSON을 링크한다.
   PASS 실행은 one run/turn이 safety block 없이 완료됐음을 뜻한다(canary는 `RQC_TTS_BASE_URL`
   유무를 더 이상 따지지 않는다 — 배포 환경에는 늘 있다). JSON은
   one run/turn과 provider call 2~4, drain timing을 기록하지만 local media-reference count를
   측정하지 않으므로 `media-reference count zero`의 증거로 쓰지 않는다. live provider 실행 권한이나
   canary credential이 없으면 실행하지 않고 **release blocker**로 남긴다. 이어서 disposable
   deterministic environment의 `scripts/chat_load_smoke.py`가 20 runs/turns, concurrency 4,
   provider call 0, 5xx/failed/duplicate 0, generation drain 120초 미만, assessment drain 300초
   미만으로 PASS한 JSON을 링크한다.
6. Platform gateway가 invite된 18세 이상 사용자만 인증하고 user-level rate limit을 적용하며,
   client가 보낸 `X-User-Id`/`X-RQC-Internal-Token`을 제거한 뒤 trusted 값을 주입한다는
   배포 설정 증거를 링크한다. 이 증거가 없으면 chat-svc unit test가 green이어도 production
   beta를 승인하지 않는다.
7. API와 assessment-worker의 env profile 모두에 `RQC_ENV`가 `prod`(dev 배포면 `dev`)로 있는지
   확인한다 — 기본값이 없어 빠지면 기동을 거부한다. `RQC_TEXT_ONLY_BETA`는 적지 않는다(기본
   false = 음성 열림). 음성을 막아야 하는 사고 때만 두 역할에 같이 `true`를 준다.
8. `/internal/operations`는 public Platform route에서 제거하고 private operations network에서만
   `X-RQC-Internal-Token`으로 호출한다. 이 route에는 synthetic `X-User-Id`를 주입하지 않는다.
   아래 non-mutating check를 배포 image와 production 설정으로 실행한다. 이 명령은 job을
   claim하거나 provider를 호출하지 않는다.

   ```bash
   relationship-quest-assessment-worker --check
   ```
9. chat runtime과 migration credential이 분리됐는지 확인한다. backoffice의
   `ADMIN_DATABASE_URL`, `CONTENT_DATABASE_URL`, `CONTENT_ENVIRONMENT`, `API_SVC_BASE_URL`,
   `API_SVC_ADMIN_TOKEN`, `JWT_SECRET`은 별도 deployment에만 있고 public API와 worker에는 주지
   않는다. 두 database URL은 `postgresql+asyncpg` driver를 사용한다.
10. 현재/목표 Alembic revision, content release head, API / assessment replica와 DB pool
   예산을 기록한다. Inline API는
   `RQC_INLINE_GENERATION_MAX_IN_FLIGHT`, `RQC_INLINE_GENERATION_MAX_WAITERS`,
   `RQC_INLINE_DB_MAX_CONCURRENCY`, `draftStreaming.notificationQueueUsage`를 기록한다.
   `draftStreaming.listenerReady`는 더 이상 보고되지 않는다(아래 draft streaming 절 참고).
   이 릴리스의 baseline은 `0001_initial_schema`, 목표 head는 `0014_lifecycle_commands`다.

## Legacy turn-result delivery worker decommission

새 스트리밍 대화의 본문은 Chat에 저장하고 api-svc가 필요할 때 읽는다. API에는 기존
메시지 ID와 Chat 원본을 가리키는 참조만 저장한다. 생성 상태와 자동 정산 확인은 기존
API 정산 작업자가 처리한다. 새 Chat 코드는 전달 큐를 등록하거나 전달 worker를 실행하지 않는다.

두 서비스의 전환 사이에 완료 확인 경로가 비지 않도록 새 생성 요청의 유입을 잠시 중단하고,
진행 중 요청의 terminal·정산 반영을 확인한 뒤 아래 순서를 진행한다. 새 API의 조회와
정산 확인 경로를 검증한 후 요청을 재개한다.

1. api-svc migration `061_chat_history_refs`를 먼저 적용한다. 기존 본문과 참조 없는 행은 유지한다.
2. Chat의 `GET /v1/runs/{run_id}/generation?clientMessageId=...`을 제공한 뒤 참조를 지원하는
   API를 배포한다. 소유권 검증과 원본 시각·세그먼트 반환을 확인한다.
3. 새 Chat image에는 전달 worker 명령이 없으므로 기존 전달 ECS service/task/process를
   새 image로 교체하지 않는다. 기존 서비스의 desired count를 0으로 내리고 모든 task가
   STOPPED인지 확인한다. 이 서비스에는 새 task를 기동하지 않는다.
4. deployments의 `turn-result-delivery-worker` 역할 매핑과 로컬 Compose 서비스를 제거한다.
   매핑 삭제는 실행 중인 ECS 서비스의 종료를 대신하지 않는다. 별도로 남은 task role·log·
   Terraform export를 퇴역시키며, 검토 없이 운영 자원을 삭제하지 않는다.
5. `runtime.terminal_delivery_jobs`는 한 릴리스 동안 남겨 둔 뒤
   `0023_drop_legacy_presentation`이 지웠다. 과거 migration은 그대로 남는다. API의 내부 terminal
   수신 endpoint는 과도기 중복 전달에도 본문을 복제하지 않고 멱등 참조 반영을 사용한다.
6. staging에서 완료 SSE가 끊긴 뒤 이력을 다시 조회하여 본문·순서·메시지 ID를 확인한다.
   같은 요청의 동시 재시도, 실패 후 재시도, 오프닝, 사진과 통화 마커도 확인한다.
   사용자 재접속 없이 기존 API 정산 작업자가 정확한 run을 완료하는지 검증한다.

### Reference data rollback

참조나 본문 식별값이 저장된 이후에는 migration 061을 단순 downgrade하지 않는다.
이전 API는 NULL 본문과 참조를 해석하지 못하므로 검증된 원본 연결·본문 복원 계획 없이
이전 API image로 되돌리지 않는다. 기존 전달 테이블을 보존했다는 사실만으로 새 대화 본문이
API에 복원되는 것은 아니다. 원본 Chat DB와 생성 이벤트는 계속 보존한다.

Chat 장애 시 새 대화 본문 조회가 재시도 가능한 503으로 지연되는 것이 이 설계의 비용이다.
운영에서는 Chat 유한 조회의 실패·지연과 기존 API 정산 작업의 대기 상태를 확인한다.
전달 큐의 lane·DEAD·lease 지표는 새 구성의 동작을 판단하는 기준으로 사용하지 않는다.

## Platform gateway와 content 운영 계약

chat-svc는 login session, 생년월일, invite 상태, rate-limit 상태를 저장하지 않는다. production
beta의 adults-only/invite/rate-limit enforcement와 그 증거는 Platform gateway 소유다. public
client는 chat-svc hostname, internal token, `/internal/operations`에 접근할 수 없어야 한다.

backoffice Admin은 limited-beta runtime 선행 조건이 아니다. authoring, review, evidence,
promotion과 platform sync는 backoffice API/runbook만 사용한다. chat-svc에는 content mutation
credential, Admin route 또는 production publisher job을 다시 추가하지 않는다.

## Aggregate baseline canary 리셋

현재 direct cutover는 squashed baseline `0001_initial_schema`와 그 위 head `0014_lifecycle_commands`만
지원한다. legacy migration DB를
번호별로 이어 올리지 않는다. 승인된 canary에 한해 배포 **앞에** 한 번 리셋하고, 이미 현재
baseline과 Aggregate invariants를 만족하는 DB면 이 절은 건너뛴다.

1. Platform→chat traffic을 멈추고 **inline generation을 수행하는 API와 assessment-worker를
   모두 정지**한다.
   대상 DB에 client session이 남아 있으면 리셋이 거부된다.
2. 리셋을 실행할 **호스트 체크아웃이 배포 image와 정확히 같은 revision**인지 확인한다.
   이 스크립트는 컨테이너가 아니라 호스트 트리에서 `alembic upgrade head`와 repository-only
   fixture seed/verification을 돌리므로, 체크아웃이 앞서거나 뒤처지면
   canary DB에 배포 image와 **다른** 스키마 head나 다른 콘텐츠가 들어간다. 배포 기록의 image
   digest에 대응하는 git SHA를 확인하고 그 SHA를 체크아웃한다. 같은 SHA의 `data/` content
   tree를 그대로 쓰고(로컬 수정 없음, `git status` 클린), 목표 head가
   `0014_lifecycle_commands`(baseline `0001_initial_schema`)인지 확인한다. 불일치하면 리셋하지 않는다.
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
   repository-only fixture seed → `python -m scripts.db_ops.content_release verify` 순으로
   돌고, Alembic head가 `0014_lifecycle_commands`(baseline `0001_initial_schema`)인지 검증한다. publisher/compiler가 immutable
   `character_versions`·`chapter_versions`·`generation_profile_versions`를 만들고, 현재 release의
   `release_characters`·`release_chapters` membership이 비어 있지 않으며
   `content_release_head`가 그 release를 가리켜야 한다. 모든 open run은 완전한
   `runtime.run_content_snapshots`를 가져 `open_runs_without_snapshot=0`이어야 한다. 어느
   단계든 실패하면 traffic을 멈춘 채로 둔다.

   migrate는 owner 역할로 도므로 새 schema·table·sequence가 모두 owner 소유가 된다.
   권한 부트스트랩 단계는 owner로 접속해 한 transaction에서 `GRANT`를 실행한다 — content 역할에는
   `content` schema USAGE와 DML, runtime 역할에는 `runtime` DML·`content` 읽기 전용·
   `public.alembic_version` SELECT, Admin application 역할에는 `admin` schema USAGE·table
   DML·sequence USAGE/SELECT를 주고, 각 역할의 향후 owner 객체를 위한
   `ALTER DEFAULT PRIVILEGES`까지 건다. CREATE나 소유권은 주지 않는다. 이 단계가
   없으면 publish, runtime 불변식, 최초 Admin metadata/bootstrap이 파괴적 DROP
   **이후에** 권한 부족으로 실패한다. runtime·migration·content 세 역할이 같은 role인
   구성은 지원하지만 Admin application 역할은 반드시 별도다.
5. inline API와 assessment/result-delivery 두 워커를 다시 올리고 `/ready`를 확인한 뒤 아래
   일반 배포 절차로 간다.

**production에서 리셋은 자동으로 거부된다**(`RQC_DEPLOY_ENV`가 정확히 `canary`가
아니면 실패). 가드를 우회하지 않는다. production은 아래 추가 배포만 한다.

## Legacy generation-worker rollback compatibility: generated-output safety 첫 rollout fence

generated-output safety가 처음 포함된 image를 배포할 때만 일반 배포 절차 1~4를 마친 뒤 5번을
아래 순서로 대체하고, 성공하면 6번부터 계속한다. 구 generation-worker가 이미 저장한
`TEXT_COMMITTED` 행은 새 worker의 fresh-generation safety gate를 거치지 않았으므로, 구/신
worker를 겹쳐 실행하거나 traffic을 연 채 전환하지 않는다.

1. Platform→chat traffic을 완전히 멈추고 새 generation 요청이 들어오지 않음을 확인한다.
2. **모든 구 generation-worker를 drain한 뒤 정지**한다. 새 claim을 멈추고 in-flight 작업이
   끝날 시간을 준 다음, 구 digest의 generation-worker replica/process가 정확히 0인지 확인한다.
3. 새 image와 같은 revision의 체크아웃/컨테이너에서 runtime DB 자격증명
   (`RQC_DATABASE_URL`)으로 아래 read-only fence를 실행한다.

   ```bash
   uv run python scripts/check_generation_rollout_fence.py
   ```

   이 명령은 `runtime.generation_jobs`의 `PENDING`, `GENERATING_TEXT`, `TEXT_COMMITTED`,
   `PREPARING_TURN_OUTPUT` 건수만 확인한다. 메시지, segment, ID, DSN, 콘텐츠를 조회하거나
   출력하지 않으며 DB에 쓰지 않는다.
4. exit 0으로 **비종결 generation job이 0건임을 증명한 뒤에만** 새 generation-worker를
   시작한다. non-zero면 새 worker를 시작하거나 traffic을 재개하지 않는다. traffic을 멈춘 채
   구 digest worker로 잔여 작업을 drain하고 다시 모든 구 worker를 0으로 만든 뒤 fence를
   재실행한다. 행을 수정·재작성해서 통과시키지 않는다.
5. 새 generation-worker의 readiness와 replica 수를 확인한 뒤에만 Platform→chat traffic을
   재개한다.

이 절차는 일회성 rollout fence다. marker column, migration, committed output rewrite, 별도
persistence 경로를 추가하는 대신 전환 순간에 구 worker의 durable 비종결 행이 없음을 증명한다.

## Legacy generation-worker rollback compatibility: Draft streaming rollout and rollback

이 절은 PostgreSQL `LISTEN/NOTIFY` draft data plane을 추가하는 호환 rollout 순서다. 기존
`POST /messages`와 `GET /events`의 durable 경로를 먼저 안정화하고, draft가 없어도 durable final은
정상이어야 한다. 일반적인 migration, content, safety fence와 worker drain 기준은 이 절보다 우선한다.

혼합 fleet와 pre-readiness canary 기간에는 POST /messages:stream 외부 traffic은 정확히 0으로 유지한다.
모든 serving API replica가 route를 제공하기 전까지 외부 traffic은 계속 정확히 0이다. 모든 serving API
replica에서 이 조건을 충족한 것이 pass condition이다.

> **이 절은 완료된 rollout의 기록이다.** `draftStreaming.listenerReady` gate는 더 이상 쓸 수 없다:
> 그 값을 내보내던 draft subscriber hub는 generation-worker 제거 뒤 어디서도 시작되지 않아 영구히
> false였고, hub와 필드를 함께 걷어냈다. 아래의 listener 확인 단계는 역사적 맥락으로만 읽는다.
pre-readiness synthetic probe는 private operations network에서만 실행하고 external gateway
route/hostname으로 reachable하지 않게 한다. 기존 POST /messages와 GET /events는 혼합 fleet 동안
계속 유지한다. 구 API replica로 신규 stream을 보내지 않도록 gateway route와 replica 상태를 함께
확인한다.

### 호환 rollout 순서

1. 신규 API를 먼저 배포하되 위 route fence에 따라 신규 `POST /messages:stream` 외부 traffic은
   정확히 0으로 유지한다. 이 시점에 구 generation worker가 계속 실행 중이어도 draft는 아직 publish하지
   않지만, 기존 `POST /messages`와 durable `GET /events`의 final은 정상이어야 한다.
2. 모든 serving API replica의 `/internal/operations`에서 `notificationQueueUsage`가 정상 범위인지
   기록한다. (이 단계는 `draftStreaming.listenerReady=true`도 확인했다. 그 필드는 제거됐다.)
   새 route가 모든 serving replica에서 확인되기 전에는 traffic을 확대하지 않는다.
3. 신규 generation worker를 배포한다. worker는 기존 `RQC_DATABASE_URL`과 engine pool의 짧은
   transaction에서 `pg_notify()`를 실행하고 즉시 commit하며 held LISTEN connection을 만들지 않는다.
4. private internal synthetic POST /v1/runs/{runId}/messages:stream은 external gateway
   route/hostname으로 reachable하지 않은 private operations network에서만 실행한다. 첫 `draft_delta`가
   도착하고, listener gap 또는 disconnect를 가정한 뒤 durable `output_ready` 또는 `failed`로 final reconciliation이
   되는지 확인한다. `draft_delta`와 `draft_reset`에는 SSE `id`가 없고 durable event에는 숫자형 id가
   있어야 한다.
5. pass condition을 충족하고 새 API와 worker가 안정된 뒤에만 Platform external traffic을 확대한다. proxy buffering, compression/
   transformation, body aggregation이 꺼져 있고 POST stream idle timeout이 provider generation과
   text terminal(`output_ready`/`failed`) 전달을 허용하는지 확인한다.

### Gemini native dialogue streaming canary

Gemini native dialogue는 코드와 Aggregate release를 분리해 단계적으로 전환한다. Git의
`data/pointers/content-pointers-v1.json`은 publisher/compiler의 **authoring input**일 뿐 production
runtime pointer가 아니다. 아래 순서를 지키며 canary publication은 격리된 canary content
database만 대상으로 하고 production `content_release_head`를 바꾸지 않는다. canary 결과와
production promotion 기록에는 생성된 대화 본문을 남기지 않고
`rqc-stream-canary-result-v1`의 bounded metrics만 보관한다. 실제 provider 30회 실행은 명시적인
paid-environment 승인이 없으면 실행하지 않는다.

1. Deploy code to canary and production while the production Aggregate release head remains unchanged.

   ```bash
   uv run pytest -q
   ```

2. In backoffice, promote the reviewed immutable authoring revision to the isolated canary
   `CONTENT_ENVIRONMENT`. Record the returned release ID and manifest hash; do not use the retired
   Git publisher command against a production or canary database.

3. Run 30 paid provider turns against that isolated canary environment.

   ```bash
   RQC_DEPLOY_ENV=canary \
   RQC_CANARY_BASE_URL=https://canary-chat.internal \
   RQC_INTERNAL_AUTH_TOKEN="$RQC_INTERNAL_AUTH_TOKEN" \
   uv run python scripts/chat_stream_canary.py --confirm-live-provider
   ```

   PASS는 `sampleCount=30`, `p95FirstDraftMs<=2000`, `terminalFailures=0`,
   `reconciliationMismatches=0`, `burstSamples=0`이어야 한다. `--confirm-live-provider`는
   실제 유료 provider 호출을 허용하는 명시 승인으로 취급하며, canary 환경이 아니면 CLI가
   즉시 거부한다.

4. After the gate passes, promote that approved revision through backoffice with the production
   source-lineage and `expectedReleaseId` checks. The resulting release membership must verify before
   `content_release_head` advances; activation remains a separate operator action.

#### Gemini native dialogue rollback

Names alone are not a rollback artifact: the checked-in `data/pointers/content-pointers-v1.json`
is an authoring manifest that now selects native revisions for compilation. Before publishing it,
create and retain an immutable prior authoring artifact from the last pre-native commit. The
repository commit below is the reviewed pre-native authoring input; the artifact is deliberately
outside the checkout's `data/` directory.

```bash
set -eu
export RQC_PRIOR_CONTENT_COMMIT=c5b3cab57450ee61b975c586919860e49bfb4ead
export RQC_PRIOR_CONTENT_ARTIFACT_ROOT=/srv/rqc/content-artifacts
export RQC_PRIOR_CONTENT_ARTIFACT_DIR="$RQC_PRIOR_CONTENT_ARTIFACT_ROOT/gemini-native-dialogue-streaming-$RQC_PRIOR_CONTENT_COMMIT"
test ! -e "$RQC_PRIOR_CONTENT_ARTIFACT_DIR"
mkdir -p "$RQC_PRIOR_CONTENT_ARTIFACT_ROOT"
mkdir "$RQC_PRIOR_CONTENT_ARTIFACT_DIR"
git archive --format=tar "$RQC_PRIOR_CONTENT_COMMIT" data \
  | tar -xf - -C "$RQC_PRIOR_CONTENT_ARTIFACT_DIR"
export RQC_PRIOR_CONTENT_DATA_DIR="$RQC_PRIOR_CONTENT_ARTIFACT_DIR/data"
test -f "$RQC_PRIOR_CONTENT_DATA_DIR/pointers/content-pointers-v1.json"
test "$RQC_PRIOR_CONTENT_DATA_DIR" != "$PWD/data"
jq -e '
  [.pointers[] | select(.kind == "quest")]
  | sort_by(.key)
  | map({key, state, revision})
  == [
    {key: "han-seoyun", state: "ACTIVE", revision: "han-seoyun-quest-v9"},
    {key: "moon-haewon", state: "ACTIVE", revision: "moon-haewon-quest-v2"},
    {key: "wang-dagyeong", state: "ACTIVE", revision: "wang-dagyeong-quest-v10"}
  ]
' "$RQC_PRIOR_CONTENT_DATA_DIR/pointers/content-pointers-v1.json"
```

If canary or production observation fails, stop new traffic as required by the surrounding rollback
procedure. Restore the prior approved workspace state, create a new immutable revision, repeat
validation/evidence/review, and use backoffice promotion with the current `expectedReleaseId`. This
creates a new forward release. New sessions snapshot it; already-open runs keep their existing
`runtime.run_content_snapshots`. Never UPDATE `content_release_head`, mutate old Aggregate bytes, or
run a retired Git publisher command against production.

### Draft streaming rollback 순서

1. 신규 generation worker를 먼저 drain하고 이전 digest의 generation worker로 내린다. 구 worker가
   새 draft event를 만들지 않고, 기존 in-flight job과 durable final 상태를 확인한다.
2. 이전 worker digest가 안정되고 `/internal/operations`의 generation heartbeat와 failed count를
   확인한 뒤 API를 이전 digest로 내린다. API 변경과 worker 변경을 한 번에 겹쳐 전환하지 않는다.
3. 새 worker의 PostgreSQL `NOTIFY`를 구 API가 수신하지 않아도 durable `generation_events`의
   `sentence`, `output_ready`, `failed`는 유지되므로, 구 API는 기존 `POST /messages`와
   `GET /events + Last-Event-ID`로 final을 계속 제공한다. 이 경우 draft preview만 없어진다.
4. rollback 뒤 synthetic legacy POST/GET과 신규 stream admission 상태를 확인한다. listener가 준비되지
   않은 API는 신규 `POST /messages:stream`에 `503 DRAFT_STREAM_UNAVAILABLE`을 반환할 수 있지만,
   기존 POST/GET을 draft 경로로 바꾸거나 draft delta를 DB에 INSERT해서 보완하지 않는다.

이 절의 rollback은 DB migration downgrade나 draft replay를 의미하지 않는다. generation cancel API도
추가하지 않으며, client disconnect는 generation cancellation으로 처리하지 않는다. 완전한 애플리케이션
rollback은 아래 safety-capable digest, worker zero, generation fence, traffic 차단 조건을 함께 만족해야
한다.

## 순서 (일반 추가 배포)

새 call/session admission을 멈추고 기존 inline generation owner와 불확실한 요청을 drain한 뒤
chat-svc를 먼저 배포하고 api-server를 나중에 배포한다. 이 릴리스는 `0014_lifecycle_commands`
migration이 필요하며, 같은 요청을 구/신 session 구현에서 겹쳐 처리하지 않는다. 응답이 유실된
요청은 저장된 key와 body 그대로 alias를 지원하는 Chat에 재시도한다. 복구도 alias와 durable
call-session intent를 이해하는 호환 image로 진행하며, 단순히 배포 순서를 거꾸로 실행하지 않는다.

1. singleton `chat-migrate` job으로 `alembic upgrade head`를 실행해
   `0014_lifecycle_commands`를 먼저 적용한다.
2. backoffice release runbook에서 schema fence, old writer quiescence, writer-secret cutover와
   promotion/reconcile 상태를 별도로 확인한다. chat deployment에는 Admin/content credential이나
   mutation job을 넣지 않는다.
3. `GENERATION_EXECUTION_MODE=inline`이고 assessed cursor 기준 backlog admission을 쓰는
   chat-api를 `RQC_LIFECYCLE_COMMANDS_ENABLED=false`로 `/ready` 성공을 조건으로 점진 rollout한다.
   Platform API도 `CHAT_LIFECYCLE_COMMANDS_ENABLED=false`로 먼저 배포하고 completion consumer가
   claim/apply/ACK할 준비가 됐는지 확인한다. Chat flag를 먼저 true로 바꾼 뒤 Platform flag를
   true로 바꿔 새 lifecycle command를 연다.
4. API가 안정된 뒤 **기존 assessment-worker**(`chat-worker`) 전부에 SIGTERM을 보내 새 claim을
   멈추고, 현재 batch의 in-flight 작업을 끝낼 drain 시간(`stop_grace_period` 90s)을 준다.
   모든 기존 worker가 drain을 마치고 종료했으며 남은 기존 replica/process가 0인지 확인한 뒤에만
   새 digest의 assessment-worker를 시작한다. 새 worker는 inference 슬롯과 독립된 durable
   projector를 함께 실행한다. 이 전환은 겹치는 rolling update로 하지 않는다.
   **구/신 assessment-worker 혼합 버전은 fencing되지 않으며**, 하나라도 기존 worker가 남아 있으면
   새 assessment-worker를 시작하지 않는다.
5. catalog, journey, session idempotency, 기존 open run restore를 smoke한다. provider 실호출 smoke는
   별도 승인된 canary에서만 한다.
   챕터당 일반 턴 예산이 10이고, 예산을 다 쓴 run이 스스로 정산하지 않고 `RESOLVING`으로
   남아 `/finalize`를 기다리는지도 함께 확인한다. `/finalize`는 정산만 반환한다 — 종단
   대사가 없으므로 그 호출에서 provider call과 TTS 발송은 0이어야 한다.
6. 5xx, readiness, DB pool, pending/failed assessment, inline generation,
    provider 429를 관찰하고 배포를 종료한다.

## 정확한 rollout 중단 기준

[alert response runbook](chat-svc-alerts.md)의 초기 threshold를 그대로 쓴다. vendor alert가 아직
배선되지 않았으면 배포자가 structured event와 `/internal/operations` snapshot으로 같은 window를
직접 확인한다.

- readiness가 2분 동안 실패: rollout 중단
- API 5xx가 5분 동안 5% 초과(요청 20건 이상): urgent
- generation oldest pending가 120초를 5분 동안 초과: urgent
- assessment oldest pending가 300초를 5분 동안 초과: warning
- worker heartbeat가 2분 동안 없음: urgent
- provider operation timeout/429/5xx가 5분 동안 10% 초과(operation 10건 이상): urgent.
  분모는 `provider.completed + provider.failed` operation이며, 이는 raw transport-call metric이
  아니다. bounded repair attempt는 별도 operation으로 세지 않는다.
- terminal-failed job이 새로 1건 발생: warning
- 15분 동안 output safety block 3건 또는 output의 2% 초과: human review와 rollout 확대 중단
- migration job non-zero 또는 기존 run snapshot Aggregate resolve 실패: 즉시 rollout 중단

실패 job을 무한 재시작하지 않는다. 원인과 DB 상태를 확인한 뒤 동일 digest/job을 명시적으로 다시
실행한다. publish는 멱등이지만 immutable revision 충돌은 데이터 손상 신호이므로 우회하지 않는다.

## Legacy generation-worker rollback compatibility: presentation worker 제거 배포 순서

이 릴리스는 presentation worker 프로세스를 제거한다. 이 변경이 포함된 첫 배포에서는 다음
순서를 지킨다 — 소진 확인 전에 컨테이너를 내리면 구 image가 남긴 presentation 작업을 소비하는
프로세스가 사라진다.

1. chat-api와 chat-generation-worker를 새 이미지로 배포한다.
2. outbox가 비었음을 확인한다 — 다음 질의가 0을 반환할 때까지 기다린다:
   `SELECT count(*) FROM runtime.presentation_jobs WHERE status IN ('PENDING','RUNNING')`
3. 0이 확인되면 `chat-presentation-worker` 컨테이너를 내린다.
4. `presentation_jobs`와 `turn_outputs` 테이블은 그 릴리스에서 유지했고, 다음 릴리스의
   `0023_drop_legacy_presentation`이 `terminal_delivery_jobs`와 함께 drop했다. 이 migration이
   포함된 image로 올리기 전에 위 2번 소진 질의가 0인지 다시 확인한다 — drop은 남은 행을
   복원하지 않는다.

## 애플리케이션 rollback

현재 `0014_lifecycle_commands` 릴리스에서는 Platform의 `CHAT_LIFECYCLE_COMMANDS_ENABLED=false`로
새 의도 dispatch를 먼저 막고 Chat의 `RQC_LIFECYCLE_COMMANDS_ENABLED=false`로 새 command insert를
막는다. 두 flag를 꺼도 exact replay와 status read, 이미 접수된 명령의 Chat drain, Platform의
claim/apply/ACK는 계속 돌린다. 아래 query와 API의 pending ACK가 모두 0일 때까지
lifecycle-capable 양쪽 image를 유지한다.

```sql
SELECT count(*) FROM runtime.lifecycle_commands WHERE acked_at IS NULL;
```

ordinary application rollback은
`0014_lifecycle_commands` table을 보존하며, ACK되지 않은 행이 있으면 migration downgrade를
시도하지 않는다.

inline owner와 DB 결과가 확정될 때까지 기다린다. alias와 call-session intent를 보존하는 호환 image로만 교체한 뒤,
동일 session key의 원래 run 반환과 `/ready`를 확인하고 traffic을 재개한다. 구/신 assessment
worker는 drain/zero 확인 없이 겹쳐 실행하지 않는다. 아래 legacy worker 절차를 현재 fleet에
적용하거나 retired generation/terminal delivery worker를 복구 수단으로 시작하지 않는다.

C2 적용 뒤 `runtime.assessment_results`에 아직 canonical 반영되지 않은 행이 있으면 구형
inference-only assessment worker만으로 되돌리지 않는다. assessed cursor 기준 backlog를 읽는
호환 API와 새 projector를 유지해 `assessment_projection_jobs`의 dirty work를 끝낸 뒤 rollback
범위를 결정한다. schema downgrade로 raw result나 projection job을 지우지 않는다.

### Legacy generation-worker rollback compatibility

rollback을 시작하기 전에 Platform→chat traffic을 완전히 멈추고, 절차가 끝날 때까지 새 message와
finalize 요청이 들어오지 않음을 확인한다. **generated-output safety 첫 릴리스부터는 pre-safety
API 또는 generation-worker digest로 traffic을 절대 재개하지 않는다.** 목표 digest가 generation
worker의 full-output gate를 포함한 `safety-capable` digest라는 빌드·테스트 증거를 배포 기록에서
확인한다. API finalization의 user-final/character-final gate는 더 이상 판정 대상이 아니다 —
정산 전용 `/finalize`는 종단 대사를 생성하지 않으므로 그 경로에는 안전 평가를 걸 생성 출력
자체가 없다. 다만 **rollback 대상 digest에는 있을 수 있다**: 옛 finalize는 종단 대사를
생성했으므로, 종단 대사를 만드는 digest로 되돌린다면 그 digest는 finalize gate까지 갖춘
safety-capable digest여야 한다. 그런 이전 digest가 없으면
rollback 성공으로 처리하지 않는다. 현재 safety-capable digest로 roll-forward하거나 traffic을
멈춘 채 incident 대응을 계속한다.

이 릴리스가 배포되어 presentation-worker 컨테이너가 내려간 뒤의 transition window에서는,
구 image로 rollback할 때 presentation-worker 컨테이너를 다시 올린다(구 image가 가진
`deploy/roles.yaml`의 presentation-worker 역할 선언으로 되돌린다). 구 image의 commit은 여전히
`presentation_jobs` outbox 항목을 기록하므로, 컨테이너를 복원하지 않으면 그 항목을 소비하는
프로세스가 없어 구 세계의 audio/video 전달은 컨테이너가 돌아올 때까지 깨진 채로 남는다.
컨테이너를 내리는 순서 자체는 이 절차 바로 앞의 **presentation worker 제거 배포 순서**를
따른다 — 소진 게이트가 0이 되기 전에 내리지 않는다.

`0023_drop_legacy_presentation`이 적용된 DB에는 `presentation_jobs`와 `turn_outputs`가 없다.
그 표에 쓰는 구 image로 되돌리려면 먼저 `alembic downgrade 0022_deferred_lifecycle_capacity`로
표의 모양을 되살려야 한다. 지워진 행은 돌아오지 않으므로, 이 rollback은 구 image가 새로
기록하는 항목만 소비한다.

traffic이 멈춘 상태에서 다음 순서를 지킨다.

1. 현재 digest의 assessment-worker와 generation-worker 모두에 새 claim 중지를 요청하고 in-flight
   작업을 drain한다. 두 worker 종류 모두 현재 digest replica/process가 0인지 확인하고, 아직
   시작하지 않은 목표 digest의 두 worker 종류도 0인지 확인한다. 구/신 worker를 겹쳐 실행하지
   않는다.
2. 두 digest의 generation-worker가 모두 0인 상태에서
   `scripts/check_generation_rollout_fence.py`를 목표 safety-capable image와 같은 revision으로
   실행한다. 비종결 generation job이 0이라는 exit 0 증거가 없으면 어떤 worker도 전환하거나
   traffic을 재개하지 않는다. 행을 수정·재작성해서 fence를 통과시키지 않는다.
3. 목표 digest의 API를 traffic이 차단된 상태로 올리고 `--check`/`/ready`를 확인한다. 이어서 목표
   digest의 assessment-worker를 시작해 health와 replica 수를 확인한 뒤, 목표 digest의
   generation-worker를 시작해 `relationship-quest-generation-worker --check`, heartbeat, replica
   수를 확인한다. worker transition은 반드시 drain/zero와 generation fence 뒤에 일어난다.
4. public API / assessment-worker / migrate 세 역할/잡이 같은
   검증된 safety-capable digest이고,
   구 digest worker가 0이며, operations snapshot에 새 failed job이 없음을 확인한 뒤에만 traffic을
   재개한다.

migration downgrade는 기본 rollback 수단이 아니다. expand/backfill/switch 단계의 schema는 구
image와 호환돼야 한다. destructive contract migration은 구 image가 완전히 제거되고 rollback
window가 끝난 별도 release에서만 한다. 이 규칙은 `tests/architecture/test_migration_expand_contract.py`가
기계적으로 세운다 — drop·rename·기본값 없는 NOT NULL 을 담은 새 리비전은 파일 안에 `contract-step:` 한 줄
(구 image가 더는 읽지 않는다는 근거)이 없으면 CI 에서 떨어진다.

### Content rollback은 forward promotion

published content를 되돌릴 때 `content_release_head`, Aggregate version, release membership,
run snapshot을 수정·삭제하거나 옛 artifact bytes를 제자리에서 바꾸지 않는다. 이전에 승인된
immutable artifact를 선택하고 현재
target head를 새 `expectedReleaseId`로 읽어 **새 promotion**을 만든다. production이면 먼저 승인된
non-production source release lineage를 확인하고, 서로 다른 ACTIVE reviewer와
`PRODUCTION_PUBLISHER`가 다시 authorization을 만족해야 한다. 결과는 이전 revision을 가리키는
immutable Character/Chapter/Generation Profile version을 membership으로 묶은 새 forward release다.
기존 run은 `runtime.run_content_snapshots`를 계속 쓴다. stale-head conflict나 ambiguous `PENDING` 재시도 절차는
[private Admin content API guide](../deployment/chat-svc-admin-content-api.md)를 따른다.

현재 schema 복구는 baseline `0001_initial_schema`/head `0014_lifecycle_commands`와 호환되는 recovery
point만 대상으로 한다. legacy
번호별 migration backup을 current image에 붙이거나 revision row를 바꾸지 않는다. migration
downgrade는 이 경로에서도 rollback 수단이 아니다.

DB 쓰기 자체가 잘못된 경우 traffic/worker를 멈추고 DBA와 복구 시점을 정한 뒤
[chat DB backup/restore](chat-db-backup-restore.md)를 따른다. PITR은 chat DB만 복구하므로 Platform DB와
identity lifecycle 변화가 있었다면 별도 reconcile이 필요하다.
