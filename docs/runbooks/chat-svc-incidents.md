# chat-svc incident runbook

Priority: **P0 release blocker**. 먼저 request ID와 영향 시간대를 확보하고 raw transcript, user ID,
token, provider key, DSN을 incident channel에 복사하지 않는다.

| 증상 | 확인 | 안전한 조치 |
|---|---|---|
| DB down/pool timeout | `/ready`, DB health, connection limit, API×pool 예산 | 신규 traffic 제한, worker 정지, DB 복구. pool을 무작정 늘리지 않음 |
| migration mismatch | DB `alembic_version`, image `alembic heads` | rollout 중지, 맞는 image/migration job 선택. 자동 downgrade 금지 |
| content drift/unresolvable | content verify, release head, immutable hash | publish 중지, 승인된 git revision의 content job 재실행. 행 직접 수정 금지 |
| provider timeout/429 | role/model별 latency·status·quota | concurrency 축소, exponential backoff, circuit/open traffic 제한. 새 idempotency key 발급 금지 |
| final barrier timeout | pending job/oldest age, worker health | proposal 재전송 대신 같은 `clientActionId` 재시도, worker 원인 복구 |
| stuck RUNNING job | `lease_expires_at`, worker heartbeat/log | lease 만료 뒤 정상 claim 회수. DB status 강제 변경은 승인된 절차로만 |
| FAILED assessment | attempts/error code/run Aggregate snapshot | 재현 가능한 config 복구 후 선택 재queue. settlement 행 수동 생성 금지 |
| identity rejection | Platform header rewrite, token version, clock/rollout | browser header를 신뢰하지 않음. Platform/chat secret을 원자적으로 rotate |
| SSE disconnect | proxy buffering/compression/timeouts, request ID | committed run GET 후 reconcile, 같은 `clientMessageId`로 retry |

## 공통 대응

1. 영향 범위(user 수가 아닌 request/run hash, endpoint, release)를 확정한다.
2. 쓰기 확대를 막는다. DB 문제면 worker를 먼저 멈추고 API write traffic을 제한한다.
3. `/live`와 `/ready`를 구분한다. live 성공/ready 실패는 dependency 문제다.
4. 최근 image digest, migration revision, content release, provider config 변경을 대조한다.
5. 데이터 삭제/강제 status 변경보다 idempotent retry, lease recovery, 이전 image rollback을 우선한다.
6. 복구 후 journey/session replay, transcript, settlement uniqueness, outbox backlog를 검증한다.

DB 손상이 의심되면 즉시 [backup/restore runbook](chat-db-backup-restore.md)으로 전환한다. 배포 직후
장애면 [deploy/rollback runbook](chat-svc-deploy-rollback.md)의 중단 기준과 rollback 순서를 따른다.
