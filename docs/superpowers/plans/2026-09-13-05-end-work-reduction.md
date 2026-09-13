# R06 종료 한 건의 작업량 축소 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 종료 한 건이 Chat에서 실행하는 SQL 문 수와 Python CPU, API에서 여는 트랜잭션 수를 줄여 end100 p95를 3,461ms(R05 E)에서 3,000ms 아래로 내린다.

**Architecture:** hop 구조는 R05에서 정리됐으므로 각 hop 안의 트랜잭션 경계만 손댄다. Chat은 성공 경로에서 스냅샷 전이를 메모리에서 이어 붙여 한 번만 저장하고, 저장 도중 다시 읽던 헤더와 스냅샷을 없앤다. API는 정산된 응답 하나를 처리하는 여섯 트랜잭션을 세 개로 합친다. 도메인 규칙, lease·digest·ACK 계약, 잠금 순서(pair → call → intent → run, aggregate → run → command)는 바꾸지 않는다.

**Tech Stack:** Python 3.12, SQLAlchemy(동기 Chat, 비동기 API), PostgreSQL 17, pytest, `scripts.capacity.completion_measurement_run`.

**Spec:** [R05 결과와 남은 시간의 분포](/Users/johnhuh619/.codex/worktrees/160d/relationship-quest-chat/docs/reports/2026-09-13-r05-end-path-results.md). 근거 수치: Chat `accept_and_execute` 한 번에 SQL 57문(SELECT 43), 벤치 단일 스레드 30ms·CPU 15ms, 서버 안에서 154ms. API 종료 요청 하나가 DB 연결을 12번 꺼냄.

## Global Constraints

- Chat 작업 트리는 `/Users/johnhuh619/.codex/worktrees/160d/relationship-quest-chat`(브랜치 `codex/completion-progress-20260912`), API는 `/private/tmp/rqc-completion-progress-api-20260912`(브랜치 `codex/completion-progress-api-20260912`)이다. 각자의 `.venv/bin/python`을 쓴다.
- Chat PG 시험은 `source /tmp/rqc-pg-env.sh` 뒤에 돌린다(`rqc_test_r06chat`, head 0022). 이 파일이 없으면 `scripts/postgres_gate.py`의 절차로 일회용 DB를 다시 만든다. API PG 레인은 `FINALIZATION_TEST_DATABASE_URL`(`rqc_test_r06api`)를 준다.
- 도메인 의미를 바꾸지 않는다. `tests/adapters/storage/test_chapter_run_repository_contract.py`가 "저장 → 재수화가 도메인 등가"를 판정하므로, 메모리 스냅샷을 저장하지 않고 이어서 쓰는 것은 이 시험이 통과하는 한 안전하다.
- lease 토큰, result digest, completion claim 토큰, ACK 경로, `state_version` CAS는 그대로다. 트랜잭션을 합칠 때 잠금 순서는 기존 함수가 잡는 순서를 유지한다.
- 각 Task는 자기 파일만 `git add`하고 커밋한다. Chat의 무관한 dirty 문서 2개와 untracked 산출물은 건드리지 않는다. push와 배포는 하지 않는다.
- 성능 수치는 Task 6의 하네스 실행에서만 주장한다. 그 전 Task의 커밋 메시지에는 SQL 문 수와 벤치 수치만 적는다.

---

## 파일

- Modify: `src/relationship_quest_chat/adapters/storage/postgres/lifecycle.py` (`_advance_locked` 917–958행, `_persist_transition` 1009–1023행)
- Create: `tests/support/statement_counter.py`
- Create: `tests/adapters/storage/test_lifecycle_statement_budget_postgres.py`
- Modify(API): `app/services/conversation/finalization_lifecycle.py` (`dispatch_claim` 460–515행, `_process_completion` 585–700행)
- Modify(API): `tests/test_call_lifecycle_commands.py`
- Modify: `docs/reports/2026-09-13-r05-end-path-results.md`에 R06 결과 절을 덧붙인다.

---

### Task 1: Chat SQL 문 예산 시험

**Files:**
- Create: `tests/support/statement_counter.py`
- Create: `tests/adapters/storage/test_lifecycle_statement_budget_postgres.py`

**Interfaces:**
- Produces: `statement_counter.count_statements(engine) -> ContextManager[Counter]`. `Counter.total`, `Counter.by_verb: dict[str, int]`, `Counter.commits`. Task 2·3이 같은 시험의 상한을 내린다.

- [ ] **Step 1: 카운터 헬퍼를 만든다**

```python
# tests/support/statement_counter.py
"""Count SQL statements one engine executes inside a block.

A finalize is CPU and round-trip bound, so the number of statements it issues
is the regression signal for this work. The counter listens on the engine and
is removed when the block ends; nothing here reaches the application.
"""

from __future__ import annotations

from collections import Counter as _Counter
from contextlib import contextmanager
from dataclasses import dataclass, field

from sqlalchemy import event


@dataclass
class Counter:
    total: int = 0
    commits: int = 0
    by_verb: dict[str, int] = field(default_factory=_Counter)


@contextmanager
def count_statements(engine):
    counter = Counter()

    def before(conn, cursor, statement, parameters, context, executemany):
        counter.total += 1
        counter.by_verb[statement.lstrip().split(None, 1)[0].upper()] += 1

    def committed(conn):
        counter.commits += 1

    event.listen(engine, "before_cursor_execute", before)
    event.listen(engine, "commit", committed)
    try:
        yield counter
    finally:
        event.remove(engine, "before_cursor_execute", before)
        event.remove(engine, "commit", committed)
```

- [ ] **Step 2: 예산 시험을 쓴다(현재 값 57을 상한으로 고정)**

```python
# tests/adapters/storage/test_lifecycle_statement_budget_postgres.py
"""How many statements one finalize costs. The number only goes down."""

from __future__ import annotations

import pytest
import sqlalchemy as sa

from relationship_quest_chat.adapters.storage.postgres.lifecycle import LifecycleCommandState
from relationship_quest_chat.adapters.storage.postgres.run_state_delivery import register_producer
from tests.support.lifecycle_commands import finalize_command, lifecycle_store
from tests.support.run_scenarios import created_run
from tests.support.statement_counter import count_statements

pytestmark = pytest.mark.pg

# R05 measured 57 after the content cache. Each task that lowers the real cost
# lowers this number in the same commit, so a regression cannot hide.
STATEMENT_BUDGET = 57


def _ready_runs(pg_clean, names):
    lifecycle, repository = lifecycle_store(pg_clean)
    with pg_clean.begin() as conn:
        conn.execute(sa.text(
            "INSERT INTO runtime.capacity_counters(scope,hard_limit) "
            "VALUES('lifecycle',10000),('run_state_delivery',10000) ON CONFLICT DO NOTHING"
        ))
    for name in names:
        created_run(repository, name, user_id=f"user_{name}")
        # Production runs have a channel from their opening; create it here so the
        # counted transaction is the finalize alone.
        with pg_clean.begin() as conn:
            register_producer(conn, name, "generation:seed", kind="generation", enable=True)
    return lifecycle


def test_a_ready_finalize_stays_within_the_statement_budget(pg_clean):
    lifecycle = _ready_runs(pg_clean, ["budget-warm", "budget-run"])
    # The first call fills the content cache; the budget is for the steady state.
    lifecycle.accept_and_execute(finalize_command("budget-warm-op", "budget-warm", user_id="user_budget-warm"))

    with count_statements(pg_clean) as counted:
        acceptance = lifecycle.accept_and_execute(
            finalize_command("budget-op", "budget-run", user_id="user_budget-run")
        )

    assert acceptance.status.state is LifecycleCommandState.SUCCEEDED
    assert counted.total <= STATEMENT_BUDGET, counted.by_verb
```

- [ ] **Step 3: 시험을 돌려 통과와 실제 값을 확인한다**

Run: `source /tmp/rqc-pg-env.sh && .venv/bin/python -m pytest -q tests/adapters/storage/test_lifecycle_statement_budget_postgres.py -v`
Expected: PASS. 실패하면 `counted.by_verb`를 읽고 STATEMENT_BUDGET을 측정값으로 맞춘다(올리는 것은 이 Step에서만 허용).

- [ ] **Step 4: 커밋**

```bash
git add tests/support/statement_counter.py tests/adapters/storage/test_lifecycle_statement_budget_postgres.py
git commit -m "test(lifecycle): pin the statement budget of one finalize"
```

---

### Task 2: 성공 경로에서 전이를 한 번만 저장한다

**Files:**
- Modify: `src/relationship_quest_chat/adapters/storage/postgres/lifecycle.py:930-957` (`_advance_locked`의 FINALIZE 분기)
- Test: `tests/adapters/storage/test_lifecycle_statement_budget_postgres.py`, `tests/adapters/storage/test_lifecycle_one_ready_postgres.py`, `tests/adapters/storage/test_lifecycle_accept_and_execute_postgres.py`

**Interfaces:**
- Consumes: `self._runtime.begin_finalization(snapshot)`, `settle(snapshot, terminal_action_present=True)`, `complete_without_dialogue(snapshot)`(모두 순수 함수, 새 스냅샷 반환), `self._persist_transition(conn, run_id, version, before, after) -> int`.
- Produces: 같은 시그니처, 같은 반환. 동작 차이는 저장 횟수뿐이다.

현재 코드는 ACTIVE 상태에서 `begin_finalization`을 저장한 뒤 헤더와 스냅샷을 DB에서 다시 읽고, 그 재수화된 스냅샷으로 `settle`과 `complete_without_dialogue`를 계산해 두 번째로 저장한다. 재수화 결과는 계약 시험이 보장하듯 메모리 스냅샷과 도메인 등가이므로, 두 번째 읽기와 첫 번째 저장은 성공 경로에서 필요 없다. 대기(WAITING_ASSESSMENT)나 `SettlementNotReady`로 빠지는 경로는 지금처럼 `begin_finalization`만 저장해야 run이 RESOLVING과 cutoff를 갖는다.

- [ ] **Step 1: 실패하는 시험(예산 인하)을 만든다**

`tests/adapters/storage/test_lifecycle_statement_budget_postgres.py`의 `STATEMENT_BUDGET = 57`을 `STATEMENT_BUDGET = 44`로 바꾼다. 근거: 제거되는 것은 두 번째 `_persisted`(헤더 1 + 콘텐츠 캐시 적중 + 행 읽기 `_rows` 약 6문)와 첫 번째 `_persist_transition`(CAS 1 + append 3~4 + singleton 확인 2 + 내부 `_header` 1)이다.

- [ ] **Step 2: 실패를 확인한다**

Run: `source /tmp/rqc-pg-env.sh && .venv/bin/python -m pytest -q tests/adapters/storage/test_lifecycle_statement_budget_postgres.py`
Expected: FAIL, `assert 57 <= 44`.

- [ ] **Step 3: FINALIZE 분기를 다시 쓴다**

`_advance_locked`에서 `before = snapshot`부터 `return self._mark_succeeded(conn, row, result, cutoff=cutoff)`까지를 아래로 바꾼다.

```python
            before = snapshot
            version = persisted.state_version
            resolving = (
                self._runtime.begin_finalization(before)
                if before.status is ChapterStatus.ACTIVE
                else before
            )
            if resolving.status is not ChapterStatus.RESOLVING:
                raise ValueError("finalize requires an active or resolving run")
            cutoff = resolving.settlement_cutoff_turn
            if cutoff is None:
                raise ValueError("resolving run has no cutoff")
            if resolving.assessed_through_turn < cutoff:
                # The run must be RESOLVING with its cutoff on disk while it waits,
                # exactly as before: this is the one transition that is persisted
                # on its own.
                if resolving is not before:
                    self._persist_transition(conn, run_id, version, before, resolving)
                return self._set_waiting(
                    conn, row, LifecycleCommandState.WAITING_ASSESSMENT, cutoff=cutoff,
                    waiting=waiting,
                )
            try:
                settled = self._runtime.settle(resolving, terminal_action_present=True)
            except SettlementNotReady:
                if resolving is not before:
                    self._persist_transition(conn, run_id, version, before, resolving)
                raise
            completed = self._runtime.complete_without_dialogue(settled)
            # One CAS, one append, one singleton pass: from the snapshot that was
            # loaded to the one that is final. The intermediate RESOLVING state
            # never needs to exist on disk when settlement follows at once; the
            # append-only rows it would have added are a prefix of these.
            self._persist_transition(conn, run_id, version, before, completed)
            result = self._settled_result(completed)
            return self._mark_succeeded(conn, row, result, cutoff=cutoff)
        except SettlementNotReady:
```

바깥의 `except SettlementNotReady:` 처리(`_set_waiting(... cutoff=row["cutoff_turn"] ...)`)는 그대로 둔다. 안쪽에서 `begin_finalization`을 먼저 저장하고 다시 raise하므로, 바깥 처리가 실행될 때 run은 예전과 같이 RESOLVING이다. 단, 바깥 처리의 cutoff는 `row["cutoff_turn"]`(명령 행의 값, 새 명령이면 None)이므로 `cutoff=cutoff`로 바꿔 방금 계산한 값을 쓰도록 한다. 이를 위해 `cutoff = None`을 `try:` 앞에 선언하고 바깥 처리를 `cutoff=cutoff if cutoff is not None else row["cutoff_turn"]`로 쓴다.

- [ ] **Step 4: 예산 시험과 기존 lifecycle PG 시험을 돌린다**

Run:
```bash
source /tmp/rqc-pg-env.sh && .venv/bin/python -m pytest -q \
  tests/adapters/storage/test_lifecycle_statement_budget_postgres.py \
  tests/adapters/storage/test_lifecycle_one_ready_postgres.py \
  tests/adapters/storage/test_lifecycle_accept_and_execute_postgres.py \
  tests/integration/run_execution/test_lifecycle_commands_postgres.py \
  tests/integration/run_execution/test_lifecycle_completion_state_postgres.py \
  tests/integration/run_execution/test_run_state_delivery_postgres.py \
  tests/adapters/storage/test_chapter_run_repository_contract.py
```
Expected: 전부 PASS. `test_a_command_that_returns_to_waiting_releases_its_claim`(one_ready)이 대기 경로의 RESOLVING 저장을, contract 시험이 등가성을 증명한다. 예산 시험이 44를 넘으면 `by_verb`를 보고 어느 읽기가 남았는지 확인한 뒤 코드를 고친다. 상한을 올리지 않는다.

- [ ] **Step 5: 벤치로 CPU를 확인하고 커밋한다**

Run: `source /tmp/rqc-pg-env.sh && .venv/bin/python /tmp/rqc-bench.py 60 1 && .venv/bin/python /tmp/rqc-bench.py 60 6` (파일이 없으면 R05 결과 문서의 벤치 설명대로 다시 만든다: 60개 run을 만들고 `accept_and_execute`를 1스레드와 6스레드로 돌려 wall·CPU·처리량을 출력한다).
Expected: 단일 스레드 per-call p50이 30ms에서 내려간다. 값을 커밋 메시지에 적는다.

```bash
git add src/relationship_quest_chat/adapters/storage/postgres/lifecycle.py tests/adapters/storage/test_lifecycle_statement_budget_postgres.py
git commit -m "perf(lifecycle): persist a settled finalize once

begin_finalization was written, the run re-read, and the settlement written
again. The rehydrated snapshot is domain-equal to the in-memory one (the
repository contract test proves it), so the success path now composes the
three transitions in memory and persists once. Waiting and SettlementNotReady
still persist the RESOLVING transition alone. Statements per finalize: 57 -> <N>."
```

---

### Task 3: 저장 도중의 헤더 재조회를 없앤다

**Files:**
- Modify: `src/relationship_quest_chat/adapters/storage/postgres/lifecycle.py:1009-1023` (`_persist_transition`)와 그 호출부 4곳(`_advance_locked` 안 3곳, `_complete_settled_without_dialogue_locked`)
- Test: 예산 시험

**Interfaces:**
- Produces: `_persist_transition(self, conn, run_id, version, before, after, *, assessor_version) -> int`. 호출부는 이미 들고 있는 `persisted.assessor_version`을 넘긴다.

- [ ] **Step 1: 예산을 다시 내린다**

`STATEMENT_BUDGET`을 Task 2에서 측정된 값에서 2를 뺀 값으로 바꾼다(`_header` 재조회 1문 + 콘텐츠 캐시 적중이므로 2문). 시험을 돌려 FAIL을 확인한다.

- [ ] **Step 2: `_persist_transition`에 assessor_version을 넘긴다**

```python
    def _persist_transition(
        self, conn: sa.Connection, run_id: str, version: int, before, after,
        *, assessor_version: str | None,
    ) -> int:
        before_rows = chapter_serde.snapshot_to_rows(before)
        after_rows = chapter_serde.snapshot_to_rows(after)
        new_version = self._repository._cas(conn, run_id, version, after_rows.run_fields)
        self._repository._append(
            conn,
            run_id,
            _added_rows(before_rows, after_rows),
            # The caller loaded the run under the same locks moments ago; the
            # assessor version it read is the one this transition belongs to.
            assessor_version=assessor_version,
            client_message_id=None,
        )
        self._repository._insert_singletons(conn, run_id, before=before_rows, after=after_rows)
        return new_version
```

호출부마다 `assessor_version=persisted.assessor_version`을 넘긴다. `grep -n "_persist_transition(" src/relationship_quest_chat/adapters/storage/postgres/lifecycle.py`로 4곳을 모두 찾는다.

- [ ] **Step 3: 시험과 벤치를 돌리고 커밋한다**

Run: Task 2 Step 4와 같은 명령.
Expected: 전부 PASS.

```bash
git add src/relationship_quest_chat/adapters/storage/postgres/lifecycle.py tests/adapters/storage/test_lifecycle_statement_budget_postgres.py
git commit -m "perf(lifecycle): carry the assessor version into the transition instead of re-reading the run"
```

---

### Task 4: API가 정산된 응답을 한 트랜잭션으로 접수한다

**Files:**
- Modify(API): `app/services/conversation/finalization_lifecycle.py:489-515` (`dispatch_claim`의 settlement_commit 이후)
- Test(API): `tests/test_call_lifecycle_commands.py` (`test_a_settled_acceptance_is_applied_through_the_receive_path_at_once` 확장)

**Interfaces:**
- Consumes: `mark_dispatched(db, *, claim, operation_id, now) -> bool`, `receive_completion(db, *, event, now) -> bool`, `claim_completion(db, *, event, now, lease_seconds, refresh_ack=True) -> (FinalizationClaim | None, bool)`, `_process_completion(session_factory, event, *, attempt=None, received=False, claim=None)`(`claim`이 주어지면 receive와 local claim을 건너뛴다).
- Produces: `dispatch_claim`의 반환값은 그대로(SUCCEEDED / DEFERRED / LEASE_LOST / RETRY).

세 함수는 모두 `f._run`/`_fenced`로 같은 `ChatRunFinalization` 행만 만지고 pair 잠금을 잡지 않으므로 한 세션에서 순서대로 실행해도 잠금 순서가 바뀌지 않는다. `mark_dispatched`가 `_release`로 sender lease를 풀고 state를 pending으로 두면, 같은 세션의 `claim_completion`이 flush된 그 상태를 보고 새 lease를 잡는다.

- [ ] **Step 1: 시험을 확장한다(commit 수 계측)**

기존 시험 함수 끝에 아래를 추가하기 전에, 시험 파일 상단에 헬퍼를 둔다.

```python
from contextlib import contextmanager
from sqlalchemy import event


@contextmanager
def count_commits(db_session_factory):
    engine = db_session_factory.kw["bind"].sync_engine
    commits = []

    def committed(conn):
        commits.append(1)

    event.listen(engine, "commit", committed)
    try:
        yield commits
    finally:
        event.remove(engine, "commit", committed)
```

그리고 `test_a_settled_acceptance_is_applied_through_the_receive_path_at_once`에서 `assert await lifecycle.dispatch_claim(db_session_factory, claim) == "succeeded"` 줄을 아래로 바꾼다.

```python
    with count_commits(db_session_factory) as commits:
        assert await lifecycle.dispatch_claim(db_session_factory, claim) == "succeeded"
    # request read, one admission transaction (mark + receive + claim), run
    # event, reconciliation, apply. Six before this task.
    assert len(commits) <= 5, len(commits)
```

- [ ] **Step 2: 실패를 확인한다**

Run: `.venv/bin/python -m pytest -q tests/test_call_lifecycle_commands.py -k applied_through_the_receive_path`
Expected: FAIL, commit 수가 6이다(요청 읽기는 commit이 없을 수 있으므로 실제 값을 확인하고, 그 값에서 2를 뺀 값을 상한으로 쓴다).

- [ ] **Step 3: `dispatch_claim`의 정산 경로를 합친다**

```python
        with command_stages.phase("settlement_commit", command_kind=kind):
            async with worker._session(session_factory) as db:
                sent = await mark_dispatched(
                    db, claim=claim, operation_id=request["operationId"], now=worker.now()
                )
                local = None
                if sent and completion is not None:
                    # Chat leased us the result in its 200. Store the proof and take
                    # the local applier's lease in the same transaction that released
                    # the sender's: same row, no pair lock, two commits fewer.
                    if await receive_completion(db, event=completion, now=worker.now()):
                        local, already = await claim_completion(
                            db, event=completion, now=worker.now(), lease_seconds=120,
                            refresh_ack=False,
                        )
                        if already:
                            await db.commit()
                            return AttemptOutcome.SUCCEEDED
                await db.commit()
        if not sent:
            return AttemptOutcome.LEASE_LOST
        if completion is None:
            return AttemptOutcome.DEFERRED
        if local is None:
            # Received but not claimable now (another applier holds it, or it is
            # not due yet): the consumers finish it from the stored proof.
            return AttemptOutcome.DEFERRED
        progress = await _process_completion(
            session_factory, completion, received=True, claim=local
        )
        return (
            AttemptOutcome.SUCCEEDED
            if progress is CompletionProgress.ADVANCED
            else AttemptOutcome.DEFERRED
        )
```

`claim_completion`이 `_CompletionNotDue`를 던지면 기존 `except Exception`이 `LIFECYCLE_SEND_FAILED`로 재시도를 기록해 버리므로, 위 블록을 `try: ... except _CompletionNotDue: local = None`으로 감싼다(그 경우도 commit은 한다: proof는 저장돼야 한다).

- [ ] **Step 4: 관련 시험을 돌린다**

Run: `.venv/bin/python -m pytest -q tests/test_call_lifecycle_commands.py tests/test_chat_lifecycle_transport.py tests/test_call_finalization_worker.py tests/services/test_call_session.py`
Expected: 전부 PASS. `test_a_settled_acceptance_that_cannot_apply_yet_is_kept_as_durable_proof`가 "받았지만 적용 못 함" 경로를, 확장한 시험이 commit 수를 판정한다.

- [ ] **Step 5: 커밋**

```bash
git add app/services/conversation/finalization_lifecycle.py tests/test_call_lifecycle_commands.py
git commit -m "perf(lifecycle): take the settled result in the transaction that releases the sender"
```

---

### Task 5: closed reconciliation과 apply를 한 트랜잭션으로 합친다

**Files:**
- Modify(API): `app/services/conversation/finalization_lifecycle.py:635-672` (`_process_completion`의 reconciliation·sweep·apply 구간)
- Test(API): Task 4의 commit 수 상한을 1 더 내린다.

**Interfaces:**
- Consumes: `f.begin_closed_reconciliation(db, *, claim, now, judged) -> bool`(pair 잠금 → `_fenced` 순), `apply_completion(db, *, claim, event, now)`(pair 잠금 → call → intent → `_fenced` 순). 두 함수 모두 pair를 먼저 잡으므로 한 세션에서 이어 불러도 순서가 같다.

- [ ] **Step 1: 상한을 내린다**

Task 4에서 확정한 상한에서 1을 뺀다. 시험을 돌려 FAIL을 확인한다.

- [ ] **Step 2: 이벤트 구동 복구가 켜진 경로에서 두 호출을 한 세션에 둔다**

`_process_completion`에서 `judged = event.result.kind == "SETTLED"` 아래를 아래로 바꾼다. sweep이 필요한 경로(이벤트 구동 복구가 꺼진 경우)는 예전 그대로 세 세션을 쓴다. sweep이 reconciliation과 apply 사이에서 별도 트랜잭션으로 읽어야 하기 때문이다.

```python
        judged = event.result.kind == "SETTLED"
        if get_settings().chat_event_driven_recovery_enabled:
            # No sweep sits between the barrier and the settlement here, so both
            # run under one pair lock in one transaction: the barrier is only
            # meaningful together with the settlement it protects.
            with phase_metrics.phase('apply'):
                async with worker._session(session_factory) as db:
                    if not await phase_metrics.observe(
                        'closed_reconciliation',
                        f.begin_closed_reconciliation(db, claim=claim, now=worker.now(), judged=judged),
                    ):
                        await db.commit()
                        if attempt is not None:
                            attempt.outcome = "lease_lost"
                            attempt.reason = "completion_lease_lost"
                        return CompletionProgress.NO_WORK
                    outcome = await apply_completion(
                        db, claim=claim, event=event, now=worker.now()
                    )
                    await db.commit()
        else:
            if not await phase_metrics.observe('closed_reconciliation', worker._begin_closed_reconciliation(
                session_factory, claim, judged=judged
            )):
                if attempt is not None:
                    attempt.outcome = "lease_lost"
                    attempt.reason = "completion_lease_lost"
                return CompletionProgress.NO_WORK
            sweep = await phase_metrics.observe('readiness', worker._completed_turns_available(
                session_factory, claim, confirmed_closed=True
            ))
            if sweep.unfinished:
                await phase_metrics.observe("retry", worker._retry(
                    session_factory, claim, "GENERATION_PENDING", next_due=sweep.next_due
                ))
                if attempt is not None:
                    attempt.outcome = "deferred"
                    attempt.reason = trace.reason or "generation_pending"
                return CompletionProgress.DEFERRED
            with phase_metrics.phase('apply'):
                async with worker._session(session_factory) as db:
                    outcome = await apply_completion(
                        db, claim=claim, event=event, now=worker.now()
                    )
                    await db.commit()
```

그 아래의 `owner = worker._worker_for(session_factory)`부터는 그대로 둔다. `begin_closed_reconciliation`이 하던 `retire_closed_unbound`는 같은 세션 안에서 apply 전에 실행되므로 순서는 예전과 같다.

- [ ] **Step 3: 시험을 돌리고 커밋한다**

Run: Task 4 Step 4와 같은 명령에 `tests/integration`(`FINALIZATION_TEST_DATABASE_URL` 지정)을 더한다.
Expected: 전부 PASS.

```bash
git add app/services/conversation/finalization_lifecycle.py tests/test_call_lifecycle_commands.py
git commit -m "perf(lifecycle): apply a settled completion under the same pair lock as its barrier"
```

---

### Task 6: end100 재측정과 기록

**Files:**
- Modify: `scripts/capacity/completion_measurement_sides.py`(REVISED_CHAT_COMMIT, REVISED_API_COMMIT을 Task 3과 Task 5의 커밋으로)
- Modify: `docs/reports/2026-09-13-r05-end-path-results.md`(R06 절 추가)

- [ ] **Step 1: side guard를 새 business 커밋으로 옮기고 baseline에 overlay한다**

```bash
cd /Users/johnhuh619/.codex/worktrees/160d/relationship-quest-chat
# REVISED_CHAT_COMMIT과 REVISED_API_COMMIT을 각각 git rev-parse --short HEAD 값으로 바꾼다
git add scripts/capacity/completion_measurement_sides.py
git commit -m "chore(capacity): revised side guard follows the R06 business trees"
rsync -a --delete --exclude __pycache__ scripts/capacity/ /private/tmp/rqc-r04-baseline-chat-290c2c82/scripts/capacity/
cd /private/tmp/rqc-r04-baseline-chat-290c2c82 && git add scripts/capacity && git commit -m "chore(capacity): overlay the R06 harness on the baseline sources"
git diff --quiet 290c2c82 HEAD -- src && echo src-unchanged
```

- [ ] **Step 2: 양쪽을 같은 상한으로 순서대로 돌린다(R05 E 조건)**

```bash
OV="--profile-override chat_lifecycle_slots=6 --profile-override chat_pool=8 --profile-override chat_overflow=4 --profile-override api_finalization_http_slots=8"
cd /private/tmp/rqc-r04-baseline-chat-290c2c82
.venv/bin/python -m scripts.capacity.completion_measurement_run --scenario end100 --side baseline \
  --api-source /private/tmp/rqc-r04-baseline-api-7a116ab $OV --execute --output /private/tmp/rqc-r06-end100-baseline-A
cd /Users/johnhuh619/.codex/worktrees/160d/relationship-quest-chat
.venv/bin/python -m scripts.capacity.completion_measurement_run --scenario end100 --side revised \
  --api-source /private/tmp/rqc-completion-progress-api-20260912 --peer /private/tmp/rqc-r06-end100-baseline-A \
  $OV --execute --output /private/tmp/rqc-r06-end100-revised-A
```
Expected: 두 실행 모두 `end-probe.json`이 생기고 exit는 FAIL 판정이면 1, PASS면 0이다. `end_latency_ms.p95`를 읽는다. 결과가 3,000ms를 넘으면 한 번 더(B) 돌려 재현성을 확인한다.

- [ ] **Step 3: 결과를 문서에 적고 커밋한다**

`docs/reports/2026-09-13-r05-end-path-results.md` 끝에 "## R06" 절을 추가한다. 실행 A(와 B)의 baseline·revised p50/p95/max, 판정, Chat 예산 시험의 최종 STATEMENT_BUDGET, API commit 수, 그리고 R05와 같은 방식으로 분해한 남은 시간의 구간별 p50/p95를 표로 싣는다. 3,000ms를 못 넘겼다면 어느 구간이 남았는지와 그 다음 후보(Chat worker 수, opening 경로의 `run_state_delivery` 카운터 잠금)를 적는다.

```bash
git add docs/reports/2026-09-13-r05-end-path-results.md
git commit -m "docs(capacity): record the R06 remeasurement"
```

---

## Self-Review

- 근거 문서의 세 지목(Chat의 두 번 저장, API 트랜잭션 묶기, 헤더 재조회)은 Task 2·3·4·5가 각각 맡는다. opening 경로의 잠금과 worker 수는 이 계획의 범위 밖이며 Task 6의 기록 항목으로만 남긴다.
- Task 2의 `cutoff` 처리와 Task 4의 `_CompletionNotDue` 처리는 본문에 코드로 적었다. "적절히 처리"류 문구는 없다.
- `_persist_transition`의 새 시그니처(Task 3)는 Task 2의 호출 코드에는 아직 없다. Task 3 Step 2에서 4곳을 모두 바꾸도록 했다. Task 4가 정의한 `count_commits`와 `local` 변수명은 Task 5에서 그대로 쓴다.

