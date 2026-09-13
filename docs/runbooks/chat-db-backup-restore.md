# chat DB backup and restore runbook

Priority: **P0 release blocker**. Platform DB는 이 backup의 대상이 아니다.

## 정책

운영은 managed PostgreSQL PITR을 활성화하고 RPO/RTO, WAL 보존, 암호화, 접근권한, 분기 복구를
정기적으로 시험한다. migration 전에는 recovery point를 만들고, 장기 보관이 필요하면
`pg_dump --format=custom --no-owner --no-privileges`를 추가한다. backup URI와 credential을 로그나
저장소에 넣지 않는다.

production beta 배포에는 배포일 기준 **30일 이내**에 실제 managed PostgreSQL에서 성공한 분기
복구 증거가 필요하다. 운영자는 [PITR 증거 템플릿](chat-svc-pitr-evidence.md)을 채우고 접근 통제된
배포 기록에 링크한다. 또한 매 migration 직전에 provider recovery point 또는 아래 custom-format
backup을 별도로 만들어 식별자만 배포 기록에 남긴다. 둘 중 하나라도 없으면 배포하지 않는다.

로컬 예시:

```bash
pg_dump "$RQC_DATABASE_URL" --format=custom --no-owner --no-privileges --file chat.dump
createdb "$RQC_RESTORE_DATABASE_URL"
pg_restore --dbname "$RQC_RESTORE_DATABASE_URL" --exit-on-error --no-owner --no-privileges chat.dump
```

원본 DB 위에 restore하지 않는다. 새 임시 DB/instance에 복원한 후 검증하고 application DSN을
명시적으로 전환한다.

## 현재 baseline과 backup 호환성

현재 image는 squashed Alembic baseline `0001_initial_schema`와 그 위 head `0022_deferred_lifecycle_capacity`만 지원한다. 번호별 legacy
migration을 현재 DB에 이어 적용하거나, 과거 backup의 Alembic revision row만 바꾸는 호환 경로는
없다. 현재 복구 경로는 같은 Aggregate schema를 사용한 recovery point/PITR과 동일 image digest다.
그보다 오래된 backup이 필요하면 current image에 연결하지 말고 별도의 historical system으로
격리해 보존한다.

`0013_session_aliases`의 `runtime.session_run_aliases`는 응답이 유실된 session 요청을 원래
run에 다시 연결하는 복구 데이터다. run과 alias를 같은 recovery point에서 함께 복원하고,
alias를 지원하는 image로 forward recovery한다. 과거에 기록되지 않은 resume key를 현재
active run이나 생성 시각으로 추측해 backfill하지 않는다. creator key는 `chapter_runs.id`로
직접 찾을 수 있지만, 과거 resume key의 반환 run이 불명확하면 요청을 격리하고 확정된 기록으로
복구 범위를 정한다. schema downgrade로 alias를 삭제하지 않는다.

## 복구 검증

다음을 원본 backup 시점의 배포 기록과 비교한다.

- `alembic_version.version_num`이 배포 image가 지원하는 revision인지
- immutable `content.character_versions`, `content.chapter_versions`,
  `content.generation_profile_versions`
- release의 `content.release_characters`·`content.release_chapters` membership과
  `content.content_release_head`
- `runtime.chapter_runs`의 소유자·캐릭터·status별 수
- `runtime.session_run_aliases`의 행 수와 요청 ID별 원래 run ID가 backup 시점과 같은지
- chapter runs, `runtime.run_content_snapshots`, dialogue turns, assessments, settlements 수와 대표
  run transcript
- open run마다 정확히 한 snapshot이 존재하는지. 아래 read-only 결과
  `open_runs_without_snapshot`은 반드시 `0`이어야 한다.
- assessment jobs의 status별 수, RUNNING lease 만료 여부
- 사용자 A/B ownership, journey 카드 상태, open session resume
- alias를 가진 session key를 재시도했을 때 원래 run이 닫혔거나 새 run이 있어도 원래 run을
  반환하는지

복원 직후에는 API/worker를 붙이기 전에 content `verify`를 실행한다. backup 시점 image가 없으면
content pin을 해석할 수 없을 수 있으므로 image digest와 DB recovery point를 한 배포 기록에 보관한다.

자동 로컬 실증은 다음 명령이다. 새 `rqc_restore` DB를 만들고 image의 Alembic
`0022_deferred_lifecycle_capacity` head(baseline `0001_initial_schema`), immutable Aggregate version과 release membership/head, runtime 핵심
table count를 확인한다. 복원 DB를 대상으로 content `verify`를 실행하고, 모든 open run이 완전한
`runtime.run_content_snapshots`를 갖는지 검사한다. source/restore snapshot의 canonical SHA-256
fingerprint를 비교하고 `open_runs_without_snapshot=0`일 때만 성공한다. 마지막에는 전용 Compose
project/volume만 제거한다.

smoke는 backup 전에 서로 다른 두 session key로 같은 finite run을 재개한다. 복원된 alias가
하나 이상인지 확인하고 source/restore의 요청 ID·run ID·생성 시각을 정렬한 SHA-256 fingerprint를
비교하므로, 행 수가 같아도 연결 대상이 바뀌면 실패한다. 이 script는 복원 DB에 API를 띄워
session key를 재시도하지 않으므로, 위의 종료된 run 재시도 검증은 별도로 수행한다.

복구 대상의 grant도 확인한다. 기존 runtime 테이블 DML grant와 migration owner의 default
privilege를 적용한 뒤 실제 runtime login으로 alias SELECT/INSERT가 성공해야 하며,
content/Admin login으로는 두 작업 모두 거부되어야 한다. 이 검증에는 alias 전용 grant를
추가하지 않는다.

```bash
./scripts/chat_restore_smoke.sh
```

이 명령은 custom-format 논리 backup의 로컬 복원 경로만 실증한다. managed provider의 WAL 보존,
요청 시각 분기 복구, 실제 RPO/RTO를 시험하거나 대신하지 않으며, 그 결과를 production PITR
증거라고 기록해서는 안 된다.

## PITR 전환

1. Platform→chat traffic과 worker를 정지한다.
2. 장애 직전 안전 시각으로 새 DB instance를 분기 복구한다.
3. 읽기 전용으로 위 검증을 수행한다.
4. runtime/content/migration credential을 최소 권한으로 새 DB에 발급한다.
5. 동일 image digest로 migration compatibility, content verify, `/ready`를 확인한다.
6. canary traffic 후 전체 전환한다. 이전 DB는 보존 정책까지 read-only로 격리한다.
