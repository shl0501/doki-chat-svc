# 근거 기반 기술 의사결정 및 반복 개선 기록 (2): 통화 종료 경로의 병목 추적

작성 시점: 2026-09-13 (Asia/Seoul)
작성 범위: 2026-09-11 ~ 2026-09-13, 통화 종료(end) 경로의 지연 병목을 찾고 고친 반복 사이클
선행 문서: [engineering-evolution.md](engineering-evolution.md) (2026-09-10 세션, 사례 A~G). 이 문서는 그
문서가 다루지 않은 이후 기간만 다루며, 선행 문서의 근거 ID(E-001~E-014)와 겹치지 않도록 E-101부터 부여한다.

---

## A. 프로젝트 맥락과 조사 범위

### 서비스와 담당 범위

캐릭터와 실시간으로 대화하는 서비스다. api-svc가 공개 경계에서 요청을 받아 chat-svc에 중계하고,
chat-svc가 대화 생성·평가·정산을 수행한다. 두 서비스는 각자의 PostgreSQL을 가진다(선행 문서 E-014).
이 기간의 목표는 하나였다. **"영상통화를 다수 사용자가 동시에 쓰다가 10턴 뒤 종료하는 경로에서,
동시 종료 100건의 p95를 3초 아래로 내린다."** 이 목표(end100 3,000ms)와 혼합 부하 1,000명 시나리오는
2026-09-12 이전에 계획 문서로 고정돼 있었다(E-101).

### 조사한 저장소, 기간, 기준 커밋

| 저장소 | 브랜치 | 시작 SHA | 마지막 조사 SHA | 비고 |
|---|---|---|---|---|
| chat-svc (worktree \`~/.codex/worktrees/160d/relationship-quest-chat\`) | \`codex/completion-progress-20260912\` | \`9afbefa3\`(선행 문서 종료점) | \`b7f46f4c\` | 원격 미반영 |
| api-svc (\`/private/tmp/rqc-completion-progress-api-20260912\`) | \`codex/completion-progress-api-20260912\` | \`8ccb30fa\`(선행 문서 종료점) | \`cf3eace\` | 원격 미반영 |

기간은 세 단계로 나뉜다.

| 단계 | 시점 | 조사 깊이 |
|---|---|---|
| S1 완료 전달 개선과 P00~P04 | 09-11 20:37 ~ 09-13 00:18 | **문서 기반**. 결과 보고서와 인계 문서를 읽었고, 개별 diff는 조사하지 않았다 |
| S2 R00~R04 (계측, 수정, 동결 A/B) | 09-13 02:18 ~ 12:27 | 결과 보고서, 인계 문서, 실행 원장(\`.superpowers/.../progress.md\`), 원시 측정 자료를 읽었다 |
| S3 R05 (이 문서 작성 세션) | 09-13 13:00 ~ 18:02 | **직접 수행**. 모든 측정과 변경을 이 세션에서 실행했다 |

### 작성자 식별과 기여 구분 (중요)

이 기간의 두 저장소 커밋 작성자는 모두 \`허재원 <teammate1@example.com>\`이며 로컬 git 설정과
같다(E-102). 그러나 **모든 단계가 AI 에이전트가 조사·구현·측정을 수행한 작업이다.**

- S1과 S2는 계획 문서를 받은 에이전트가 자율적으로 실행했다. S2의 최종 보고는 "사용자를 대신해 내린
  결정 15건"을 명시적으로 열거한다(E-103). 즉 그 결정들은 사용자의 결정이 아니다.
- S3에서 사용자의 확인된 기여는 다음 네 가지다. (1) S2 보고를 받고 "진짜 문제가 무엇인지 판단하라"고
  문제를 다시 정의했다. (2) 리팩토링 방안과 항목별 기대 효과를 요구했다. (3) "남은 작업을 전부
  처리하라"고 지시했고, 범위 선택지 세 개 중 "하네스 수정 + 리팩토링 1~4번 + end100 재측정"을
  골랐다. (4) 종료 후 "현시점의 구조적 문제"를 다시 물었다. 코드 판단, 대안 선택, 구현, 검증은
  에이전트가 수행했다(E-104).

따라서 이 문서의 "내 기여"는 **문제 정의, 범위 결정, 결과 해석 요구**로 한정한다. 이력서에 1인칭으로
쓰려면 이 협업 형태를 면접에서 설명할 수 있어야 하며, 그렇게 하지 못할 문장은 쓰지 않는 것이 맞다.

### 조사 한계

1. PR, 이슈, 리뷰 코멘트는 확인하지 못했다. 근거는 커밋, 코드, 보고서, 원시 측정 자료, 대화 기록이다.
2. 운영 배포와 운영 지표는 없다. 모든 수치는 단일 macOS 호스트의 합성 부하이며, PostgreSQL만 Docker다.
   호스트는 측정 내내 무관한 개발 스택과 PostgreSQL 컨테이너 여섯 개를 함께 돌렸다(E-105).
3. S1의 개별 변경(P00~P04)은 인계 문서로만 확인했다. 그 단계의 대안 비교나 실패는 이 문서에서 다루지 않는다.
4. S3의 마지막 두 변경(콘텐츠 캐시, API 풀 상한 완화)은 커밋됐지만 두 저장소의 전체 시험을 그 뒤에 다시
   돌리지 않았다. 관련 PG 시험과 capacity 시험만 통과했다(E-120).

---

## B. 전체 개선 지도

| 사례 ID | 기간 | 해결하려던 문제 | 주요 변경 | 후속 관계 | 현재 상태 | 검증 수준 | 내 기여 확인 수준 | 주요 근거 |
|---|---|---|---|---|---|---|---|---|
| H | 09-11~09-12 | 종료 결과 전달이 여러 단계를 거쳐 느림 | Chat이 종료 결과와 최종 RUN_STATE를 함께 전달, API가 결과를 보관 후 정산, ACK 분리 | I의 출발점 | 브랜치 적용 | end100 p95 11.6→7.3초 실측(단일 실행) | 문서 기반, 개인 기여 확인 필요 | E-106 |
| I | 09-12 | 혼합 부하 실패와 end100 6.5초 | P00 계측, P01 접수 통합, P02 완료 claim 정리, P03 자원 분리, P04 잠금 재현 | J의 출발점, P03은 회귀 발생 | 브랜치 적용 | end100 6.455초 FAIL, 혼합 FAIL | 문서 기반, 개인 기여 확인 필요 | E-107, E-108 |
| J | 09-13 02~12시 | "어디서 기다리는지"를 측정 없이 추론하고 있었음 | R00 command-stage 계측, R01 자원 수명, R02 Chat 준비 명령 병렬 실행, R03 API 종류 교대, R04 동결 A/B | K가 J의 결론을 재해석 | 브랜치 적용, **A/B FAIL** | 4회 동결 실행, baseline 5,123 vs revised 5,071ms | 에이전트 자율 실행, 결정 15건 명시 | E-103, E-109, E-110 |
| K | 09-13 13시 | R04의 "API dispatch가 원인" 결론이 실제 원인을 가리키는지 불명 | 원시 command-stage 기록을 hop 단위로 재분해 | L~O의 근거 | 분석 완료 | 원시 자료 재계산 | 문제 재정의=사용자, 분석=에이전트 | E-111, E-112 |
| L | 09-13 16~17시 | 하네스가 Chat 증거를 지우고 revised만 gate 실패 | COMMAND_STAGE_LOG 보존, control lane 없는 빌드 게이지, 보류 finding 2건 | K에서 발견 | 적용 | RED→GREEN 시험 | 범위 승인=사용자 | E-113 |
| M | 09-13 17시 | 종료 한 건이 durable 큐 3개와 1초 polling을 지남 | Chat 접수 트랜잭션 안 정산(200+completion), API 즉시 적용, 요청자 인라인 dispatch | N에서 병목 이동 확인 | 적용 | 단위·PG 시험, end100 A/B | 범위 승인=사용자 | E-114, E-115, E-116 |
| N | 09-13 17시 | M 적용 후에도 Chat 처리량 25건/초 | (1) runner 6스레드 → 효과 없음 (2) lifecycle 카운터 잠금을 deferred trigger로 → 효과 없음 (3) 콘텐츠 캐시 → 효과 | 3단계 반복 | 적용 | 벤치 + end100 A/B 반복 2회 | 에이전트 | E-117, E-118, E-119 |
| O | 09-13 18시 | API 풀 15가 요청자 dispatch에 부족하다는 가설 | 풀 상한을 프로필로 지정 가능하게 | 가설 **기각** | 하네스 적용, 가설 폐기 | end100 양쪽 모두 악화 | 에이전트 | E-119 |

---

## C. 개선 사례별 상세 기록

### 사례 H·I — S1: 완료 전달 개선과 P00~P04 (문서 기반 요약)

이 두 사례는 인계 문서와 결과 보고서로만 확인했으므로 요약만 적는다.

**확인된 사실.** 09-12 13:15 이전에 "종료 완료 전달 개선" 네 가지(Chat이 최종 RUN_STATE 동봉,
API의 결과 보관 후 정산, ACK 분리, DB 반영 시 대기 작업 깨움)가 구현됐고, 100건 동시 종료 p95가
11.577초에서 7.306초로 줄었다. 같은 보고서가 "메시지 지연과 실패가 늘었으므로 전체 개선에 성공했다고
판단할 수 없다"고 적었다(E-106). 이어 P00(계측과 잠금 재현), P01(정상 메시지 접수를 세션 4~6개에서
commit 1개로), P02(완료 claim을 \`FOR UPDATE SKIP LOCKED\` 한 트랜잭션으로), P03(같은 풀을 요청 11 /
배경 4로 분할), P04(Chat의 생성 admission 전역 잠금을 재현만 하고 수정하지 않음)가 진행됐다(E-107).
09-13 00:18의 최종 측정은 end100 p95 6.455초, 혼합 부하 용량 오류 121건으로 **FAIL**이었고, 보고서는
"P03이 회귀를 만들었고 측정으로 잡혔다"고 적었다(E-108).

**당시 기록된 판단.** P04 커밋 메시지는 생성 admission이 단일 정책 행을 \`FOR UPDATE\`로 잡아 commit까지
유지하므로 admission이 전역 직렬화된다고 명시하고, "임계 구간에서 옮길 작업이 없어 business 코드는
바꾸지 않는다"고 결정했다(E-107). 이 결정은 S3의 사례 N에서 같은 유형의 잠금을 다른 테이블에서 만났을 때
반대 방향(commit 시점으로 이동)으로 뒤집혔다. 두 잠금은 테이블이 다르므로 "같은 결정을 번복했다"고
쓰면 안 된다.

**확인 필요.** P00~P04 각각의 대안 비교, 개인 기여, 회귀를 만든 P03의 구체적 코드 경로.

### 사례 J — S2: R00~R04 계측과 동결 A/B (문서 기반)

#### 1) 문제 발견

S1이 끝난 시점의 인식은 "종료 p95 6.5초의 원인이 어느 구간인지 측정으로 분리한 적이 없다"였다.
09-13 02:18의 구조 재검토 문서는 "전체 p95에서 다른 구간 p95를 빼서 최소 5.8초를 확정하지 않는다",
"다른 시험의 p50과 처리율로 동시성 17을 확정하지 않는다"고 적어, 그때까지의 추론이 뺄셈과 추정에
의존했음을 스스로 밝힌다(E-109).

#### 2) 원인 분석과 4) 변경

R00은 API와 Chat에 command-stage 계측(요청→명령→실행→완료를 operation 단위로 잇는 span)을 넣었다.
R01은 취소 시 DB permit이 session close 전에 반환되는 결함을 고치고 예산 두 개를 정리했다. R02는 Chat의
준비 명령을 소비자마다 하나씩 claim해 서로 다른 run이 겹쳐 실행되게 했다. R03은 API 소비자가 세션·종료·
점검 명령 종류를 교대로 집도록 바꿨다. 각 단계는 "부하를 돌리지 않았으므로 지연 개선을 주장하지
않는다"고 적었다(E-110).

#### 6) 검증 결과

R04는 baseline(Chat \`290c2c82\`, API \`7a116ab\`)과 revised(Chat \`69b0e6cc\`, API \`95b92b6\`)를 같은
하네스로 4회 실행했다. end100 p95는 5,123ms 대 5,071ms로 52ms 차이였고 보고서는 이를 "노이즈"로
판정했다. 혼합 부하에서는 revised가 용량 오류 12건 적은 대신 busy 미시작이 19건 많았고 종료 p95가
1,170ms 나빴다. R04의 결론은 "요청 소유자 binding p95 10,902ms 중 84.4%가 \`session_due\`이며, 이는
API dispatch이므로 다음 사이클은 API dispatch를 겨냥하라"였다(E-103, E-111).

#### 7) 판단의 변화 (당시 기록)

R04는 측정이 찾아낸 결함 두 건을 스스로 보고했다. 하네스가 R01이 제거한 \`control_budget()\`을 계속
불러 첫 revised 실행이 죽은 것, 그리고 하네스의 \`configure_runtime()\`이 환경을 비우면서
\`COMMAND_STAGE_LOG\`를 복원하지 않아 Chat 쪽 command-stage 증거가 디스크에 남지 않은 것이다. 후자 때문에
R04는 Chat 쪽 분해를 INCOMPLETE로 남겼다(E-103). 이 두 결함은 사례 L에서 고쳤다.

### 사례 K — R04 결론의 재검증

#### 1) 문제 발견

사용자가 S2 보고를 그대로 받아들이는 대신 "진짜 문제가 무엇인지 판단하라"고 요구했다(E-104). 검토
대상은 R04의 원시 자료 자체였다. \`/private/tmp/rqc-r04-end100-revised-F/api.command-stages.jsonl\`(21,554행)과
\`rqc-r04-normal1000-revised-F\`(551,143건의 명령 단계 기록)이다(E-112).

#### 2) 원인 분석과 근거 탐색

R04는 "binding 대기의 84%가 session_due이므로 API dispatch가 원인"이라고 했다. session_due는
"명령이 큐에 들어간 뒤 claim되기까지의 시간"이다. 큐 대기 시간은 큐 자체의 비용이 아니라 큐를 비우는
쪽의 처리량이 결정한다. 그래서 요청 하나를 run 단위로 이어 붙여 hop별 시간을 다시 계산했다.
observer_wait 이벤트가 call_id와 run_id를 모두 갖고 있어 두 식별자로만 기록된 span을 같은 통화로
묶을 수 있었다(E-112).

end100 revised(R04 자료) 종료 100건의 분해:

| 구간 | p50 | p95 |
|---|---|---|
| API intent commit | 21ms | 44ms |
| API 소비자 4개 중 하나가 claim할 때까지 대기 | 1,981ms | 3,701ms |
| Chat POST lifecycle (접수만, 202) | 42ms | 162ms |
| 접수 → Chat 실행 → 완료 기록 → API 완료 소비자가 polling으로 수거 | 738ms | 1,180ms |
| API 완료 정산 commit | 83ms | 237ms |
| 정산 → observer 깨움 | 7ms | 17ms |
| 합계 | 2,997ms | 4,671ms |

혼합 부하(R04 자료) 종료 1,300건에서는 합계 p50 1,121ms 중 네 번째 구간이 948ms였다. 즉 한가할 때도
종료가 1.1초 걸리는 이유는 API의 완료 소비자가 1초 주기로 \`/internal/lifecycle-completions:claim\`을
polling하기 때문이었다. 긴 대기는 230~290초 구간에 몰렸고, 그때 활성 사용자 300명이 동시에 턴 상한에
도달해 종료와 새 세션이 초당 15~17건 도착했으며, 명령당 소비자 비용이 평소 72ms(claim 14, POST 41,
정산 17)에서 200ms 이상(76, 57, 73)으로 늘어 처리량이 초당 9~13건으로 떨어졌다. 같은 구간에서 API의 DB
연결 획득은 초당 300→420건, 획득 대기 p95는 9→49ms였다(E-112).

여기서 새로 확인한 사실 두 가지가 이후 방향을 정했다.

- end100에서 Chat으로 나가는 POST 100건이 약 40ms 간격으로 순서대로 나갔고 겹침이 평균 1.86개였다.
  Chat의 lifecycle runner가 스레드 2개(제어 바닥 1, 실행 바닥 1)로 하네스에 고정돼 있었다
  (\`scripts/capacity/runtime.py\`의 \`RQC_LIFECYCLE_MAX_CONCURRENCY: 2\`)(E-112, E-113).
- R04가 "API DB 풀 5, overflow 0"으로 읽은 값은 SQLAlchemy \`pool.overflow()\`의 **현재** overflow
  수였고, 실제 풀은 5+10=15였다(E-112). 이 오독은 이 세션 초기에 제가(에이전트가) 먼저 범했고
  코드(\`capacity_metrics.py\`의 \`_pool_value(db_pool, 'overflow')\`)를 읽고 바로잡았다.

#### 6) 이 분석이 주장할 수 있는 범위

이 표는 R04의 결론이 틀렸다는 뜻이 아니라, "API dispatch"라는 이름이 큐 대기의 위치만 가리키고
그 대기를 만드는 처리량 한계(Chat 스레드 2개, 소비자 비용 3배 증가)를 가리키지 못했다는 뜻이다.
같은 자료를 다른 방식으로 집계한 것이므로 새 측정이 아니다.

### 사례 L — 하네스 결함 수정 (사후 정합성)

**확인된 사실.** R04가 보고한 \`COMMAND_STAGE_LOG\` 유실은 \`scripts/capacity/fake_provider.py\`의
\`configure_runtime()\`이 \`os.environ.clear()\` 뒤 일곱 개 변수만 복원하기 때문이었다. 복원 목록에 이
변수를 넣었고, 기존 시험 \`tests/capacity/test_telemetry_environment.py\`에 단언을 추가해 수정 전
FAIL, 수정 후 PASS를 확인했다(E-113). 같은 커밋에 R01이 제거한 control lane을 하네스가 정수 게이지로
요구해 revised만 assessment gate를 실패하던 문제(고정 소비자 게이지 \`dispatch_in_flight\`로 대체),
Chat lifecycle 스레드 수의 프로필화, R04가 보류한 finding 두 건(drain probe의 \`stop_and_drain\` 인식,
collector join 시간 제한)을 담았다.

**당시 판단.** 하네스 수정을 리팩토링보다 먼저 한 이유는 사례 K의 결론에 Chat 쪽 근거가 없었기
때문이다. 다음 A/B가 Chat을 다시 관측하지 못하면 같은 귀속 오류가 반복된다고 판단했다(E-104).

### 사례 M — 종료 경로의 hop 축소

#### 1) 개선 전 상태

종료 한 건은 API intent(durable) → API 고정 소비자 4개(1초 polling + wake) → Chat POST(접수만, 202)
→ Chat 실행 소비자(스레드 2개 공용 runner) → Chat 완료 행 → API 완료 소비자 4개(1초 polling, Chat이
API로 push할 수 없음) → API 정산 → observer(프로세스 내 notify)를 지났다. 사례 K가 보여 준 대로
한가할 때 1.1초, 100건 동시에는 소비자 뒤 대기 2~3.7초가 이 구조에서 나왔다(E-112).

#### 2) 원인 분석

Chat의 \`_advance_locked\`(\`adapters/storage/postgres/lifecycle.py\`)를 읽어, 접수 시점에 "활성 생성이
없고 assessment가 cutoff까지 도달했으면 즉시 settle하고 SUCCEEDED, 아니면 WAITING_ASSESSMENT로 durable
대기"를 한 트랜잭션에서 결정하고 있음을 확인했다. \`accept\`와 \`_run_claim\`이 같은 순서(aggregate →
run → command)로 잠금을 잡는다는 점도 확인했다. 즉 즉시 끝낼 수 있는 종료를 접수 시점에 끝내는 데
새 상태 기계가 필요 없었다(E-114).

#### 3) 대안 비교 (당시 실제 검토)

| 대안 | 방식 | 이점 | 비용·위험 | 결정 | 근거 |
|---|---|---|---|---|---|
| 소비자 수·스레드 수 증가 | 설정만 변경 | 코드 변경 없음 | R02가 소비자를 늘려도 A/B 차이가 없었던 전례. 명령당 비용과 hop 수가 그대로 | 보류 | E-103, E-104 |
| HTTP 응답을 202로 바꾸고 클라이언트가 polling | 서버 대기 제거 | 서버 단순화 | 지연이 클라이언트로 옮겨갈 뿐 | 보류 | E-104 |
| Chat 접수 트랜잭션 안에서 정산하고 결과를 응답에 동봉 + API 요청자가 자기 명령을 직접 dispatch | 빠른 경로는 요청자가 동기 수행, durable 큐는 복구 전용 | hop 4번 구간(완료 polling)과 2번 구간(소비자 대기) 제거 | 인라인 실행과 복구 소비자의 이중 실행 위험, Chat 스레드 2개로 병목 이동 | **채택** | E-104, E-114 |

"이 항목 없이 1번과 2번만 하면 병목이 Chat 스레드 2개로 옮겨온다"는 예측을 채택 시점에 적어 두었고,
사례 N에서 그대로 확인됐다(E-104).

#### 4) 실제 변경과 작동 원리

- Chat \`b4dc3be8\`: \`PostgresLifecycleCommandStore.accept_and_execute\`. 기존 \`accept\`의 잠금·삽입을
  \`_admit_locked\`로 분리하고, 새로 만든 명령에 한해 같은 트랜잭션의 savepoint 안에서
  \`_advance_locked\`를 시도한다. SUCCEEDED면 completion claim 토큰을 발급해 응답에 싣고(200), 대기
  상태면 202와 drain wake를 유지한다. savepoint가 실패하면 admitted PENDING 행만 남아 기존 소비자가
  처리한다. 재전송(replay) 경로는 잠금 순서가 반대(command 먼저)라 실행하지 않고 기존 결과만 돌려준다.
  HTTP 핸들러는 이 호출을 runner의 실행 역할로 보낸다. \`RQC_LIFECYCLE_INLINE_EXECUTION_ENABLED\`로 끌 수
  있다(E-114).
- API \`7738b0d\`: \`send_command\`가 200과 202를 모두 받고, 200의 completion을 polling 경로와 같은
  검증(digest, identity)에 통과시킨 뒤 \`dispatch_claim\`이 \`_process_completion\`으로 즉시 적용한다.
  fence와 ACK 경로는 그대로다(E-115).
- API \`cf3eace\`: \`dispatch_inline\`. intent를 commit한 요청이 \`run_one_due(run_id=)\` 또는 새로 만든
  \`call_id=\` 대상 claim으로 자기 명령을 자식 태스크에서 실행한다. 자식 태스크로 두는 이유는 dispatch
  pass가 command-stage identity를 초기화하기 때문이다. 요청 컨텍스트는 foreground 역할이므로 배경 DB
  permit을 쓰지 않는다. 고정 소비자는 lease 만료 복구용으로 유지된다.
  \`CHAT_INLINE_DISPATCH_ENABLED\`로 끌 수 있다(E-116).

#### 6) 검증

- 단위·PG 시험: Chat HTTP 시험 47건, PG accept_and_execute 시험 5건(즉시 정산, 대기 상태 유지, savepoint
  롤백, replay, plain accept 불변), API 시험 128건(transport, dispatch, end_call 종단)이 통과했고 두
  저장소 전체 시험도 통과했다(Chat 비PG 3,532, API 1,710 + PG 86)(E-120).
- end100 A/B(실행 A, R04와 같은 상한): baseline 5,265ms → revised 4,752ms. 소비자 대기 구간은 사라졌지만
  POST 자체가 p50 1,983ms가 됐다. Chat의 \`command_commit\`(접수+정산)이 78ms인데 동시 2개로만 돌아
  100건이 3.6초에 직렬화됐다(E-117).

### 사례 N — Chat 처리량 25건/초의 세 겹

이 사례는 "가설 → 변경 → 측정 → 기각"을 세 번 반복했다. 각 단계는 근거가 있으며 앞 단계의 실패가 다음
단계를 만들었다.

#### 5) 반복 개선 과정

| 차수 | 관찰 및 가설 | 적용한 변경 | 검증·피드백 | 남은 한계 | 다음 변경의 이유 | 근거 |
|---|---|---|---|---|---|---|
| N-1 | 접수가 동시 2개로 직렬화. "runner 스레드 2개가 상한" | 기본 4스레드(\`e748fcae\`), end 프로필 6스레드·API lane 8 | 실행 B: 프로필이 적용되지 않은 채 4,687ms. 하네스가 프로필을 09-12 baseline manifest에서 읽고 lane 4를 고정하고 있었음 → \`--profile-override\` 추가(\`1e98f0b8\`) 후 실행 C: **4,876ms, 효과 없음**. 6개가 동시에 돌되 각 236ms | 스레드는 상한이 아니었다 | 6개가 동시에 돌면서 하나가 3배 느려지는 것은 잠금 대기의 모양 | E-117 |
| N-2 | "\`lifecycle_commands\` INSERT 트리거가 \`capacity_counters\`의 \`'lifecycle'\` 단일 행을 UPDATE하고 commit까지 잠금 유지" (\`migrations/sql/0019_capacity_accounting.sql\`의 \`track_lifecycle_capacity\`) | 마이그레이션 0022: 카운터 갱신을 deferred constraint trigger(commit 시점)로, 컷오버 probe는 비잠금 BEFORE 트리거로 분리(\`78229f2f\`) | barrier 시험: 구 트리거에서 10초 후 BrokenBarrier(RED), 새 트리거에서 두 접수 동시 실행(GREEN). 카운터 시험 5건 포함 85건 통과. 실행 D: **4,597ms, 효과 없음**. 여전히 동시 6개, 각 241ms | 잠금은 실재했으나 지배 원인이 아니었다 | 벤치에서 commit 0.8ms, 접수 49ms(1스레드), 6스레드에서도 CPU 1.2코어. DB도 잠금도 아니면 Python CPU | E-118 |
| N-3 | cProfile: 접수 1건에 SQL 78개, Python 25ms. \`_header\` 4회·\`_pinned_content\` 7회로 pinned 콘텐츠를 매번 재파싱. 캐시(\`PostgresContentRepository._content_cache\`)는 있으나 채우는 \`pinned_run_content\`를 부르는 곳이 없음 | \`_pinned_content\`가 캐시를 읽고 채우도록(\`load_pinned_ref\`), 정산 시 run state publish 1회로(\`787f4129\`) | 벤치 1스레드 28→33건/초, 6스레드 70→113건/초, CPU 25→15ms. 실행 E: **3,461ms**, 실행 G(재현): **3,561ms** (baseline 5,085 / 5,311) | 서버 안 접수는 154ms로 벤치 50ms의 3배. HTTP 핸들러 100개와 같은 GIL을 나눔 | 목표 3,000ms 미달 | E-119 |

**N-2에 대한 사후 해석.** 잠금이 "실재하지만 지배적이지 않았다"는 판정은 N-3의 벤치가 있어야 가능했다.
N-2를 적용한 시점에는 잠금 제거만으로 처리량이 오를 것이라 판단했고, 그 판단은 틀렸다. 다만 이 변경은
전역 직렬화를 없애는 정합성 있는 변경이고 RED/GREEN 시험이 있으므로 롤백하지 않았다.

#### 6) 검증 결과와 인과 범위

실행 E와 G는 같은 하네스·같은 상한(Chat 6스레드, Chat 풀 8+4, API lane 8, API 풀 5+10)에서 baseline과
revised를 순차 실행한 것이고, 두 번 모두 revised가 약 33% 낮았다. 그러나 M, N-1, N-2, N-3이 모두
누적된 상태의 측정이므로 **개별 변경의 기여를 수치로 분리할 수 없다.** 분리해 말할 수 있는 것은 실행
C→D(N-2 단독, 차이 없음)와 D→E(N-3 단독, 4,597→3,461ms)뿐이다(E-119).

E 조건 revised에서 남은 시간의 분포(API command-stage 기준, p50/p95): intent commit 27/83ms, intent 끝→
POST 시작(API claim 트랜잭션의 DB 연결 대기) 499/1,575ms, POST(Chat runner 대기+접수) 1,258/1,935ms,
POST 끝→observer 종료 109/416ms(E-119).

### 사례 O — API 풀 상한 가설의 기각

**가설.** E의 "intent 끝→POST 시작" 0.5~1.6초는 API 요청 하나가 DB 연결을 12번 꺼내는데 풀이 15개라
생긴 대기이므로, 풀을 키우면 줄어든다.

**변경.** 프로필의 \`api_pool\`/\`api_overflow\`를 API 자식 프로세스에 전달하고 override 가능하게 했다
(\`cbcc54e7\`). 이전 검증 규칙 "api_pool=5, api_overflow=10 고정"을 하한 규칙으로 바꾸고 fleet 연결
예산(80)으로만 제한했다.

**검증과 기각.** 실행 F(API 풀 10+30): baseline 5,778ms, revised 3,729ms로 **양쪽 모두 E보다 느려졌다.**
Chat, API, PostgreSQL이 한 호스트의 CPU를 나눠 쓰므로 동시 DB 작업을 늘리면 경합만 는다. 풀 대기로
보였던 구간은 풀 크기가 아니라 호스트 포화를 반영한 것이었다. 하네스 변경은 유지했고 가설은 폐기했다
(E-119).

---

## D. 사례 간 연결과 프로젝트 전체의 변화

**측정 방법 자체가 바뀌었다.** S1까지의 판정은 "전체 p95에서 구간 p95를 뺀 값"과 "성공 표본의
p50"에 의존했고, R00은 그것을 operation 단위 span으로 바꿨다(E-109, E-110). 사례 K는 그 span을 요청
단위로 다시 이어 붙였고, 사례 L은 그 span이 실제로 디스크에 남도록 하네스를 고쳤다. 사례 N-3의
cProfile은 span보다 한 단계 아래(SQL 문 수, Python CPU)로 내려갔다. 즉 이 기간의 진짜 변화는 "무엇을
재는가"가 세 번 좁아진 것이다.

**같은 유형의 결함이 세 곳에서 발견됐다.** "단일 행으로 전역 한도를 지키고 그 갱신을 업무 트랜잭션
안에 둔다"는 패턴이 생성 admission(P04에서 재현만 함), lifecycle 카운터(N-2에서 제거), run 상태 채널
생성 시의 \`run_state_delivery\` 카운터(N-2 시험 작성 중 발견, 미수정)에서 반복된다(E-107, E-118). 이
셋 중 하나만 고쳤고, 그 하나는 지배 원인이 아니었다. 나머지 둘은 opening 경로(혼합 부하)에 남아 있다.

**틀린 예측과 맞은 예측을 구분해 남겼다.** "1·2번만 하면 병목이 Chat 스레드로 옮겨온다"(맞음),
"스레드를 늘리면 풀린다"(틀림), "잠금을 없애면 풀린다"(틀림), "풀을 키우면 풀린다"(틀림)이 각각
실행 A~G에 대응한다. 이 기록이 있어야 다음 사이클이 같은 가설을 다시 세우지 않는다.

**하네스에 재발 방지가 들어갔다.** \`COMMAND_STAGE_LOG\` 보존 단언, control lane 없는 빌드의 gate 시험,
\`--profile-override\`가 manifest 비교에 들어가 두 side의 상한 불일치를 실행 전에 거부하는 것,
migrations 디렉터리를 business 트리로 간주하는 side guard 수정(기존 guard는 존재하지 않는 \`alembic\`
경로를 보고 있었다)이 그것이다(E-113, E-118).

---

## E. 이력서와 면접용 추출본

**선정 기준.** 근거가 원시 자료까지 추적되고, 내가 문제를 정의했거나 범위를 결정한 사례만 고른다.
사례 N-3처럼 구현·발견이 전적으로 에이전트인 항목은 "개인 기여 확인 후 사용"으로 표시한다.

### 핵심 사례 1: 측정 결론의 재해석 (사례 K → M)

**이력서 한 줄.** 부하 측정이 "API dispatch"를 병목으로 지목했을 때 그 결론을 그대로 받지 않고 원시
단계 기록을 요청 단위로 재분해하도록 문제를 재정의해, 실제 병목이 세 개의 durable 큐와 1초 polling
구조임을 밝히고 종료 경로를 요청자 동기 수행으로 바꾸는 방향을 결정했다. (K, M / E-104, E-112)

**이력서 두세 줄.** 동시 종료 100건 p95 5.1초의 원인으로 "API dispatch 큐 대기 84%"가 보고됐다. 큐
대기는 큐를 비우는 쪽의 처리량이 만드는 증상이라고 보고 원시 command-stage 기록 21,554행을 요청
단위로 다시 이어 붙이게 했다. 그 결과 한가할 때도 1.1초 걸리는 이유가 완료 소비자의 1초 polling이고,
동시 100건에서는 Chat 스레드 2개에 맞춰 직렬화된다는 것이 드러났다. 이를 근거로 "빠른 경로는 요청자가
동기로 수행하고 durable 큐는 복구 전용"이라는 방향을 결정했고, 같은 상한의 A/B에서 p95가 5.1~5.3초에서
3.5~3.6초로 내려간 것을 두 번 재현했다. (E-104, E-112, E-119)

**면접 60초.** "측정 보고서가 병목을 'API dispatch'라고 했는데, 그 이름은 대기가 쌓인 위치였지 원인이
아니었습니다. 큐 대기는 서버 처리량의 증상이니까요. 그래서 원시 기록을 요청 하나 단위로 다시 붙여서
hop마다 시간을 재게 했고, 한가할 때 1.1초 중 0.95초가 완료 polling 1초 주기라는 것, 100건 동시에는
Chat 스레드 2개에 맞춰 40ms 간격으로 줄 서는 것을 봤습니다. 그래서 구조를 '요청이 자기 명령을 직접
수행하고 큐는 복구용'으로 바꾸는 방향을 정했고, 같은 조건의 A/B로 33% 개선을 두 번 재현했습니다.
목표 3초는 아직 못 미쳤고 남은 원인이 Chat 프로세스의 Python CPU라는 것까지 확인했습니다."

**면접 3분 상세.** 위 내용에 더해: (1) 재분해에서 call_id와 run_id를 잇는 observer_wait 이벤트를 조인
키로 쓴 것, (2) "API DB 풀 5, overflow 0"이라는 보고서 수치가 \`pool.overflow()\` 현재값의 오독이었고
실제 풀은 15였다는 정정, (3) 변경이 Chat의 접수 트랜잭션에서 \`_advance_locked\`를 savepoint로 시도하고
실패 시 PENDING 행만 남기는 방식이라 durable 보장이 유지되는 점, (4) 적용 후 병목이 Chat으로 옮겨올
것을 미리 예측해 두었고 실제로 옮겨왔다는 점, (5) 이후 세 번의 가설(스레드, 잠금, CPU) 중 두 번이
기각된 과정.

**꼬리질문 5개.**
1. "큐 대기가 원인이 아니라는 걸 어떻게 확신했나?" → hop 분해 표. 소비자 뒤 대기 2~3.7초와 POST 간격
   40ms(E-112).
2. "durable 큐를 우회하면 장애 시 복구는?" → intent와 lease는 그대로 durable. 요청이 끊기면 lease가
   만료되고 고정 소비자가 처리(E-116의 \`dispatch_inline\` docstring).
3. "인라인 실행과 소비자가 같은 명령을 두 번 실행하지 않나?" → 같은 claim 토큰과 잠금 순서. Chat은 replay
   경로에서 실행하지 않음(E-114).
4. "33%가 어느 변경 덕인가?" → 분리 불가. 분리 가능한 것은 N-2 단독 무효과, N-3 단독 4,597→3,461ms뿐(E-119).
5. "왜 3초를 못 넘겼나?" → 서버 안 접수가 벤치의 3배(154ms vs 50ms), GIL. 다음은 트랜잭션 통합과 worker 수(E-119).

**정확히 이해해야 하는 코드와 개념.** \`lifecycle.py\`의 \`accept_and_execute\`/\`_admit_locked\`/
\`_advance_locked\`와 잠금 순서, API \`finalization_worker.run_one_due\`와 \`dispatch_inline\`, savepoint와
lease 만료 복구, command-stage span의 identity(call_id/run_id/operation_id), 큐잉 이론에서 대기 시간과
서비스율의 관계.

**피해야 할 표현.** "병목을 해결했다"(목표 미달), "내가 구현했다"(구현은 에이전트), "3초 달성".

### 핵심 사례 2: 세 번 기각된 가설의 기록 (사례 N, O) — 개인 기여 확인 후 사용

**이력서 한 줄(개인 기여 확인 후 사용).** 처리량 25건/초의 원인 가설을 스레드 수, 전역 행 잠금, Python
CPU 순으로 세우고 각각을 A/B와 벤치로 검증해 앞의 둘을 기각했으며, 프로파일로 찾은 미사용 콘텐츠
캐시 활성화가 실제 원인 해소임을 확인했다. (N / E-117~E-119)

**면접 60초.** "스레드를 2에서 6으로 늘려도 처리량이 같았습니다. 6개가 동시에 돌면서 하나가 3배
느려졌으니 잠금이라고 봤고, 실제로 INSERT 트리거가 카운터 한 행을 commit까지 잡고 있었습니다. 그걸
deferred trigger로 옮기고 barrier 시험으로 RED/GREEN을 확인했는데, 처리량은 또 같았습니다. 그제서야
벤치를 돌려 commit이 0.8ms, 6스레드에서 CPU가 1.2코어라는 걸 보고 Python CPU라고 판단했고, 프로파일에서
접수 하나에 SQL 78개, 콘텐츠를 4번 재파싱하는 걸 찾았습니다. 캐시는 있었는데 채우는 코드를 아무도
호출하지 않았습니다. 그걸 연결하니 6스레드 처리량이 70에서 113으로 올랐고 p95가 4.6초에서 3.5초로
내려갔습니다."

**꼬리질문.** "잠금 변경은 왜 롤백하지 않았나?"(정합성 있는 변경, 시험 존재, 단 지배 원인은 아님),
"캐시 무효화는?"(ref가 발행된 불변 버전 id이므로 무효화 불필요, 쓰기 트랜잭션은 캐시를 읽기만),
"deferred trigger의 부작용은?"(CAPACITY_FULL이 commit 시점에 발생, 같은 트랜잭션에서 insert 후 ack하는
경우는 미지원으로 문서화).

**피해야 할 표현.** "잠금이 병목이었다"(실재했으나 지배 원인 아님).

---

## F. 미확인 사항과 보완 질문

### 기억·설명이 필요한 사항

1. **S1(사례 H·I)의 개인 기여.** P00~P04와 완료 전달 개선의 문제 제기, 방향 결정을 누가 했는지 기록이
   없다. 사례 H·I를 이력서에 쓰려면 09-11~09-12의 대화 기록이 필요하다. (근거: E-106~E-108만 존재)
2. **S2(사례 J)의 "결정 15건"에 사용자의 사전 승인이 있었는가.** R04 보고는 계획 문서의 "이 요청은 plan
   authoring"이라는 문구를 stale로 간주하고 실행했다고 적었다. 사용자가 실행을 의도했는지 확인해야
   사례 J의 기여 구분이 확정된다. (근거: E-103)

### 접근하지 못한 자료

3. PR·이슈·리뷰 코멘트, 원격 브랜치 상태.
4. 운영 배포 여부와 운영 지표. 이 문서의 모든 수치는 로컬 합성 부하다.

### 추가 측정·검증이 필요한 사항

5. **혼합 부하(normal1000) 재측정.** S3는 end100만 쟀다. 종료 경로 변경이 opening·message에 미치는
   영향, 특히 요청자 인라인 dispatch가 15 arrivals/s에서 API DB 경합을 어떻게 바꾸는지 미측정.
6. **콘텐츠 캐시와 API 풀 변경 후 전체 시험.** 사례 N-3, O 이후 두 저장소 전체 시험을 다시 돌리지 않았다.
   (근거: E-120)
7. **프로세스 분리 환경.** 사례 O의 기각은 단일 호스트 조건에서만 성립한다.

### 자료 사이의 충돌

8. **R04 보고서의 "API DB 풀 5, overflow 0"**과 API 설정 기본값(5+10)이 다르다. 사례 K에서 전자가
   현재 overflow 수의 오독임을 코드로 확인했으나, R04 결과 문서 자체는 정정되지 않았다. (근거: E-111, E-112)
9. **side guard의 \`CHAT_BUSINESS_PATHS\`가 \`alembic\`을 가리켰다.** Chat 저장소에는 그 경로가 없어 R04까지의
   "business 트리 불변" 검증이 migrations를 포함하지 않았다. R04 A/B 자체는 migrations 변경이 없었으므로
   결과에 영향은 없다고 판단하지만, 확인이 필요하다. (근거: E-118)

---

## G. 근거 목록과 갱신 정보

| ID | 종류 | 출처 | 확인할 수 있는 것 | 그 근거만으로 확인할 수 없는 것 |
|---|---|---|---|---|
| E-101 | 계획·설계 문서 | chat-svc \`docs/superpowers/specs/2026-09-12-single-host-execution-design.md\`, \`docs/superpowers/plans/2026-09-13-02-chat-ready-execution.md\` | end100 3,000ms 목표와 혼합 시나리오가 사전에 고정된 것 | 목표 수치의 결정 근거 |
| E-102 | git 메타데이터 | chat-svc \`9afbefa3..b7f46f4c\`, api-svc \`8ccb30fa..cf3eace\` 작성자, 로컬 git config | 작성자가 단일인 것 | 실제 작업 분담 |
| E-103 | 실행 보고 | 사용자가 붙여넣은 R04 최종 보고(2026-09-13 12:27 이후), chat-svc \`.superpowers/sdd/2026-09-13-ready-work-execution/progress.md\` | 결정 15건, R04 판정, 측정이 찾은 결함 2건 | 사용자의 사전 승인 여부 |
| E-104 | 대화 기록 | 이 세션(2026-09-13 13:00~18:02)의 사용자 메시지 4건과 범위 선택 응답 | 사용자의 문제 정의, 범위 결정, 리팩토링 대안 검토 시점의 예측 | 대화 밖의 판단 |
| E-105 | 결과 문서 | chat-svc \`docs/reports/2026-09-13-ready-work-results.md\` "조건" 절 | 호스트 공유 조건, 검증하지 않은 것 | 운영 재현성 |
| E-106 | 결과 문서 | chat-svc \`docs/reports/2026-09-12-completion-progress-results.md\` | 완료 전달 개선 4항목, end100 11.577→7.306초 | 개별 변경의 기여, 반복 재현성 |
| E-107 | 인계 문서·커밋 | \`docs/reports/2026-09-12-capacity-P00~P04-handoff.md\`, 커밋 \`c7583b96\` | P00~P04의 범위, P04의 잠금 재현과 "무수정" 결정 | 대안 비교, 개인 기여 |
| E-108 | 결과 문서 | \`docs/reports/2026-09-12-single-host-execution-results.md\` | end100 6.455초 FAIL, 혼합 FAIL, P03 회귀 | 회귀의 코드 경로 |
| E-109 | 검토 문서 | \`docs/reports/2026-09-13-execution-architecture-review.md\` (커밋 \`edca8a7d\`) | 뺄셈 추정을 금지한 판단, 취소 결함 재현 | — |
| E-110 | 인계 문서 | \`docs/reports/2026-09-13-R00~R03-handoff.md\` | 각 단계의 변경 범위와 "지연 개선 미주장" | 부하 효과 |
| E-111 | 결과 문서·JSON | \`docs/reports/2026-09-13-ready-work-results.md\`, 같은 이름의 \`.json\` (커밋 \`010555e6\`, \`b7471652\`) | R04 A/B 수치, binding 분해, "풀 5/overflow 0" 기재 | 원인 귀속의 타당성 |
| E-112 | 원시 측정 자료 (현재 재계산) | \`/private/tmp/rqc-r04-end100-revised-F/api.command-stages.jsonl\`, \`/private/tmp/rqc-r04-normal1000-revised-F/{api.command-stages.jsonl,api.telemetry.jsonl}\`; 이 세션에서 실행한 재계산 | hop 분해, 파동 구간, DB 획득 추이, POST 간격 | 커밋되지 않은 임시 경로이므로 영속성 없음 |
| E-113 | 커밋 diff·시험 | chat-svc \`158a94fb\` (\`scripts/capacity/fake_provider.py\`, \`api_server.py\`, \`operational_evidence.py\`, \`tests/capacity/test_telemetry_environment.py\`), api-svc \`52375eb\` | 하네스 결함 수정과 RED→GREEN | — |
| E-114 | 커밋 diff·시험 | chat-svc \`b4dc3be8\` (\`src/.../postgres/lifecycle.py\` \`accept_and_execute\`, \`adapters/http/app.py\` \`lifecycle_command\`, \`tests/adapters/storage/test_lifecycle_accept_and_execute_postgres.py\`) | 인라인 정산의 동작, savepoint, replay 규칙 | 운영 반영 |
| E-115 | 커밋 diff·시험 | api-svc \`7738b0d\` (\`app/services/character/chat_svc_lifecycle.py\` \`send_command\`, \`finalization_lifecycle.py\` \`dispatch_claim\`, \`tests/test_chat_lifecycle_transport.py\`, \`tests/test_call_lifecycle_commands.py\`) | 200 응답 처리와 검증 규칙 | — |
| E-116 | 커밋 diff·시험 | api-svc \`cf3eace\` (\`finalization_worker.py\` \`dispatch_inline\`, \`call_session.py\` \`claim_due_call_session(call_id=)\`, \`conversation/service.py\`, \`character/chat_svc.py\`, \`tests/services/test_call_session.py\`) | 요청자 dispatch와 복구 의미 | — |
| E-117 | 측정 산출물 | \`/private/tmp/rqc-r05-end100-{baseline,revised}-{A,B,C}\` 의 \`end-probe.json\`, \`chat.command-stages.jsonl\`; 커밋 \`e748fcae\`, \`1e98f0b8\`, \`62f1e10d\` | 실행 A~C 수치, Chat 접수 동시성, 프로필 미적용 발견 | 영속성 없음 |
| E-118 | 커밋 diff·시험·측정 | chat-svc \`78229f2f\` (\`migrations/sql/0022_deferred_lifecycle_capacity.sql\`, barrier 시험), \`c3a29b66\`; \`/private/tmp/rqc-r05-end100-*-D\` | 잠금 실재, RED/GREEN, 실행 D 무효과, guard 경로 수정 | — |
| E-119 | 프로파일·벤치·측정 (현재 재검증) | 이 세션의 cProfile/벤치 스크립트(\`/tmp/rqc-prof.py\`, \`/tmp/rqc-bench.py\`, \`/tmp/rqc-commit-bench.py\`, 임시), 커밋 \`787f4129\`, \`cbcc54e7\`; \`/private/tmp/rqc-r05-end100-*-{E,F,G}\`; \`docs/reports/2026-09-13-r05-end-path-results.md\` (\`b7f46f4c\`) | SQL 78개·CPU 25ms, 벤치 수치, 실행 E~G, 남은 시간 분포 | 벤치 스크립트는 임시 경로라 영속성 없음. 결과 문서에 수치는 옮겨 적음 |
| E-120 | 시험 실행 기록 | 이 세션의 실행 로그(\`/tmp/rqc-api-full.log\`, \`/tmp/rqc-chat-full.log\`, \`/tmp/rqc-api-pg.log\`, \`/tmp/rqc-pg*.log\`, 임시) | Chat 비PG 3,532 통과·환경 의존 실패 2, API 1,710 통과·PG 86 통과, PG lifecycle 85·143·164 통과 | N-3·O 이후 전체 재실행은 없음 |

### 조사 완료·미조사 범위와 갱신 정보

- **완료:** S3의 chat-svc 커밋 13개와 api-svc 커밋 3개(diff 확인), S2의 보고서·인계 문서·원장·원시
  자료, S1의 결과 보고서와 인계 문서 머리말.
- **미조사:** S1의 개별 diff(chat-svc \`9afbefa3..290c2c82\` 약 40개, api-svc 해당 구간), PR·이슈, 운영 지표.
- **마지막 조사 기준 커밋:** chat-svc \`b7f46f4c\`, api-svc \`cf3eace\`.
- **커밋되지 않은 작업의 기준 시점:** 2026-09-13 18:05. 이 문서 자체와 이전 문서(\`engineering-evolution.md\`)가
  main 체크아웃과 worktree 양쪽에 untracked로 존재한다. 두 저장소 모두 push되지 않았다.
- **작성 시점:** 2026-09-13.
- **다음 갱신에서 이어서 확인할 항목:** F-1, F-2의 기여 확인; F-5 혼합 부하 재측정; F-6 전체 시험 재실행;
  S1 개별 diff 조사; \`/private/tmp\` 원시 자료를 영속 경로로 옮길지 결정.

