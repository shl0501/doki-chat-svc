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

## `0012` backup의 위치

`0013_binary_chapter_outcome` 이전(`0012_prompt_frame_kind`)에 뜬 backup은 옛 3값
`runtime.settlements` 스키마(`hold_reason`, `outcome IN ('PASS','HOLD','FAIL')`)를
담고 있다. 이것은 **구 릴리스로 통째로 되돌아갈 때 쓰는 선택적 아티팩트**이고,
복원하려면 그 시점 image digest와 같은 content tree가 함께 있어야 한다.

`0012` backup을 `0013` 애플리케이션에 붙이지 않는다. 현재 앱은
`runtime.settlements.failure_reason`과 `outcome IN ('PASS','FAIL')`를 전제하고,
`0013` migration은 비어 있지 않은 `runtime.settlements`에서 즉시 실패한다.
따라서 `0012` backup은 현재 릴리스의 복구 경로가 아니다 — 현재 릴리스의 복구는
`0013` 이후 recovery point로 하는 PITR이다.

## 복구 검증

다음을 원본 backup 시점의 manifest와 비교한다.

- `alembic_version.version_num`이 배포 image가 지원하는 revision인지
- `content.content_release_head`와 release/definition/pointer 행
- `runtime.quest_playthroughs`의 ACTIVE/COMPLETED 수
- chapter runs, run pins, dialogue turns, assessments, settlements 수와 대표 run transcript
- assessment jobs의 status별 수, RUNNING lease 만료 여부
- 사용자 A/B ownership, journey 카드 상태, open session resume

복원 직후에는 API/worker를 붙이기 전에 content `verify`를 실행한다. backup 시점 image가 없으면
content pin을 해석할 수 없을 수 있으므로 image digest와 DB recovery point를 한 배포 기록에 보관한다.

자동 로컬 실증은 다음 명령이다. 새 `rqc_restore` DB를 만들고 image의 Alembic head, content release
head, runtime 핵심 table count, open-run pin count를 확인한다. 복원 DB를 대상으로 content
`verify`를 실행하고, 모든 run pin이 해당 immutable release definition으로 해석되는지 검사한 뒤
`(run_id, slot, kind, revision)` 정렬 결과의 SHA-256 fingerprint를 원본과 비교한다. 마지막에는 전용
Compose project/volume만 제거한다.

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
