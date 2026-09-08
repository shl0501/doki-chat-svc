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
| 프로세스 전역 `AppContext.runs`가 완료된 `RunRecord`를 계속 보존 | 요청이 소유한 `RunHandle`에는 필요한 projection만 두고, 기존 계보는 반복 조회로 다시 구성하며 완료 뒤 전역 참조를 남기지 않는 후보 수정을 적용해야 함 | 장시간 통화 수에 따라 Python 객체가 무한히 늘어나는 경로를 제거 |
| Chat이 과부하를 알렸는데 API가 일반 502로 바꾸고 재시도 시간을 제거 | 실제 Chat 오류 envelope의 알려진 필드만 검증하고 공개 코드·재시도 시간을 전달 | 클라이언트가 용량 거절과 일반 장애를 구분하고 같은 요청으로 재시도 가능 |

## 과부하 시험에서 확인한 추가 보완 범위

`overload100-0013-01`은 초당 20턴으로 600개 요청을 시작했으며, 338개가 성공하고 262개가 API의 오류 변환 때문에 예상하지 않은 502를 받았다. 정상 부하로 복귀한 뒤에는 45개 요청이 모두 성공했고 100개 통화가 종료됐다. 자원 한도와 최종 정합성 검사는 통과했지만, 과부하 응답 계약이 실패했으므로 이 시험은 실패로 보존한다.

같은 시험에서 결과가 없는 generation을 조회한 404 응답이 7,778개 발생했다. 코드를 검토하니 가장 오래된 미완료 참조 32개만 반복 선택하므로, 오래된 미접수 요청들이 뒤에 있는 정상 완료 결과의 복구를 계속 막을 수 있었다. 미완료 참조가 32개를 넘으면 기존 이력 조회도 503으로 막히며, 유한 통화의 정산 완료 뒤에도 미접수 참조가 남을 수 있었다.

이에 따라 API에 다음 보완을 구현했다. 새 후보는 별도 회귀 검사와 같은 부하 시험을 통과해야 하며, 앞선 정상 부하 결과로 이 변경의 검증을 대신하지 않는다.

- 조회 예정 시점·claim·만료·실패 횟수를 DB에 저장하고, due 순서로 유한한 묶음을 claim한다. 외부 조회 중에는 DB 트랜잭션을 유지하지 않는다.
- 미접수 404는 1, 2, 4, 8, 16, 최대 30초로 조회 간격을 늘린다. 오래된 응답은 새 접수 attempt나 완료 결과의 예약·상태를 덮어쓰지 못한다.
- 지금 조회할 대상이 없다는 사실과 미완료 참조가 없다는 사실을 구분한다. 다음 조회 시각까지 runner를 미루며, 알려진 terminal은 해당 요청을 지정해 복구한다.
- 회원·캐릭터별 미완료 참조는 기본 64개로 제한한다. 기존 pending 요청의 동일 키 재시도와 결과 재생은 허용하고, 새로운 참조나 실패한 요청을 다시 pending으로 바꾸는 작업은 예산을 사용한다.
- 미완료 참조가 많아도 이미 확정된 정본 이력은 조회할 수 있게 한다. 실제 결과의 소유권·본문·attempt 검증은 유지한다.
- 원격 종료·정산을 확인한 유한 통화와 FREE_CHAT 모두에서 미접수 참조를 유한한 묶음으로 정리한다. 종료 장벽과 접수·run 연결을 같은 회원·캐릭터 잠금으로 직렬화하며, 정리된 참조를 들고 있던 늦은 요청은 재시도 가능한 409로 끝낸다. 열려 있는 run의 404만으로 실패를 확정하지 않는다.
- SSE accepted의 작업 ID와 attempt를 중계 전에 저장한다. 중복 replay는 예약을 다시 깨우지 않으며, 연결이 끊겨도 복구할 정확한 attempt가 남는다.
- claim 전부터 복구 묶음 전체에 실행 기한을 적용한다. 기본 실행 예산은 119초이고 claim lease는 진행 중 DB 명령과 연결 정리 시간을 포함한 160초다. 기한이 지나면 새 HTTP·저장·조회 예약 작업을 시작하지 않고 남은 claim은 만료 후 회수한다.

외부 HTTP/provider 응답을 기다리는 동안 DB 트랜잭션을 유지하지 않는다. API의 동일 pair 잠금 재사용은 같은 바깥 트랜잭션 안에서만 유효하고 commit·rollback 뒤에는 다시 획득한다. savepoint에서 얻은 잠금을 바깥 트랜잭션의 획득 증거로 저장하지 않는다.

### 065 후보 fault 재시험과 후속 설계

`faults100-065-01`은 통과하지 못했다. 총 630개 요청 중 55개가 실패했고 33개는 예상 밖 실패였다. disconnect 재시도에서 Chat은 attempt 2를 접수했지만 API 원장은 attempt 1을 `STREAMING`으로 유지했고, API는 첫 `accepted`를 신원 불일치로 판단해 `502 UPSTREAM_PROTOCOL_ERROR`를 반환했다. 이 결과는 065의 성공 근거로 사용하지 않는다.

API `67c9dc2`와 Chat `2c52ef6`의 저장소 gate, 같은 fault 재시험과 필수 단기 target 시험은 통과했다. 이후 발견한 Chat 객체 수명 결함의 수정과 새 후보 gate·부하 재검증, 지속 부하는 아직 완료되지 않았다.

- API가 Chat에 보내는 내부 message와 opening 요청에 양의 정수 `targetAttempt`를 포함한다. Chat은 지정된 attempt만 시작하거나 재생하며, attempt 2의 중복 요청으로 attempt 3을 자동 시작하지 않는다.
- API는 POST 전에 유한한 preflight를 수행한다. 신규 요청임이 확인되면 attempt 1을 지정하고, 기존 요청은 알려진 접수·terminal 증거로 재생·재시도 target을 정한다. 실행 중이거나 접수 여부가 불명확하면 재시도 가능한 응답을 반환하고 POST하지 않는다.
- 실패한 attempt `N`을 `PENDING`으로 되돌릴 때 pair 상한 64개의 자리를 예약하고, `N+1`을 프로세스 재시작 뒤에도 같은 target으로 유지한다.
- 각 요청은 유한 조회 전에 최대 attempt를 고정한다. 다른 요청이 더 새 실패를 반영해도 이 요청은 다음 attempt를 자동 승인하지 않으며, 원장이 최대값보다 앞서 있으면 POST 없이 재시도 가능한 409를 반환한다.
- Chat은 같은 target 요청에서 기존 접수 또는 terminal을 재생하고 다음 attempt를 만들지 않는다. API는 실행 중이거나 불명확한 preflight에서 POST하지 않으며, 변경 불가능한 terminal의 정확한 target만 새 provider 실행 없이 재생한다.
- 재시도 `PENDING` 행은 나이만으로 해제하지 않는다. 정확한 target의 결과 또는 확인된 close/end로만 해소한다.
- 원격 settlement, `ABANDONED`, FREE_CHAT `COMPLETED`로 실제 닫힘을 검증한 sweep만 pair·행·claim 및 정확한 실패 신원을 다시 확인해 이전 예약을 해제한다. 종료 의도나 force/close 장벽만으로는 해제하지 않는다.
- 기존 데이터의 attempt 공백은 추측해 채우거나 POST하지 않고 재시도 가능한 진단 오류로 남긴다. 이번 변경은 그 공백을 자동 복구하지 않는다.
- 이 보완은 서비스 사이의 비공개 계약이다. 별도 provider generation worker, 만료 전 admission, iOS 계약 변경은 포함하지 않는다.

### 짧은 target 결과와 장시간 시험 중단

API `67c9dc2`와 Chat `2c52ef6` 조합은 저장소 gate와 실제 PostgreSQL gate를 통과했다. 같은 조합의 `faults-100`, `normal-100`, `high-100`, `overload-100`, reconciliation backlog, FREE_CHAT 12턴·100턴 단기 시험도 각각 통과했다. 이는 짧은 합성 workload의 근거이며 장시간 안정성이나 수정 중인 다음 Chat 후보의 통과 근거가 아니다.

`normal100-30m-target-01`은 약 314초에 중단을 결정했고 산출물에는 elapsed 318.9초가 기록됐다. 정적 검토에서 프로세스 전역 `AppContext.runs`가 모든 `RunRecord`를 영구 보존해 통화 수에 따라 객체가 계속 늘어나는 경로를 확인했기 때문이다. 중단 시점까지 예정 발행 468/468과 누락 0이었지만 soak 결과는 `INCOMPLETE`다. 중단 과정의 message `DRIVER_CANCELLED` 1건과 cleanup 중 end `ReadError` 2건을 보존했으며 cleanup 자체는 통과했다. 이는 측정된 RSS 상한 초과 실패가 아니다.

다음 Chat 후보는 새 요청이 소유하는 `RunHandle` projection, 반복 방식의 기존 계보 구성, 완료된 run의 프로세스 전역 참조 제거를 만족해야 한다. 이 수정은 DB schema나 전체 prompt 입력 계약을 바꾸지 않는다. 전체 prompt compaction은 별도 설계로 미루며, 객체 수명 수정 뒤 Chat gate와 모든 필수 단기·장시간 부하를 다시 실행하기 전에는 최종 후보로 표시하지 않는다.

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

API 확장 migration `063`, `064`, `065_turn_reconcile_schedule`과 Chat `0010 → 0011 → 0012 → 0013_session_aliases`의 적용 여부를 확인한다. `0013`은 재개 키의 연결을 저장하는 확장 테이블을 추가한다. 기록되지 않은 과거 키는 추측해서 채우지 않는다. 신규 통화 유입을 멈추고 기존 통화·실행 작업을 drain한 뒤 Chat과 API를 조합해 전환한다. 고정 session 키를 모르는 구 API와 새 API에 같은 통화를 번갈아 보내지 않는다.

구 assessment worker의 신규 claim을 중지하고 실행 작업을 drain한 뒤, 모든 구 replica와 process가 실제로 0개임을 확인한다. 이 확인 후 새 worker를 시작한다. 구·신 worker가 겹치는 rolling update는 지원하지 않는다. 원본 결과가 아직 반영되지 않았다면 호환 API와 새 projector를 유지한다. 새로운 session/end 상태를 모르는 구 API로 단순 rollback하지 않는다.

최종 코드, migration 상태, 시험 결과, CI 변경안을 구체적으로 준비한 후 원격 push·CI·dev 배포 직전에 사용자 확인을 한 번 받는다. 이 로컬 구현으로 원격 변경까지 승인받았다고 간주하지 않는다.
