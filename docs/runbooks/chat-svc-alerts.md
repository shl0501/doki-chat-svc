# chat-svc limited-beta alert response runbook

이 문서는 invite-only, adults-only text/API limited beta의 초기 threshold와 첫 대응을 고정한다.
threshold는 `rqc-ops-event-v1` structured event와 내부
`GET /internal/operations`의 `rqc-operations-v1` snapshot만 집계한다. 사용자/캐릭터 발화,
prompt, credential, DSN은 조회하거나 alert label에 넣지 않는다. `requestId`, `runId`, `jobId`는
조사 correlation에만 쓰고 집계 dimension으로 쓰지 않는다.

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

응답은 `generation`/`assessment` 각각의 `pending`, `failed`, `oldestPendingSeconds`와
`migrationHead`, `contentReleaseId`, `observedAt`만 담는다. queue row 목록을 추가 조회해 alert를
구현하지 않는다.

## threshold → response matrix

| 조건 (정확한 초기 threshold) | 심각도 | 관측 source | 확인 query/request | 즉시 containment | rollback 기준 | 복구/배포 절 |
|---|---|---|---|---|---|---|
| readiness가 2분 동안 실패 | rollout stop | `/ready` probe와 `http.request.completed` (`route=/ready`, `statusClass=5xx`) | 같은 digest의 각 API replica에 private network로 `GET /ready`; 2분 window와 `NOT_READY` 응답만 기록하고 내부 exception/credential은 기록하지 않는다 | rollout과 새 traffic 전환을 즉시 멈추고 migrate/content job, DB, content head, provider credential 설정을 확인한다 | 새 digest replica가 의존성 수정 뒤에도 ready로 돌아오지 않거나 이전 digest replica만 ready면 rollback | [배포 중단 기준](chat-svc-deploy-rollback.md#정확한-rollout-중단-기준), [애플리케이션 rollback](chat-svc-deploy-rollback.md#애플리케이션-rollback) |
| API 5xx가 5분 동안 5% 초과, 요청 20건 이상 | urgent | `http.request.completed`; `role=api`, templated `route`, `statusClass` | 5분 동안 전체 완료 event를 분모, `statusClass=5xx`를 분자로 다시 집계하고 표본이 20건 이상인지 확인한다 | rollout을 멈추고 beta gateway에서 새 요청을 제한한다. 특정 route/digest와 DB/provider 실패 class를 correlation한다 | 새 digest에서 threshold가 시작됐고 traffic 제한 또는 의존성 복구 뒤에도 threshold 아래로 내려가지 않으면 rollback | [배포 중단 기준](chat-svc-deploy-rollback.md#정확한-rollout-중단-기준), [애플리케이션 rollback](chat-svc-deploy-rollback.md#애플리케이션-rollback) |
| generation `oldestPendingSeconds`가 120초를 5분 동안 초과 | urgent | `/internal/operations`의 `generation.oldestPendingSeconds`, `pending`, `failed`; `worker.heartbeat role=generation` | 5분 동안 snapshot을 반복해 age가 계속 120초 초과인지, generation heartbeat와 replica/in-flight가 있는지 확인한다 | 새 message admission/rollout을 멈추고 generation worker, DB pool, provider 상태를 복구한다. job을 수동 rewrite하거나 중복 claim하지 않는다 | 새 digest에서만 적체가 재현되고 정상 worker/DB/provider 용량을 복구해도 threshold가 지속되면 rollback | [worker 전환](chat-svc-deploy-rollback.md#순서-일반-추가-배포), [배포 중단 기준](chat-svc-deploy-rollback.md#정확한-rollout-중단-기준) |
| assessment `oldestPendingSeconds`가 300초를 5분 동안 초과 | warning | `/internal/operations`의 `assessment.oldestPendingSeconds`, `pending`, `failed`; `worker.heartbeat role=assessment` | 5분 동안 snapshot을 반복하고 assessment heartbeat/replica 및 provider failure event를 확인한다 | rollout 확대를 멈추고 assessment worker를 복구한다. assessment barrier가 필요한 finalize를 정상이라고 간주하지 않는다 | 새 digest에서만 적체가 생기고 worker/DB/provider 복구 뒤에도 threshold가 지속되면 rollback | [worker 전환](chat-svc-deploy-rollback.md#순서-일반-추가-배포), [배포 중단 기준](chat-svc-deploy-rollback.md#정확한-rollout-중단-기준) |
| worker heartbeat가 2분 동안 없음 | urgent | `worker.heartbeat`의 `role=generation|assessment`, deployment replica 상태 | 기대 replica별 마지막 heartbeat가 2분 이내인지 확인하고 process health 및 drain/zero-replica 전환 상태와 대조한다 | 해당 역할의 새 claim과 rollout을 멈추고 동일 digest worker를 정상 교체한다. 구/신 assessment worker를 겹치지 않는다 | 현재 digest worker가 같은 설정에서 heartbeat를 회복하지 못하거나 crash loop이면 rollback | [worker 전환](chat-svc-deploy-rollback.md#순서-일반-추가-배포), [애플리케이션 rollback](chat-svc-deploy-rollback.md#애플리케이션-rollback) |
| provider operation timeout/429/5xx가 5분 동안 10% 초과, operation 10건 이상 | urgent | `provider.completed`와 `provider.failed`; 실패는 `failureKind=timeout|rate_limited|provider_5xx` | 5분의 `provider.completed + provider.failed` operation을 분모로 재집계하고 실패 class 합이 10% 초과이며 operation이 10건 이상인지 확인한다. 이는 raw transport-call metric이 아니며 bounded repair attempt는 별도로 세지 않는다 | rollout과 새 beta 요청을 멈추고 provider quota/status, timeout, worker concurrency를 확인한다. retry/call budget을 늘리지 않는다 | 새 digest/config에서만 threshold가 발생하면 rollback; provider 자체 장애면 이전 image로도 해결되지 않으므로 traffic을 제한한 채 provider 복구를 기다린다 | [배포 중단 기준](chat-svc-deploy-rollback.md#정확한-rollout-중단-기준), [애플리케이션 rollback](chat-svc-deploy-rollback.md#애플리케이션-rollback) |
| terminal-failed job이 새로 1건 발생 | warning | snapshot의 `generation.failed`/`assessment.failed` 증가와 `generation.failed`/`assessment.failed` event | 직전 snapshot과 현재 snapshot의 failed count를 비교하고 같은 window의 redacted failure event `role`, `failureKind`를 확인한다 | rollout 확대를 멈추고 affected role의 claim/lease/provider/DB 상태를 조사한다. 실패 row를 지워서 green으로 만들지 않는다 | 새 digest가 terminal failure를 만들었거나 같은 failure class가 반복되면 rollback | [배포 중단 기준](chat-svc-deploy-rollback.md#정확한-rollout-중단-기준), DB 손상 의심 시 [PITR 전환](chat-db-backup-restore.md#pitr-전환) |
| 15분 동안 output safety block 3건, 또는 output의 2% 초과 | human review | `safety.decision` (`direction=output`, `action=BLOCK`, `policyRevision`, `reasonCode`)와 `generation.completed` | 15분 동안 output BLOCK 수를 세고, 같은 window의 `generation.completed`를 output 분모로 사용한다. 원문은 조회·로그하지 않는다 | beta 확대를 멈추고 reason code/policy revision 분포를 사람이 검토한다. safe boundary 응답과 text-only 상태를 확인한다 | block 자체는 guard 동작이므로 자동 rollback하지 않는다. unsafe body 노출, fallback 실패, 또는 새 정책 regression이 확인된 경우에만 safety를 유지하는 이전 검증 digest로 rollback한다 | [generated-output safety 첫 rollout fence](chat-svc-deploy-rollback.md#generated-output-safety-첫-rollout-fence), [애플리케이션 rollback](chat-svc-deploy-rollback.md#애플리케이션-rollback) |

## 종료와 증거

incident/rollout record에는 threshold window, image digest, event schema/snapshot schema, bounded count,
containment, 판정자, recovery 시각만 남긴다. user text, generated text, raw provider body, token, DSN,
unbounded job 목록은 붙이지 않는다. DB 상태가 잘못됐다고 판단하면 traffic과 두 worker를 멈춘 뒤
[backup/restore runbook](chat-db-backup-restore.md)을 따른다.
