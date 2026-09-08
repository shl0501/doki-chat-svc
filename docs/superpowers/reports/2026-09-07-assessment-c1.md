# 평가 실행기 확장성 개선 — C1과 P0 일부

기준은 `main@3e80844`이며, 현재 작업 checkout에서 구현했다. 기존 writer·종료 처리 변경을 포함한 기준으로 진행했고 모델·프롬프트·관계 규칙·iOS 계약은 변경하지 않았다. migration이나 원격 배포는 없다.

## 바뀐 실행 구조

기존 worker는 여러 작업을 먼저 claim하고 run별 그룹을 모두 처리할 때까지 다음 배치를 시작하지 않았다. 느린 평가 하나가 남아 있으면 다른 슬롯이 비어도 재사용하지 못했다. claim한 뒤 실행을 기다리는 작업은 그동안 lease가 소모됐으며, heartbeat 로그와 별개로 assessment lease를 연장하는 기능도 없었다.

새 scheduler는 프로세스 수명 동안 하나의 supervisor를 유지하고 **빈 슬롯만큼 claim**한다. 완료된 슬롯에는 다음 작업을 채운다. 기본 실행 상한 K=4는 유지했다. `batch_size`는 한 번의 claim 상한이고, `run_once`에서는 총 처리 상한이다.

같은 run의 평가 추론은 병렬로 실행한다. 실제 입력 컴파일 테스트로, 앞선 평가 값과 완료 순서를 바꿔도 고정된 전사의 일반 writer·assessor 입력이 동일함을 확인했다. 결과 반영만 프로세스 안에서 run별로 직렬화하며 잠금을 얻은 뒤 최신 상태를 읽는다. 이 잠금은 사용자가 없으면 제거되므로 과거 run 수에 비례해 쌓이지 않는다. 프로세스 간 충돌은 기존 DB CAS와 순서 반영 로직으로 처리한다.

## 자원과 소유권

| 자원 | 이번 변경의 상한과 수명 |
|---|---|
| 평가 실행 슬롯 | 프로세스당 K개. SDK 호출과 결과 처리·lease 작업이 실제로 종료될 때 반환한다. |
| 동기 평가 executor | 최대 K개 스레드. 모델 호출을 포함한 작업을 실행한다. |
| lease executor | 최대 K개 스레드. 모델 호출과 별개로 기간의 1/3마다 갱신한다. |
| claim·통계 executor | 최대 1개 스레드. DB 조회가 모델 executor를 점유하지 않는다. |
| 로컬 projection 잠금 | 실행 중인 run만 보관한다. 모델 호출 중에는 잡지 않는다. |
| DB engine·pool | 기존 공유 풀을 사용한다. 별도 DB 풀을 추가하지 않았다. 현재 설정 검사의 K+2는 최소값이며 fleet 용량 보장이 아니다. |

갱신은 동일한 `RUNNING` claim version과 살아 있는 lease에만 허용한다. PostgreSQL의 `now()`는 트랜잭션 시작 시각에 고정되므로, **작업 행 잠금을 얻은 뒤 `clock_timestamp()`로 만료를 검사**한다. 갱신·실패 기록·결과 저장 모두 이 경계를 검증했다.

유효한 소유자가 작업 행 잠금을 얻은 뒤 시작한 결과 저장은, 기존 계약대로 결과·관계 상태·DONE을 한 트랜잭션으로 마친다. 이때 잠금은 끝까지 유지되므로 복구 worker가 중간에 소유자를 바꿀 수 없다. 따라서 잠금 획득 전 만료된 요청은 거절하고, 이미 검증된 원자적 저장을 벽시계 만료만으로 버리지는 않는다.

대기 코루틴 취소나 SIGTERM은 새 claim을 중단한다. 이미 실행 중인 Python SDK 스레드가 취소됐다고 간주하지 않으며, 실행과 lease 갱신을 함께 유지한다. 강제 종료 기한은 프로세스 감독자가 집행한다. 현재 Compose의 유예는 90초이고, 강제 종료 후에는 DB lease 만료와 재검색으로 복구한다. 별도 실행 환경의 종료 유예는 배포 시 확인해야 한다.

## 계측

| 이벤트·필드 | 의미 |
|---|---|
| `assessment.claimed.count` | 이번 DB claim에서 받은 작업 수. 실제 모델 호출 수와 다르다. |
| `assessment.started.jobAgeMs` | 최초 작업 생성부터 claim까지의 전체 나이. 이전 실행·재시도 대기까지 포함하며 순수 ready queue 대기 시간이 아니다. |
| `provider.completed.latencyMs` | 실제 assessor 호출 구간의 시간. |
| `assessment.completed.loadLatencyMs` | 최초 run 로딩 시간. |
| `assessment.completed.persistLatencyMs` | 로컬 projection 잠금 대기, 최신 상태 조회, CAS 재시도와 원자적 저장을 포함한 결과 반영 시간. |
| `assessment.completed.projectionLagTurns` | 이 결과를 반영한 스냅샷의 확정 턴 수와 연속 반영 cursor 차이. |
| `worker.heartbeat.inFlight` | 실행 슬롯을 점유하는 미완료 작업 수. |
| `worker.heartbeat.providerInFlight` | 현재 assessor 호출 내부에 있는 실제 작업 수. |
| `assessment.lease_lost` | 갱신 소유권을 잃은 뒤 늦은 결과·실패 기록을 중단한 작업. |

DB pool wait, 가장 오래 막힌 cursor의 나이, fleet별 provider 총량은 아직 계측하지 않았다. P0 전체를 완료한 것으로 보지 않는다.

## 검증 결과

- 전체 비 PostgreSQL 테스트: **2,637 passed**, 기존 Starlette deprecation 경고 1개.
- PostgreSQL 전체 gate: **267 passed**, skip 0개, 144.95초. gate가 일회용 `rqc_test_*` DB를 만들고 migration·콘텐츠 fixture 발행·검증·회귀 테스트 후 삭제했다. 검증 전용 PostgreSQL 컨테이너도 정리했다.
- 잠금 대기 중 만료되는 갱신·실패·결과 저장, 유효한 잠금을 이미 얻은 원자적 저장, 서로 다른 프로세스의 stale claim과 역순 결과 반영을 검증한다.
- 독립 코드 리뷰에서 발견한 로컬 CAS 경합과 DB 시각 판정 문제를 수정했다.
- `ruff check src tests scripts`와 `git diff --check`가 통과했다. 전체 작업 폴더의 `ruff check .`에는 기존 untracked `outputs/chat-svc-internal-audit-20260907` 재현 스크립트의 11개 오류가 있어 그대로 보존했다.

가짜 모델과 메모리 저장소로 수행한 로컬 부하 결과는 다음과 같다. 작업 수는 동시 통화 수를 뜻하지 않는다.

| 작업 수 / 독립 run 수 | 완료 | 설정 K / 실제 호출 최대 | 긴 작업 중 빈 슬롯 재사용 |
|---|---:|---:|---|
| 100 / 100 | 100 | 4 / 4 | 확인 |
| 1,000 / 1,000 | 1,000 | 4 / 4 | 확인 |

JSON: [100개 작업](2026-09-07-assessment-c1/local-100-k4.json), [1,000개 작업](2026-09-07-assessment-c1/local-1000-k4.json).

재현 명령은 `python scripts/assessment_capacity_probe.py --jobs 100 --max-in-flight 4`다. 이 수치는 스케줄러와 메모리 저장소의 동작 검증이며, 거의 즉시 응답하는 가짜 모델의 처리량을 실제 모델 처리량으로 해석하면 안 된다.

## 다음 범위

C2에서는 평가 결과 저장과 순서 반영을 durable하게 분리한다. 현재는 DB 결과 저장 실패나 여러 worker의 CAS 재시도 소진 시 모델을 다시 호출할 수 있다. 이후 C3의 실패 복구·provider 총량, C4의 전체 admission 예산을 진행한다. 기존 run별 미완료 평가 3개 정책은 이번에 변경하지 않았다.

실제 100명 동시 통화 및 1,000명 확장 검증에는 P0의 나머지 자원 계측, API·voice·gateway 개선, 실제 provider quota와 지연, 재시작·장시간 부하 시험이 필요하다. 이번 결과로 제품의 지원 인원을 선언하지 않는다.
