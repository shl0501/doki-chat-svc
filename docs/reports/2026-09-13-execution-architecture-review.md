# 2026-09-13 실행 구조 재검토

이번 검토는 현재 소스와 보존 로그를 다시 읽고, 실제 예산 모듈에 가짜 세션을 주입한 결정적 취소 재현까지 수행했다. 새 부하·운영 조회·애플리케이션 변경은 수행하지 않았다.

## 기준과 증거

Chat HEAD는 `290c2c82`, API HEAD는 `7a116ab`이다. [이전 최종 결과](/Users/johnhuh619/.codex/worktrees/160d/relationship-quest-chat/docs/reports/2026-09-12-single-host-execution-results.md)의 측정 소스는 Chat `c7583b96`, API `7a116ab`이다. 문서 commit과 측정 소스를 구분한다. 아래 로그 경로는 비공개 원본이며 git에는 넣지 않는다.

- end100 자료는 `/private/tmp/rqc-capacity-final-end100-revised-02`에 있다.
- mixed 자료는 `/private/tmp/rqc-capacity-final-normal1000-revised-01`에 있다.

## 코드에서 다시 확인한 구조

| 영역 | 실제 경로 | 판단 |
|---|---|---|
| API 종료 요청 | `conversation/service.py`의 end 처리에서 `request_call_end` 후 commit, `wait_for_call_end` 후 refresh를 수행한다. | durable 접수와 동기 관측은 이미 분리돼 있다. HTTP를 202로 바꿀 필요가 없다. |
| API 명령 배출 | `finalization_worker.run_one_due`의 같은 고정 소비자가 call-session 생성과 finalization을 번갈아 우선 선택한다. | 서로 다른 작업이 같은 실행 소비자를 공유한다. 실제 지배적 대기 여부는 별도 계측이 필요하다. |
| API 실행 예산 | `run_one_due`와 `consume_completions`가 여전히 `execution_budget()`을 얻는다. `lane_sizing.execution_lane_slots`는 pool+overflow를 반환한다. | P03 인계의 “제거했다”는 설명과 현재 코드가 다르다. 존재만으로 병목이라고 단정하지 않는다. |
| API DB 예산 | `db_work_session`은 session 전체에 permit을 적용하며 `get_db`는 예외로 빠져 있다. | 실제 checkout의 전역 분할이 아니다. F=11/B=4라는 값을 연결 격리 보장으로 읽으면 안 된다. |
| Chat 명령 배출 | `app._lifecycle_drain_loop` 하나가 `run_ready(limit=20)`을 await한다. `run_ready`는 claims를 for-loop로 직렬 실행한다. | run이 달라도 이 배출 경로에서는 실행이 직렬이다. thread pool 전체 크기와 실제 동시 실행 수는 다르다. |
| Chat 실행 내부 | `_run_claim`은 aggregate→run→command 잠금과 lease 확인 뒤 `_advance_locked`를 수행한다. | ACTIVE 생성과 assessment 미완료는 durable 대기 상태로 돌아간다. readiness 조건은 이미 있으므로 큐 전체를 새로 만들지 않는다. |
| Chat runner | lifecycle accept/status/claim/ACK와 drain이 같은 `_lifecycle_calls` runner를 쓴다. 기본 thread 상한은 2이다. | 병렬 drain을 추가한다면 control 호출의 기아를 막아야 한다. 기존 한도를 무조건 늘리는 해법은 제외한다. |

파일 근거: [API worker](/private/tmp/rqc-completion-progress-api-20260912/app/services/conversation/finalization_worker.py), [DB 예산](/private/tmp/rqc-completion-progress-api-20260912/app/services/common/db_work_budget.py), [Chat drain](/Users/johnhuh619/.codex/worktrees/160d/relationship-quest-chat/src/relationship_quest_chat/adapters/http/app.py), [Chat store](/Users/johnhuh619/.codex/worktrees/160d/relationship-quest-chat/src/relationship_quest_chat/adapters/storage/postgres/lifecycle.py).

## 보존 로그를 다시 집계한 사실

mixed 실행 전체 `api.telemetry.jsonl`에서 outcome=`rejected`인 stream-capacity 사건 119건은 모두 reason=`request_owner_capacity_full`이다. 각 사건의 request_owners는 정확히 100이다. binding_waiters는 최소 11, 평균 74.4202, 최대 99이고 active_streams는 최소 1, 평균 24.1092, 최대 85이다. 이는 **거절 순간의 표본**이며 전체 시간 평균이 아니다. 초기화·paced·cleanup으로 아직 분리하지 않은 전체 실행 집계이다.

따라서 “119건은 DB capacity 거절”이라고 해석하면 안 된다. 바인딩 대기, stream 점유, 나머지 preparation을 요청 소유권 시간 안에서 분리해야 한다. 다음 통화의 바인딩 지연이 어디서 생기는지는 아직 확정되지 않았다.

end100의 completion 자료에는 run/operation별 Chat completed, API received/state applied/settled/ACK 시각이 있다. 그러나 요청 도착과 최초 claim의 전체 연결이 없어 앞 구간을 직접 분해하지 못한다. 전체 p95에서 다른 구간 p95를 빼서 “최소 5.8초”를 확정하지 않는다. 다른 시험의 p50과 처리율로 동시성 17을 확정하지 않는다. SQL timestamp와 commit 관측 시각도 구분한다.

## 이번에 새로 재현한 취소 결함

실제 `db_work_session`에 `close()`가 Event를 기다리는 가짜 세션을 전달했다. close 시작 뒤 outer task를 취소하면 결과는 다음과 같았다.

```json
{"cancelled_task_finished": true, "close_finished": false, "foreground_permits_active": 0}
```

이후 Event를 해제해 close까지 완료했고 잔류 task를 남기지 않았다. `await asyncio.shield(_close(session))` 한 번은 내부 close의 취소를 막지만 outer task가 close 완료 전에 빠져나가는 것을 막지 못한다. 실제 DB 누수를 이 재현만으로 주장하지 않으며, **close 이전 permit 반환**은 확인된 제어 흐름 결함이다. worker의 `_drained_session`에는 별도 drain loop가 있으므로 두 구현을 같은 것으로 취급하지 않는다.

## 해석을 수정할 사항

- 전역 policy lock은 존재하지만 신규 admission의 현재 COUNT 전체 스캔은 없다. 339건 전체를 이 잠금으로 설명하지 않는다. `ASSESSMENT_CAPACITY_EXCEEDED`만으로 SQLSTATE 55P03도 확정하지 않으며 세부 rejectionReason을 함께 확인한다.
- 같은 run에서 1초 이상 기다린 시험은 관측 구간의 대기를 증명한다. 모든 호출 환경에서 무한 대기가 가능하다고 주장하려면 lock/statement/driver/상위 deadline을 함께 확인해야 한다.
- hard limit을 정확히 보존하면서 고정 quota를 shard에 분배하는 방식도 가능하지만 미사용 quota와 복잡성 비용이 있다. “모든 sharding은 반드시 hard limit을 완화한다”는 일반화는 맞지 않는다. 지금은 필요성이 입증되지 않아 도입하지 않는다.
- 단위 시험 1,690건 통과는 실제 자원 수명 계약을 검증했다는 뜻이 아니다. 수정 전 import 실패보다 실제 동작의 실패를 증명하는 회귀 시험이 필요하다.

## 설계 판단

권고는 기존 durable 명령·완료 증거를 유지하면서 **대기는 영속 상태로 표현하고, 실행권은 즉시 실행할 준비가 된 한 건에만 주는 구조**다. 요청 소유권, 명령 실행, DB 점유, 원격 HTTP, 완료 적용, 관측을 각각의 수명으로 구분한다. API와 Chat의 서비스 경계는 유지한다.

이 판단은 구조를 단순하게 만드는 방향이다. end100 3초 달성을 보장하지 않는다. 특히 Chat 직렬 배출의 실제 CPU/DB 서비스 시간과 assessment 대기를 나누기 전에는 병렬 실행 효과를 수치로 약속하지 않는다.

## 취소 재현 절차

API 전용 가상환경에서 아래 코드를 실행했다. 실제 DB나 부하를 사용하지 않는다. 이 코드는 현재 결함을 관측하는 probe이며 최종 회귀 시험은 close 완료까지 outer task가 살아 있어야 한다는 반대 단언을 사용해야 한다.

```python
import asyncio
from app.services.common.db_work_budget import DbWorkBudget, install, db_work_session

async def probe():
    budget = DbWorkBudget(foreground=1, background=1)
    install(budget)
    started, release, closed = asyncio.Event(), asyncio.Event(), asyncio.Event()

    class Session:
        async def close(self):
            started.set()
            await release.wait()
            closed.set()

        async def invalidate(self):
            closed.set()

    async def work():
        async with db_work_session("foreground", Session):
            return

    task = asyncio.create_task(work())
    await started.wait()
    task.cancel()
    try:
        await task
    except asyncio.CancelledError:
        pass
    print(task.done(), closed.is_set(), budget.active["foreground"])
    release.set()
    await closed.wait()
    install(None)

asyncio.run(probe())
```

현행 출력은 `True False 0`이었다. 수정을 적용한 뒤에는 이 관측 probe를 그대로 기다리게 두지 말고 R01의 Event 기반 회귀 시험을 사용한다.
