# chat-svc deploy and rollback runbook

Priority: **P0 release blocker**. 이 절차와 DB 복구 절차를 검증하지 않은 image는 운영에 배포하지 않는다.

일곱 프로세스 역할(public API의 inline generation, private Admin API, assessment worker,
turn-result-delivery worker, migrate, Admin grant, content)은 항상 같은 image digest를 쓴다.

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
2. `scripts/chat_restore_smoke.sh`의 source/restore run snapshot fingerprint 일치와 content `verify` PASS를
   배포 기록에 남긴다. 이것은 local custom-format restore 증거일 뿐 managed PITR 증거를
   대신하지 않는다.
3. git SHA image를 push하고 immutable digest를 배포 기록에 남긴다. public API / private
   Admin API / assessment-worker / turn-result-delivery-worker / migrate /
   Admin grant / content job 모두 같은 digest다.
4. production beta 승인 전, 배포일 기준 **30일 이내**에 실제 managed PostgreSQL 분기 복구가
   성공한 `PASS` 증거를 [PITR 증거 템플릿](chat-svc-pitr-evidence.md)으로 확인하고 배포 기록에
   링크한다. migration 직전에는 provider recovery point 또는 custom-format backup을 만든다.
   증거가 누락됐거나 30일보다 오래됐거나 `FAIL`이면 production beta를 승인하지 않는다.
5. canary에서 두 deployed worker를 먼저 0으로 만든 뒤 명시 승인된
   `scripts/chat_provider_canary.py --confirm-live-provider`의 PASS와 redacted JSON을 링크한다.
   PASS 실행은 production text-only가 TTS input을 거절하고, configured external
   `RQC_TTS_BASE_URL`/`RQC_VOD_BASE_URL`이 있으면 canary가 거부하며, 따라서 external TTS/VOD
   egress가 configured/attempted되지 않은 상태에서 safety block 없이 완료됐음을 뜻한다. JSON은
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
7. production의 API와 두 worker 모두 `RQC_TEXT_ONLY_BETA=true`인지 확인한다. 이 beta는
   `ttsClientId`를 거절해 외부 TTS dispatch를 막는다. `RQC_TTS_BASE_URL`과
   `RQC_VOD_BASE_URL`을 설정하지 않아 외부 TTS/media provider를 제외하고, TTS/media를
   검증 범위나 완료 항목으로 기록하지 않는다.
8. `/internal/operations`는 public Platform route에서 제거하고 private operations network에서만
   `X-RQC-Internal-Token`으로 호출한다. 이 route에는 synthetic `X-User-Id`를 주입하지 않는다.
   아래 non-mutating check를 배포 image와 production 설정으로 실행한다. 두 명령 모두 job을
   claim하거나 provider를 호출하지 않는다.

   ```bash
   relationship-quest-assessment-worker --check
   relationship-quest-turn-result-delivery-worker --check
   ```
9. runtime, migration, content, Admin credential이 서로 분리됐는지 확인한다. Admin
   프로세스만 `RQC_ADMIN_DATABASE_URL`, `RQC_CONTENT_DATABASE_URL`,
   `RQC_ADMIN_AUTH_TOKEN`을 받고 public API와 worker에는 주지 않는다. Admin token과
   `RQC_INTERNAL_AUTH_TOKEN`은 둘 다 비공백이어야 하고 서로 달라야 한다.
10. 현재/목표 Alembic revision, content release head, API / assessment /
   turn-result-delivery replica와 DB pool 예산을 기록한다. Inline API는
   `RQC_INLINE_GENERATION_MAX_IN_FLIGHT`, `RQC_INLINE_GENERATION_MAX_WAITERS`,
   `RQC_INLINE_DB_MAX_CONCURRENCY`, `draftStreaming.listenerReady`,
   `draftStreaming.notificationQueueUsage`를 기록한다. Result delivery는
   `RQC_TERMINAL_DELIVERY_MAX_IN_FLIGHT`와 `runtime.terminal_delivery_jobs`의
   상태별 전체 건수, 배포 전 `DEAD` 기준선 및 PENDING/RUNNING/FAILED의 oldest unresolved
   age를 각각 기록한다.
   이 릴리스의 baseline은 `0001_initial_schema`, 목표 head는 `0005_release_playthrough_writes`다.

## Ordered turn-result delivery rollout

이 절은 `0005_release_playthrough_writes`와 api-svc의 사건 시각 projection을 함께
배포하는 순서를 고정한다. chat-svc의 실시간 응답은 API의 inline SSE가 계속 담당하고,
`turn-result-delivery-worker`는 커밋된 terminal outbox만 api-svc에 반영한다. 순서를
바꾸거나 두 서비스의 migration과 application을 한 번에 올리지 않는다.

1. api-svc에서 `052_chatting_history_occurred_at` migration을 먼저 적용하고 Alembic head가
   하나인지 확인한다. 이 단계의 nullable `occurred_at`과 legacy fallback은 구 application과
   호환된다.
2. `POST /internal/chat-stream/turns/terminal`의 `new`/`replay`/`obsolete` 및 구조화된
   `GENERATION_IDENTITY_CONFLICT` 계약을 포함한 api-svc application을 배포한다.
3. 검증된 chat-svc git SHA로 image를 한 번 build/push하고 immutable digest를 기록한다.
4. 먼저 production manifest에 선언된 result-delivery worker는 아직 없었음을 확인하고, 과거에
   수동 기동한 legacy terminal-delivery ECS service/task/process가 하나라도 있으면 desired를
   0으로 내린 뒤 모든 task가 STOPPED가 될 때까지 기다린다. 구 claim SQL은 같은 user의 여러
   row를 한 batch에서 `RUNNING`으로 바꿀 수 있어 0003의 `RUNNING(user_id)` unique index와
   호환되지 않는다. 이 drain 확인 뒤 그 digest의 one-shot migrate job으로 chat-svc head
   `0005_release_playthrough_writes`를 적용한다. application replica보다 migration이 먼저다.

   신규 infra가 아직 없으므로 deployments repo의 기존 chat API ECS family와 network를 빌려
   아래처럼 실행한다. `CHAT_IMAGE`는 3단계에서 기록한 repository@sha256 digest여야 하며 tag는
   금지한다. `ENVIRONMENT`와 API role mapping은 deployments inventory에서 읽고, container
   이름은 현재 API task definition에서 읽는다. 값을 직접 복제해 적지 않는다.

   ```bash
   set -euo pipefail

   cd /path/to/deployments
   export ENVIRONMENT=prod SERVICE=chat-svc
   export EXPECTED_CHAT_IMAGE_REF='ACCOUNT.dkr.ecr.REGION.amazonaws.com/chat-svc@sha256:...'
   source scripts/lib.sh

   AWS_DEFAULT_REGION=$(require "$(env_get "$ENVIRONMENT" .region)" region)
   export AWS_DEFAULT_REGION
   cluster=$(require "$(env_get "$ENVIRONMENT" .cluster)" cluster)
   api_service=$(require \
     "$(env_get "$ENVIRONMENT" '.services."chat-svc".roles."api".ecs_service')" \
     'chat-svc/api ecs_service')
   service_exists "$cluster" "$api_service" \
     || die "기존 chat API ECS service가 ACTIVE가 아니다: $api_service"
   image_repository=$(require \
     "$(manifest_get "$ENVIRONMENT" "$SERVICE" .image.repository)" \
     'chat-svc image.repository')
   image_digest=$(require \
     "$(manifest_get "$ENVIRONMENT" "$SERVICE" .image.digest)" \
     'chat-svc image.digest')
   case "$image_digest" in
     sha256:*) ;;
     *) die "immutable sha256 digest가 아니다: $image_digest" ;;
   esac
   CHAT_IMAGE="${image_repository}@${image_digest}"
   [ "$CHAT_IMAGE" = "$EXPECTED_CHAT_IMAGE_REF" ] \
     || die "manifest image가 3단계에서 승인한 digest와 다르다: $CHAT_IMAGE"
   api_taskdef=$(aws ecs describe-services \
     --cluster "$cluster" --services "$api_service" \
     --query 'services[0].taskDefinition' --output text)
   api_taskdef=$(require "$api_taskdef" 'chat API task definition')
   container_name=$(aws ecs describe-task-definition \
     --task-definition "$api_taskdef" \
     --query 'taskDefinition.containerDefinitions[0].name' --output text)
   container_name=$(require "$container_name" 'chat API container name')

   legacy_tasks=()
   running_task_arns=$(aws ecs list-tasks \
     --cluster "$cluster" --desired-status RUNNING \
     --query 'taskArns[]' --output text)
   for task_arn in $running_task_arns; do
     [ -n "$task_arn" ] && [ "$task_arn" != None ] || continue
     task_json=$(aws ecs describe-tasks \
       --cluster "$cluster" --tasks "$task_arn" --output json)
     taskdef=$(jq -r '.tasks[0].taskDefinitionArn // empty' <<<"$task_json")
     override_command=$(jq -r \
       '[.tasks[0].overrides.containerOverrides[]?.command[]?] | join(" ")' \
       <<<"$task_json")
     declared_command=$(aws ecs describe-task-definition \
       --task-definition "$taskdef" \
       --query 'taskDefinition.containerDefinitions[0].command' --output text)
     case "$override_command $declared_command" in
       *relationship-quest-terminal-delivery-worker* | \
       *relationship-quest-turn-result-delivery-worker*) legacy_tasks+=("$task_arn") ;;
     esac
   done
   [ "${#legacy_tasks[@]}" -eq 0 ] \
     || die "migration 전에 실행 중인 terminal-delivery task를 모두 중지해야 한다: ${legacy_tasks[*]}"

   sync_env_to_ssm "$ENVIRONMENT" chat-svc
   migrate_taskdef=$(register_task_definition "$api_taskdef" "$CHAT_IMAGE" chat-svc)
   netcfg=$(network_config_of "$cluster" "$api_service")
   registered_image=$(aws ecs describe-task-definition \
     --task-definition "$migrate_taskdef" \
     --query 'taskDefinition.containerDefinitions[0].image' --output text)
   [ "$registered_image" = "$EXPECTED_CHAT_IMAGE_REF" ] \
     || die "migration task image가 승인된 digest와 다르다: $registered_image"
   run_task_and_wait "$cluster" "$migrate_taskdef" "$container_name" "$netcfg" \
     alembic upgrade head
   run_task_and_wait "$cluster" "$migrate_taskdef" "$container_name" "$netcfg" \
     python -c 'import subprocess, sys; expected="0005_release_playthrough_writes"; revisions=lambda command: [line.split()[0] for line in subprocess.check_output(["alembic", command], text=True).splitlines() if line.strip()]; current=revisions("current"); heads=revisions("heads"); ok=current == [expected] and heads == [expected]; print({"current": current, "heads": heads}); sys.exit(0 if ok else 1)'
   ```

   두 `run_task_and_wait`가 각각 task 종료와 container exit code 0을 확인해야 다음 gate로
   진행한다. 두 번째 RunTask는 실제 DB가 `0005_release_playthrough_writes` head인지 검증한다.
5. 같은 digest를 `chat_image_digest`로 전달해 infra를 apply한다. 이 단계에서 private
   `api.<internal-zone>:8000` 주소표(SSM `infra/endpoints`)와
   `chat-turn-result-delivery` ECS service가 desired 0으로 함께 생겨야 한다. 7단계 검증 전에는
   worker task를 기동하지 않는다.
6. Terraform output을 deployments inventory에 sync한다. required
   `turn-result-delivery-worker` mapping이 비어 있으면 배포를 중단한다.
7. CI가 deployments manifest를 3단계의 digest와 현재 `deploy/roles.yaml`로 교체했는지 먼저
   검증한다. 그 manifest로 chat-svc API(inline generation), assessment-worker와
   turn-result-delivery-worker를 같은 digest로 배포한다. 두 worker는 모두 drain 후 새
   revision을 deployments inventory의 steady-state desired count로 기동한다. result-delivery의 claim fencing은 동일 코드 revision의 장애 복구를
   보호하지만, 초기 도입/cutover에서 구 claim SQL과의 rolling 공존을 허용하는 근거가 아니다.
   production에서 별도 generation role을 기동하지 않는다.

   두 worker는 **각자의** `.env` profile을 쓴다 — 그 SSM 네임스페이스가 곧 그 worker 실행
   역할의 IAM 경계다. API profile(`chat-svc`)을 공유하면 admin·migration DB 비밀번호와 남의
   provider 키까지 열린다. 배포 직전 다음 hard gate로 `replace: drain`과 자기 profile을 함께
   검증한다.

   ```bash
   set -euo pipefail
   for worker_role in assessment-worker turn-result-delivery-worker; do
     WORKER_ROLE="$worker_role" WORKER_PROFILE="chat-svc-${worker_role%-worker}" yq -e \
       '.deploy.roles | any_c(.name == strenv(WORKER_ROLE) and .replace == "drain" and .env_profile == strenv(WORKER_PROFILE))' \
       "deployments/$ENVIRONMENT/chat-svc.yaml" >/dev/null \
       || die "worker가 자기 profile의 drain 계약과 다르다: $worker_role"
   done
   ```
8. 아래 queue 상태, oldest unresolved age, obsolete 수, delivery latency와 lease recovery를
   확인한다. `DEAD` 증가나 5분을 넘은 unresolved row가 있으면 traffic 확대를 중단한다.
9. 안정화 뒤 stale presentation ECS service가 남아 있지 않은지 확인한다.

배포 직후 read-only DB 확인은 다음 두 query를 사용한다.

```sql
SELECT user_id, count(*)
FROM runtime.terminal_delivery_jobs
WHERE status = 'RUNNING'
GROUP BY user_id
HAVING count(*) > 1;

SELECT status, count(*)
FROM runtime.terminal_delivery_jobs
GROUP BY status
ORDER BY status;

SELECT EXTRACT(EPOCH FROM (clock_timestamp() - MIN(created_at)))
       AS oldest_unresolved_age_seconds
FROM runtime.terminal_delivery_jobs
WHERE status IN ('PENDING', 'RUNNING', 'FAILED');
```

첫 query는 항상 0행이어야 한다. 두 번째 query의 전체 상태 수는 DB audit 자료이며 queue
snapshot metric이 상태별 집계를 제공한다고 간주하지 않는다. 배포 직전 `DEAD` 수를 baseline으로
기록하고 배포 뒤 수 및 `turn_result_delivery.dead_letter` event와 비교해 증가가 없어야 한다.
세 번째 query의 unresolved 범위만 queue의 oldest unresolved age와 비교한다. queue metric의
pending/ready lane/active lane은 각각의 의미가 상태 전체 집계와 다르므로 서로 같은 값이라고
판정하지 않는다.

### Ordered delivery rollback

DB migration을 먼저 내리지 않는다. api-svc의 `occurredAt`은 optional이고
`ChattingHistory.occurred_at`은 nullable이며, chat-svc constraint는 rolling 호환을 위해
구형 `FAILED`를 읽을 수 있다. application rollback이 필요하면 다음 순서를 지킨다.

1. 새 result-delivery worker의 새 claim을 막고 `RUNNING`을 drain한다. 신·구 worker를 같은
   lane에 동시에 투입하지 않는다.
2. outbox가 안전한 경계에 도달한 뒤 검증된 이전 application digest로 되돌린다. api-svc와
   chat-svc 어느 쪽도 rollback을 이유로 schema downgrade하지 않는다.
3. rollback 대상이 과거의 별도 generation role을 요구하는 digest일 때만 아래의 명시적
   legacy rollback 절과 generation fence를 적용한다. 현재 production topology에는 그
   별도 role이 없다.
4. 복귀 뒤 동일한 invariant query와 history 중복 여부를 다시 확인한다. 원인을 해결한
   `DEAD` row만 운영 절차로 `PENDING`에 되돌려 replay한다.

운영 경보 기준은 다음과 같다.

- `DEAD` 증가: 즉시 경보하고 오류 코드/마지막 HTTP status를 조사한다.
- oldest unresolved age가 5분 초과: api-svc 가용성, token, DNS와 lane head를 조사한다.
- 같은 user의 `RUNNING` row가 2개 이상: DB invariant 위반으로 즉시 traffic을 제한한다.
- lease recovery가 지속 증가: worker stop timeout, API latency와 DB contention을 조사한다.
- obsolete 급증: 정상 retry race인지 generation attempt identity 이상인지 구분한다.

staging에서는 같은 사용자가 빠르게 두 턴을 보내는 동안 다른 사용자도 한 턴을 보내고,
api-svc task를 일시 중지했다가 복구한다. 다른 사용자 lane이 독립 진행되고, 같은 사용자의
history가 사건 순서를 유지하며, 각 logical turn의 history가 한 번만 생성되고,
`last_chatting_id`가 논리적으로 최신 row를 가리키며, 최종 outbox가 `DONE`이고 `DEAD`가
증가하지 않는 것을 배포 증거에 기록한다.

## Platform gateway와 content 운영 계약

chat-svc는 login session, 생년월일, invite 상태, rate-limit 상태를 저장하지 않는다. production
beta의 adults-only/invite/rate-limit enforcement와 그 증거는 Platform gateway 소유다. public
client는 chat-svc hostname, internal token, `/internal/operations`에 접근할 수 없어야 한다.

Track B Admin은 limited-beta runtime 선행 조건이 아니다. Track B가 별도로 승인될 때까지 content
운영은 같은 image의 기존 authenticated CLI/runbook 경로만 쓴다.

```bash
relationship-quest-content publish
relationship-quest-content verify
```

Track B 상태나 UI를 이유로 publish/verify를 복제하거나 Track A safety/runtime semantics를 바꾸지
않는다.

## Aggregate baseline canary 리셋

현재 direct cutover는 squashed baseline `0001_initial_schema`와 그 위 head `0005_release_playthrough_writes`만
지원한다. legacy migration DB를
번호별로 이어 올리지 않는다. 승인된 canary에 한해 배포 **앞에** 한 번 리셋하고, 이미 현재
baseline과 Aggregate invariants를 만족하는 DB면 이 절은 건너뛴다.

1. Platform→chat traffic을 멈추고 **inline generation을 수행하는 API, assessment-worker,
   turn-result-delivery-worker를 모두 정지**한다.
   대상 DB에 client session이 남아 있으면 리셋이 거부된다.
2. 리셋을 실행할 **호스트 체크아웃이 배포 image와 정확히 같은 revision**인지 확인한다.
   이 스크립트는 컨테이너가 아니라 호스트 트리에서 `alembic upgrade head`와
   `relationship-quest-content publish && verify`를 돌리므로, 체크아웃이 앞서거나 뒤처지면
   canary DB에 배포 image와 **다른** 스키마 head나 다른 콘텐츠가 들어간다. 배포 기록의 image
   digest에 대응하는 git SHA를 확인하고 그 SHA를 체크아웃한다. 같은 SHA의 `data/` content
   tree를 그대로 쓰고(로컬 수정 없음, `git status` 클린), 목표 head가
   `0005_release_playthrough_writes`(baseline `0001_initial_schema`)인지 확인한다. 불일치하면 리셋하지 않는다.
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
   돌고, Alembic head가 `0005_release_playthrough_writes`(baseline `0001_initial_schema`)인지 검증한다. publisher/compiler가 immutable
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
모든 serving API replica가 route를 제공하고 listenerReady=true를 보고하기 전까지 외부 traffic은 계속
정확히 0이다. 모든 serving API replica에서 이 두 조건을 충족한 것이 pass condition이다.
pre-readiness synthetic probe는 private operations network에서만 실행하고 external gateway
route/hostname으로 reachable하지 않게 한다. 기존 POST /messages와 GET /events는 혼합 fleet 동안
계속 유지한다. 구 API replica로 신규 stream을 보내지 않도록 gateway route와 replica 상태를 함께
확인한다.

### 호환 rollout 순서

1. 신규 API를 먼저 배포하되 위 route fence에 따라 신규 `POST /messages:stream` 외부 traffic은
   정확히 0으로 유지한다. 이 시점에 구 generation worker가 계속 실행 중이어도 draft는 아직 publish하지
   않지만, 기존 `POST /messages`와 durable `GET /events`의 final은 정상이어야 한다.
2. 모든 serving API replica의 `/internal/operations`에서 `draftStreaming.listenerReady=true`를
   확인한다. API replica마다 LISTEN 전용 connection이 하나씩 있고, `notificationQueueUsage`가 정상
   범위인지 함께 기록한다. 새 route와 listener가 모든 serving replica에서 확인되기 전에는 traffic을
   확대하지 않는다.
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

2. Compile the reviewed native authoring manifest into immutable Aggregate versions and publish a new
   release only to the isolated canary content database.

   ```bash
   RQC_CONTENT_DATABASE_URL="$RQC_CANARY_CONTENT_DATABASE_URL" \
   uv run relationship-quest-content publish --data-dir data
   ```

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

4. After the gate passes, compile and publish the same reviewed authoring input in production. The
   resulting release membership must verify before `content_release_head` advances.

   ```bash
   uv run relationship-quest-content publish --data-dir data
   uv run relationship-quest-content verify --data-dir data
   ```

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

If canary or production observation fails, stop new traffic as required by the surrounding
rollback procedure, select the target content database explicitly, and publish and verify only
that prior artifact:

```bash
export RQC_PRIOR_CONTENT_DATA_DIR=/srv/rqc/content-artifacts/gemini-native-dialogue-streaming-c5b3cab57450ee61b975c586919860e49bfb4ead/data
test -f "$RQC_PRIOR_CONTENT_DATA_DIR/pointers/content-pointers-v1.json"
test "$RQC_PRIOR_CONTENT_DATA_DIR" != "$PWD/data"
jq -e '[.pointers[] | select(.kind == "quest")] | sort_by(.key) | map(.revision) == ["han-seoyun-quest-v9", "moon-haewon-quest-v2", "wang-dagyeong-quest-v10"]' \
  "$RQC_PRIOR_CONTENT_DATA_DIR/pointers/content-pointers-v1.json"
export RQC_ROLLBACK_CONTENT_DATABASE_URL="$RQC_PRODUCTION_CONTENT_DATABASE_URL"
RQC_CONTENT_DATABASE_URL="$RQC_ROLLBACK_CONTENT_DATABASE_URL" \
uv run relationship-quest-content publish --data-dir "$RQC_PRIOR_CONTENT_DATA_DIR"
RQC_CONTENT_DATABASE_URL="$RQC_ROLLBACK_CONTENT_DATABASE_URL" \
uv run relationship-quest-content verify --data-dir "$RQC_PRIOR_CONTENT_DATA_DIR"
```

The publisher/compiler turns the verified prior authoring artifact into immutable Aggregate versions,
creates a new release membership, and advances the release head. New sessions snapshot that release;
already-open runs keep their existing `runtime.run_content_snapshots`. Keep the native adapter code in
the deployed image for those run snapshots. Do not run
`relationship-quest-content publish --data-dir data` during rollback: that command republishes the
current native authoring input. This rollback is a new forward Aggregate publication, not a database
migration downgrade or draft replay.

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

chat-svc를 먼저 배포하고 api-server를 나중에 배포한다. api-server가 먼저 올라가면 아직
옛 finalize 구현을 부르게 되고, 그 구현은 종단 대사를 생성한다. rollback은 역순이다 —
api-server를 먼저 되돌리고 그 다음 chat-svc다. 이 순서 자체는 DB migration을 요구하지
않는다.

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
6. `GENERATION_EXECUTION_MODE=inline`인 `/ready` 성공을 조건으로 chat-api를 점진 rollout한다.
7. API가 안정된 뒤 **기존 assessment-worker**(`chat-worker`) 전부에 SIGTERM을 보내 새 claim을
   멈추고, 현재 batch의 in-flight 작업을 끝낼 drain 시간(`stop_grace_period` 90s)을 준다.
   모든 기존 worker가 drain을 마치고 종료했으며 남은 기존 replica/process가 0인지 확인한 뒤에만
   새 digest의 assessment-worker를 시작한다. 이 전환은 겹치는 rolling update로 하지 않는다.
   **구/신 assessment-worker 혼합 버전은 fencing되지 않으며**, 하나라도 기존 worker가 남아 있으면
   새 assessment-worker를 시작하지 않는다.
8. 이어서 **turn-result-delivery-worker**의 기존 task를 모두 drain한 뒤 새 revision을 기동하고
   `relationship-quest-turn-result-delivery-worker --check`, heartbeat, replica 수를 확인한다.
   claim fencing은 장애 복구를 보호하지만, 호환성이 확인되지 않은 서로 다른 claim SQL을
   rolling으로 함께 실행하는 근거로 사용하지 않는다.
9. catalog, journey, session idempotency, 기존 open run restore를 smoke한다. provider 실호출 smoke는
   별도 승인된 canary에서만 한다.
   챕터당 일반 턴 예산이 10이고, 예산을 다 쓴 run이 스스로 정산하지 않고 `RESOLVING`으로
   남아 `/finalize`를 기다리는지도 함께 확인한다. `/finalize`는 정산만 반환한다 — 종단
   대사가 없으므로 그 호출에서 provider call과 TTS 발송은 0이어야 한다.
10. 5xx, readiness, DB pool, pending/failed assessment·terminal delivery, inline generation,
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
- migration/Admin grant/content job non-zero 또는 기존 run snapshot Aggregate resolve 실패: 즉시 rollout 중단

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
4. `presentation_jobs`와 `turn_outputs` 테이블은 이번 릴리스에서 유지하고, 다음 릴리스에서
   별도 migration 계획으로 drop한다.

## 애플리케이션 rollback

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
4. public API / private Admin API / assessment-worker / turn-result-delivery-worker /
   migrate / Admin grant / content job 일곱 역할이 같은 검증된 safety-capable digest이고,
   구 digest worker가 0이며, operations snapshot에 새 failed job이 없음을 확인한 뒤에만 traffic을
   재개한다.

migration downgrade는 기본 rollback 수단이 아니다. expand/backfill/switch 단계의 schema는 구
image와 호환돼야 한다. destructive contract migration은 구 image가 완전히 제거되고 rollback
window가 끝난 별도 release에서만 한다.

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

현재 schema 복구는 baseline `0001_initial_schema`/head `0005_release_playthrough_writes`와 호환되는 recovery
point만 대상으로 한다. legacy
번호별 migration backup을 current image에 붙이거나 revision row를 바꾸지 않는다. migration
downgrade는 이 경로에서도 rollback 수단이 아니다.

DB 쓰기 자체가 잘못된 경우 traffic/worker를 멈추고 DBA와 복구 시점을 정한 뒤
[chat DB backup/restore](chat-db-backup-restore.md)를 따른다. PITR은 chat DB만 복구하므로 Platform DB와
identity lifecycle 변화가 있었다면 별도 reconcile이 필요하다.
