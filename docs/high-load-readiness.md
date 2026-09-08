# Chat 고부하 개선과 검증 범위

이 문서는 2026-09-09 로컬 구현 후보를 설명한다. 원격 배포 또는 실제 provider 계정의 용량을 확인한 문서가 아니다. 최종 시험 결과는 별도 집계 보고서로 연결한다.

## 요청과 작업의 수명

```text
iOS POST/SSE
  → API: 통화별 고정 session 의도 저장 → 제한된 runner가 Chat session 생성·연결
  → Chat: 소유자 확인 → 유한 생성 슬롯 → DB admission/attempt 접수
  → inline provider 생성 → 본문·terminal·평가 작업을 DB에 확정
  → API: 정본 이력 참조 반영 → 클라이언트 완료 응답

평가 worker: 유한 claim → provider 평가 → 원본 결과 저장
projector: 연속 원본 결과 반영 → cursor 이동 → admission credit 반환
API runner: 일반 상태 확인 또는 명시적 종료·정산 처리
```

생성은 계속 inline으로 실행한다. 평가 결과 반영과 정산에는 영속 작업 행과 유한 실행기를 사용한다. generation worker 및 퇴역한 terminal delivery worker는 다시 실행하지 않는다.

## 이번에 고친 문제

| 이전 문제 | 수정한 동작 | 부하가 늘 때의 효과 |
|---|---|---|
| 정상 평가 대기가 실패 재시도 횟수에 섞이고 다음 발화까지 기다리게 함 | 정상 확인과 필수 종료·정산 장벽을 분리하고 총 claim 횟수와 연속 실패 횟수를 별도 저장 | 정상 진행 중인 통화가 장애 backoff와 긴 관찰 대기에 들어가는 일을 막음 |
| session 생성 응답 유실이나 API 재시작 때 다른 run을 만들 수 있음 | 외부 요청 전에 고정 키와 요청 본문을 DB에 저장하고 기존 제한된 runner가 같은 요청을 회수 | 재시도·재시작에도 같은 통화를 같은 run으로 연결 |
| 같은 session 키의 동시 요청이 이전 run 종료와 신규 생성을 따로 수행 | owner별 advisory lock 아래 키 재확인, 이전 FREE run 종료, 계보·신규 run·content pin을 한 트랜잭션으로 확정 | 중복 run, 불필요한 종료, 중간 실패의 부분 반영을 막음 |
| 새 키로 기존 유한 run을 재개한 뒤 응답이 유실되면, 종료 후 재시도가 다른 run을 만들 수 있음 | 재개한 요청 키와 실제 run의 연결도 같은 트랜잭션에서 저장하고 이후 상태와 관계없이 재사용 | API가 저장한 생성 의도를 회수할 때 통화 대상이 바뀌지 않음 |
| 첫 오프닝 요청이 종료 처리보다 늦게 도착하면 닫힌 run에 READY 결과를 새로 만들 수 있음 | run 잠금 안에서 첫 오프닝 접수를 ACTIVE 상태로 제한하고 이미 확정된 READY는 재생 | 종료 후 이력 복구가 미접수라고 판단한 요청이 뒤늦게 새 결과를 남기지 않음 |
| FREE_CHAT 종료가 유한 챕터의 정산을 기다림 | 고정된 FREE 계약과 실제 close, 이력 반영을 확인한 뒤 무정산 종료를 확정 | 평가 작업 없이 완료 `200` 계약을 유지 |
| 연결 취소 후 provider나 DB 결과가 불확실한데 슬롯을 먼저 반환할 수 있음 | 실제 SDK 종료와 정확한 attempt의 DB 결과가 확인될 때까지 작업 소유권과 슬롯을 유지 | 보이지 않는 실행이 누적돼 동시 실행 한도를 넘는 일을 막음 |
| DB 접수 commit 후 응답 오류를 미접수로 판단할 수 있음 | commit 전 기록한 정확한 receipt로 접수 여부를 확인하고 불확실한 동안 정리 소유권 유지 | 늦은 commit을 놓치거나 다른 재시도 attempt를 실패 처리하지 않음 |
| 생성 직전 전체 run 복원과 API run 조회가 중복 | Chat은 소유자만 짧게 조회하고 실제 생성 복원은 한 번 수행. API는 고정 identity를 재사용하며 최신 상태·identity 검사는 유지 | 불필요한 DB 연결 점유·객체 복원·내부 HTTP 호출 감소 |

외부 HTTP/provider 응답을 기다리는 동안 DB 트랜잭션을 유지하지 않는다. API의 동일 pair 잠금 재사용은 같은 바깥 트랜잭션 안에서만 유효하고 commit·rollback 뒤에는 다시 획득한다. savepoint에서 얻은 잠금을 바깥 트랜잭션의 획득 증거로 저장하지 않는다.

## 로컬 실행 예산

모델 지연은 생성 0.5초, 평가 1초, clip 0.1초인 합성 fixture다. 평가 polling 간격 0.25초를 포함하고 목표 이용률 70%로 슬롯을 계산한다. 100명이 각각 15초마다 발화하는 6.667턴/초에는 평가 슬롯 12개와 생성 슬롯 8개를 할당한다.

| 자원 | high-100 할당 |
|---|---:|
| Chat inline 생성 / provider 동시 실행 | 8 / 8 |
| 평가 worker | 3개 프로세스 × 4슬롯 |
| API provider 동시 실행 | 4 |
| provider fleet 총 동시 실행 할당 | 24 |
| Chat DB pool + overflow | 6 + 2 |
| 평가 worker당 DB pool + overflow | 6 + 0 |
| API DB pool + overflow | 5 + 10 |
| 관리 여유 포함 총 DB 연결 할당 | 49, 시험 예산 80 이내 |
| 정상 미완료 평가 credit | 전체 200 / 회원당 10 |
| 과부하 시험 credit | 전체 24 / 회원당 4 |
| 관찰 프로세스별 / fleet RSS 상한 | 512 MiB / 4 GiB |

슬롯을 늘리면 DB 연결, provider 동시 실행·RPM·TPM의 전체 할당도 함께 계산해야 한다. 이 표의 provider quota는 합성 수치다. 운영 quota 확인 gate에서는 통과할 수 없다. 1,000명은 단순히 이 설정을 복사하는 대상이 아니며 실제 도착률과 provider 지연, replica 수를 다시 계산하고 검증해야 한다.

## 전환과 복구

API 확장 migration `063`, `064`와 Chat `0010 → 0011 → 0012 → 0013_session_aliases`의 적용 여부를 확인한다. `0013`은 재개 키의 연결을 저장하는 확장 테이블을 추가한다. 기록되지 않은 과거 키는 추측해서 채우지 않는다. 신규 통화 유입을 멈추고 기존 통화·실행 작업을 drain한 뒤 Chat과 API를 조합해 전환한다. 고정 session 키를 모르는 구 API와 새 API에 같은 통화를 번갈아 보내지 않는다.

구 assessment worker의 신규 claim을 중지하고 실행 작업을 drain한 뒤, 모든 구 replica와 process가 실제로 0개임을 확인한다. 이 확인 후 새 worker를 시작한다. 구·신 worker가 겹치는 rolling update는 지원하지 않는다. 원본 결과가 아직 반영되지 않았다면 호환 API와 새 projector를 유지한다. 새로운 session/end 상태를 모르는 구 API로 단순 rollback하지 않는다.

최종 코드, migration 상태, 시험 결과, CI 변경안을 구체적으로 준비한 후 원격 push·CI·dev 배포 직전에 사용자 확인을 한 번 받는다. 이 로컬 구현으로 원격 변경까지 승인받았다고 간주하지 않는다.
