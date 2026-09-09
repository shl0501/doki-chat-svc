# 동시성 재설계 통합 상태

현재는 격리된 로컬 구현과 검증 단계다. 원격 push·배포·Terraform·실제 제공자 요청은 실행하지 않았다. 설정 상한, 실제 동시 SSE, 논리 통화 수와 실제 WebRTC 통화 수를 구분한다. 새 제품 기능 flag는 기본 OFF이며 이 문서는 출시 승인서가 아니다.

| 영역 | 구현 상태 | 확인한 범위 / 남은 검증 |
|---|---|---|
| Chat 실행 수명 C7 / API relay A0 | 통합 | 느린 observer를 생성 owner와 분리. 실제 TCP write 차단·연결 종료 후에도 lease 갱신과 PG 정본 완료. API 양쪽 hop·replica 장애 전체 조합은 별도 검증 필요. |
| Chat C1–C4 | 통합 | DB 대기 상한, scalar control, session heads, 얇은 실행 상태·증분 commit/projector. FREE_CHAT 전체 문맥 유지. |
| Chat C5–C6 | 통합, schema0021 | DB-owned lifecycle/assessment credit, generation/RUN_STATE receipt와 정확한 claim/ACK. 신규 DDL 잠금500ms·statement10초 제한, held-writer 실패 후 재실행 확인. |
| API A1–A3 | 통합, schema069 포함 | 로컬 binding 입장 판정, 멱등 receipt 반영, RUN_STATE와 종료 cursor fence. 첫 pinned terminal binding 오류를 실제 통합 시험에서 발견해 수정. |
| API A4–A5 | `cf572a5` 통합, schema070 | due≤20 복구, lease/backoff/quarantine, 정상 check·history 사전 복구 제거, HTTP/control/combined 역할. Root 독립 검토36개 통과. |
| API A6 / Chat C8 | A6 진행 / C8 통합 | 역할별 선언 예산과 실제 프로세스 설정 일치 검사. 선언된 배치 검증은 분산 실행 제어 또는 실제 배포 수 조회가 아니다. |
| iOS | 별도 frontend 변경 | 복구503와 영구FAILED 처리, 연결 종료·재연결 경합 수정, 최종 관련10개 Simulator 테스트 통과. 실제 음성 재생/대규모 단말 시험은 미검증. |
| 실제 동시 SSE 측정 | 도구 검토 중 | 25–1,000 연결의 단일 프로세스 관측 계획. 짧은 메모리 저장소 시험을 운영 용량으로 승인하지 않는다. |

## 최신 회귀 근거

Chat 통합 회귀: PostgreSQL **540 passed / 5 skipped**(437.27초), non-PG **3,254 passed**(141.74초). PG 실행은 제품 `cccb79eb` 기준으로 시작했고, 실행 중 추가된 변경은 별도 probe·문서·형식 정리다. non-PG 실행 기준은 `ae770079`다. 원본 로그는 `/tmp/rqc-concurrency-pg-final21.log`, `/tmp/rqc-concurrency-nonpg-final21.log`에 있다. 이후 변경에는 영향 범위에 맞는 검증을 추가한다.

API A4/A5 구현자 회귀: **1,207 passed / 87 skipped**, 관련 실제 PG13개 통과. 이 수치는 `cf572a5` checkpoint의 결과이며 이후 A6 결과로 재사용하지 않는다. Root는 A4/A5 코드와36개 별도 focused 테스트를 독립 확인했고, 신규070 DDL 무한 대기 및 완전히 drain한 뒤에도 downgrade를 막는 조건을 지적했다. 두 항목은 checkpoint 전에 실제 PG 테스트와 함께 수정됐다.

## 보존하는 실패와 미검증 범위

- 기존 `normal1000-03`의 논리1,000통화/300active/15TPS 결과: 요청 실패292건·시작 누락32건, **FAIL 유지**.
- durable feed 두 번째 통합 시험: 기능 정합성 통과지만 server-added p95 **351.601ms >250ms**, **전체 FAIL 유지**. 호스트 동시 작업이 있었더라도 실패 결과를 통과로 바꾸지 않는다.
- 작은 로컬 시험의 단일 지연 수치로 개선률이나 운영 상한을 확정하지 않는다.
- 동일 코드/seed 반복, 실제1/2/4프로세스·replica loss/drain, 장기 soak, 실제 음성·외부 제공자 예산은 아직 모두 충족되지 않았다.

세부 근거: [TCP 연결 종료](2026-09-10-inline-tcp-closure.md), [durable feed 통합](2026-09-10-durable-feed-integration.md), [iOS](2026-09-10-ios-stream-contract.md), [음성 경로](2026-09-10-voice-path-contract.md), [배포 설정 읽기](2026-09-10-fleet-configuration-audit.md).
