# 로컬 용량 시험에서 발견한 대화 수명주기 문제 수정 설계

작성일: 2026-09-09. 상태: 로컬 구현·검증 완료, 출시 자격 NOT PASS. 원격 반영은 별도 최종 확인 전이다.

## 목표와 근거

일반 대화가 정산 확인 때문에 멈추는 문제, FREE_CHAT의 run 연결·종료 실패, 연결 취소 후 정리 지연을 해결한다. 같은 조건의 로컬 100명 시험을 다시 통과시킨 뒤 높은 활동량을 실제로 처리하고, 할당 용량을 넘은 부하는 유한하게 거절·회수하는 구조까지 검증한다. 초기 제품 출시 목표는 실제 동시 통화 1,000개다. 현재 로컬 단계는 백엔드 동시 논리 session/message 부분을 검증하며 실제 iOS·오디오·gateway·원격 topology·provider는 출시 자격에 필요한 미검증 조건이다.

[2026-09-08 시험 보고서](../../capacity-baseline-20260908.md)가 재현 근거다. 버전별 기준과 증거 경계는 [출시 검증 기준](../../release-verification-20260909.md)에 고정한다. 일반 100명에서 발화 180회를 계획했으나 178회만 발행했고 175회 성공, 3회 502, 2회 발행 누락이 있었다. 응답 p95는 41.848초였다. 반면 Chat 생성 p95는 0.552초였고 평가·DB 포화는 관측되지 않았다. FREE_CHAT은 첫 메시지와 종료가 실패했다. SSE 중단 후에는 약 120초의 lease 만료로 복구됐지만 즉시 취소 정리는 완료되지 않았다.

후속 `faults100-065-01` 시험도 실패로 보존한다. 총 630개 요청 중 55개가 실패했고 33개는 예상 밖 실패였다. disconnect 재시도에서 Chat은 attempt 2를 접수했지만 API 원장은 이전 attempt 1을 `STREAMING`으로 유지했다. API는 첫 `accepted`의 신원이 원장과 다르다고 판단해 `502 UPSTREAM_PROTOCOL_ERROR`를 반환했다. 이 결과는 065 후보의 통과 근거가 아니며, 아래의 정확한 attempt 지정 프로토콜을 구현하고 같은 fault를 다시 검증해야 한다.

현재 검증 후보는 아래와 같다. 1,000 profile과 RSS v2 도구는 깨끗한 Chat harness `282e6e18070531aa85cc9221c3776fc4d7a1d496`에 통합했고 전체 Ruff와 capacity suite 366개를 통과했다. harness의 제품 source는 `a8366a4`와 동일하다. API는 실제 PostgreSQL·migration 환경 전체 suite 975개를 0 skip, 131.39초에 통과했다. 첫 `normal1000-v2-01`의 원래 실행은 **FAIL / report 없음 / audit INCOMPLETE**이고 복원본 추가 정본 감사는 **COMPLETE / FAIL**이다. 같은 설정의 `normal1000-v2-02`와 strict 증거를 보강한 `normal1000-v2-03`도 기능·지연·전체 판정이 **FAIL**이다.

| 저장소 | 현재 로컬 후보 | 상태 |
|---|---|---|
| API | `aadc44e73fdce756a25a78cfccb1ce0fe69f3fcc` | 실제 PostgreSQL·migration 전체 975 passed/0 skipped, 원격 미반영 |
| Chat | `a8366a4de77eb85df78e12091f99c0d7763e407f` | 저장소·실제 PostgreSQL gate와 단기 시험 9개 통과, 원격 미반영 |
| Chat 검증 harness | `282e6e18070531aa85cc9221c3776fc4d7a1d496` | 제품 source는 `a8366a4`와 동일, 전체 Ruff·capacity 366 passed |

원격 반영 직전에 다시 fetch하고 새 차이만 검토한다. 현재 사용자 작업 공간의 미커밋 변경은 그대로 보존한다.

## 접근 선택

| 접근 | 결과 | 결정 |
|---|---|---|
| 대기 시간·재시도 횟수·worker 수만 조정 | 이번 지연을 줄일 수 있으나 메시지와 정산의 잘못된 의존성, FREE_CHAT 충돌, 취소 경계가 남는다. | 선택하지 않는다. |
| 현재 구조 안에서 실행 목적·통화 소유권·취소 정리를 명확히 구분 | 기존 DB 원장과 복구를 유지하면서 정상 경로와 장애 경로를 각각 검증할 수 있다. | 추천 범위다. |
| 생성 전체를 새 큐와 별도 worker로 이전 | iOS 전달·취소·재접속·운영 범위가 크게 늘어난다. 현재 관측된 API 지연의 직접 원인도 별도로 고쳐야 한다. | 이번 범위에서 제외한다. |

Chat 생성은 inline으로 유지한다. 평가 worker, 원본 결과 저장, 순차 projector, durable credit 및 API의 제한된 정산 실행기는 유지한다. generation worker와 퇴역한 terminal delivery worker를 다시 시작하지 않는다.

## 2026-09-09 사용자 지시에 따른 고부하 구현 범위

높은 부하를 뒤로 미루지 않는다. high100은 100명 전원이 15초마다 한 턴을 보내는 초당 6.667턴이다. 생성 0.5초·평가 1초의 고정 fixture와 목표 이용률 70%에서 생성 최소 5슬롯·평가 최소 10슬롯이 필요하다. 후보 프로필은 생성 8슬롯, 동일 버전 평가 worker 3개 × 4슬롯이다. 배포 최대 replica와 surge/draining까지 포함한 provider 예산 및 모든 DB pool+overflow를 검증한다.

일반·고부하 모두 DB의 admission 정책을 실제 enforce로 적용한다. high100의 전역 미완료 상한은 200개, 회원별 10개다. 초당 20턴 과부하 프로필은 전역 24개·회원별 4개로 제한하고 명시적인 재시도 가능한 접수 거절만 예상 결과로 인정한다. 이미 접수한 작업의 실패, 일반 구간의 거절, timeout, 누락 발행을 정상 처리량으로 합산하지 않는다. 부하 중단 후 30초 안에 적체가 해소되고 초당 1.5턴 복구 구간에서 오류가 없어야 한다.

새 broker 없이 기존 DB 원장·claim·projector를 유지한다. 확장은 동일 버전의 worker 수와 유한 예산을 함께 조정하는 방식이다. 실제 provider quota 확인 없이 이 로컬 수치를 원격의 처리 용량으로 표현하지 않는다.

## 지켜야 할 계약

- iOS 공개 POST/SSE와 통화 종료의 완료 `200`·재시도 가능한 오류 계약을 유지한다. `202`·앱 polling 도입은 이번 범위가 아니다.
- 같은 통화는 고정된 run을 사용한다. 새로운 통화에서만 새로운 FREE_CHAT run을 만든다. run·회원·캐릭터·챕터·baseline의 충돌 검사를 유지한다.
- 정상 대화의 원본 확인 작업과 다음 챕터·이전 통화·명시적 종료의 필수 정산 장벽을 구분한다. 정산 장벽은 제거하지 않는다.
- 종료 의도는 DB에 저장한다. HTTP 요청이 취소돼도 제한된 실행기가 계속 복구하며, 요청마다 새 실행기를 만들지 않는다.
- FREE_CHAT은 평가·챕터 정산 없이 종료한다. 가짜 PASS/FAIL이나 정산 원장을 만들지 않으며 서버 턴 상한을 추가하지 않는다.
- 유한 챕터는 고정 cutoff까지 평가가 실제 반영된 뒤 정산한다. ABANDONED를 정상 평가 완료로 바꾸지 않는다.
- 외부 HTTP·provider 응답을 기다리는 동안 DB 트랜잭션을 유지하지 않는다. 짧은 DB 잠금, version, lease token 및 attempt 검증으로 경합을 해결한다.
- 취소 후 failure 기록은 현재 attempt에서만 가능하다. 이미 커밋된 대사와 평가로 이전된 credit을 취소 경로가 되돌리지 않는다.
- 실제 SDK 작업이 살아 있는 동안 해당 프로세스의 provider 슬롯을 먼저 반환하지 않는다. 취소가 반복돼도 정리 작업이 무제한으로 생기지 않아야 한다.
- DB lease는 이전 실행의 쓰기를 차단하는 수단이다. lease 만료가 외부 모델 연산의 종료나 모델 호출의 정확히 한 번 실행을 보장한다고 표현하지 않는다.
- 프로세스 메모리는 요청 중인 작업의 유한 handle만 보존한다. 완료된 run의 전체 객체를 전역 map에 계속 쌓아 DB의 영속 수명과 프로세스 객체 수명을 같게 만들지 않는다.

## API 수정

### 1. 일반 확인과 필수 정산을 구분한다

일반 메시지에서 이미 연결된 활성 run을 사용할 수 있다면 같은 run의 background 확인 작업 전체를 기다리지 않는다. 대신 통화 종료 접수 여부, 정확한 run 연결, 생성 가능 상태를 확인한다. 현재 run이 소진됐거나 이전 run의 정산이 다음 단계 결정에 필요하면 기존 필수 장벽을 적용한다. run을 얻기 위해 매 발화마다 journey와 새 session 생성 경로를 반복하지 않는다.

정산 job은 현재 claim 총횟수와 연속 장애 횟수를 분리한다. `GENERATION_PENDING`처럼 정상적으로 작업이 진행 중인 상태는 짧고 제한된 재확인 간격을 사용하고 장애 횟수를 증가시키지 않는다. 성공 확인은 연속 장애 횟수를 초기화한다. 통신·저장 등 실제 실패에는 bounded backoff를 적용한다.

새 terminal 버전은 오래된 정상 대기를 깨울 수 있다. 같은 terminal을 반복해서 읽거나 같은 종료 요청을 반복하는 것은 새 작업으로 세지 않는다. 실제 의존 서비스 장애의 backoff를 terminal 중복으로 우회하지 않는다. 실행 중 새 요청이 들어왔을 때도 이전 claim의 완료·재시도 저장이 새 요청을 덮어쓰거나 유실시키지 않도록 동일한 DB 전이에서 판단한다.

### 2. 통화와 run 연결을 DB에서 고정한다

기존 `CallFinalizationIntent.run_id`를 연결의 정본으로 사용한다. 바인딩된 run이 있으면 opening, message, 재시도 모두 이를 먼저 조회한다. Chat journey의 FREE_CHAT `activeRunId=None` 계약과 `CALL_RUN_CONFLICT` 검사는 유지한다.

아직 연결되지 않은 통화에는 외부 session 요청 전에 안정적인 생성 키와 해당 요청의 고정 문맥을 저장한다. 같은 통화의 동시 opening/message 요청 및 응답 유실 후 재요청은 같은 키·본문을 사용한다. 짧은 DB claim/CAS → 트랜잭션 종료 → Chat 요청 → 짧은 DB 바인딩 순서로 실행한다. Chat 생성과 API 바인딩 사이에서 프로세스가 종료돼도 새 키로 다른 run을 만들지 않는다.

생성 의도에는 다음 실행 시각과 claim token/lease를 함께 둔다. 아직 run이 없는 작업을 run 단위 정산 job에 억지로 연결하지 않고 call intent로 claim한다. 실행 슬롯은 기존 제한된 runner와 공유한다. 클라이언트가 다시 요청하지 않아도 lease 만료 후 고정 요청을 회수해야 한다. 사용자 종료와 재진입 정리를 구분하는 `end_reason`도 저장한다.

Chat에도 같은 키의 동시 session 생성 검증이 필요하다. 현재 코드는 요청 키의 run 조회, 이전 FREE_CHAT 종료, 새 run 삽입을 별도 트랜잭션에서 실행한다. 두 요청이 모두 첫 조회에서 run을 못 찾으면 후행 요청이 선행 요청의 run을 닫고 중복 삽입에서 실패할 수 있다. 이는 코드로 확인한 경합 가능성이며 앞선 로컬 시험에서 실측한 실패와 구분한다. owner별 DB 잠금 아래 같은 키를 먼저 재확인하고, 새 키일 때의 이전 run 종료·계보 확정·새 run 생성을 동일 connection/트랜잭션으로 묶는다. 이미 완료된 키의 재조회도 최신 run을 닫으면 안 된다.

종료가 먼저 접수되면 새 생성·메시지 접수를 막는다. 이미 외부 session 생성이 진행 중이면 그 고정 요청의 결과를 찾아 연결한 뒤 같은 종료 의도를 처리한다. 아직 원격 작업을 시작하지 않은 빈 통화는 새 Chat run을 만들지 않고 멱등 종료할 수 있어야 한다. 불명확한 기존 데이터는 임의의 최신 run으로 덮어 연결하지 않는다.

### 3. FREE_CHAT의 종료 완료를 정산 완료와 구분한다

통화 종료 의도를 먼저 저장하고, 고정 run을 닫는 일을 기존 제한된 실행기에 맡긴다. API는 Chat의 해당 run이 실제 닫힌 것을 확인하고 미완료 이력 참조를 복구한 뒤 `ended`, 완료 시각, 종료 마커를 하나의 짧은 트랜잭션으로 확정한다. 응답 유실·중복 종료·API/worker 재시작에서 같은 결과로 수렴해야 한다.

FREE_CHAT의 무정산 종료 완료와 유한 챕터의 `ABANDONED` 정리 상태를 명시적으로 구분한다. 종료와 생성 커밋의 경합에서는 Chat의 원자적 close/commit 결과를 따른다. 커밋이 먼저 성공했다면 그 원문을 보존해 이력에 반영하고, close가 먼저 확정되면 늦은 생성이 커밋되지 않아야 한다. API가 새 메시지를 거절하는 것만으로 이미 진행 중인 Chat 생성까지 막았다고 간주하지 않는다.

## Chat 연결 취소 수정

첫 단계는 실제 HTTP/ASGI 재현이다. 현재 관측 환경에서는 Uvicorn의 ASGI 2.3 경로와 Starlette/AnyIO의 cancel scope를 사용한다. `accepted`가 정리용 `try/finally`보다 먼저 전달되고, 바깥 SSE iterator가 내부 iterator를 명시적으로 닫지 않는 경계와 정리 중 반복 취소를 함께 확인한다. 정확히 어느 await가 실패했는지는 재현 로그로 확정한다.

세션의 정리 소유권은 `accepted` 이전부터 시작하고 바깥 SSE 종료에서도 명시적으로 닫는다. 생성 task·provider iterator·생성 permit·최종 DB 상태를 하나의 멱등 정리 경로에서 관리한다. 성공·실패·생성 opening·재조회·취소를 같은 소유권 규칙으로 다룬다.

소유권은 admission 호출 전 슬롯 확보 시점부터 시작한다. `open()`이 세션을 반환하기 전에 취소되더라도 DB 스레드가 뒤늦게 accepted를 commit할 수 있으므로 그 future와 결과를 회수한다.

정상 취소는 제한된 시간 안에 실행 중 SDK 호출을 취소·닫고, 현재 attempt를 확인해 `CLIENT_DISCONNECTED`와 아직 RESERVED인 credit 반환을 원자적으로 기록한다. SDK 종료가 확인되기 전에 재시도 가능한 실패를 먼저 공개하지 않는다. 이미 commit이 이겼다면 `output_ready`를 보존한다.

정상 취소 fixture의 판정 목표는 서버가 disconnect를 관측한 때부터 SDK 종료·DB terminal·credit 반환까지 5초 이내다. 이 기준은 사전에 고정하며 정상적으로 닫힌 결과만 사후 선택하지 않는다. 고의로 close/DB를 중단시킨 장애 fixture는 별도로 판정한다.

SDK 종료나 DB 완료가 불확실하면 임의의 실패·슬롯 반환을 하지 않는다. 소유 중인 작업과 슬롯을 계속 계산하고 정리 미완료를 계측한다. 기존 120초 lease 회수는 프로세스 종료·불확실한 실패의 최후 복구 경로로 유지한다. 같은 프로세스의 살아 있는 소유자를 무시하고 재시작하지 않는다. 다른 replica의 lease 회수와 외부 provider의 계속 실행이 겹칠 수 있는 장애 경계는 여전히 존재하므로, 이전·draining 프로세스를 포함한 fleet 예산과 재시도 여유를 유지한다. 전역 provider exactly-once 보장을 이번 수정의 성과로 주장하지 않는다.

## 재시도 attempt 신원 고정과 현재 검증

API가 Chat에 보내는 내부 message와 opening 요청에 양의 정수 `targetAttempt`를 추가한다. Chat은 이 값이 지정한 attempt만 시작하거나 재생한다. 예를 들어 attempt 2의 중복 요청은 attempt 2를 재생할 수 있지만 스스로 attempt 3을 시작할 수 없다. 이는 서비스 사이의 비공개 계약이며 iOS의 공개 요청·SSE 계약은 바꾸지 않는다.

API는 Chat POST 전에 유한한 preflight를 수행한다. 신규 요청임이 확인되면 attempt 1을 지정한다. 기존 요청은 알고 있는 접수 또는 terminal 증거로 현재 attempt와 재생·재시도 target을 정한다. 현재 실행 중이거나 접수 여부를 확정할 수 없으면 재시도 가능한 응답을 반환하고 Chat에 POST하지 않는다. 실패한 attempt `N`을 다시 `PENDING`으로 전이할 때는 회원·캐릭터별 미완료 상한 64개의 자리를 예약하고, `N+1`을 재시도 target으로 영속화해 프로세스가 중단돼도 같은 값을 사용한다.

각 API 요청은 유한 조회를 시작하기 전에 자신이 보낼 수 있는 최대 attempt를 고정한다. 다른 요청이 그 사이 `N+1` 실패를 반영해도 이 요청이 `N+2`를 새로 승인할 수 없다. 현재 원장이 이 최대값보다 앞서 있으면 Chat에 POST하지 않고 재시도 가능한 409로 끝낸다. API preflight에서 실행 중이거나 불명확한 target도 POST하지 않는다. Chat이 같은 target 요청을 받은 경우에는 기존 접수 또는 terminal을 재생하고 새 provider 실행을 만들지 않으며, API는 변경 불가능한 terminal 증거를 정확한 target으로 재생해 새 용량을 만들지 않는다.

재시도 `PENDING` 행은 나이만으로 삭제하거나 용량에서 빼지 않는다. 이전 POST가 늦게 도착할 수 있기 때문이다. API는 정확한 target의 결과를 확인하거나 Chat이 해당 요청을 닫았거나 끝냈음을 확인한 뒤에만 이 상태를 해소한다. 이 상한과 유한 preflight로 불확실한 행의 수와 요청 시간을 제한한다.

종료 정리는 검증된 원격 settlement, `ABANDONED`, 또는 FREE_CHAT `COMPLETED`처럼 실제 닫힘을 확인한 경우에만 이전 FAILED attempt와 정확히 일치하는 `PENDING` 예약을 해제한다. 종료 의도나 API의 force/close 장벽만으로는 해제하지 않는다. pair 잠금, 턴 행 잠금, 조회 claim 및 job·attempt·terminal 신원을 모두 다시 확인해 늦게 접수된 새 attempt를 지우지 않는다. 기존 데이터에 attempt 공백이 있으면 새 값을 추측하거나 POST하지 않고 진단 가능한 재시도 오류로 닫는다. 이 보완은 과거 공백을 자동 복구하지 않는다.

이번 보완에는 별도 provider generation worker, 만료 전에 미리 admission하는 경로, iOS 계약 변경을 포함하지 않는다. API `67c9dc2`와 교체된 Chat `2c52ef6`의 target 시험은 역사적 근거로 보존한다. 객체 수명 결함을 고친 현재 Chat `a8366a4`는 Ruff, serving canary 43개, 일반 2,906개, fresh PostgreSQL 415개와 필수 단기 시험 9개를 통과했다. 이 결과는 최대 100명의 짧은 합성 workload 근거이며 장시간이나 1,000 동시 통화의 증거가 아니다.

## Chat run 객체의 수명을 요청에 한정한다

`normal100-30m-target-01`을 실행하던 중 정적 검토로 `AppContext.runs`의 프로세스 전역 dict가 완료된 `RunRecord`를 제거하지 않는 사실을 확인했다. 약 314초에 중단을 결정했고 산출물에는 elapsed 318.9초가 기록됐다. 468/468 예정 발행과 누락 0은 부분 관찰일 뿐 30분 soak 통과가 아니다. 중단 산출물의 상태는 `INCOMPLETE`로 보존하고, cleanup이 통과했더라도 메모리 안전성을 입증한 것으로 사용하지 않는다. 측정된 RSS가 상한을 넘어서 중단한 시험도 아니다.

Chat `a8366a4`에서 새 요청은 자신이 처리하는 run에 필요한 projection만 담은 `RunHandle`을 소유한다. 기존 계보는 DB의 정본 행을 반복 방식으로 구성해 재귀 깊이와 전체 계보 객체의 프로세스 상주를 피한다. 요청이 끝나면 handle과 projection을 해제하며, 완료된 run을 찾기 위한 프로세스 전역 registry를 두지 않는다. 동시 요청의 신원·attempt·content pin과 terminal 판정은 계속 DB를 정본으로 사용한다.

이 객체 수명 수정은 DB schema, 전체 prompt 내용, 공개 API 계약을 바꾸지 않는다. FREE_CHAT 100턴 시험에서 SDK JSON은 75,949바이트에서 193,462바이트로, 입력 텍스트는 42,971바이트에서 148,307바이트로 증가했고 재진입 요청은 각각 195,245바이트와 156,874바이트였다. `wire bytes / 4`의 합계 3,416,411은 합성 추정치이며 실제 tokenizer나 청구 token이 아니다. 전체 prompt compaction은 이 수정에 포함하지 않고 별도 설계·검증으로 미룬다.

객체 수명 수정 뒤 Chat Ruff, serving canary 43개, 일반 2,906개, fresh PostgreSQL 415개와 단기 시험 9개를 새 후보로 다시 실행해 통과했다. 계측 진단에서는 bounded heap·cache를 관찰했고 확정된 누수를 찾지 못했지만, 지연 기준을 넘은 비자격 실행이므로 지속 시험의 대체 증거로 쓰지 않는다. 전체 prompt compaction은 계속 별도 설계로 남는다.

## 검증 범위와 완료 조건

1. 위 세 API 문제와 Chat 취소 문제를 기존 코드에서 각각 재현한다. 취소의 미확정 원인은 측정 후 구현한다.
2. 실제 PostgreSQL 다중 연결, 별도 API/Chat/assessment 프로세스, 실제 HTTP/SSE와 SDK를 사용하는 로컬 모의 provider로 경합·장애 복구를 검증한다.
3. 동일한 모의 지연(생성 0.5초, 평가 1초, clip 0.1초)으로 10→30→100명 일반 활동량을 재시험한다. 기존 100명 실패 재현 조건을 먼저 고정한다.
4. 공개 FREE_CHAT 12턴 이상, 중복 요청·종료, 새 통화 재개와 이전 계보를 검증한다. 평가·정산·credit 증가가 0인지 함께 확인한다.
5. 각 요청의 provider 구간과 API→Chat 처리 구간을 연결해 서버 추가 지연을 계산한다. 독립적인 p95끼리 빼지 않는다. 목표는 서버 추가 지연 p95 250ms, 평가 queue p95 2초, 연속 결과 준비 후 projection p95 1초, 확정 턴 이력 반영 p95 1초 이하다. 이는 통과 판정 기준이며 현재 달성 사실이 아니다.
6. 높은 활동량 6.7턴/초는 먼저 슬롯과 fleet 예산을 산정한다. 평가 1초·4슬롯의 상한은 부대 비용 이전에도 4평가/초다. 이용률 70% 기준 최소 10슬롯을 계산 예시로 삼고, 같은 신버전 worker 3개×4슬롯 등 후보를 로컬 예산 안에서 시험한다. provider 지연을 줄여 기존 조건을 통과한 것으로 처리하지 않는다.
7. 일반·높은 활동량 각 30분, 동시 논리 통화 1,000개, 일반 100명 2시간을 독립 시험으로 실행한다. 요청 누락·오류, 결과/원장 정합성, 적체 추세, DB 연결, RSS, 살아 있는 task·provider 슬롯을 기록한다. 실패는 다른 profile의 성공으로 상쇄하지 않으며 첫 RSS 경고만으로 나머지 필수 시험을 중단하지 않는다.

정상 drain의 제안 기준은 end 요청 후 30초이며 session 생성·정산·종료 intent도 포함한다. 모든 worker 인스턴스의 계측과 실제 슬롯 상한을 검증한다. queue·cursor·oldest·timing coverage와 회수 기한은 계속 엄격한 판정 기준이다. lease 회수 fault에는 실제 만료와 작업별 deadline을 반영한 별도 복구 예산을 사용한다.

RSS v2는 소유 Python 프로세스당 512MiB와 fleet 4GiB 절대 상한을 유지한다. warmup 뒤 완전한 창이 4개 이상일 때 중앙값의 모든 쌍에서 계산한 강건한 중앙 기울기(MiB/시간), 순증가량, 완료 작업 1,000개당 MiB를 함께 본다. worker의 완료 작업 분모는 특정 worker 귀속 추정이 아니라 fleet assessment `DONE` 노출량이다. v1의 작은 연속 증가, 마지막 중앙값이 예산의 80% 이상, 순증가가 예산의 1% 이상, 또는 72시간 안에 예산 80% 도달 투영은 경고다. 같은 제품·workload·topology의 독립 실행에서 양의 순증가가 재현되고 24시간 안에 80% 도달로 투영되면 출시 blocker다. 완료 객체의 무제한 보존은 hard blocker다. 사용자 기준 변경 뒤의 추가 침습 메모리 분석은 총 20분으로 제한한다. 앞선 약 30분 계측 진단은 별도로 보존하며 현재 추가 분석은 계획하지 않는다.

원래 `normal100-30m-projections-01`의 v1 FAIL 보고서는 수정하지 않고 정책 버전과 SHA-256 sidecar를 함께 보존한다. 그 v2 memory 판정은 warning 4개, blocker 0개다. `high100-30m-projections-01`도 actor 12,000/12,000과 missed 0을 기록했지만 message `GENERATION_CAPACITY_EXCEEDED` 2건, opening 1건, 서버 추가 p95 368.440ms와 v1 RSS 추세로 FAIL했다. end 1,500/1,500과 cleanup은 통과했고 v2 memory 판정은 warning 7개, blocker 0개다. 두 sidecar 모두 독립 재현·24시간 risk가 없어 `memory_ok=true`지만 원본 전체 FAIL을 바꾸지 않는다. instrumented 진단 sidecar는 `qualification_eligible=false`라 출시 planning 증거가 아니다.

100명은 이번 시험에서 API/DB 통화 세션 수다. 초기 출시 목표를 위한 로컬 백엔드 1,000 profile은 15턴/초를 300초 동안 보내며 평가 worker 7개×4슬롯, generation 16슬롯, API runner 4슬롯을 사용하도록 구현했다. 현재 Chat harness `282e6e1`의 전체 Ruff·capacity suite 366개와 API `aadc44e`의 실제 PostgreSQL·migration 전체 975개가 통과했다. 첫 probe는 예정 4,500 중 시작 4,411, missed 89, message 4,354 중 성공 4,251·실패 103이고 fatal audit로 `report.json`이 없어 원래 실행은 **FAIL / audit INCOMPLETE**다. 복원본 추가 정본 감사는 COMPLETE/FAIL, unverifiable 0이며 정합성 오류 168건과 Chat run 1,300개 대 API bound call 1,290개의 orphan/unbound run 10개를 확정했다. 이 중 binding mismatch 39건, history 누락 39건과 unbound run 10개는 `/end` 503 뒤 잘못 계속된 driver의 invalid call-only 흐름에서 생겼다. 별도의 정상 opening-first call 1건에서 지연된 API persistence가 greeting을 빠뜨린 제품 history-loss 결함이 당시 확인됐으며, API `aadc44e`의 PostgreSQL 시각 admission과 PG 회귀에서 수정·검증됐다. 실패 수치를 보존하되 전부를 제품 데이터 손상으로 분류하지 않는다.

API 수정은 pair lock 뒤 기존 admission `INSERT ... RETURNING`의 시각을 PostgreSQL `clock_timestamp()`로 바꿔 host skew와 오래 열린 transaction snapshot을 피한다. 추가 roundtrip과 migration은 없다. Chat harness는 `/end` HTTP 200과 같은 양의 정수 call identity를 모두 요구하고 실패 시 pending call을 유지하며 같은 call의 연속 opening attempt만 재시도한다. strict canonical·history 감사도 유지한다.

두 번째 1,000 probe는 예정 4,500 중 4,455 시작, missed 45, 실제 14.2766TPS였고 message 실패 12건, opening/history/end 503 68/208/36건과 서버 추가 p95 1,275.012ms로 실패했다. canonical accepted 5,571건·미등록 job 0, run/call 1,300/1,300·orphan 0, credit·cursor 0은 하위 통과다. 반환된 history 1,922페이지·33,706개 항목도 통과했지만 latest 50 완전성·순서를 검사하지 않아 public-history 전체 자격은 미검증이다. 최신 harness는 provider·assessment 직접 증거와 exact final/latest-page history 검사를 보강했다.

다음 설계 우선순위는 bounded history bulk/canonical fetch, lifecycle service 격리, binding 대기 중 stream permit 비점유, lane·observer 직접 계측과 replica-aware harness다. pending intent 36→155와 oldest due 20.68초는 확인됐지만 observer 128·stream 100의 실제 점유는 측정되지 않았다. REST admission 실패 595건에도 HTTP pool 실패는 0·acquire p95 0.001ms이고 assessment oldest는 1.4–1.9초여서 해당 상한을 근거 없이 올리지 않는다. 현재 역할의 단순 2배 복제는 DB 73→96/80, permit 48→68/64, 합성 TPM 135M→200M/160M으로 예산을 넘는다. shared DB cross-replica 동일 키 retry·crash와 실제 원격 config·routing을 별도 검증한다. history response-content, 실제 음성·WebRTC, iOS, gateway, 다중 replica, 원격 topology와 유료 모델·quota도 출시 자격에 필요한 미검증 조건이다.

첫 800개 provider admission의 8턴 cohort에서 output reserve를 포함한 call당 예약량은 36,595에서 39,899 token이었다. 최대 39,899×900턴/분은 35.9091M token/분이고 70% 목표 이용률의 필요량은 51.2987M TPM이다. probe는 Chat 55M TPM, assessment worker 7개에 각 10M TPM, API에 10M TPM을 할당해 합계 135M/160M 합성 TPM, RPM 90,000/100,000, provider concurrency 48/64를 사전에 고정한다. 기존 profile의 Chat 10M TPM과 구분하고 profile·환경·fleet 검사값이 모두 같아야 한다. 시험 도중 결과에 맞춰 올리지 않는다.

첫 100개의 synthetic completion token usage 16,018은 실제 유료 provider 사용량·quota·비용이 아니다. 전체 prompt가 8턴을 넘는 FREE 통화의 길이와 내용 다양성은 예약량을 늘릴 수 있으므로 별도 quota calibration이 필요한 미검증 조건이다.

## 원격 반영과 복구

로컬 수정·검증·독립 검토를 끝내고 적용할 두 저장소의 정확한 커밋, migration, CI 전환 순서와 복구 조건을 준비한다. **main push로 시작되는 CI 배포를 포함해 최종 원격 변경 직전에 사용자 확인을 한 번 받는다.** 이번 계획 수립에서는 push·배포·Terraform apply를 실행하지 않는다.

새 API 스키마는 확장 migration과 호환 구간을 검증한다. 기존 1–5번의 Chat migration과 C2 전환 계약도 함께 적용한다. 구 assessment worker의 신규 claim 중지 → drain → 모든 구 replica/process 실제 0개 확인 → 새 worker 시작 순서를 지키며 구·신 혼합 rolling update를 하지 않는다. 같은 새 버전의 다중 worker 동작 시험은 구·신 버전 호환성 검증과 별개다.

dev 전환은 신규 통화 유입 중단과 기존 통화 drain을 포함한다. Chat의 session 원자성과 호환 조회가 준비된 뒤 새 API/runner를 전환하고 worker 교체를 완료한다. 같은 통화가 구 API의 임의 키와 새 API의 고정 키 사이를 오가지 않게 하며, 두 서비스와 worker의 합성 canary가 성공한 뒤 유입을 재개한다. 기존 CI가 이 순서를 지원하지 않으면 확인 자료를 완성하기 전에 전환 제어를 준비한다.

미반영 원본 결과가 있으면 호환 API와 새 projector를 유지한다. 새 통화 연결 의도·무정산 종료 상태를 해석하지 못하는 구 API로 단순 rollback하지 않는다. 롤백은 데이터 삭제나 원장 downgrade가 아니라 검증된 호환 코드와 미완료 작업 drain을 기준으로 준비한다.

실행 항목은 [수정 구현 계획](../plans/2026-09-09-local-capacity-fixes.md)에 정의한다.

최신 harness `282e6e1`의 FREE 12·fault·overload·reconciliation·FREE 100 단기 시험 5개는 모두 통과했다. 최종 `normal1000-v2-03`은 예정 4,500/시작 4,446/missed 54, 실제 14.28996TPS였고 message·opening·history·end 실패 21·58·198·43건과 서버 추가 p95 1,424.414ms로 기능·지연·전체 판정이 **FAIL**이다. 실패 320건은 모두 retryable과 `Retry-After: 1`을 보존했다. strict canonical accepted 5,566건, exact final history 1,000페이지와 inflight 940페이지·총 34,269항목, provider·assessment·telemetry·resource·cleanup은 통과했지만 출시 자격을 충족하지 못했다.
