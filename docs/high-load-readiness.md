# Chat 고부하 개선과 검증 범위

이 문서는 2026-09-09 로컬 구현 후보를 설명한다. 원격 배포 또는 실제 provider 계정의 용량을 확인한 문서가 아니다. 버전별 판정과 미검증 조건은 [출시 검증 기준](release-verification-20260909.md)에 고정하고 최종 시험 결과는 별도 집계 보고서로 연결한다.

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
| 프로세스 전역 `AppContext.runs`가 완료된 `RunRecord`를 계속 보존 | Chat `a8366a4`에서 요청이 소유한 `RunHandle`에 필요한 projection만 두고, 기존 계보는 반복 조회로 다시 구성하며 완료 뒤 전역 참조를 남기지 않음 | 장시간 통화 수에 따라 Python 객체가 무한히 늘어나는 경로를 제거 |
| Chat이 과부하를 알렸는데 API가 일반 502로 바꾸고 재시도 시간을 제거 | 실제 Chat 오류 envelope의 알려진 필드만 검증하고 공개 코드·재시도 시간을 전달 | 클라이언트가 용량 거절과 일반 장애를 구분하고 같은 요청으로 재시도 가능 |
| API admission이 host 시각 또는 오래 열린 트랜잭션 시각으로 due 경계를 기록해 늦은 greeting persistence를 건너뛸 수 있음 | pair lock 뒤 기존 `INSERT ... RETURNING`에서 PostgreSQL `clock_timestamp()`를 사용 | 추가 roundtrip·migration 없이 session 간 동일 DB 시각으로 순서를 판정 |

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

API `67c9dc2`와 교체된 Chat `2c52ef6`의 저장소 gate, 같은 fault 재시험과 필수 단기 target 시험은 역사적 근거로 통과했다. 이후 발견한 Chat 객체 수명 결함은 Chat 제품 `a8366a4`에서 수정했다. 현재 API `aadc44e`는 실제 PostgreSQL·migration 환경 전체 suite 975개를 0 skip, 131.39초에 통과했다. Chat harness `282e6e1`은 제품 source가 `a8366a4`와 동일하며 전체 Ruff와 capacity suite 366개를 1.32초에 통과했다. 앞선 세 번의 1,000 probe는 모두 실패했고, 최신 실행도 목표 처리량·availability·지연 기준을 넘지 못했다. 전체 출시 자격은 **NOT PASS**다.

- API가 Chat에 보내는 내부 message와 opening 요청에 양의 정수 `targetAttempt`를 포함한다. Chat은 지정된 attempt만 시작하거나 재생하며, attempt 2의 중복 요청으로 attempt 3을 자동 시작하지 않는다.
- API는 POST 전에 유한한 preflight를 수행한다. 신규 요청임이 확인되면 attempt 1을 지정하고, 기존 요청은 알려진 접수·terminal 증거로 재생·재시도 target을 정한다. 실행 중이거나 접수 여부가 불명확하면 재시도 가능한 응답을 반환하고 POST하지 않는다.
- 실패한 attempt `N`을 `PENDING`으로 되돌릴 때 pair 상한 64개의 자리를 예약하고, `N+1`을 프로세스 재시작 뒤에도 같은 target으로 유지한다.
- 각 요청은 유한 조회 전에 최대 attempt를 고정한다. 다른 요청이 더 새 실패를 반영해도 이 요청은 다음 attempt를 자동 승인하지 않으며, 원장이 최대값보다 앞서 있으면 POST 없이 재시도 가능한 409를 반환한다.
- Chat은 같은 target 요청에서 기존 접수 또는 terminal을 재생하고 다음 attempt를 만들지 않는다. API는 실행 중이거나 불명확한 preflight에서 POST하지 않으며, 변경 불가능한 terminal의 정확한 target만 새 provider 실행 없이 재생한다.
- 재시도 `PENDING` 행은 나이만으로 해제하지 않는다. 정확한 target의 결과 또는 확인된 close/end로만 해소한다.
- 원격 settlement, `ABANDONED`, FREE_CHAT `COMPLETED`로 실제 닫힘을 검증한 sweep만 pair·행·claim 및 정확한 실패 신원을 다시 확인해 이전 예약을 해제한다. 종료 의도나 force/close 장벽만으로는 해제하지 않는다.
- 기존 데이터의 attempt 공백은 추측해 채우거나 POST하지 않고 재시도 가능한 진단 오류로 남긴다. 이번 변경은 그 공백을 자동 복구하지 않는다.
- 이 보완은 서비스 사이의 비공개 계약이다. 별도 provider generation worker, 만료 전 admission, iOS 계약 변경은 포함하지 않는다.

### 현재 projection 후보와 장시간 시험

이전 API `67c9dc2`와 Chat `a8366a4` 조합은 Chat Ruff, serving canary 43개, 일반 2,906개와 fresh PostgreSQL 415개를 통과했다. 같은 조합의 `faults-100`, `normal-10`, `normal-30`, `normal-100`, `high-100`, `overload-100`, reconciliation backlog, FREE_CHAT 12턴·100턴 단기 시험 9개도 각각 통과했다. 이는 최대 100명의 짧은 합성 workload에 대한 역사적 근거이며 1,000명이나 장시간 안정성 근거가 아니다.

교체된 Chat `2c52ef6`의 `normal100-30m-target-01`은 약 314초에 중단했다. `AppContext.runs`가 모든 `RunRecord`를 영구 보존하는 결함을 확인했기 때문이다. 중단 당시 468/468 발행과 누락 0이었지만 결과는 `INCOMPLETE`이며, 새 후보의 증거로 합산하지 않는다.

현재 Chat `a8366a4`의 `normal100-30m-projections-01`은 2,700/2,700 message, 오류·누락 0과 end 430/430을 기록했지만 당시 v1의 작은 연속 RSS 증가 규칙으로 **FAIL**했다. 원본 보고서는 수정하지 않고 정책 버전과 SHA-256 sidecar를 함께 보존한다. 계측 진단에서는 bounded heap·cache를 관찰했고 확정된 누수를 찾지 못했으나, 진단 자체는 지연 기준을 넘은 비자격 실행이다.

`high100-30m-projections-01`은 **FAIL**로 끝났다. actor start 12,000/12,000, missed 0, message POST 11,999개 중 성공 11,997개와 inline admission의 retryable `GENERATION_CAPACITY_EXCEEDED` 2개였고 같은 opening 오류 1개가 나머지 actor를 설명한다. 다른 실패는 없고 end 1,500/1,500은 HTTP 200이었다. 서버 추가 p95 368.440ms와 전체 message p95 882.387ms로 지연도 실패했다. assessment queue p95 186ms, downstream, canonical·history·inventory, provider·admission·recovery·telemetry, 절대 RSS·DB와 cleanup은 통과했다. peak fleet RSS는 828,240KiB, DB 31개, credit 22개다.

Chat `a8366a4`는 새 요청이 소유하는 `RunHandle` projection, 반복 방식의 기존 계보 구성, 완료된 run의 프로세스 전역 참조 제거를 구현했다. 이 수정은 DB schema나 전체 prompt 입력 계약을 바꾸지 않는다. 전체 prompt compaction은 별도 설계로 미룬다.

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

### RSS 판정 정책 v2

프로세스별 512MiB와 소유 Python fleet 4GiB의 절대 상한은 유지한다. warmup 뒤 완전한 창이 4개 이상일 때 창 중앙값의 모든 쌍으로 계산한 강건한 중앙 기울기(MiB/시간), 처음·마지막 창의 순증가량, 완료 작업 1,000개당 MiB를 함께 기록한다. worker 분모는 개별 worker 귀속 추정이 아니라 fleet 전체 assessment `DONE` 노출량이다.

v1은 작은 단조 증가만으로 전체 시험을 막아 절대 headroom, 완료 작업량 관계와 독립 재현을 함께 보지 못했고, 확정된 완료 객체 보존 결함이 없는 상태에서도 필수 시험을 중단시켰다. 사용자는 이 맥락을 함께 보는 v2로 바꾸되 원래 FAIL을 보존하도록 했다. v1의 작은 연속 증가, 마지막 중앙값이 예산의 80% 이상, 순증가가 예산의 1% 이상, 또는 72시간 안에 예산 80% 도달로 투영되는 경우는 경고다. 같은 제품·workload·topology의 독립 실행에서 양의 순증가가 재현되고 24시간 안에 80% 도달로 투영되면 출시 blocker다. 첫 관측은 임시 위험 경고로 남기고 모든 필수 시험을 중단하지 않는다. 완료 객체의 무제한 보존이 확인되면 수치와 관계없이 hard blocker다. 사용자 기준 변경 뒤의 추가 침습 메모리 분석은 총 20분으로 제한한다. 앞선 약 30분 계측 진단은 별도로 보존하며 현재 추가 분석은 계획하지 않는다. queue·cursor·oldest·timing coverage의 기존 엄격한 기준은 그대로 유지한다.

초기 제품 출시 목표는 **실제 동시 통화 1,000개**다. 로컬 `normal1000-v2-01`은 그중 백엔드 동시 논리 session/message 경로를 15턴/초로 300초 동안 시험했다. 예정 4,500 중 시작 4,411, missed 89, message 4,354 중 성공 4,251·실패 103이었고 strict audit가 ID 없는 pre-admission opening 거절 51개에서 fatal로 끝나 `report.json`이 없다. 원래 결과는 **FAIL / audit INCOMPLETE**로 보존한다. 복원본 추가 정본 감사는 ID를 만들지 않고 COMPLETE/FAIL, unverifiable 0으로 끝났으며 binding mismatch 39건, history reference gap/duplicate 40건, 미완료 end intent 49건, finalization·settlement·종료 run 위반 각 10건과 global unfinished 10건을 확인했다. Chat run 1,300개와 API bound call 1,290개 사이 orphan/unbound run도 10개다.

사후 원인 분류 결과, binding mismatch 39건과 history reference 누락 40건 중 39건, orphan/unbound run 10개는 `/end` 503 뒤 이미 종료된 call에 standalone message를 계속 보낸 driver 상태 전이·검증 공백에서 나왔다. 39개 새 run은 뒤에 새 call에 연결됐고, 10개 unbound run은 generation capacity 429 뒤 `ACTIVE` turn/job 0과 API pending attempt 0·job 없음 상태였다. 39개 opening 누락은 해당 standalone-first run의 truly-late opening을 의도대로 억제한 결과다. 이 수치는 자격 실패로 보존하되 전부를 서비스 데이터 손상으로 분류하지 않는다. 별도의 정상 opening-first call 1건에서 greeting이 빠진 것은 당시 확인된 product history-loss blocker였지만 API `aadc44e`의 PostgreSQL 시각 admission과 skew·old transaction·delayed greeting·exact replay PG 회귀 및 최신 canonical 시험으로 **수정·검증 완료**다.

API `aadc44e`는 pair lock 뒤 기존 admission `INSERT ... RETURNING`에서 host clock 대신 PostgreSQL `clock_timestamp()`를 사용한다. 추가 roundtrip과 migration 없이 ±6시간 skew, 다른 session의 오래 열린 트랜잭션, delayed greeting 무손실과 exact replay를 검증했다. 실제 PostgreSQL·migration 전체 suite는 975 passed / 0 skipped / 131.39초다. 변경 파일 `F` Ruff는 통과했지만 전체 API `F` Ruff의 34건은 기존 위반이라 전체 clean으로 쓰지 않는다. Chat harness `282e6e1`는 `/end` HTTP 200과 같은 양의 정수 call identity를 모두 요구하고, 실패 시 pending call을 유지하며, 같은 call의 연속 opening attempt만 재시도한다. strict canonical·history 감사도 유지한다.

두 번째 probe는 예정 4,500 중 4,455 시작, missed 45, 실제 14.2766TPS였다. message 4,283건 중 4,271건 성공·12건 실패, opening/history/end에도 각각 stream 503 68건, history 503 208건, settlement 503 36건이 있었다. 서버 추가 p95 1,275.012ms와 message p95 1,823.274ms도 상한을 넘었다. 최종 cleanup end·history 각 1,000건은 HTTP 200이다. canonical audit는 accepted 5,571건, 미등록 job 0으로 COMPLETE/PASS이고 run/call 1,300/1,300, orphan 0, credit·cursor 0이다. 이 하위 통과는 전체 FAIL을 상쇄하지 않는다.

history 반환 항목 1,922페이지·33,706개 검사는 통과했지만 latest 50 완전성·순서를 검사하지 않아 public-history 전체 자격은 미검증이다. 당시에는 provider bound와 assessment-started 직접 증거도 부족했다. 최신 harness의 단기 시험과 세 번째 probe에서 이 검사를 보강해 통과했지만, 과거 report를 소급 변경하지 않는다. lifecycle burst는 pending intent 36→155와 oldest due 20.68초를 만들었지만 observer 128·stream 100의 실제 점유는 측정하지 않았다. REST admission 실패 595건과 generation 16슬롯 거절은 확인됐고 HTTP pool 실패 0·acquire p95 0.001ms, assessment oldest 1.4–1.9초라 pool이나 assessment 증설 근거는 없다.

최신 strict-evidence harness의 FREE 12·fault·overload·reconciliation·FREE 100 단기 시험 5개는 모두 통과했다. 최종 `normal1000-v2-03`은 예정 4,500/시작 4,446/missed 54, 실제 14.28996TPS였고 message·opening·history·end 실패가 각각 21·58·198·43건이었다. 실패 320건은 모두 `retryable=true`와 `Retry-After: 1`을 보존했다. strict canonical accepted 5,566건, exact final history 1,000페이지와 inflight 940페이지·총 34,269항목, provider·assessment·telemetry·resource·cleanup은 통과했다. 그러나 서버 추가 p95 1,424.414ms와 message p95 1,980.957ms로 기능·지연·전체 판정은 **FAIL**이며 출시 자격은 통과하지 않았다.

다음 구조 우선순위는 bounded history bulk/canonical fetch, lifecycle service 격리, binding 대기 중 stream permit 비점유, lane·observer 계측과 replica-aware harness이며 아직 구현되지 않았다. 역할을 그대로 두 배로 늘리면 DB 73→96/80, permit 48→68/64, 합성 TPM 135M→200M/160M으로 예산을 넘는다. cross-replica 동일 키 retry·crash와 실제 원격 config·routing도 미검증이다. 성공 history 본문은 보존되지 않아 이전 실행의 응답 내용 감사는 여전히 불가능하다. 실제 iOS, 오디오, gateway, 유료 provider, 다중 replica와 원격 topology는 출시 자격에 필요한 미검증 조건이다.

원본 보고서를 바꾸지 않은 RSS v2 sidecar에서 normal 30분은 `memory_ok=true`, 경고 4개, blocker 0개이고 worker0 최대 기울기는 6.140625MiB/시간, 마지막 144.640625MiB, 80% headroom 43.1486시간이다. high 30분은 `memory_ok=true`, 경고 7개, blocker 0개이고 Chat은 6.2109375MiB/시간·157.234375MiB, worker1은 8.703125MiB/시간·147.90625MiB·30.0689시간, worker2는 9.7734375MiB/시간·148.140625MiB·26.7520시간이다. 독립 재현과 24시간 risk는 확인되지 않았다. 이는 두 원본 FAIL을 PASS로 바꾸지 않는다. instrumented 진단 sidecar는 `qualification_eligible=false`라 그 RSS 투영을 출시 planning에 쓰지 않는다.

첫 800개 provider admission의 8턴 cohort 전체에서 output reserve를 포함한 call당 예약량은 36,595에서 최대 39,899 token이었다. 최대값에 15턴/초, 즉 900턴/분을 적용한 최대 예약은 35.9091M token/분이며 70% 목표 이용률에 필요한 예산은 51.2987M TPM이다. probe는 Chat 55M TPM, assessment worker 7개에 각 10M TPM, API에 10M TPM을 배정해 합계 135M/160M 합성 TPM, RPM 90,000/100,000, provider concurrency 48/64로 사전 고정한다. 기존 profile의 Chat 10M TPM과 다르다. profile·환경·fleet 검증값이 모두 일치해야 하며 시험 도중 조정하지 않는다.

첫 100개 synthetic completion token usage 16,018은 실제 유료 사용량이나 비용이 아니다. 8턴보다 긴 FREE 전체 prompt의 길이와 내용 다양성은 예약량을 더 키울 수 있으므로 실제 vendor quota·비용과 함께 별도 calibration해야 하며 아직 검증되지 않았다.

## 전환과 복구

API 확장 migration `063`, `064`, `065_turn_reconcile_schedule`과 Chat `0010 → 0011 → 0012 → 0013_session_aliases`의 적용 여부를 확인한다. `0013`은 재개 키의 연결을 저장하는 확장 테이블을 추가한다. 기록되지 않은 과거 키는 추측해서 채우지 않는다. 신규 통화 유입을 멈추고 기존 통화·실행 작업을 drain한 뒤 Chat과 API를 조합해 전환한다. 고정 session 키를 모르는 구 API와 새 API에 같은 통화를 번갈아 보내지 않는다.

구 assessment worker의 신규 claim을 중지하고 실행 작업을 drain한 뒤, 모든 구 replica와 process가 실제로 0개임을 확인한다. 이 확인 후 새 worker를 시작한다. 구·신 worker가 겹치는 rolling update는 지원하지 않는다. 원본 결과가 아직 반영되지 않았다면 호환 API와 새 projector를 유지한다. 새로운 session/end 상태를 모르는 구 API로 단순 rollback하지 않는다.

최종 코드, migration 상태, 시험 결과, CI 변경안을 구체적으로 준비한 후 원격 push·CI·dev 배포 직전에 사용자 확인을 한 번 받는다. 이 로컬 구현으로 원격 변경까지 승인받았다고 간주하지 않는다.
