# 단일 호스트 실행 구조 개선 최종 검증 결과

작성일 2026-09-12. **전체 판정: FAIL.** 목표 지연을 달성하지 못했다. 이 문서는 실패를 포함한 완결된 검증 산출물이며 성능 목표 달성을 뜻하지 않는다.

## 최종 SHA

| 저장소 | 경로 | SHA |
|---|---|---|
| Chat | `/Users/johnhuh619/.codex/worktrees/160d/relationship-quest-chat` | `c7583b96` |
| API | `/private/tmp/rqc-completion-progress-api-20260912` | `7a116ab` |

원시 자료는 `/private/tmp/rqc-capacity-final-end100-revised-02`와 `/private/tmp/rqc-capacity-final-normal1000-revised-01`에 보존했다. 커밋하지 않았다.

## 판정

| 항목 | 결과 | 근거 |
|---|---|---|
| 정확성 | 조건부 통과 | 새 오류·중복 정산·누락 history 없음. 다만 정상 부하에서 용량 거절 121건이 남았다. |
| 정상 부하 | **FAIL** | 예상하지 않은 capacity 오류 121건(`CHAT_STREAM_CAPACITY_EXCEEDED` 119, `ASSESSMENT_CAPACITY_EXCEEDED` 1, `CHAT_SETTLEMENT_UNAVAILABLE` 1)과 busy로 시작하지 못한 turn 302건. |
| 지연 | **FAIL** | 동시 종료 100건 p95 6.455초 > 3초 목표. |
| 측정 신뢰성 | 통과 | telemetry drop 0, identity 검증 통과, cleanup 완료, 모든 요청이 종료됨. |

## 동시 종료 100건

| 지표 | 값 |
|---|---|
| p50 / p95 / p99 / max | 4,055 / **6,455** / 6,590 / 6,601 ms |
| 요청 / 실패 / 503 | 100 / 0 / 0 |
| 통과하지 못한 gate | `end_p95_under_three_seconds` 하나 |

나머지 gate는 전부 통과했다: 503 없음, 실패 없음, observer·capacity queue·REST lane·Chat 접수 거절 전부 0, 모든 요청이 응답을 받았다.

참고로 공통 설계가 기록한 과거 수치는 11.577초 → 7.306초였다. 이번 값은 6.455초다. **다만 이것은 clean A/B가 아니다.** 아래 "하지 않은 것"을 반드시 함께 읽어야 한다.

## 정상 부하 1,000명 / 300 활성 / 15 arrivals per second / 300초

| 작업 | 건수 | 성공 | 실패 | p50 | p95 | p99 |
|---|---|---|---|---|---|---|
| message | 4,079 | 4,018 | 61 | 2,395 | 4,401 | 5,149 |
| opening | 1,359 | 1,300 | 59 | 386 | 14,392 | 18,891 |
| end | 1,301 | 1,300 | 1 | 1,141 | 31,316 | 34,656 |
| history | 1,026 | 1,026 | 0 | 73 | 171 | 246 |
| clip | 4,018 | 4,018 | 0 | 113 | 161 | 1,108 |

예정 4,500 turn 중 4,198건이 시작했고 302건은 busy로 시작하지 못했다. 실제 시작률은 13.99/s다. scheduler lag는 p95 1.65ms로 부하 생성기 자체는 병목이 아니다.

실패 코드 구성: `CHAT_STREAM_CAPACITY_EXCEEDED` 119건(message 60, opening 59), `ASSESSMENT_CAPACITY_EXCEEDED` 1건, `CHAT_SETTLEMENT_UNAVAILABLE` 1건. **성공 요청의 p95만으로 통과를 주장하지 않는다.** 이 실패율이 정상 부하 FAIL의 근거다.

provider 실행과 서버 추가 시간은 같은 호스트 monotonic 시계로 짝지어 측정했다. 표본에서 provider 0.505–0.535초, 서버 추가 0.13–0.22초다. 서로 다른 집단의 p95를 빼서 단계 시간을 만들지 않았다.

## 남은 가장 큰 지연 구간

`end` p95 31초와 `opening` p95 14초가 가장 크다. `message` p95는 4.4초다. end의 45초 상한 계약은 유지됐고 초과는 1건뿐이다. 종료가 message보다 훨씬 느린 것은 종료가 정산 완료를 동기로 기다리기 때문이며, 그 대기는 Chat의 assessment 진행에 묶여 있다. 이 결과만으로 "단일 서버의 한계"라고 결론내리지 않는다. 아직 분리해서 측정하지 않은 구간이 남아 있다.

## 각 작업이 무엇을 바꿨는가

- **P00**은 단계 계측과 잠금 재현 도구를 만들었다. 이 측정의 blocker 증거 형식과 오프라인 집계 계약이 여기서 나왔다.
- **P01**은 이미 run이 고정된 call의 정상 메시지 접수를 세션 4–6개에서 **1개 commit**으로 줄였다. 이번 실행은 `bound_run_admission=true`로 이 경로를 사용했다.
- **P02**는 중복 재전달을 진행으로 세지 않게 하고 due claim을 `FOR UPDATE SKIP LOCKED` 한 트랜잭션으로 묶었다. 완료 소비자의 헛도는 재실행이 사라졌다.
- **P03**은 같은 pool을 요청 11 / 배경 4로 나눴다. **이 작업이 이번 측정에서 회귀를 만들었고 측정으로 잡혔다**(아래).
- **P04**는 전역 접수 policy 행이 커밋까지 유지되는 잠금이라는 것을 확정했고 코드는 바꾸지 않았다. 이번 실행의 `ASSESSMENT_CAPACITY_EXCEEDED` 1건이 그 신호이며, 이 규모에서는 지배적 원인이 아니다.

## 측정이 잡아낸 회귀

첫 end100 실행은 100건 전부 60초 timeout으로 실패했다(자료: `rqc-capacity-final-end100-revised-01`, 보존함). 원인은 P03이 요청 범위 의존성 세션(`get_db`)에 역할 permit을 씌운 것이었다. `/end`는 정산을 최대 45초 기다리는 동안 그 세션을 들고 있지만 연결은 트랜잭션 사이에 반납한다. 그래서 먼저 들어온 11건이 연결을 하나도 쥐지 않은 채 foreground 몫 전부를 점유했고, 나머지 89건은 아무것도 쓰기 전에 막혔다. 단위 시험은 이 조합을 잡지 못했다.

수정(`7a116ab`): 요청 범위 의존성 세션은 예산에서 제외하고, 실제로 연결을 점유하는 짧은 세션에만 예산을 적용한다. 회귀 시험을 추가했고 두 번째 실행에서 100건 전부 성공했다. 실패한 첫 자료는 지우지 않았다.

## 하지 않은 것

- **동결 시작 SHA를 별도 worktree로 복원한 새 baseline A/B를 실행하지 않았다.** 위의 6.455초와 과거 7.306초·11.577초 비교는 서로 다른 시점·서로 다른 소스의 결과이며 clean A/B가 아니다. 개선 폭을 이 숫자 차이로 주장하면 안 된다.
- 1,000명 **동시 SSE**는 검증하지 않았다. 이 시나리오는 1,000명 등록·300명 활성 혼합 부하다. 1,000명 동시 활성 처리량을 이 결과로 추론하지 않는다.
- 배포 자원(특정 CPU/메모리 제한)에서 실행하지 않았다. macOS 호스트 프로세스이고 PostgreSQL만 Docker다. "특정 사양의 서버가 검증됐다"고 말할 수 없다.
- 백만 행 규모 plan probe 3건은 opt-in이라 미검증이다.
- 배포·push·모델 변경은 하지 않았다.

## 재실행 방법

```bash
cd /Users/johnhuh619/.codex/worktrees/160d/relationship-quest-chat
.venv/bin/python -m scripts.capacity.completion_measurement_run --scenario end100 \
    --api-source /private/tmp/rqc-completion-progress-api-20260912 --execute --output <새 경로>
.venv/bin/python -m scripts.capacity.completion_measurement_run --scenario normal1000 \
    --api-source /private/tmp/rqc-completion-progress-api-20260912 --execute --output <새 경로>
```

두 명령 모두 종료 코드 1을 반환했다. 이는 실행 실패가 아니라 gate 판정이다.

