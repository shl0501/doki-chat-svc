# 단일 호스트 실행 구조 개선 설계

작성일: 2026-09-12. 이 문서는 실행 계획의 공통 계약이다. 사용자가 승인한 방향을 구체화하며, 특정 모델의 능력이나 성능 개선을 보장하지 않는다.

## 판단과 증거

현행 구조에서 정상 요청의 여러 DB 세션, 완료 처리의 중복 후보 선택과 광범위한 wake, foreground/background 자원 공유를 우선 개선한다. Chat 잠금 경합은 별도로 검증한다. 서비스 전체 재작성, 마이크로서비스 분할, 캐시로 권한 검증 생략은 범위 밖이다.

[기존 결과](/Users/johnhuh619/.codex/worktrees/160d/relationship-quest-chat/docs/reports/2026-09-12-completion-progress-results.md)와 [추가 집계](/Users/johnhuh619/.codex/worktrees/160d/relationship-quest-chat/docs/reports/2026-09-12-current-capacity-audit.json)를 읽는다. 추가 집계는 원인 확정 보고서가 아니다.

| 관측 | 이전 → 현행 | 해석의 한계 |
|---|---|---|
| API 진입→provider 시작 p95 | 417.337 → 7,229.872ms | 동일 요청의 시각을 연결한 결과지만, 내부 단계별 원인은 아직 분리되지 않았다. |
| provider 실행 p95 | 약 513 → 536ms | 모델 실행 시간만으로 수초 증가를 설명하기 어렵다. |
| Chat DB lock 대기 세션 평균 | 0.58 → 5.14 | 5초 간격 표본이며 특정 잠금이 원인임을 증명하지 않는다. |
| API idle-in-transaction 평균 | 5.34 → 11.03 | 트랜잭션 점유를 조사할 근거이며 네트워크를 트랜잭션 안에서 기다렸다는 증거는 아니다. |
| 정상 메시지 | 3,937/3,937 → 3,956/4,295 성공 | 현행 339건 실패를 지연 통계에서 숨기면 안 된다. |
| 동시 종료 100건 p95 | 11.577 → 7.306초 | 개선됐지만 3초 목표는 실패했다. 과거 baseline은 완전한 clean A/B가 아니다. |

성공 요청만의 p95는 실패율과 함께 제시한다. 과거 두 시험은 같은 설정이지만 종료 속도에 따라 요청 구성이 달랐다. DB의 `now()` 시각은 commit 관측 시각이 아니다. macOS `ps %cpu`는 감쇠 평균이며 전체 호스트 포화의 증거가 아니다.

## 실행 기준

| 저장소 | 작업 위치 | 동결한 시작점 |
|---|---|---|
| Chat | `/Users/johnhuh619/.codex/worktrees/160d/relationship-quest-chat` | `556363ff4f0556c4ac5bf0d069e0a05f5258e7af` |
| API | `/private/tmp/rqc-completion-progress-api-20260912` | `3e6249a8d5f0ea157c5d205037d2cc0fc4b3c984` |

Chat 측정 당시 소스는 `cddfe56e3a50914dc5dec4ae605c8cad8e0ee8a0`이며 시작점과 소스 차이를 확인한다. 이들은 로컬 기준이며 운영 배포 상태라고 주장하지 않는다. `/private/tmp` 작업 트리가 사라졌으면 같은 저장소에서 해당 SHA로 `codex/` worktree를 복원하고 두 경로를 인계 기록에 갱신한다. 다른 main checkout으로 조용히 대체하지 않는다.

API의 `AGENTS.md`, `llmwiki/index.md`, ADR-0006, ADR-0008/0009, CONTRACT-0001, ADR-0020과 `docs/api-capacity.md`를 먼저 읽는다. 스키마 변경이 필요하면 ADR-0003과 ERD 갱신 규칙을 추가 적용한다. 과거 계획을 처음부터 재실행하지 않는다. `completion-progress` 구현은 보존하고, 과거 `lifecycle-lane-contention`의 DB 전체 크기만으로 실행 예산을 정하는 설계는 P03이 대체한다. 기존 문서의 claim 1건·정상 deferral 원격 release 설명은 현행 claim 최대 20건·로컬 inbox 유지와 다르므로 관련 구현 작업에서 갱신한다.

## Global Constraints

- Python 3.12와 각 저장소의 잠금 파일을 사용한다. 공용 가상환경을 변경하지 않는다.
- API 1개, Chat 1개, assessment worker 7개와 기존 DB 연결 총예산 80을 유지한다. 프로세스·레플리카·요청 소유권 상한을 늘려 통과시키지 않는다.
- `/end`는 정산 결과를 반환하는 동기 계약과 45초 상한을 유지한다. 목표 p95는 3초 이하이다.
- 승인·중복 방지·시도 번호·lease/version fencing·정산·ACK의 영속성을 보존한다. 네트워크 대기 동안 DB 트랜잭션을 유지하지 않는다.
- 구현 중에는 단위·통합·결정적 동시성 시험만 수행한다. 모든 구현과 검토를 끝낸 뒤 P05에서만 성능 부하를 실행한다.
- 관련 없는 변경과 과거 증거를 보존한다. 자기 파일만 stage하며 push·배포는 포함하지 않는다.

## 반드시 보존할 동작

1. 정상 접수에서 회원·캐릭터·call/run 소유권과 활성 상태, 종료 장벽, 메시지 fingerprint와 client id를 검증한다. API 접수 뒤 Chat에서 close와 경쟁할 수 있으므로 Chat의 실행 시점 검증도 보존한다.
2. 공개 accepted 응답은 generation identity를 API DB에 commit한 뒤에만 노출한다. 불확실한 전송은 기존 재조회·재시도 규칙으로 복구하며 새 attempt를 임의로 만들지 않는다.
3. Completion의 `runState`는 저장된 RUN_STATE 증거 그대로다. event id, digest, version, 시각을 재생성하지 않는다. 누락 필드에 대한 구버전 호환성을 보존한다.
4. `result.cutoff <= usedTurns`, `result.assessedThrough <= snapshot.assessedThrough <= usedTurns`를 유지한다. CLOSED의 nullable cutoff와 결과 이후 진전된 snapshot을 허용한다. 누락된 턴이나 cursor를 건너뛰지 않는다.
5. 완료 inbox는 commit한 뒤 처리한다. 원격 claim token 갱신은 로컬 lease를 훔치지 않는다. settlement·digest·ACK intent는 원자적으로 기록하고 payload는 SQL NULL로 정리한다.
6. readiness 검사와 durable due 갱신은 같은 pair lock 아래 수행한다. notify는 commit 뒤 원래 session factory를 기준으로 한다. 알림 유실과 프로세스 재시작은 주기적 복구로 회복한다.
7. 이벤트 ACK는 정확한 token/schema/digest의 저장된 적용 증거가 있을 때만 한다. 적용과 ACK의 분리, 고정 task 수, bounded batch, 취소 시 DB 작업 drain을 보존한다.
8. Chat completion bundle의 384KiB/최대 20건 제한과 event lease 비점유를 유지한다. 로컬 wake의 bounded drain과 다른 프로세스용 fallback poll을 보존한다.

## 시험 환경과 실패 처리

각 저장소에서 `uv sync --locked --python 3.12`를 실행하고 자기 `.venv/bin/python`을 사용한다. 실제 PG 시험은 기존 `pg_clean` fixture 및 API `FINALIZATION_TEST_DATABASE_URL` 계약을 사용한다. Chat은 `tests/support/postgres.py`의 `RQC_DATABASE_URL`과 `RQC_PG_TEST_DATABASE`가 같은 `rqc_test_*` DB를 가리켜야 한다. fixture가 요구하는 주소와 DB 이름 검증을 먼저 읽고 저장소의 기존 PG 시험 실행 절차로 전용 loopback 일회용 DB를 준비한다. API와 Chat은 별도 일회용 DB를 사용한다. DSN·원시 로그·대화 내용·dump는 보고서나 git에 넣지 않는다. 기존 개발 DB를 초기화하지 않는다.

API 이전 전체 시험은 1,652건 통과했고 이후 수정은 109건의 관련 시험으로 검증됐다. Chat 이전 전체 시험에는 기준점에서도 재현되는 12건 실패가 있었다. 이 숫자를 현재 결과로 재사용하지 않는다. 동일한 환경과 기준 SHA에서 재현한 실패만 기존 실패로 분류한다. 새 실패는 해결하고 PG skip은 미검증으로 기록한다.

## 실행자에게 맡기는 결정과 제한

실행 대상은 사용자가 지정한 Opus 5 max이다. 모델 능력을 추측해서 작업을 생략하지 않는다. 작업별 입력·출력·검증을 고정하고 필요한 코드만 읽도록 분리한다. 함수 추출과 내부 타입은 제안 계약을 만족하도록 조정할 수 있지만, 공개 HTTP 계약·영속 의미·용량 증설·지연 목표 변경은 이 계획의 재량 범위가 아니다. 구현 중 발견한 사실로 세부 설계를 수정할 때에는 근거와 후속 영향까지 문서에 기록한다.

P00부터 P04까지는 구현 및 정확성 검증, P05는 최종 성능 검증이다. 실패한 성능 결과도 완결된 검증 산출물이지만 성능 목표 달성을 뜻하지 않는다.
