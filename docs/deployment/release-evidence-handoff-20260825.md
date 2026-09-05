# 배포 팀 핸드오프 — production beta 잔여 증거 체크리스트 (2026-08-25)

링크된 2026-08-25 readiness 출력은 pre-Aggregate historical snapshot이라 현재 release green
증거로 사용할 수 없다. 현재 배포 후보에서 `0001_initial_schema` baseline/head
`0005_release_playthrough_writes`, 5캐릭터 UID release membership,
PG skip 0, restore snapshot fingerprint MATCH와 `open_runs_without_snapshot=0`을 다시 기록해야 한다.
아래 항목은 **repository 밖에서만 만들 수 있는 증거**이며,
하나라도 비면 판정은 RELEASE BLOCKED로 유지된다. 없는 증거를 PASS로 간주하지 않는다.

## 체크리스트 (소유: 배포/SRE/플랫폼)

| # | 증거 | 완료 기준 | 기록 위치 |
|---|---|---|---|
| 1 | Managed PostgreSQL PITR drill | 배포일 기준 30일 이내 성공 기록. RPO/RTO 관측 포함 | [`docs/runbooks/chat-svc-pitr-evidence.md`](../runbooks/chat-svc-pitr-evidence.md) 템플릿의 required 필드 전부 |
| 2 | Migration 직전 recovery point | provider backup/recovery-point ID (URI·secret 제외) | 같은 템플릿 "배포 연결" 절 |
| 3 | Gateway 정책 | invite된 18세 이상 사용자 인증, rate limit, trusted header(`X-User-Id`/`X-RQC-Internal-Token`) stripping 설정 증적 | 배포 기록 + 정책 config proof |
| 4 | `/internal/operations` 노출 정책 | private network 한정 + internal auth 확인 증적 | 배포 기록 |
| 5 | Provider tracing 정책 | 프로덕션 응답 원문 미보존 설정 증적 | provider/operator 정책 문서 |
| 6 | Immutable release image | clean commit에서 빌드한 단일 digest, 일곱 운영 역할/잡 digest 일치. API generation은 inline | 배포 기록 (digest + git SHA) |
| 7 | 실 provider canary | 명시 승인 후, 두 deployed worker가 0인 상태에서 bounded 실행. 호출 수·drain 타이밍 기록 | 배포 기록. 절차는 [`chat-svc-deploy-rollback.md`](../runbooks/chat-svc-deploy-rollback.md) |
| 8 | Deployed load smoke | disposable deployed 환경의 deterministic 20-run 타이밍 | 배포 기록 |
| 9 | Alert 배선 | Slack/PagerDuty/Prometheus 등 수집·paging 연결. threshold는 [`chat-svc-alerts.md`](../runbooks/chat-svc-alerts.md) | deployment platform 기록 |

## 실행 순서 제안

1. 릴리스 커밋 확정 → #6 이미지 빌드 → 그 커밋에서 `scripts/gate_all.sh` +
   `scripts/gate_postgres.sh`(PG skip 0) 재실행 기록
2. 환경 준비: #3 #4 #5 #9 (정책·배선 — 코드 배포 전 병렬 가능)
3. DB: #1 #2 (PITR drill은 30일 유효창이므로 릴리스 일정에 맞춰 실행)
4. 배포 리허설: migrate → grant + publish → `/ready` → #8 load smoke → #7 canary

canary 한 줄(README 배포 판정 절과 동일): 같은 digest로 migrate → grant + publish →
`/ready` 뒤 list response에서 canonical UUID를 얻어 세션 1턴 → `/finalize`한다. Slug를 UUID path에
넣지 않는다.

```bash
CHARACTER_UID="$(curl --fail --silent "$CHAT_BASE_URL/v1/characters?limit=20" \
  | jq -er '.items[] | select(.characterSlug == "wang-dagyeong") | .characterUid' \
  | head -n 1)"
test -n "$CHARACTER_UID"
curl --fail --silent "$CHAT_BASE_URL/v1/characters/$CHARACTER_UID"
```

`RQC_TEXT_ONLY_BETA=true` 필수, 실 TTS/media는 기대하지 말 것.

## 완료 후

9건이 모이면 readiness 아티팩트를 개정해 Decision을 갱신한다. repository 게이트가
green이어도 이 문서의 ABSENT가 남아 있으면 production beta를 승인하지 않는다.
