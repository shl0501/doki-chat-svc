# chat-svc deploy and rollback runbook

Priority: **P0 release blocker**. 이 절차와 DB 복구 절차를 검증하지 않은 image는 운영에 배포하지 않는다.

다섯 프로세스 역할(API, assessment worker, generation worker, migrate, content)은 항상 같은
image digest를 쓴다.

## 배포 전

1. backend test, PG contract, image build, Compose smoke, restore smoke가 모두 green인지 확인한다.
2. git SHA image를 push하고 immutable digest를 배포 기록에 남긴다. API / assessment-worker /
   generation-worker / migrate / content job 모두 같은 digest다.
3. managed PostgreSQL PITR 상태와 최근 복구 성공 시각을 확인하고 migration 직전 manual recovery
   point 또는 custom-format backup을 만든다.
4. runtime, migration, content credential이 서로 분리됐는지 확인한다.
5. 현재/목표 Alembic revision, content release head, API / assessment / generation replica,
   DB pool 예산, generation `K`(`RQC_GENERATION_MAX_IN_FLIGHT`)를 기록한다. 권장:
   generation replica=2, K=8 → 동시 생성 ≈ 16. K를 올리려면 풀(≥ K+2)과
   generation 상자(기본 2 CPU / 1G / pids 256)를 같이 올린다.

## 순서

1. singleton `chat-migrate` job으로 `alembic upgrade head`를 실행한다.
2. migration 성공 뒤 같은 digest의 content job에서 `publish && verify`를 실행한다.
3. `/ready` 성공을 조건으로 chat-api를 점진 rollout한다.
4. API가 안정된 뒤 **assessment-worker**(`chat-worker`)를 rollout한다. SIGTERM 후 현재 batch를
   끝낼 drain 시간(`stop_grace_period` 90s)을 받는다.
5. 이어서 **generation-worker**(`chat-generation-worker`)를 rollout한다. 역시 SIGTERM drain
   시간 90s를 받아 in-flight job을 정리한다. 용량은 `replica × K`다.
6. catalog, journey, session idempotency, 기존 open run restore를 smoke한다. provider 실호출 smoke는
   별도 승인된 canary에서만 한다.
7. 5xx, readiness, DB pool, pending/failed assessment·generation, provider 429를 관찰하고 배포를
   종료한다.

## 중단 기준

- migration/content job non-zero
- 새 API `/ready` 실패
- error ratio 또는 DB pool timeout 급증
- assessment 또는 generation oldest pending가 허용 시간을 초과
- 기존 run/content pin을 resolve하지 못함

실패 job을 무한 재시작하지 않는다. 원인과 DB 상태를 확인한 뒤 동일 digest/job을 명시적으로 다시
실행한다. publish는 멱등이지만 immutable revision 충돌은 데이터 손상 신호이므로 우회하지 않는다.

## 애플리케이션 rollback

이전의 검증된 image digest로 API를 먼저, assessment-worker를 다음에, generation-worker를 그
다음에 되돌린다. 다섯 역할 모두 같은 digest로 맞춘다. migration downgrade는 기본 rollback 수단이
아니다. expand/backfill/switch 단계의 schema는 구 image와 호환돼야 한다. destructive contract
migration은 구 image가 완전히 제거되고 rollback window가 끝난 별도 release에서만 한다.

DB 쓰기 자체가 잘못된 경우 traffic/worker를 멈추고 DBA와 복구 시점을 정한 뒤
[chat DB backup/restore](chat-db-backup-restore.md)를 따른다. PITR은 chat DB만 복구하므로 Platform DB와
identity lifecycle 변화가 있었다면 별도 reconcile이 필요하다.

