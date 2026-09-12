# 준비된 명령 중심 실행 구조 설계

선행 문서: [구조 재검토 보고서](/Users/johnhuh619/.codex/worktrees/160d/relationship-quest-chat/docs/reports/2026-09-13-execution-architecture-review.md). 이번 설계는 사용자 피드백을 그대로 재서술하지 않고 현재 코드와 보존 증거의 차이를 반영한다. 실행 기준은 Chat `290c2c82`, API `7a116ab`이며 전체 SHA는 실행 시작 시 기록한다.

## 비교한 방향

| 방향 | 장점 | 비용·한계 | 결정 |
|---|---|---|---|
| 현행 큐를 유지하고 상한·poll만 조정한다. | 변경 범위가 작다. | 자원 수명 혼동과 직렬 배출은 남고, 지연이 다른 단계로 이동할 수 있다. | 단독 해법으로 채택하지 않는다. |
| 기존 durable 상태를 유지하고 준비·claim·실행·관측을 분리한다. | 정확성 증거를 재사용하며 실제 실행 병렬도와 대기를 통제할 수 있다. | claim 경합, control 공정성, 취소 수명을 검증해야 한다. | 채택한다. |
| 외부 broker 또는 per-run actor로 전면 전환한다. | 스케줄링 경계가 명확해질 수 있다. | 새로운 전달·복구·배포 계약이 필요하며 현재 증거로 비용을 정당화하기 어렵다. | 이번 범위에서 제외한다. |

## 목표 구조

```mermaid
flowchart LR
  H[HTTP 요청] --> I[API 영속 접수]
  I --> O[요청의 완료 관측]
  I --> Q[API due 명령]
  Q --> D[짧은 원격 전송]
  D --> C[Chat 영속 명령]
  C --> R[준비 조건과 due 확인]
  R --> E[한 건 claim 후 실행]
  E --> W[생성·평가 대기 상태]
  W --> R
  E --> P[완료 증거 commit]
  P --> A[API inbox와 정산]
  A --> O
  A --> K[별도 ACK]
```

### 1. 접수와 관측

P01 fast path는 유지한다. `/end`는 durable intent를 commit한 뒤 관측하며, 관측에는 DB/실행/HTTP permit을 보유하지 않는다. 요청 소유권 100은 전송·메모리 보호를 위한 현행 상한으로 남는다. 바인딩을 기다린다는 이유로 실제 요청 객체를 제한 밖으로 숨기거나 무제한 대기를 추가하지 않는다.

### 2. Chat의 준비된 명령 실행

현재 readiness 필터와 run/command fencing을 보존한다. 직렬 batch 20건 선점 대신, 기존 lifecycle runner 용량 안에서 각 실행 소비자가 한 건을 claim하고 즉시 수행한다. 서로 다른 run은 겹칠 수 있고 같은 run은 기존 잠금 순서를 유지한다. 실제 DB 서비스 시간이 긴 경우에만 동시 실행이 유효할 수 있으며 CPU가 지배적이면 같은 프로세스 thread 추가가 해법이라고 가정하지 않는다.

control(accept/status/completion claim/ACK)과 execution은 같은 기존 runner의 총 thread 상한을 공유한다. control이 대기하면 다음 반환 슬롯을 control에 먼저 배정하되, control이 연속 유입될 때 execution도 유한 순서 내 배정하는 공정성을 시험한다. 실행 중인 동기 DB 작업을 선점하지 않는다. 새 process, thread 상한 증설, 무제한 executor queue는 사용하지 않는다.

### 3. API의 명령 공정성

call-session 생성과 end 전송을 서로 식별되는 due 집합으로 다루되 기존 총 dispatch 소비자 수를 유지한다. 현재 번갈아 우선 선택하는 구현의 실제 공정성을 먼저 재현한다. 한 종류의 느린 전송이 나머지를 막는 경우에만, 빈 슬롯이 생길 때 대기 종류를 교대로 배정하고 lease를 실행 직전에 얻는 방식으로 바꾼다. call/run별 종료 장벽은 우회하지 않는다. 영속 상태를 별도 새 queue에 복제하지 않는다.

### 4. 자원 수명 단순화

현재 F=11/B=4는 `get_db`를 포함한 연결 격리가 아니다. 따라서 이 구성을 완전한 두 pool처럼 홍보하거나 session 수명 제한을 다시 씌우지 않는다. 요청 범위 세션의 수명은 유지하고, 대화 처리 내부의 짧은 트랜잭션과 worker의 짧은 DB 작업을 명시한다.

권고 초기 구현은 **하나의 물리 pool과 background의 짧은 DB 작업 상한 B=4**로 단순화한다. foreground의 중복 session semaphore는 제거하고 물리 pool/기존 요청 한도가 관리한다. 이는 background가 4개 이상 점유하는 것을 막는 정책이며 foreground/background 양쪽의 최소 연결 보장이나 전체 애플리케이션 격리를 뜻하지 않는다. 모든 background 진입점을 조사하고 예외를 기록한다. 상호 보장을 요구하는 별도 fair connection arbiter는 이번에 만들지 않는다.

DB 크기로 원격 HTTP까지 감싸는 기존 `execution_budget`은 호출자를 전부 조사한 뒤 제거하거나 명확히 작업 수 budget으로 재정의한다. 고정 소비자 수로 이미 제한되는 경로에는 중복 permit을 남기지 않는다. 수명과 보호 자원을 증명할 수 없는 예산은 추가하지 않는다.

## Global Constraints

- Python 3.12와 각 저장소의 잠금 파일·전용 가상환경을 사용한다.
- API 1개, Chat 1개, assessment 프로세스 7개, 기존 pool·thread·HTTP·provider 상한과 DB 총예산 80을 유지한다. 요청 소유권 100을 늘리지 않는다.
- `/end`의 정산 결과 응답과 45초 계약을 유지하며 end100 p95 목표는 3초이다. ACK 완료는 응답의 새 선행 조건으로 만들지 않는다.
- P01 접수·P02 inbox/claim/fencing의 정확성 개선과 원래 정산·cursor·idempotency 계약을 보존한다.
- 네트워크·관측 대기는 DB 점유와 구분한다. 취소가 와도 실제 close/invalidate가 끝나기 전에는 점유 몫을 돌려주지 않는다.
- 이번 요청은 계획 작성이다. 이후 실행자는 R00–R03의 구현·정확성 검토를 모두 끝내고 R04에서만 성능 부하를 실행한다. 작은 결정적 재현과 기존 자료의 오프라인 분석은 앞 단계에서 허용한다.
- 기존 FAIL 증거와 무관한 dirty 파일을 보존한다. 자기 파일만 커밋하고 push·배포는 하지 않는다.

## 보존 계약

공통 계약은 [이전 설계](/Users/johnhuh619/.codex/worktrees/160d/relationship-quest-chat/docs/superpowers/specs/2026-09-12-single-host-execution-design.md)의 보존할 동작 1–8을 그대로 따른다. 새 계획은 이전 P03의 session 수명 분할과 완료되지 않은 P05 clean A/B를 대체한다. 이전 인계는 역사 자료로 남기며 본문을 소급 변경하지 않는다.

추가로 claim 직후 crash, 실행 중 lease 만료, old token 적용, commit 뒤 notify 유실, assessment 도착 후 프로세스 재시작, ACK 중복을 보존한다. cleanup의 반복 취소도 자원 반환을 앞당기지 않는다. 정책 shadow/enforce 의미와 hard limit은 바꾸지 않는다.

## 증거에 따른 변경 경계

R00은 각 stage의 점유·due 나이·실제 claim 시각을 연결하고 소수 동시 명령으로 구조적 head-of-line blocking을 재현한다. R01의 취소 수명 수정은 확정 결함이다. R02 병렬 배출과 R03 공정성 변경은 결정적 재현이 지지하는 범위만 수행한다. 근거가 없으면 계측과 기각 결과를 남기고 R04를 진행한다. 구현 중 부하로 파라미터를 탐색하지 않는다.

end100, mixed workload, 1,000 동시 SSE, 배포 사양 검증은 서로 다른 주장이다. 이번 필수 gate는 앞의 두 가지와 clean A/B이며 뒤의 두 가지는 검증하지 않았다고 명시한다. 목표를 놓치면 FAIL을 기록한다.
