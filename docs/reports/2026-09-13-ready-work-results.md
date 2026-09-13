# 준비된 명령 실행 구조: 동결 비교와 최종 판정

작성일 2026-09-13. **전체 판정: FAIL.** 두 시나리오 모두 양쪽에서 목표를 놓쳤다. 이 문서는
실패를 포함한 완결된 검증 산출물이며 성능 목표 달성을 뜻하지 않는다. 비교 자체는 성립했다.
네 번의 실행이 하나의 하네스로 돌았고 manifest와 실제 상한이 양쪽에서 일치했다. 다만 Chat
명령 단계 분해는 확보하지 못했고 그 부분만 INCOMPLETE로 남긴다.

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
| mixed | **FAIL** | 예상 밖 용량 오류가 baseline 89건, revised 77건 남았고 busy 미시작이 6건과 25건이다. |
| correctness | 조건부 통과 | 실패 0, 미완료 0, 모든 요청 종료, downstream latency gate 통과, cleanup 완료. 다만 용량 거절이 남는다. |
| comparison | 성립 | 같은 하네스·같은 workload·같은 실제 상한. Chat 명령 단계 분해만 INCOMPLETE. |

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

작업별 지연(ms)과 결과다. 1,300건의 종료는 양쪽 모두 전부 성공했으므로 성공 전용 백분위수와
전체 백분위수가 동일하다. 미완료 종료는 존재하지 않으므로 따로 보고할 항목이 없다.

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

예정 4,500 turn 중 baseline은 4,494건이 시작하고 6건이 busy로 시작하지 못했으며, revised는
4,475건이 시작하고 **25건이 busy로 시작하지 못했다.** busy 미시작은 성공률 분모에서 숨기지
않고 여기에 따로 적는다. 실제 시작률은 14.98/s와 14.92/s다.

실패는 양쪽 모두 `CHAT_STREAM_CAPACITY_EXCEEDED` 한 종류뿐이다. baseline 89건(opening 76,
message 13), revised 77건(opening 70, message 7)이다. 두 실행의 요청 소유권 거절은 각각 89건과
77건이고 **전부 `request_owner_capacity_full`이며 전부 preparation 구간, 전부 paced 구간에서
발생했다.** 초기화와 cleanup에서는 한 건도 없다. R00이 보존 자료에서 본 것과 같은 모양이다.

**revised가 mixed에서 더 낫지 않다.** 용량 오류는 12건 줄었지만 busy 미시작이 19건 늘었고
end p95는 1,170ms, opening p95는 1,425ms 나빠졌다. message p95만 226ms 좋아졌다.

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

## 측정 신뢰성

네 실행 모두 cleanup이 완료됐다. 소유한 컨테이너 제거, 프로세스 종료, 오류 0이다. end100의
PASS/FAIL telemetry gate는 양쪽 모두 통과했다.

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
  구간이다.
- 원시 dump, DSN, 로그는 비공개로 남기고 검토한 집계만 커밋했다.
- 배포와 push는 하지 않았다.
