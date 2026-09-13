# 준비된 명령 실행 구조: 동결 비교와 최종 판정

작성일 2026-09-13. **전체 판정: FAIL.** 두 시나리오 모두 양쪽에서 목표를 놓쳤다. 이 문서는
실패를 포함한 완결된 검증 산출물이며 성능 목표 달성을 뜻하지 않는다. **비교 판정은
INCOMPLETE이다.** 네 번의 실행은 하나의 하네스로 돌았고 manifest와 실제 상한도 일치했는데,
여기서 일치했다는 말은 `COMPARED_LIMIT_FIELDS`가 비교 대상으로 지정한 17개 설정 상한이 모두
같았다는 뜻이다. 비교 가능한 정산 동시 실행 상한 `CALL_FINALIZATION_CONCURRENCY`는 양쪽 모두
4로 고정됐다. control lane은 baseline이 상한 15를 발표하고 revised는 발표하지 않는데, 이 차이는
R01이 의도한 결과이므로 비교 대상에서 제외했고 기록만 남긴다. 그럼에도 계획 Task 2가 요구한
요청별 실제 execution service time은 Chat 명령 단계 분해가 디스크에 남지 않아 계산하지 못했다.
필수 단계 자료가 빠지면 comparison을 INCOMPLETE로 둔다는 계획 규정에 따라 그렇게 판정한다.

## 동결한 네 소스

| side | Chat business | Chat worktree HEAD | API | 경로 |
|---|---|---|---|---|
| baseline | `290c2c82` | `7cbe2979` | `7a116ab` | `/private/tmp/rqc-r04-baseline-chat-290c2c82`, `/private/tmp/rqc-r04-baseline-api-7a116ab` |
| revised | `69b0e6cc` | `11f19cba` | `95b92b64` | `/Users/johnhuh619/.codex/worktrees/160d/relationship-quest-chat`, `/private/tmp/rqc-completion-progress-api-20260912` |

baseline worktree의 HEAD가 동결 commit과 다른 것은 공통 하네스 overlay 때문이다. business
tree는 움직이지 않았다. `HEAD:src`와 `290c2c82:src`가 같은 객체
`e26932bf747cc377d0a44dac40a5e466f8db1175`이고, 이것을 source guard가 실행 전에 매번 확인한다.
하네스 digest는 네 실행 모두 `8f1a7f48c2b9...`로 같다. 두 저장소의 `uv.lock`과
`pyproject.toml`은 양쪽이 바이트 단위로 같으므로 의존성 차이는 없다.

원시 자료는 `/private/tmp/rqc-r04-{end100,normal1000}-{baseline,revised}-F`에 있고 커밋하지
않았다.

## 판정

| 항목 | 결과 | 근거 |
|---|---|---|
| end100 | **FAIL** | 양쪽 모두 p95가 3초를 넘었다. baseline 5,123ms, revised 5,071ms. |
| mixed | **FAIL** | 예상 밖 용량 오류가 baseline 89건, revised 77건 남았고 busy 미시작이 6건과 25건이다. server-added 지연 gate는 양쪽 모두 실패했고, assessment gate는 revised만 실패했다. |
| correctness | 조건부 통과 | 실패 0, 미완료 0, 모든 요청 종료, downstream latency gate 통과, cleanup 완료. 다만 용량 거절이 남는다. |
| comparison | **INCOMPLETE** | 같은 하네스, 같은 workload, 비교 대상 17개 상한 일치까지는 확인했다. 그러나 계획 Task 2가 요구한 요청별 실제 execution service time을 Chat 명령 단계 분해가 없어 계산하지 못했다. |

## 동시 종료 100건

| 지표 | baseline | revised | 차이 |
|---|---|---|---|
| p50 | 3,127 ms | 3,210 ms | +83 |
| **p95** | **5,123 ms** | **5,071 ms** | **-52** |
| p99 | 5,244 ms | 5,126 ms | -118 |
| max | 5,263 ms | 5,137 ms | -126 |
| 요청 / 실패 / 503 | 100 / 0 / 0 | 100 / 0 / 0 | - |
| burst 창 | 5.27 s | 5.14 s | -0.13 |

**개선본은 빨라지지 않았다.** p95 차이 52ms는 5초 구간의 1%이고 같은 호스트에서 연속 실행한
두 표본의 차이다. R02의 병렬 실행과 R03의 종류 교대가 end100 p95를 의미 있게 바꾸지 않았다고
읽어야 한다. 통과하지 못한 gate는 양쪽 모두 `end_p95_under_three_seconds` 하나뿐이고 나머지는
전부 통과했다. 503 없음, 실패 없음, observer·capacity queue·REST lane·Chat 접수 거절 전부 0,
모든 요청이 응답을 받았고 telemetry 무결성도 통과했다.

## 정상 부하 1,000명 / 300 활성 / 15 arrivals per second / 300초

작업별 지연(ms)과 결과다. **아래 표의 p50부터 max까지는 모두 시도 전체 기준이며 실패한 시도를
포함한다.** `opening`과 `message`에는 실패가 있고 그 실패는 빠른 503 거절이므로, 두 작업의
시도 전체 백분위수는 성공 전용 백분위수보다 낮게 나온다. 실패한 시도의 p50은 baseline에서
opening 11.1ms와 message 37.2ms이고, revised에서 opening 9.9ms와 message 13.6ms이다. 성공 전용
값은 표 바로 아래에 따로 싣는다. `end`는 1,300건이 양쪽 모두 전부 성공했으므로 두 기준이 같고
미완료 종료도 존재하지 않는다.

이 표는 전체가 아니라 부분 집합이다. `final_history`를 싣지 않았는데, 이 작업은 양쪽 모두
1,000건이고 값이 거의 같다. baseline은 p50 19.2ms와 p95 30.6ms이고 revised는 p50 19.6ms와
p95 30.0ms이며 실패는 양쪽 모두 0건이다.

| 작업 | side | 건수 | 성공 | 실패 | p50 | p95 | p99 | max |
|---|---|---|---|---|---|---|---|---|
| call_start | baseline | 1,300 | 1,300 | 0 | 19 | 52 | 95 | 155 |
| call_start | revised | 1,300 | 1,300 | 0 | 19 | 58 | 92 | 194 |
| opening | baseline | 1,376 | 1,300 | 76 | 303 | 11,163 | 11,911 | 12,362 |
| opening | revised | 1,370 | 1,300 | 70 | 307 | 12,588 | 13,752 | 14,198 |
| message | baseline | 4,342 | 4,329 | 13 | 712 | 2,097 | 3,945 | 4,512 |
| message | revised | 4,335 | 4,328 | 7 | 719 | 1,871 | 4,119 | 4,576 |
| end | baseline | 1,300 | 1,300 | 0 | 1,132 | 14,792 | 17,988 | 19,593 |
| end | revised | 1,300 | 1,300 | 0 | 1,141 | 15,962 | 19,828 | 21,045 |
| history | baseline | 1,124 | 1,124 | 0 | 38 | 85 | 130 | 177 |
| history | revised | 1,130 | 1,130 | 0 | 38 | 89 | 116 | 194 |
| clip | baseline | 4,329 | 4,329 | 0 | 107 | 123 | 145 | 192 |
| clip | revised | 4,328 | 4,328 | 0 | 107 | 127 | 160 | 230 |

성공 전용 백분위수는 실패한 시도를 빼고 다시 계산한 값이다. 실패가 존재하는 두 작업만 싣는다.
나머지 작업은 실패가 0건이어서 위 표의 값이 그대로 성공 전용 값이다.

| 작업 | side | 성공 건수 | p50 | p95 | p99 | max |
|---|---|---|---|---|---|---|
| opening | baseline | 1,300 | 307.5 ms | **11,192.9 ms** | 11,911.1 ms | 12,361.6 ms |
| opening | revised | 1,300 | 311.1 ms | **12,678.3 ms** | 13,751.5 ms | 14,198.4 ms |
| message | baseline | 4,329 | 712.5 ms | 2,100.2 ms | 3,945.0 ms | 4,512.4 ms |
| message | revised | 4,328 | 719.5 ms | 1,871.0 ms | 4,118.9 ms | 4,575.5 ms |

예정 4,500 turn 중 baseline은 4,494건이 시작하고 6건이 busy로 시작하지 못했으며, revised는
4,475건이 시작하고 **25건이 busy로 시작하지 못했다.** busy 미시작은 성공률 분모에서 숨기지
않고 여기에 따로 적는다. 실제 시작률은 14.98/s와 14.92/s다.

실패는 양쪽 모두 `CHAT_STREAM_CAPACITY_EXCEEDED` 한 종류뿐이다. baseline 89건(opening 76,
message 13), revised 77건(opening 70, message 7)이다. 두 실행의 요청 소유권 거절은 각각 89건과
77건이고 **전부 이유가 `request_owner_capacity_full`이다.** 거절이 일어난 위치는 서로 다른 두
축으로 나누어 읽어야 한다. 용량 단계(capacity phase)로는 전부 `preparation`에서 발생했고, 이는
요청이 stream으로 승격되기 전에 거절됐다는 뜻이다. workload 단계(workload phase)로는 전부
`paced`에서 발생했고, 이는 초당 15건으로 유입을 조절하던 구간에서 거절됐다는 뜻이다. 두 축은
같은 축이 아니므로 한 줄로 이어 읽으면 안 된다. workload 단계 기준으로 `initialization`과
`cleanup`에서는 거절이 한 건도 나오지 않았다. R00이 보존 자료에서 본 것과 같은 모양이다.

**revised가 mixed에서 더 낫지 않다.** 용량 오류는 12건 줄었지만 busy 미시작이 19건 늘었다.
end p95는 1,170.4ms 나빠졌고 opening p95는 성공 전용 기준으로 1,485.5ms 나빠졌다. 시도 전체
기준으로 읽으면 같은 값이 1,425.4ms인데, 실패한 빠른 거절이 baseline 쪽 백분위수를 더 많이
끌어내렸기 때문에 차이가 작아 보인다. 좋아진 항목은 두 가지다. message p95가 성공 전용 기준으로
229.2ms 좋아졌고, 아래에 싣는 server-added 지연 p95가 222.8ms 좋아졌다. 다만 server-added는
양쪽 모두 gate를 통과하지 못했으므로 이 개선이 판정을 바꾸지는 않는다.

### server-added 지연 gate

하네스는 API ASGI 진입부터 마지막 응답 본문까지의 시간에서 provider가 실제로 쓴 구간을 뺀
나머지를 server-added로 정의하고, 그 p95가 250ms 이하일 때만 `latency_passed`를 참으로 둔다.
**두 실행 모두 이 gate를 통과하지 못했다.**

| 지표 | baseline | revised | gate |
|---|---|---|---|
| server-added p50 | 202.6 ms | 209.7 ms | - |
| **server-added p95** | **1,566.1 ms** | **1,343.3 ms** | **250 ms 이하** |
| server-added p99 | 3,425.8 ms | 3,599.3 ms | - |
| server-added max | 3,945.4 ms | 4,060.9 ms | - |
| 표본 / 누락 / 무효 | 4,329 / 0 / 0 | 4,328 / 0 / 0 | - |

이 표가 계획이 요구한 정정이다. 계획은 대표 표본의 0.13초에서 0.22초를 전체 server-added
지연으로 일반화하지 말라고 했다. 실측 p50인 202.6ms와 209.7ms는 그 구간 안에 들어오지만, p95는
gate의 6.3배(baseline)와 5.4배(revised)에 이른다. 대표 표본만 보면 통과로 착각할 수 있고 실제로는
양쪽 모두 FAIL이다. 누락과 무효 표본이 양쪽 모두 0건이므로 `latency_passed`가 거짓인 이유는
표본 부족이 아니라 오직 p95가 250ms를 넘었기 때문이다. revised가 이 지표에서 222.8ms 빨라졌다는
사실도 함께 적는다. 이 문서는 다른 대목에서 revised가 나아지지 않았다고 적고 있으므로, 개선이
나타난 지표를 빠뜨리지 않는다.

## 가장 큰 실제 대기 구간

요청 소유자의 다섯 구간을 실제 겹치지 않는 command-stage 구간으로 재면 binding이 지배한다.
p95끼리 빼서 만든 값이 아니라 각 구간의 실측 표본이다.

| 구간 | revised p50 | revised p95 | max | 표본 |
|---|---|---|---|---|
| preparation | 42.1 ms | 127.1 ms | 315.5 ms | 5,628 |
| **binding** | **198.0 ms** | **10,902.5 ms** | 13,179.4 ms | 1,300 |
| upstream | 42.7 ms | 1,215.0 ms | 3,651.8 ms | 5,628 |
| stream | 600.8 ms | 790.4 ms | 1,218.1 ms | 5,628 |
| cleanup | 0.005 ms | 0.008 ms | 0.042 ms | 5,628 |

R00이 관측 없음으로 남겼던 `upstream`과 `cleanup`이 이번에 처음 실측됐다. cleanup은 실제로
매우 짧다.

표를 읽을 때 다섯 구간의 표본 수가 같지 않다는 점을 함께 보아야 한다. `binding`의 표본은
1,300건이고 나머지 네 구간은 5,628건이다. `binding`은 종료 요청에만 존재하는 구간이어서 종료
건수만큼만 표본이 생기고, 나머지 네 구간은 opening과 message를 포함한 모든 소유자 요청에서
생긴다. 따라서 **binding이 지배한다는 진술은 사실이지만, 그 지배는 다른 모집단 위에서
성립한다.** 다섯 줄을 한 모집단을 구간별로 쪼갠 분해로 읽으면 안 되고, 종료 요청 1,300건이 겪는
가장 긴 구간이 binding이라고 읽어야 한다.

그리고 R03이 R04에게 먼저 보라고 한 binding 분해가 소유자를 지목한다.

| 이유 | p95 | 총 시간 | 비중 |
|---|---|---|---|
| **session_due** | **10,542.4 ms** | 1,683,906 ms | **84.4%** |
| session_http | 143.4 ms | 86,128 ms | 4.3% |
| identity_lookup | 97.4 ms | 44,289 ms | 2.2% |
| binding_commit | 92.8 ms | 41,513 ms | 2.1% |
| 미귀속 | - | 138,243 ms | 6.9% |

겹친 시도로 두 이유에 모두 계상된 시간은 0이다. 미귀속 138초는 0으로 반올림하지 않고 미귀속으로
보고한다. R03이 정한 읽는 법에 따르면 **binding 대기가 `session_due`로 몰렸으므로 원인은 API
dispatch다.** Chat(`session_http` + `identity_lookup`)은 합쳐서 6.5%, API의 DB(`binding_commit`)는
2.1%다. `session_due`는 아직 claim되지 않은 시간, 시도 사이의 간격, 재시도 backoff를 한 칸에
담으므로 이 값이 전부 슬롯 부족이라고 읽으면 안 된다. 이 분해가 다음 수정이 향할 곳을 지목한다.

**이 분해는 revised 쪽에만 있다.** baseline은 command-stage 모듈이 없어 legacy stream_capacity
사건으로 되돌아가며, 집계기가 그것을 `inclusive_fallback`으로 표시하고 `upstream`과 `cleanup`은
`not_observed`로 남긴다. baseline의 binding p95 9,883.6ms는 binding 안에 다른 구간을 포함한
값이므로 revised의 배타적 10,902.5ms와 직접 비교하거나 빼면 안 된다.

## 겹침으로 직접 계산한 동시 실행 수

계획은 동시 실행 수를 백분위수끼리 빼서 만들지 말고 active stage의 겹침으로 직접 계산하라고
했다. 이 문서는 지금까지 빼서 만들지 않았다는 사실만 적고 실제 값을 싣지 않았다. Chat 쪽은 명령
단계 분해가 없어 계산이 불가능하지만, API 쪽은 revised normal1000이 남긴 551,143건의 명령 단계
기록으로 계산할 수 있으므로 그 결과를 여기에 싣는다. 각 단계의 시작과 끝 시각을 그대로 훑어
겹친 구간의 수를 센 값이며 추정이 아니다.

| API 단계 | 성격 | 표본 | 최대 동시 | 활성 구간 평균 동시 | 활성 구간 합 |
|---|---|---|---|---|---|
| dispatch_queue | 대기 | 8,961 | 1 | 1.00 | 0.07 s |
| **dispatch_claim** | 실행 | 8,961 | **4** | **1.79** | 94.09 s |
| settlement_commit | 실행 | 6,338 | 7 | 2.43 | 107.82 s |
| http_send | 실행 | 3,900 | 4 | 1.58 | 110.26 s |
| completion_receive | 실행 | 2,438 | 4 | 1.55 | 15.12 s |
| intent_commit | 실행 | 1,300 | 4 | 1.32 | 17.33 s |
| observer_wait | 대기 | 1,300 | 165 | 14.51 | 299.54 s |
| response_end | 실행 | 1,300 | 1 | 1.00 | 0.01 s |

읽는 법은 두 가지다. 첫째, 실제로 일을 하는 단계의 동시 실행 수는 작다. `dispatch_claim`은 동시
4를 넘은 적이 없고 이 값은 배경 DB 상한 B=4와 같다. 활성 구간 평균은 1.79이므로 대부분의 시간
동안 두 건 미만이 함께 돌았다. 둘째, 크게 보이는 165는 실행이 아니라 대기다. `observer_wait`는
관측 결과를 기다리는 구간이므로 이 숫자를 동시 실행 수로 읽으면 안 된다. 실행 단계 중에서는
`settlement_commit`의 최대 7이 가장 높고, 이 단계는 B=4 lane에 묶여 있지 않다.

이 계산은 revised 쪽에만 있다. baseline은 명령 단계 모듈이 없어 같은 계산을 할 수 없으므로 이
수치를 A/B 비교에 쓰지 않고 revised의 실측 기록으로만 쓴다.

## 측정 신뢰성

네 실행 모두 cleanup이 완료됐다. 소유한 컨테이너 제거, 프로세스 종료, 오류 0이다. end100의
PASS/FAIL telemetry gate는 양쪽 모두 통과했다.

**ACK 수렴은 양쪽 모두 통과했다.** 계획은 응답 SLA와 ACK 수렴을 별도 gate로 두라고 했는데 이
문서는 지금까지 ACK를 한 번도 언급하지 않았다. 최종 경계 점검인
`final_history_boundary.checks`에서 Chat의 미확인 완료(`chat_lifecycle_unacked_completions`)가
baseline과 revised 모두 0이고, API의 대기 중 ACK(`api_lifecycle_pending_acks`)도 양쪽 모두
0이다. 같은 점검의 나머지 17개
항목도 전부 0이고 오류 목록은 비어 있으며 점검 자체가 양쪽에서 통과했다. 충분히 배출한 뒤 다시
수집한 결과이므로, 응답 SLA가 FAIL이라는 사실과 무관하게 ACK는 수렴했다고 말할 수 있다.

API 명령 단계 sink는 깨끗하다. normal1000 revised에서 551,143건을 기록했고 **drop 0, write
failure 0, final 표지 1건**이다. 주기 배출이 실제로 동작했다.

**Chat 명령 단계 증거는 확보하지 못했다.** 두 revised 실행 모두 `chat.command-stages.jsonl`이
생성되지 않았고, 게이트가 이것을 `incomplete`로 지목했다. 원인을 확인했다.
`scripts/capacity/fake_provider.py`의 `configure_runtime()`이 `os.environ.clear()` 뒤에
`PATH`, `HOME`, `TMPDIR`, `LANG`, `TZ`, `CAPACITY_RUN_DIR`, `CAPACITY_TELEMETRY_PATH`만 복원한다.
`runtime.py`가 프로세스마다 지정한 `COMMAND_STAGE_LOG`는 Chat 앱이 import되기 전에 지워진다.
`chat_server`와 `chat_worker`는 이 함수를 부르고 `api_server`는 부르지 않으며, 그래서 API 파일만
남는다. **이 때문에 Chat의 `execution_queue`·`execution_claim`·`execution_run`·`ready_wait`
분해와 pass 연결을 얻지 못했고, CF-7의 `batch_id` 간 겹침과 CF-8의 분포 이동을 평가할 수
없었다.** 배출 목적지는 수정 wave의 소유이고, 여기서 고치면 네 실행을 모두 다시 돌려야 하며
동결이 움직이므로 고치지 않고 결함으로 보고한다.

baseline 쪽 `command_stages.integrity`가 `incomplete`인 것은 다른 이유다. 두 baseline SHA 모두
command-stage 모듈이 없다(`git ls-tree`로 확인). 기대 프로세스가 비어 있고 기록이 0이며, 그것이
실제 상태이지 실패가 아니다. `admission_phases`도 목적지가 연결돼 있지 않아 항상 `incomplete`다.

## 실행 전에 확인한 실제 상한

프로필 기본값이 아니라 살아 있는 프로세스에서 읽었고, 두 번째 실행은 첫 번째와 다르면 첫 요청
전에 거절된다.

| 값 | baseline | revised |
|---|---|---|
| API 배경 DB 상한 B | 4 (`db_work.limits.background`) | 4 (`db_work.background_db_work.limit`) |
| Chat lifecycle 스레드 | 2 | 2 |
| Chat lifecycle 역할 바닥 | 없음 | control 1 / execution 1, 소비자 2 |
| assessment 접수 정책 | enforce | enforce |
| fake 지연(dialogue/assessment) | 0.5 / 1.0초 | 0.5 / 1.0초 |
| API DB pool size | 5 | 5 |

R01이 `db_work`의 모양을 바꿨으므로 두 side가 같은 숫자를 다른 키로 발표한다. 읽는 쪽이 두 모양을
하나의 값으로 정규화하고 어느 모양이었는지를 함께 남긴다. 값은 비교하고 모양은 기록만 한다.

요청 소유권 상한 100은 첫 stream이 생기기 전에는 `/internal/capacity`에서 관측되지 않는다.
설정 기본값이고 override가 없다는 사실은 manifest gate가 실행 전에 고정한다. 이 값을 실측했다고
쓰지 않는다.

## 측정이 찾아낸 결함

**R01이 제거한 이름을 하네스가 계속 부르고 있었다.** revised normal1000의 첫 시도는 workload를
한 건도 내보내기 전에 죽었다. mixed driver가 시작할 때 `/capacity-local/v1/clip-metrics`를
조회하는데, 그 엔드포인트가 `finalization_worker.control_budget()`을 부르고 R01의 `1b7eeb18`이
그 이름을 제거했기 때문에 revised API가 500을 돌려줬다. baseline에는 이름이 남아 있어 baseline만
성공했다. R01은 부하를 돌리지 않았고 end100 probe는 이 엔드포인트를 부르지 않으므로 **부하
실행만이 찾을 수 있는 결함이었다.** 하네스가 두 build를 모두 읽도록 고쳤고, 없는 lane은 API 자신의
`/internal/capacity`가 이미 그러는 것처럼 null로 보고한다. 애플리케이션 코드는 바꾸지 않았다.

**같은 제거가 조용한 방식으로 세 군데 더 나타났고, 그중 하나는 gate를 뒤집는다.** 위 문단은 이
결함이 실행을 죽인 한 가지 사례만 적었다. 원인이 같은 나머지를 여기에 모두 적는다. control lane이
사라지면서 revised API의 `lifecycle_execution` 게이지가 `active`와 `waiting`을 정수가 아니라
`null`로 발표하고, 예산도 초기화되지 않아 `budget_initialized`가 거짓으로 남는다. baseline은 같은
자리에서 `control_lane`을 `present`로, `active`와 `waiting`을 0으로, 상한을 15로 발표한다.

하네스의 운영 증거 점검은 이 게이지가 0 이상의 정수일 것을 요구한다. 그래서 revised
normal1000 실행에서 `API_LIFECYCLE_GAUGE_INVALID` 네 건과
`API_LIFECYCLE_TELEMETRY_SOURCE_MISSING` 두 건, 합계 여섯 건의 오류가 남았다. 그 결과
`checked_operational_evidence.ok`가 baseline에서는 참이고
revised에서만 거짓이다. 이 점검의 `assessment_queue_passed`는 오류 목록이 비어 있을 것을 함께
요구하므로, 오류 여섯 건이 그대로 `assessment_queue_passed`를 revised에서만 거짓으로 뒤집는다.
**계획이 mixed의 필수 gate로 지정한 assessment gate를 revised만 통과하지 못했다는 뜻이고, 지금까지
이 문서는 그 사실을 적지 않았다.** 다만 assessment 큐 자체는 revised에서도 건강하다. 기대한
4,328건을 모두 관측했고 누락은 없으며 큐 대기 p95는 160ms로 기준인 2,000ms를 크게 밑돈다.
gate가 뒤집힌 이유는 큐의 상태가 아니라 같은 오류 목록을 공유하기 때문이다.

같은 `null` 게이지가 최종 배출 관측도 막는다. 배출 판정 함수는 `lifecycle_execution`의
`active`와 `waiting`이 0인지 확인하는데, `null`은 0이 아니므로 판정이 영원히 거짓이 된다. baseline은 첫
조회인 0.023초에 배출 완료로 판정됐고, revised는 38번 조회하고 4.886초까지 가서도 거짓인 채로
시간 제한에 걸렸다. 즉 `final_drain_observations`는 revised에서 배출됨을 보고할 수 없다.

**이 두 가지는 측정 계약이 만든 결과이고 제품의 성능 퇴행이 아니다.** 같은 실행의 최종 경계
점검은 revised에서도 통과했고 19개 항목이 전부 0이다. 운영 증거 점검 자신도
`terminal_zero_gauges`를 참으로 기록했다. 실제로는 배출이 끝났는데, 하네스가 R01이 제거한 이름
자리에서 정수를 기대했기 때문에 배출을 확인하지 못한 것이다. 앞의 `control_budget()` 사례와 달리
이번에는 고치지 않았다. 고치면 네 실행을 모두 다시 돌려야 하고 동결이 움직이므로, 결함으로만
적고 수정은 수정 wave에 넘긴다.

## 검증하지 않은 것

- **1,000명 동시 SSE는 검증하지 않았다.** 이 시나리오는 1,000명 등록·300명 활성 혼합 부하다.
- **배포 CPU·메모리 제한에서 실행하지 않았다.** macOS 호스트 프로세스이고 PostgreSQL만 Docker다.
- **백만 행 규모 plan은 검증하지 않았다.**
- 한 서버의 모든 용량이 검증됐다고 말할 수 없다.

## 조건

- 이 호스트는 측정 내내 별도의 docker-compose 개발 스택과 여섯 개의 다른 PostgreSQL 컨테이너를
  함께 돌리고 있었다. 순차 A/B의 양쪽이 그 부하를 똑같이 공유한다.
- CF-6의 고아 pytest 쌍은 살아 있었고 socket도 DB 연결도 쥐고 있지 않았다.
- 동시 실행 수를 p95의 차이로 만들지 않았다. 소유자 구간은 revised 쪽의 배타적 command-stage
  구간이고, API 쪽 동시 실행 수는 실제 단계 겹침으로 직접 계산해 위에 실었다. Chat 쪽은 명령
  단계 분해가 없어 같은 계산을 하지 못했다.
- 원시 dump, DSN, 로그는 비공개로 남기고 검토한 집계만 커밋했다.
- 배포와 push는 하지 않았다.
