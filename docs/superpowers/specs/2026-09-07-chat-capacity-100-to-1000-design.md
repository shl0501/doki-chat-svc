# 채팅 파이프라인 확장 설계: 동시 통화 100명에서 1,000명까지

- 작성일: 2026-09-07
- 상태: 사용자 검토용 설계안. 사용자에게 확인된 목표는 **100명부터 검증하고 1,000명까지 확장 가능한 구조**다. 아래 구조·임계값은 제안이며 구현·배포 완료를 뜻하지 않는다.
- 주담당 범위: chat-svc의 생성·평가·정산 계약과 자원 제어다. api-svc, voice-service, streaming-gateway, infra 변경은 별도 협업 작업으로 구분한다.
- 실행 로드맵: `../plans/2026-09-07-chat-capacity-100-to-1000.md`.

## 1. 결정 제안

**기존 도메인과 PostgreSQL 정본을 유지하고 실행·자원 관리 부분을 단계적으로 재설계한다.**

| 접근 | 장점 | 한계 | 판단 |
|---|---|---|---|
| 동시성·서버 수·3개 제한만 조정한다. | 적용 범위가 작다. | 느린 배치, 실패 복구, 공유 풀 고갈, 무제한 음성 버퍼가 남는다. | 단독 해법으로 선택하지 않는다. |
| 실행기·자원 한도를 재설계하고 공개 흐름을 유지한다. | 기존 정합성·콘텐츠 자산을 보존하면서 병목별 검증과 롤백이 가능하다. | 서비스별 작업 순서와 배포 계약을 맞춰야 한다. | **추천한다.** |
| 생성·연결·조정 역할을 모두 분리하고 새 브로커를 도입한다. | 큰 규모에서 역할별 독립 확장이 가능하다. | 프로토콜·운영·장애 복구 범위가 동시에 커진다. 모델 지연이나 무제한 버퍼는 별도로 해결해야 한다. | 측정된 분리 조건을 충족할 때 후속 설계로 진행한다. |

1차에는 generation-worker를 되살리지 않는다. 생성은 inline으로 유지하고 평가 추론을 병렬화한다. 평가 결과 저장과 순서대로 점수를 반영하는 처리는 별도 책임으로 나눈다. 외부 호출·DB 연결·버퍼·대기 작업에는 각자 상한을 둔다.

## 2. 기준 코드와 과거 설계의 처리

이번 문서를 작성한 checkout은 `ddf025e`이며, 완료된 durable finalization 변경은 별도 작업 트리에 있다.

| 저장소 | 읽기 기준 | 구현 시 처리 |
|---|---|---|
| chat-svc 현재 checkout | `ddf025e` | 현재 writer·콘텐츠 변경을 보존한다. |
| chat-svc durable-finalization 작업 트리 | `6807d0f`, 구현 `d5db760` | 해당 변경과 현재 checkout의 차이를 확인하고 기준 브랜치에 통합한 뒤 시작한다. |
| api-svc durable-finalization 작업 트리 | `8979835` | 기존 iOS 계약·run 바인딩·작업 소유권 검증을 보존한다. |
| iOS | `7370462` | 기존 SSE 이벤트와 종료 응답을 계약 fixture로 고정한다. |
| voice-service / gateway | `67fbc0c` / `c4c1857` | 확인된 로컬 pull 경로를 검증 기준으로 삼고 실제 배포 모드는 별도로 확인한다. |

이 문서는 원격 프로세스 수, 적용된 환경변수, 실제 provider quota를 확인한 운영 보고서가 아니다. 다른 작업의 미커밋 파일과 live evidence는 이번 설계에서 수정하지 않는다.

2026-08-27 확장 설계는 generation-worker, draft DB notification, 당시 순차 평가 등 현재와 다른 전제를 담고 있다. 해당 문서의 공수·처리량·SLO를 그대로 승계하지 않는다. 2026-08-29 평가 동시성 설계의 같은 run 추론 직렬성도 현재 입력 계약을 기준으로 재검토한다. 두 문서는 역사적 자료로 보존하며 이번 설계가 승인되면 해당 범위의 후속 결정으로 연결한다.

## 3. 유지할 제품·데이터 계약

1. iOS의 메시지 POST/SSE, 확정 이벤트, 결과 화면 순서를 유지한다. 공개 종료 API는 현재의 완료 `200` 및 재시도 가능한 오류 계약을 유지한다. 공개 `202`와 앱 자동 polling은 별도 제품 변경으로 남긴다.
2. 같은 run에는 활성 대사 생성을 하나만 허용한다. 메시지 ID와 내용의 멱등 검사를 유지하며, 재접속 때문에 이미 확정된 대사를 다시 생성하지 않는다.
3. 대사와 평가 작업·턴 결과 outbox는 하나의 트랜잭션으로 기록한다. LLM/TTS 대기 동안 DB 트랜잭션을 유지하지 않는다.
4. 정산은 고정된 cutoff까지 평가가 실제 반영된 뒤 결정한다. 평가 누락·실패를 0점, 성공, 통과 또는 완료로 바꾸지 않는다.
5. api-svc가 통화 종료 의도·정산 재시도·진행도 반영을 소유한다. 자동 정산만으로 통화를 종료하지 않는다. 고정된 run/call/chapter/baseline과 기존 원장을 유지한다.
6. provider 요청은 장애 경계에서 중복 실행될 수 있다. DB 결과 반영은 멱등하게 수렴시킨다. 외부 모델 실행을 정확히 한 번 보장한다고 표현하지 않는다.
7. 모델·프롬프트·평가 규칙의 pin과 확정 대화 원문을 보존한다. 처리량 개선을 이유로 더 작은 모델, 평가 생략, 임의 요약·잘라내기를 도입하지 않는다.
8. FREE_CHAT은 계약상 평가가 없는 경로다. 이 경로에 평가 queue나 정산 규칙을 추가하지 않는다. 기존 무제한 턴 정책에 서버 턴 상한을 새로 붙이지 않는다.
9. 현재 결과 전달 outbox의 전역 사용자별 순서는 우선 유지한다. pair/run으로 순서 범위를 좁히는 것은 소비자 의존성을 검증하는 별도 결정이다.

## 4. 부하를 정의하는 방법

동시 연결 수만으로 지원 인원을 선언하지 않는다. `C`는 연결된 통화 수, `a`는 그중 메시지를 보내는 비율, `I`는 해당 사용자의 평균 턴 간격이다. 제안한 시험 프로파일의 발화 도착률은 `lambda = C * a / I`다.

| 시험 | 연결 수 | 발화 비율·간격 | 제안된 평균 도착률 |
|---|---:|---|---:|
| 100명 일반 | 100 | 30%, 20초 | 1.5턴/초 |
| 100명 높은 활동량 | 100 | 100%, 15초 | 약 6.7턴/초 |
| 300명 일반 / 높은 활동량 | 300 | 위와 동일 | 4.5 / 20턴/초 |
| 1,000명 일반 / 높은 활동량 | 1,000 | 위와 동일 | 15 / 약 66.7턴/초 |

이 비율과 간격은 사용자 행동 실측값이 아닌 **재현 가능한 검증 시나리오**다. 각 단계에서 일반·높은 활동량·무음 연결·재접속을 따로 보고한다. 초기 챕터 평가 비율은 100%인 보수적 경우와 평가 없는 FREE_CHAT을 각각 실행한다. 실제 제품 혼합 비율은 관측 후 추가한다.

필요한 동시 실행 수는 `K >= ceil(lambda * 평균 점유 시간 / 목표 이용률)`로 추정한다. 이용률 70%는 시험용 여유 계수다. 예를 들어 생성 시간이 4초라면 높은 활동량의 100명은 약 39개, 1,000명은 약 381개의 생성 슬롯이 필요하다. **4초는 계산 예시이며 모델 성능 보장이 아니다.** 서버 수와 provider quota가 이 요구량을 감당할 수 있는지 함께 확인한다.

모델 비용에는 대사, 평가, 평가 repair/retry, 발화 분류, 클립 선택을 각각 포함한다. TTS 연결 시간과 오디오 길이, 미디어 전송·저장도 별도 기록한다. 가격과 계정 quota가 없는 상태에서 월 비용이나 실제 최대 인원을 확정하지 않는다.

## 5. 목표 실행 구조

```text
iOS ── POST/SSE ── api-svc ── 내부 SSE ── chat-svc inline ── dialogue provider
                      │                         │
                      │                         └─ Chat DB: 대사 + 평가 job + terminal outbox
                      │                                      │                │
                      │                             bounded 평가 추론          │
                      │                                      │                │
                      │                             검증된 결과를 영속 저장     │
                      │                                      │                │
                      │                             짧은 순차 projection       │
                      │                                                       │
                      └──────────── 멱등 terminal callback ◀── delivery worker

API DB의 종료/정산 job ── 제한된 실행기 ── chat finalize ── API DB 원장·진행 반영

확정 대사 ── 유효기간이 있는 발화 요청 ── voice ── bounded PCM ── gateway ── WebRTC
```

PostgreSQL은 비즈니스 상태와 복구할 작업의 정본이다. 정상 inline draft를 token마다 DB에 쓰거나 broker를 통해 우회시키지 않는다. 알림은 실행기를 깨우는 최적화이며, 알림 유실 시 DB의 미완료 작업을 다시 찾아야 한다.

## 6. 평가 실행과 결과 반영을 분리한다

### 6.1 근거

`build_assessment_prompt_input`은 평가할 턴의 확정 user/character 쌍, 그 이전 대화 전사, 고정 콘텐츠를 사용한다. 앞선 평가 점수나 projection cursor를 입력받지 않는다. 일반 writer도 평가 결과를 입력받지 않는다.

따라서 **추론은 같은 run의 여러 턴도 병렬 실행할 수 있고, 점수·증거 반영만 턴 순서를 지키면 된다.** 기존의 `assessed_through_turn`과 제출 집합 검증은 정확성의 기반으로 유지한다. 동시성 개선과 모델·평가 의미 변경을 한 PR에서 섞지 않는다.

### 6.2 실행기

- 배치 전체를 기다리는 루프를 실행 슬롯이 비면 즉시 다음 작업을 가져오는 루프로 바꾼다. 빈 슬롯 수 이상을 미리 claim하지 않는다.
- 동시 실행 상한은 초기에는 현재 값 4를 유지해 scheduler 자체의 효과를 비교한다. 같은 run의 병렬 추론은 최초 2개를 시험용 공정성 상한으로 시작하며, 다른 run의 작업이 굶지 않게 가장 오래된 누락 턴과 정산 대기 작업을 우선한다.
- run별 상한을 전역 보장으로 제공할 때는 DB claim 단계의 run별 permit으로 강제한다. 프로세스 안의 semaphore만으로 전역 상한을 주장하지 않는다.
- 긴 외부 호출은 실제 완료될 때까지 실행 슬롯을 점유한다. 취소된 coroutine 뒤에 살아 있는 blocking thread가 있으면 슬롯을 먼저 반환하지 않는다.
- lease는 DB 시계로 발급·갱신하고 소유 token/version이 맞는 실행만 결과를 기록한다. lease 만료와 provider timeout은 별개로 다룬다.

### 6.3 검증된 결과의 영속화와 projection

현재 저장은 결과·projection·DONE을 한 트랜잭션으로 묶고 CAS 경합을 재시도한다. 이 기반을 버리지 않고, **검증된 모델 결과를 저장한 이후에는 projection 재시도 때문에 모델을 다시 부르지 않도록** 확장한다.

- 결과에는 기존 run/turn/assessor pin 멱등키, 원문 입력의 fingerprint, 검증된 payload를 고정한다.
- 결과를 저장하는 짧은 트랜잭션에서 inference job 완료와 projection 필요 표시를 함께 기록한다. 기존 `turn_assessments` payload는 같은 키에서 덮어쓰지 않는다.
- projector는 run의 aggregate를 짧게 잠그고 `assessed_through_turn + 1`부터 연속으로 존재하는 결과만 적용한다. 대사 생성용 run 상태와 평가 aggregate의 기존 잠금 순서를 문서화하고 역순 잠금을 추가하지 않는다.
- 결과 저장 직후 실행기가 종료되어도 projection 작업이 남아야 한다. projection 표시는 요청 version과 처리 version으로 완료를 판정해 처리 도중 들어온 결과를 놓치지 않는다.
- 결과가 3→2→1 순서로 도착해도 최종 상태는 1→2→3 순서 적용 결과와 같아야 한다. 앞선 결과가 없으면 뒤의 결과는 저장하되 cursor는 건너뛰지 않는다.
- 정산 barrier는 job의 DONE 개수가 아니라 실제 projection cursor가 cutoff에 도달했는지 검사한다.

### 6.4 실패와 3개 제한

`status != DONE` 세 개를 세는 현재 제한을 정확성 규칙으로 유지하지 않는다. 또한 제한을 삭제하는 것만으로 무제한 작업을 받지도 않는다.

변경 순서는 scheduler·결과 복구·전체 작업 예산을 먼저 배포하고, 기존 제한과 새 admission 결정을 함께 기록하는 shadow 단계를 거쳐 새 정책으로 전환하는 순서다. 정상적인 run의 짧은 평가 지연 때문에 입력을 막는 빈도를 줄이는 것이 목표다.

새 admission은 평가 대상 턴에 필요한 전체 미처리 작업 예산을 생성 접수 시점에 원자적으로 예약한다. 확정 시 동일 예약을 평가 작업으로 넘기고, **해당 턴이 projection cursor에 실제로 반영될 때** 반환한다. 검증 결과를 저장했더라도 앞선 gap 때문에 미반영 상태라면 예약을 유지한다. 따라서 추론과 projection 중 어느 쪽이 멈춰도 전체 적체가 예산 밖에서 늘지 않는다.

generation 실패·취소·만료 복구의 반환은 DB에 고정된 예약 ID·attempt·terminal 상태를 조건으로 수행한다. coroutine 취소만으로 반환하지 않는다. shield된 commit이 성공했다면 평가 작업으로 이전된 예약을 취소 경로가 반환할 수 없어야 한다. 반환·이전·중복 요청·회수는 멱등하게 처리하고, queue 임계값 조회 후 별도로 INSERT하는 방식은 사용하지 않는다.

예산은 `허용 peak 평가 도착률 × 허용 적체 시간`과 전체 DB·provider 용량을 기준으로 시험 프로파일별 산출한다. 초기 검증의 적체 시간 후보는 30초이며 운영 확정값이 아니다. 전체 예산과 회원별 공정성 예산을 함께 둔다. run별 3개 제한은 새 예산이 작동하는 cohort부터 비활성화한다.

일시적인 provider 429/timeout은 jitter와 backoff, provider별 제한으로 처리한다. 영구적인 콘텐츠·검증 실패는 별도 blocked 상태와 운영 복구 대상으로 남긴다. blocked 작업은 실행 슬롯을 점유하지 않지만 전체 미처리 credit과 회원별 미해결 작업 예산에는 계속 포함한다. 실패를 성공으로 바꾸거나 끝없는 즉시 재시도를 하지 않는다. 동일 pin의 명시적인 재처리와 감사 기록을 제공한다. 정산 없이 포기·종료가 확정된 run의 예약을 반환할 때도 기존 lifecycle 계약을 따르며, 해당 job을 더 이상 실행 대상으로 취급하지 않는 전이와 조건부 반환을 함께 기록한다. 단순 시간 경과나 운영 카운터 초기화로 예약을 반환하지 않는다.

평가 장애가 지속되어 예산이 소진되면 새 평가 대상 작업을 명시적으로 거절한다. 생성 중인 작업과 이미 접수된 정산은 보호한다. 평가가 없는 FREE_CHAT에는 이 평가 전용 제한을 적용하지 않는다.

## 7. 프로세스·서비스·provider 예산을 함께 관리한다

### 7.1 프로세스 예산과 전체 예산

생성, 평가, 최종 결과 전달, 정산, 발화 분류, TTS, 클립 선택의 실행 슬롯과 HTTP 풀을 구분한다. 숫자가 다른 이름의 환경변수로 존재하는 것만으로 보호가 구현됐다고 간주하지 않는다. 특히 현재 `RQC_PROVIDER_MAX_CONCURRENCY`가 실제 호출에 연결되지 않은 점을 제거한다.

1차에는 명시적인 역할별·모델 quota 그룹별 예산을 replica 상한과 함께 배포한다. **최대 replica, rolling surge, 기존 호출을 처리하는 terminating/draining 프로세스의 중첩을 포함한 슬롯 합계가 승인된 provider 동시 요청 예산을 넘지 않아야 한다.** drain 종료가 확인되기 전에는 그 프로세스의 할당을 새 프로세스에 중복 배정하지 않는다. 요청 취소·lease 만료만으로 외부 provider의 연산이 중단됐다고 가정하지 않고, 종료가 불확실한 요청을 위한 보수적인 여유와 재시도 예산을 둔다. RPM/TPM은 동시성만으로 제한되지 않으므로 역할별 시작률과 입력·출력 token 예산도 별도로 관리한다. repair·retry도 이 예산을 사용한다.

고정된 전체 할당을 배포 도구가 검증할 수 없는 탄력 확장이 필요해지면 만료·갱신이 있는 분산 permit을 별도 작업으로 도입한다. 이 단계까지 정적 할당을 넘어서는 자동 확장을 허용하지 않는다. 같은 provider 계정의 공유 quota를 모델 이름만 다르다는 이유로 중복 배정하지 않는다.

### 7.2 api-svc

- SSE, 짧은 run 조회, 정산용 HTTP client/pool을 분리한다.
- clip picker는 인증·문맥 조회를 짧은 DB transaction에서 완료하고 모델 호출 전에 연결을 반환한다. 별도 실행 한도와 deadline을 둔다.
- 정산 실행기는 제한된 runner만 job을 claim하게 한다. `/end`와 `ensure_run` waiter가 그 제한 밖에서 직접 작업을 실행하지 않게 바꾼다.
- 초기에는 api-svc 프로세스 내부에 유지한다. 여러 프로세스의 runner 합계와 정산 전용 HTTP·DB 예산을 계산한다. API 확장과 정산 처리량을 독립 조정해야 하는 측정 결과가 나오면 같은 DB job 계약을 사용하는 별도 실행 역할로 분리한다.
- waiter는 완료 결과를 기다릴 수 있지만 작업의 소유자가 아니다. 프로세스별 공유 알림과 완만한 fallback polling으로 동일 job의 중복 조회를 합친다. 알림 유실은 결과 유실로 이어지지 않는다.
- 내부 chat finalize의 대기는 짧게 유지할 수 있는지 평가하되, 공개 iOS 응답을 processing `200`으로 바꾸지 않는다. 필수 평가 실패는 운영에서 식별할 수 있어야 한다.

### 7.3 DB와 오래 유지되는 메모리

총 DB 연결 예산은 `sum(역할별 최대 프로세스 수 × (pool + overflow)) + 배포 중 추가·종료 대기 프로세스의 연결 + migration/운영 여유`로 계산한다. RDS를 공유하는 API·Chat·Voice를 모두 포함한다. pool timeout을 늘리는 방식으로 포화를 숨기지 않는다.

run 객체·파이프라인·관측 메모리는 각각 count/byte/TTL 상한을 둔다. 캐시 eviction은 DB의 확정 상태를 삭제하지 않는다. 연결이 끝난 세션과 완료된 run의 참조가 남지 않는지 soak 시험으로 확인한다.

FREE_CHAT 전사·선행 통화 누적에 따른 입력 token/메모리 증가도 측정한다. 캐시 제한과 전체 프롬프트 입력량 제한은 다른 문제다. 요약·compaction은 현재 원문 유지 정책을 변경하므로 품질 검증과 사용자 결정을 거치는 별도 설계로 분리한다. 1,000명 지원 보고서에는 검증한 대화 길이와 선행 통화 길이를 반드시 적는다.

## 8. 음성은 별도 자원 경계로 다룬다

- voice의 발화 분류, 활성 pull 응답, Fish 연결, 메모리 오디오, 저장 대기 작업, spool 바이트를 각각 제한한다. 메모리 한도에 도달한 뒤 이미 큰 buffer를 할당하는 방식을 피한다.
- 32줄의 TTS 연결을 모두 미리 여는 방식을 bounded lookahead로 바꾼다. 최초 비교값은 현재 줄과 다음 한 줄이며, TTFA와 메모리 변화로 검증한다.
- Fish의 push callback은 downstream의 `await drain`을 따라 멈추지 않는다. byte 상한 초과 시 해당 생성 연결을 취소하고 실패를 기록하는 경로를 구현한다. 검증하지 않은 transport pause를 backpressure로 가정하지 않는다.
- gateway FIFO는 chunk 수가 아닌 PCM byte 수로 제한한다. 큰 chunk도 한도 안에서 나눠 받아 엄격한 제한을 지킨다. pacer의 무한 목록은 고정 크기 ring 또는 histogram으로 바꾼다.
- gateway에는 전역 session 수·PCM 메모리·활성 source 한도를 둔다. 기존 세션을 보호하면서 초과 새 접속을 명시적으로 거절한다.
- 발화 요청은 call epoch, turn/utterance ID, 순번, 짧은 expires_at을 갖는다. DB outbox를 사용하더라도 기한이 지난 실시간 음성을 무기한 재전송하지 않는다. chat-svc의 음성 dispatch는 확정 커밋과 같은 트랜잭션에 기록하는 짧은 TTL outbox로 전환하는 후보를 포함한다.
- 수락, 합성 완료, gateway dequeue, 기기에서 재생 완료는 서로 다른 상태다. 현재 서버 dequeue를 실제 사용자가 들었다는 확인으로 쓰지 않는다.
- 재접속 시 이미 중단된 TTS source를 자동 재합성하는 정책은 중복 발화·비용 관점에서 재검토한다. 같은 call epoch의 유효한 짧은 carryover만 재사용하고, 기기 확인이 필요한 재개 UX는 iOS 협업 계약으로 분리한다.
- 업로드 실패 시 spool이 쌓이는 양과 디스크 여유를 admission에 연결한다. pending upload 파일을 정리하여 저장 성공으로 위장하지 않는다.

## 9. 계측과 검증 기준

### 9.1 지표

run/job/attempt/trace ID로 문제를 연결하되 ID와 사용자 정보는 metric label로 쓰지 않는다. 로그·trace에 상관관계를 두고 metric은 role/provider/status 등 낮은 cardinality를 유지한다.

- 생성: 접수 대기, provider TTFT/전체 시간, 실제 활성 슬롯, 출력 확정 지연, 취소 후 잔존 호출을 기록한다.
- 평가: queue age, 실제 in-flight, provider 시간, 결과 저장 지연, projection 지연·누락 cursor, retry/FAILED, lease 회수를 기록한다.
- API/DB: 활성 SSE, 각 HTTP pool 대기, DB checkout 대기, transaction 시간, event-loop 지연을 기록한다.
- 정산: end intent 접수부터 완료까지의 시간, 실행 대기와 원격 대기를 구분하고 가장 오래된 미완료 작업을 기록한다.
- 음성: 분류·합성 TTFA, Fish 연결 수, buffered PCM bytes, gateway 세션·FIFO bytes, dropped/expired/cancelled 발화, spool bytes를 기록한다.
- 비용: 입력·출력 token, 모델 호출과 repair/retry, 합성 오디오 초, 업로드·전송 바이트를 구분한다.

### 9.2 제안된 통과 기준

다음 값은 설계용 acceptance target이며 현재 달성했다고 주장하지 않는다. 실제 provider 고유 지연과 서버가 추가한 지연을 별도로 보고한다.

| 항목 | 제안 기준 |
|---|---|
| 서버가 추가하는 생성 접수·전달 지연 | 정상 부하에서 p95 250ms 이하이며 provider 시간은 별도 보고한다. |
| 평가 queue wait | 정상 부하에서 p95 2초 이하를 목표로 하고 결과 저장·projection 시간을 따로 보고한다. |
| 평가 projection | 필요한 연속 결과가 모두 저장된 뒤 p95 1초 이내에 반영한다. |
| 확정 턴의 API 이력 반영 | 내부 정상 부하에서 p95 1초 이내를 목표로 한다. |
| 장애 없는 정상 부하의 서버 오류 | 예상하지 않은 5xx/timeout은 0.1% 미만을 목표로 한다. 정상 시도와 의도적인 과부하 거절을 별도 집계한다. |
| 정합성 | 중복 턴·진행도 중복 반영·평가 누락을 건너뛴 정산·잘못된 call 반영은 0건이어야 한다. |
| 과부하 | 설정된 slot/byte/job 예산을 넘지 않고, 새 작업을 1초 이내에 명시적으로 거절해야 한다. |
| 메모리·세션 회수 | 2시간 steady load에서 workload가 일정할 때 메모리가 지속 증가하지 않아야 한다. 종료 후 활성 slot/세션/버퍼가 정해진 정리 기한 내 기준선으로 돌아와야 한다. |
| 복구 | 재시작 이후 모든 접수 작업이 완료·재시도·명시적 blocked 중 하나로 설명 가능해야 한다. 복구 시간은 lease+재검색 간격+다음 실행 대기 예산 안에 있어야 한다. |

### 9.3 시험 순서

1. fake dialogue/assessor/TTS로 서버 자체의 병목을 분리한다. 기존 20-run canary smoke를 대규모 부하 시험으로 오인하지 않는다.
2. 10→30→100명으로 올려 일반·높은 활동량을 각 30분 시험하고 100명에서 2시간 soak을 실행한다.
3. 정상 도착률의 2배를 30초씩 주는 burst, 20% 재접속, 느린 SSE 소비자·느린 PCM 소비자를 별도 시험한다.
4. 작은 provider 호출 예산을 승인된 한도 내에서 사용해 모델 지연·quota·비용을 확인한다. fake 시험 통과를 실제 provider 지원 인원으로 환산하지 않는다.
5. 동일 조건을 300→1,000명에 적용한다. 1,000명 연결만 유지한 결과와 실제 15/66.7턴·초 결과를 분리한다.
6. worker kill, 결과 저장 직후 kill, DB 단절, provider429, projection 실패, 음성 disconnect·업로드 장애를 주입한다.

부하 도구는 정상 클라이언트의 run당 활성 생성 1개 규칙을 지킨다. 응답 지연 때문에 실제 요청 발행률이 낮아졌다면 계획된 도착률·실제 발행률·지연 또는 누락된 시작을 모두 보고하여 처리량을 과장하지 않는다. 긴 FREE_CHAT과 선행 전사 누적을 포함하며, fake 시험용 토큰 크기·오디오 길이를 보고서에 고정한다.

## 10. 전면 분리로 넘어가는 조건

전면 분리는 인원 숫자만으로 결정하지 않는다. 아래 조건이 측정되면 해당 역할만 우선 분리한다.

| 관측 결과 | 다음 설계 |
|---|---|
| API의 일반 요청과 장시간 SSE가 메모리·재배포 수명 때문에 서로 간섭하고 풀·상한 조정으로 해결되지 않는다. | SSE 연결 역할을 분리하고 기존 공개 URL 뒤에서 라우팅한다. |
| inline 생성의 수명·배포 중단·CPU/메모리 특성이 HTTP 역할과 충돌한다. | 현재 멱등·확정 이벤트 계약을 보존하는 별도 생성 실행 서비스를 새로 설계한다. 레거시 generation-worker를 그대로 복구하지 않는다. |
| indexed PostgreSQL job claim·알림·복구 조회가 비즈니스 DB 지연을 지배한다. | durable outbox를 유지하면서 전달 transport를 broker로 바꾸는 비교 시험을 한다. broker 제품은 요구사항·운영 여건을 확인한 뒤 선택한다. |
| 정산 runner와 API replica를 독립적으로 조정해야 한다. | api-svc DB job을 소비하는 별도 정산 실행 역할로 옮긴다. chat-svc에 중복 소유권을 만들지 않는다. |
| 하나의 gateway가 CPU·대역폭·PCM 예산을 채운다. | 여러 gateway에 세션을 배치하고 admission이 보장하는 실제 여유량으로 신규 세션을 분배한다. |

## 11. 배포와 되돌리기

변경은 schema 확장 → 호환 reader/worker → shadow 계측 → 소규모 cohort → 전체 적용 → 구 경로 제거 순서로 진행한다. 데이터 reset이나 기존 평가 덮어쓰기를 요구하지 않는다.

새 평가 결과/projection 상태를 구 worker가 해석하지 못한다면 해당 단계의 롤백은 구 바이너리 재배포가 아니다. 새 reader를 유지한 채 동시성을 1로 낮추고 admission을 이전 정책으로 돌린다. 새 쓰기 상태를 도입하기 전에 구·신 worker 공존 가능 여부를 PG 테스트로 증명하고 불가능하면 해당 역할을 drain 후 교체한다.

초기 cohort에서 정합성 오류가 한 건이라도 나오면 확대를 중지한다. 큐가 정상 부하에서 계속 증가하거나, 종료 후 메모리·permit이 회수되지 않거나, provider quota/DB 대기 예산을 넘으면 이전의 검증된 동시성으로 축소한다. 이미 커밋된 대화·평가·종료 intent는 유지하고 복구 작업으로 처리한다.

## 12. 주요 코드 근거

- Chat: `application/assessment_input.py`, `domain/prompting/split_inputs.py`, `assessment_worker/loop.py`, `application/chapter_runtime.py`, `adapters/storage/postgres/repository.py`, `application/inline_generation.py`, `ports/chapter_run_repository.py`, `application/chapter_close.py`.
- API durable branch: `app/services/conversation/finalization.py`, `finalization_worker.py`, `app/main.py`, `app/api/routes/characters.py`, `app/api/routes/conversation_stream.py`.
- Voice: `server/application/delivery/script-stream.mjs`, `script.mjs`, `server/adapters/outbound/fish/live.mjs`, `server/application/delivery/asset-recorder.mjs`.
- Gateway: `src/rtc_gateway/audio/fifo.py`, `media/pacer.py`, `session/cue.py`, `session/registry.py`, `session/lifecycle.py`.
- Infra: `terraform/envs/prod/20-platform/tier.tf`, `main.tf`, `terraform/envs/prod/10-data/main.tf`.
