# chat-svc limited-beta alert response runbook

이 문서는 invite-only, adults-only text/API limited beta의 초기 threshold와 첫 대응을 고정한다.
threshold는 `rqc-ops-event-v1` structured event와 내부
`GET /internal/operations`의 `rqc-operations-v1` snapshot만 집계한다. 사용자/캐릭터 발화,
prompt, credential, DSN은 조회하거나 alert label에 넣지 않는다. `requestId`, `runId`, `jobId`는
조사 correlation에만 쓰고 집계 dimension으로 쓰지 않는다.

현재 production generation은 chat-api가 inline으로 수행한다. 배포된 background worker는
assessment-worker와 turn-result-delivery-worker이며 generation-worker는 production alert 대상이
아닌 rollback compatibility 경로다.

Slack, PagerDuty, Prometheus, Datadog 수집·paging·dashboard 배선은 deployment-platform 작업이다.
이 저장소는 vendor 설정이나 monitoring platform을 만들지 않으며, 아래 threshold와 response가
배선의 정본이다.

## 관측 요청

operations snapshot은 public/end-user route가 아니다. private operations network에서만 호출하고
`X-RQC-Internal-Token`을 요구한다. Platform public gateway는 이 route를 외부에 노출하지 않고,
요청에 synthetic `X-User-Id`를 붙이지 않는다.

```bash
curl --fail --silent \
  -H "X-RQC-Internal-Token: $RQC_INTERNAL_AUTH_TOKEN" \
  https://chat-svc.internal/internal/operations
```

응답은 `generation`/`assessment` 각각의 `pending`, `failed`, `oldestPendingSeconds`,
`migrationHead`, `contentReleaseId`, `observedAt`와 `draftStreaming.transport`,
`draftStreaming.listenerReady`, `draftStreaming.notificationQueueUsage`를 담는다. queue row 목록이나
draft body를 추가 조회해 alert를 구현하지 않는다.

`assessmentBacklogDepth`는 공개 assessed cursor 뒤에 남은 작업을 센다. 원본 결과를 저장한
`DONE` 작업도 상태 반영 전에는 포함하므로, inference pending이 0이라는 이유만으로 평가가
완료됐다고 판단하지 않는다. `FAILED` gap도 포함하지만, 상태 반영을 취소한 `ABANDONED` run은
제외한다. 취소 과정에서 남은 terminal failure는 별도 `assessment.failed`에 계속 표시된다.

## threshold → response matrix

| 조건 (정확한 초기 threshold) | 심각도 | 관측 source | 확인 query/request | 즉시 containment | rollback 기준 | 복구/배포 절 |
|---|---|---|---|---|---|---|
| readiness가 2분 동안 실패 | rollout stop | `/ready` probe와 `http.request.completed` (`route=/ready`, `statusClass=5xx`) | 같은 digest의 각 API replica에 private network로 `GET /ready`; 2분 window와 `NOT_READY` 응답만 기록하고 내부 exception/credential은 기록하지 않는다 | rollout과 새 traffic 전환을 즉시 멈추고 DB 연결, Alembic `0001_initial_schema` baseline/head `0009_assessment_projection`, current `content_release_head`, nonempty `release_characters`/`release_chapters` membership을 확인한다. provider credential은 `/ready`가 아니라 worker dependency check가 담당한다 | 새 digest replica가 DB/baseline/head/membership 수정 뒤에도 ready로 돌아오지 않거나 이전 digest replica만 ready면 rollback | [배포 중단 기준](chat-svc-deploy-rollback.md#정확한-rollout-중단-기준), [애플리케이션 rollback](chat-svc-deploy-rollback.md#애플리케이션-rollback) |
| `draftStreaming.listenerReady=false`가 2분 지속 | warning | `/internal/operations`의 `draftStreaming.listenerReady` | 각 API replica의 listener 연결·재연결과 PostgreSQL 상태를 확인하고 listener failure 원문이나 DSN은 기록하지 않는다 | 신규 `POST /messages:stream` admission을 중단하고 기존 `POST /messages`와 `GET /events`는 유지한다 | listener가 복구되지 않거나 durable GET까지 영향을 받으면 rollout을 멈추고 애플리케이션 rollback을 검토한다 | [draft streaming rollout](chat-svc-deploy-rollback.md#draft-streaming-rollout-and-rollback) |
| `draftStreaming.notificationQueueUsage >= 0.25`가 5분 지속 | warning | `/internal/operations`의 `draftStreaming.notificationQueueUsage` | API/worker replica 수, PostgreSQL notification queue, 장기 transaction을 조사하고 usage를 5분 window로 확인한다 | draft stream rollout을 중단하고 API/worker replica와 장기 transaction을 조사한다. draft row INSERT나 queue bypass를 추가하지 않는다 | usage가 낮아지지 않거나 final durable event까지 지연되면 traffic 제한 또는 Redis Pub/Sub 이관을 검토한다 | [draft streaming rollout](chat-svc-deploy-rollback.md#draft-streaming-rollout-and-rollback) |
| `draftStreaming.notificationQueueUsage >= 0.50`가 2분 지속 | urgent | `/internal/operations`의 `draftStreaming.notificationQueueUsage` | PostgreSQL notification queue와 API/worker replica, 장기 transaction을 즉시 확인한다 | 신규 draft stream rollout을 중단하고 traffic 제한 또는 Redis Pub/Sub 이관을 검토한다. 기존 POST/GET durable 경로는 유지한다 | durable final이 영향을 받거나 usage가 회복되지 않으면 rollback을 진행한다 | [draft streaming rollout](chat-svc-deploy-rollback.md#draft-streaming-rollout-and-rollback) |
| `generation.draft.stream_gap`가 5분에 3건 이상 | warning | `generation.draft.stream_gap` structured event와 `draftStreaming` snapshot | `reasonCode`가 `QUEUE_OVERFLOW`인지 `LISTENER_DISCONNECTED`인지 구분하고 queue usage와 listener reconnect를 함께 확인한다 | affected draft stream은 final 대기로 두고 draft rollout 확대를 멈춘다. durable `GET /events`는 계속 제공한다 | queue overflow가 capacity 조정 뒤에도 지속되거나 listener reconnect가 반복되면 rollback/Redis Pub/Sub 검토 | [draft streaming rollout](chat-svc-deploy-rollback.md#draft-streaming-rollout-and-rollback) |
| API 5xx가 5분 동안 5% 초과, 요청 20건 이상 | urgent | `http.request.completed`; `role=api`, templated `route`, `statusClass` | 5분 동안 전체 완료 event를 분모, `statusClass=5xx`를 분자로 다시 집계하고 표본이 20건 이상인지 확인한다 | rollout을 멈추고 beta gateway에서 새 요청을 제한한다. 특정 route/digest와 DB/provider 실패 class를 correlation한다 | 새 digest에서 threshold가 시작됐고 traffic 제한 또는 의존성 복구 뒤에도 threshold 아래로 내려가지 않으면 rollback | [배포 중단 기준](chat-svc-deploy-rollback.md#정확한-rollout-중단-기준), [애플리케이션 rollback](chat-svc-deploy-rollback.md#애플리케이션-rollback) |
| generation `oldestPendingSeconds`가 120초를 5분 동안 초과 | urgent | `/internal/operations`의 `generation.oldestPendingSeconds`, `pending`, `failed`; `http.request.completed role=api` | 5분 동안 snapshot을 반복해 age가 계속 120초 초과인지, inline chat-api replica/in-flight와 provider failure event를 확인한다 | 새 message admission/rollout을 멈추고 inline chat-api, DB pool, provider 상태를 복구한다. job을 수동 rewrite하거나 중복 claim하지 않는다 | 새 digest에서만 적체가 재현되고 정상 API/DB/provider 용량을 복구해도 threshold가 지속되면 rollback | [worker 전환](chat-svc-deploy-rollback.md#순서-일반-추가-배포), [배포 중단 기준](chat-svc-deploy-rollback.md#정확한-rollout-중단-기준) |
| assessment `oldestPendingSeconds`가 300초를 5분 동안 초과 | warning | `/internal/operations`의 `assessment.oldestPendingSeconds`, `pending`, `failed`; `worker.heartbeat role=assessment` | 5분 동안 snapshot을 반복하고 assessment heartbeat/replica 및 provider failure event를 확인한다 | rollout 확대를 멈추고 assessment worker를 복구한다. assessment barrier가 필요한 finalize를 정상이라고 간주하지 않는다 | 새 digest에서만 적체가 생기고 worker/DB/provider 복구 뒤에도 threshold가 지속되면 rollback | [worker 전환](chat-svc-deploy-rollback.md#순서-일반-추가-배포), [배포 중단 기준](chat-svc-deploy-rollback.md#정확한-rollout-중단-기준) |
| assessment worker heartbeat가 2분 동안 없음 | urgent | `worker.heartbeat`의 `role=assessment`, deployment replica 상태 | 기대 assessment replica별 마지막 heartbeat가 2분 이내인지 확인하고 process health 및 drain/zero-replica 전환 상태와 대조한다 | assessment의 새 claim과 rollout을 멈추고 동일 digest worker를 정상 교체한다. 구/신 assessment worker를 겹치지 않는다 | 현재 digest worker가 같은 설정에서 heartbeat를 회복하지 못하거나 crash loop이면 rollback | [worker 전환](chat-svc-deploy-rollback.md#순서-일반-추가-배포), [애플리케이션 rollback](chat-svc-deploy-rollback.md#애플리케이션-rollback) |
| provider operation timeout/429/5xx가 5분 동안 10% 초과, operation 10건 이상 | urgent | `provider.completed`와 `provider.failed`; 실패는 `failureKind=timeout|rate_limited|provider_5xx` | 5분의 `provider.completed + provider.failed` operation을 분모로 재집계하고 실패 class 합이 10% 초과이며 operation이 10건 이상인지 확인한다. 이는 raw transport-call metric이 아니며 bounded repair attempt는 별도로 세지 않는다 | rollout과 새 beta 요청을 멈추고 provider quota/status, timeout, worker concurrency를 확인한다. retry/call budget을 늘리지 않는다 | 새 digest/config에서만 threshold가 발생하면 rollback; provider 자체 장애면 이전 image로도 해결되지 않으므로 traffic을 제한한 채 provider 복구를 기다린다 | [배포 중단 기준](chat-svc-deploy-rollback.md#정확한-rollout-중단-기준), [애플리케이션 rollback](chat-svc-deploy-rollback.md#애플리케이션-rollback) |
| terminal-failed job이 새로 1건 발생 | warning | snapshot의 `generation.failed`/`assessment.failed` 증가와 `generation.failed`/`assessment.failed` event | 직전 snapshot과 현재 snapshot의 failed count를 비교하고 같은 window의 redacted failure event `role`, `failureKind`를 확인한다 | rollout 확대를 멈추고 affected role의 claim/lease/provider/DB 상태를 조사한다. 실패 row를 지워서 green으로 만들지 않는다 | 새 digest가 terminal failure를 만들었거나 같은 failure class가 반복되면 rollback | [배포 중단 기준](chat-svc-deploy-rollback.md#정확한-rollout-중단-기준), DB 손상 의심 시 [PITR 전환](chat-db-backup-restore.md#pitr-전환) |
| 15분 동안 output safety block 3건, 또는 output의 2% 초과 | human review | `safety.decision` (`direction=output`, `action=BLOCK`, `policyRevision`, `reasonCode`)와 `generation.completed` | 15분 동안 output BLOCK 수를 세고, 같은 window의 `generation.completed`를 output 분모로 사용한다. 원문은 조회·로그하지 않는다 | beta 확대를 멈추고 reason code/policy revision 분포를 사람이 검토한다. safe boundary 응답과 text-only 상태를 확인한다 | block 자체는 guard 동작이므로 자동 rollback하지 않는다. unsafe body 노출, fallback 실패, 또는 새 정책 regression이 확인된 경우에만 safety를 유지하는 이전 검증 digest로 rollback한다 | [generated-output safety 첫 rollout fence](chat-svc-deploy-rollback.md#legacy-generation-worker-rollback-compatibility-generated-output-safety-첫-rollout-fence), [애플리케이션 rollback](chat-svc-deploy-rollback.md#애플리케이션-rollback) |

## 종료와 증거

incident/rollout record에는 threshold window, image digest, event schema/snapshot schema, bounded count,
containment, 판정자, recovery 시각만 남긴다. user text, generated text, raw provider body, token, DSN,
unbounded job 목록은 붙이지 않는다. DB 상태가 잘못됐다고 판단하면 traffic과 배포된 두 worker
(assessment, turn-result-delivery)를 멈춘 뒤
[backup/restore runbook](chat-db-backup-restore.md)을 따른다.
