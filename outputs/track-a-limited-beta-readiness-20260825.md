# Track A limited-beta readiness evidence — 2026-08-25 (0015 재실행)

## Decision

**RELEASE BLOCKED — not deployable.** 판정은 2026-08-24 아티팩트와 동일하다. 이 문서의 목적은
repository 측 증거의 기준을 현행 head `0015_admin_control_plane`으로 현행화하는 것이다.
2026-08-24 증거는 head `0014_assessment_lease_fencing` 기준이라 admin control plane 병합 후의
릴리스 커밋을 대변하지 못했다. 외부/operator 증거는 여전히 전부 ABSENT이며, green repository는
managed PITR, production gateway 정책, 실 provider canary, deployed load, immutable image를
대신 증명하지 않는다.

## Source identity

- 기준 커밋: `d1820214c55db12c104acd62e1079c94626cb5b6`
  (`chore(authoring): preserve moon-haewon integration generator scripts`)
- 워킹트리 상태: 이 재실행 사이클의 미커밋 변경 2건 포함 —
  `pyproject.toml` ruff `extend-exclude`에 `_workspace` 추가(게이트 복구),
  `README.md` 배포 판정 절 2026-08-25 갱신. 둘 다 서빙 코드·콘텐츠 정본 `data/` 무변경.
- migration head: `0015_admin_control_plane` (0014 대비 admin control plane DDL 추가)
- 활성 콘텐츠 pointer: 한서윤 quest-v7 / 왕다경 quest-v8 / 문해원 quest-v1 (3캐릭터 ACTIVE)
- provider 호출: **0** (전 과정 결정론, 실 LLM/TTS/VOD 호출 없음)
- immutable release image digest: `not built` (restore smoke의 disposable 로컬 태그는
  릴리스 이미지 증거가 아니다)

## Repository-verified evidence (2026-08-25 실행)

| Command | Result | 관측 값 |
|---|---|---|
| `uv run ruff check .` | PASS | `All checks passed!` (`_workspace` exclude 적용 후 전체 트리) |
| `scripts/gate_serving.sh` | PASS | deterministic canary 38 passed + 서빙 1,879 passed / 257 skipped(비-PG 기대 skip), exit 0 |
| `scripts/gate_evaluation.sh` | PASS | 885 passed; `evaluation lane: OK` |
| `scripts/gate_all.sh` | PASS | 서빙 + 평가 레인 전체, exit 0 |
| `scripts/gate_postgres.sh` | PASS | disposable DB `rqc_test_b03059af8018` 생성·삭제; migrate → publish → verify → `pytest -m pg` 263 passed, 1,911 deselected, **PostgreSQL skip 0** |
| `scripts/chat_restore_smoke.sh` | PASS | 아래 restore 결과; exit 0 |

주의: 24일 아티팩트의 서빙 1,313/평가 904 대비 수치 변화는 그 사이 병합된
han-seoyun r6 후보·moon-haewon 편입·admin control plane 테스트 증감이며, 알려진 실패를
필터한 것이 아니다.

### Restore result

- Alembic head: `0015_admin_control_plane`
- Restored content release ID: `release-05f86c65fed648d4b2f8fcc7cfd8c7b1`
- `relationship-quest-content verify`: PASS, `driftCount=0`
- playthroughs / runs / open-run pins: 1 / 1 / 13
- turns / assessment jobs / settlements: 0 / 0 / 0
- source pin fingerprint:
  `8825573cf7b11b7356eb97a034b5416ba65665c992fc044c8d3c756de074fc5b`
- restore pin fingerprint:
  `8825573cf7b11b7356eb97a034b5416ba65665c992fc044c8d3c756de074fc5b`
- fingerprint result: **MATCH**

이것은 repository의 로컬 custom-format logical restore 계약 증명이다. managed PostgreSQL
WAL/PITR, branch restore, RPO, RTO 증거가 아니다.

## External/operator evidence gaps (변동 없음 — 전부 ABSENT)

| Required evidence | Status |
|---|---|
| Managed PostgreSQL PITR drill (30일 이내) | ABSENT — release blocker |
| Pre-migration managed recovery point / verified backup | ABSENT — release blocker |
| 성인 invite·인증·rate limit·trusted-header-stripping gateway 정책 | ABSENT — release blocker |
| `/internal/operations` private 노출 정책 | ABSENT — release blocker |
| Provider tracing 원문 미보존 정책 | ABSENT — release blocker |
| Bounded 실 provider canary | NOT RUN — 승인·credential 없음, provider-call 0 |
| Deterministic 20-run deployed load smoke | NOT RUN — disposable deployed 환경 없음 |
| Clean-commit immutable image + 일곱 역할 digest 일치 | NOT BUILT |
| Vendor alert 수집·paging 배선 | ABSENT — deployment platform 작업 |

## 08-24 대비 달라진 것

1. 증거 기준 head가 `0014` → `0015_admin_control_plane`. admin control plane migration을
   포함한 빈 DB 기동 순서(migrate → grant + publish → `/ready`)가 이 head에서 재검증됐다.
2. 로스터가 3캐릭터(문해원 `MOON_*` 포함)인 상태의 publish/verify/restore가 검증됐다.
3. 왕다경 첫 만남 `meetingContexts`는 저작·런타임 모두 해소되어 더 이상 blocker가 아니다
   (README 2026-08-25 판정 절 참조).
4. 잔여 캐릭터 품질 blocker: 왕다경 r2 병합 후 라이브의 축 약화 반복 재현 미완,
   문해원 정본 트리 반복 라이브·Golden 부재, 한서윤 r6 후보 pointer 전환 결정 대기.
   live provider 사이클은 호출 예산 확인 후 별도 진행한다.

## Release handoff

deployable로 바꾸려면: 위 operator 증거를 전부 첨부하고, 두 deployed worker가 0인 상태에서
명시 승인 하에 실 provider canary를 돌리고, disposable deployed 환경에서 20-run load smoke를
실행하고, clean commit에서 immutable image 하나를 빌드해 일곱 역할 digest 일치를 기록한 뒤,
그 릴리스 커밋에서 `scripts/gate_all.sh`와 `scripts/gate_postgres.sh`(PG skip 0)를 재실행한다.
절차는 [chat-svc-deploy-rollback.md](../docs/runbooks/chat-svc-deploy-rollback.md),
[chat-db-backup-restore.md](../docs/runbooks/chat-db-backup-restore.md),
[chat-svc-alerts.md](../docs/runbooks/chat-svc-alerts.md),
PITR 증거 템플릿은 [chat-svc-pitr-evidence.md](../docs/runbooks/chat-svc-pitr-evidence.md)를 따른다.
