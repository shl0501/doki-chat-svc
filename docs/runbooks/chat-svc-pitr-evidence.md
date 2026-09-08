# chat-svc managed PostgreSQL PITR 증거

이 문서는 operator가 실제 managed PostgreSQL의 point-in-time recovery를 수행한 뒤 채우는 증거
템플릿이다. application이 생성하는 상태나 자동화 workflow가 아니며, 로컬
`scripts/chat_restore_smoke.sh` 결과만으로 이 문서를 성공 처리하지 않는다.

production beta 배포 승인에는 배포일 기준 30일 이내에 완료된 성공 기록이 필요하다. provider
console/API의 복구 작업과 관측 자료는 접근 통제된 외부 시스템에 보관하고 여기에는 credential,
DSN, backup URI, token 또는 고객 데이터를 붙이지 않는다.

## 실행 정보

- 환경 / cluster: `<required; non-secret environment and managed cluster identifier>`
- PITR enabled 상태: `<required; enabled/disabled and provider observation timestamp>`
- 보존 기간: `<required; duration>`
- 요청 recovery timestamp: `<required; timestamp with timezone>`
- 복구 시작: `<required; timestamp with timezone>`
- 복구 종료: `<required; timestamp with timezone>`
- 관측 RPO: `<required; duration and last recovered transaction/event evidence>`
- 관측 RTO: `<required; duration from recovery start to verified readiness>`
- operator: `<required; accountable person or team identity>`
- evidence link: `<required; access-controlled provider/deploy evidence URL or record ID>`

## 복구 검증

- recovered migration head: `<required; alembic revision>`
- recovered content release ID: `<required; content.content_release_head.release_id>`
- `python -m scripts.db_ops.content_release verify` 읽기 전용 복구 검증 결과: `<required; command result and driftCount>`
- run snapshot fingerprint 결과: `<required; source hash, recovered hash, and match/mismatch>`
- `open_runs_without_snapshot`: `<required; must be 0>`
- unresolved Aggregate snapshot membership 수: `<required; must be 0>`
- 검증 image digest / git SHA: `<required; immutable image identity>`
- 판정: `<PASS or FAIL>`

## 배포 연결

- 대상 production beta 배포: `<required; deploy record ID>`
- 증거 완료일: `<required; YYYY-MM-DD>`
- migration 직전 recovery point / backup ID: `<required; identifier only, no URI or secret>`
- 승인자와 승인 시각: `<required; identity and timestamp with timezone>`

`FAIL`, disabled PITR, 누락 필드, 30일을 넘긴 증거, 또는 migration 직전 recovery point/backup이
없는 경우 production beta를 승인하지 않는다. 장애나 provider 제약으로 실행하지 못했으면 이유를
성공 증거로 대체하지 말고 `FAIL`로 남긴다.
