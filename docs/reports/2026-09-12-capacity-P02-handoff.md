# P02 인계: 완료 진행과 복구 분리

작성일 2026-09-12. 이 문서는 P02의 완료 보고이며 성능 판정이 아니다. 어떤 수치도 개선을 뜻하지 않는다.

## 저장소

| 저장소 | 경로 | P02 시작 SHA |
|---|---|---|
| Chat | `/Users/johnhuh619/.codex/worktrees/160d/relationship-quest-chat` | `40e6d870` (P01) |
| API | `/private/tmp/rqc-completion-progress-api-20260912` | `abb3e74` (P01) |

Chat 런타임 코드는 P02에서 바뀌지 않았다.

## 만든 것

### 실제 진행과 중복 확인의 분리

```python
class CompletionProgress(Enum):
    ADVANCED = "advanced"
    DEFERRED = "deferred"
    DUPLICATE = "duplicate"
    NO_WORK = "no_work"

    def __bool__(self):
        return self is CompletionProgress.ADVANCED
```

`_process_completion`이 bool 대신 이 값을 돌려준다. `__bool__`을 ADVANCED에만 참으로 두어 기존 호출부와 시험의 진위 판정은 그대로 유지되고, 바뀐 것은 **이미 반영된 결과의 재전달**이다. 예전에는 `already_applied`가 `True`를 돌려줘서 소비 루프가 이를 진행으로 세고 `sleep(0)`으로 곧바로 다시 돌았다. 중복만 계속 들어오면 루프가 쉬지 않았다.

이제 중복은 `DUPLICATE`다. ACK token 갱신은 그대로 일어나고(`receive_completion`이 갱신한다) 소비자는 기존 poll 간격만큼 쉰다. `DEFERRED`는 durable due와 원인을 커밋하며 정상 경로에서 원격 release/reclaim을 하지 않는다.

원격 claim을 촉발하는 조건은 바꾸지 않았다. 미ACK 명령은 여전히 재전달을 부르고 그래야 만료된 ACK token이 갱신된다. 달라진 것은 그 재전달이 진행으로 세어지지 않는다는 점뿐이다. (처음에는 이 조건도 "결과를 기다리는 명령"으로 좁혔지만, 기존 ACK 회수 시험 두 개가 실패해서 되돌렸다. 좁히지 않아도 중복 분류만으로 목표가 달성된다.)

### 원자적 due claim

```python
async def claim_due_completions(db, *, now, lease_seconds, limit=20) -> tuple[ClaimedCompletion, ...]
```

`ClaimedCompletion`은 `claim: FinalizationClaim`과 `event: transport.Completion`을 담는 immutable 값이다. `now`는 aware 값만 받고 DB 기준 시각은 기존 `database_now`로 얻는다. 호출자가 커밋한 뒤 반환된 claim만 처리한다.

- 선택과 lease/version 갱신을 `FOR UPDATE SKIP LOCKED` 한 트랜잭션으로 묶었다. `available_at, run_id` 정렬과 최대 20건 상한은 그대로다.
- 이 트랜잭션은 **run lease만** 쓴다. pair 잠금이 필요한 정산 반영은 claim 커밋 뒤 기존 pair→run 순서로 한다. 반대 순서 잠금을 새로 넣지 않았다.
- 살아 있는 lease의 running row, 미래 due row, 이미 적용된 row는 선택하지 않는다. 만료 lease 회수는 `request_version`/`claimed_version` fencing을 그대로 유지한다.
- 로컬 소비자는 `LOCAL_COMPLETION_CLAIMS = 1`만 claim한다. 20건은 상한일 뿐이며, 20건을 잡아 직렬 처리하면 뒤쪽 lease가 만료되기 때문이다.
- 원격 수신은 먼저 inbox에 저장한 뒤 다시 로컬 claim을 한다. 원격 token 변경만으로 살아 있는 로컬 lease를 빼앗지 않는 기존 경합 계약은 그대로다.

### wake의 목적 분리

- `FinalizationWorker.wake_completions()`가 더 이상 `self.wake()`를 부르지 않는다. 완료 소비 revision만 올린다. dispatch용 `wake()`는 그대로다.
- `wake_ready_completion(db, run_id)`이 bool을 돌려준다. run에 커밋된 완료가 실제로 준비됐을 때만 참이다. 준비된 run id는 session의 `db.info`에 기록되고 `ready_completions(db)`로 읽는다. 커밋 뒤 caller가 원래 session factory로 알린다.
- 판정 기준은 `available_at`이 바뀌었는지가 **아니라** 커밋된 준비 상태다. 이미 due인 항목도 이전 알림이 유실됐을 수 있기 때문이다.
- 조건 없이 깨우던 두 경로를 좁혔다: `run_event_application.apply_stream_receipt`와 `chat_stream/persistence.py`의 terminal 저장. 준비된 완료가 없으면 아무도 깨우지 않는다.
- `run_event_consumer`, `run_event_recovery`, `event_driven_recovery`, `run_marker_recovery`의 wake는 그대로 두었다. 이들은 요청당 경로가 아니라 복구·이벤트 소비 경로이고 P02의 대상 파일이 아니다. **`persistence.py`는 대상 파일 목록에 없지만 요청당 terminal 경로라 함께 좁혔다.** 이것을 남겨두면 이 작업의 목적이 사라진다.

## 검증과 실제 결과

```bash
cd /private/tmp/rqc-completion-progress-api-20260912
FINALIZATION_TEST_DATABASE_URL=<일회용 loopback DSN> .venv/bin/python -m pytest \
    tests/test_completion_claim_progress.py tests/integration/test_completion_claim_postgres.py \
    tests/test_completion_inbox.py tests/test_completion_wakeup.py \
    tests/test_completion_durable_due.py tests/test_run_event_rollback_drain.py -q   # 54 passed
.venv/bin/python scripts/llmwiki validate                                             # passed
.venv/bin/python scripts/sync-agent-skills --check                                    # synchronized
```

신규 회귀 시험은 수정 전 실패한다(`CompletionProgress`·`claim_due_completions`·`ready_completions`가 없어 import 단계에서 실패). 경쟁은 `asyncio.Barrier`와 실제 PostgreSQL 행 잠금으로 만든다. 시간 지연으로 경쟁을 만들지 않았고, lease 만료는 저장된 `lease_until`을 과거로 옮겨 결정적으로 만들었다.

전체 시험은 `1,670 passed, 38 skipped, 0 failed`이다. 직전 실행에서 `test_turn_reconcile_postgres.py::test_sweep_deadline_drains_postgres_statement_before_reclaim`이 한 번 실패했지만 단독 실행과 재실행에서 통과했다. P01에서 본 것과 같은 마감 시각 의존 flake다.

### PostgreSQL 동시성 시험 (실제 DB, skip 아님)

| 시험 | 결과 |
|---|---|
| 소비자 4개가 같은 barrier에서 due 2건을 claim | run마다 lease 소유자 1명, 두 run 모두 진행 |
| 살아 있는 lease | 다른 소비자가 가져가지 못한다 |
| 커밋되지 않은 claim | 두 번째 소비자가 막히지 않고 다른 run을 가져간다(SKIP LOCKED) |
| 만료 lease 회수 | 새 token, 관측한 request version 기록 |
| 묶음 | `available_at, run_id` 순서와 상한 유지 |

단위 시험은 중복 전용 재전달에서 소비자가 매 회차 poll 간격만큼 쉬는 것(`[0.25, 0.25, 0.25]`), 알림 없이 커밋된 작업을 due scan이 찾아 진행하는 것, 준비되지 않은 receipt가 아무도 깨우지 않는 것, 이미 due인 준비 상태도 알림 대상이 되는 것을 확인한다.

## 기존 시험 중 수정한 것

- `tests/test_completion_wakeup.py`: `wake_completions()` 뒤 `runner._wake.is_set()`을 단언하던 줄을 새 계약(dispatch를 깨우지 않는다)으로 뒤집었다. 대상 파일이다.
- `tests/test_call_lifecycle_commands.py`: 고정 예산 공유 시험이 `_process_completion`을 직접 대체하고 있어 새 `claim` 인자와 `CompletionProgress` 반환을 반영했고, 알 수 없는 operation id는 로컬 claim 대상이 아니므로 `claim_due_completions`도 함께 대체하도록 바꿨다. 시험의 의도(4개 소비자가 같은 실행 예산을 공유하고 전부 해제한다)는 그대로다. 이 파일은 대상 목록에 없지만 내부 인터페이스를 바꾼 결과라 수정이 불가피했다.
- `tests/test_completion_phase_diagnostics.py`: 소비 루프의 `remote_claim` 실패 경로 시험이 `pending_completions`를 대체하고 있어 `claim_due_completions`도 대체하도록 바꾸고, 가짜 session에 `commit`을 더했다. 단계 이름과 순서 단언은 그대로다.

## 후속 작업에 넘기는 것

- **P03:** 완료 소비자는 이제 claim 트랜잭션(짧게 쓰기) → 적용 트랜잭션(pair 잠금)으로 나뉜다. background 세션 예산을 나눌 때 이 두 구간이 별개다.
- **P05:** 중복 전용 재전달이 더 이상 CPU를 태우지 않으므로, 측정에서 completion 소비 루프의 backoff 분포를 함께 봐야 한다. `completion_phase_diagnostics`의 `backoff` counter가 이를 보여준다.

## 남은 위험

- `LOCAL_COMPLETION_CLAIMS = 1`은 소비자 수(=`CALL_FINALIZATION_CONCURRENCY`)만큼만 동시에 진행한다는 뜻이다. 완료가 폭주하면 처리량은 소비자 수에 묶인다. 상한을 올리면 뒤쪽 lease 만료 위험이 돌아오므로 P05에서 큐 길이를 먼저 봐야 한다.
- `db.info` 기반 readiness 전달은 같은 session 안에서만 유효하다. 다른 session에서 준비 상태를 만든 코드는 알림을 보내지 않는다. 그런 경로는 주기적 due scan이 회복하지만 지연이 한 poll 간격만큼 늘 수 있다.
- `FOR UPDATE SKIP LOCKED`는 SQLite에서 무시된다. 단위 시험의 claim 동시성은 PostgreSQL 시험만 증명한다.

## 되돌리기

스키마 변경이 없다. 소비 루프와 claim 호출부를 함께 되돌리면 된다. 되돌려도 inbox·lease·ACK 증거는 그대로 남는다.
