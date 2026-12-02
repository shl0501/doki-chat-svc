"""R02 evidence: how the lifecycle runner is shared between control and execution.

Every ordering here is fixed with threading.Event, threading.Barrier or an explicit
wait on state the runner itself publishes, so nothing passes because the host
happened to be fast. The store is a fake: these tests are about who gets a runner
slot and when, not about SQL. The single-claim contract itself is proven against
real PostgreSQL in tests/adapters/storage/test_lifecycle_one_ready_postgres.py.
"""

from __future__ import annotations

import asyncio
import contextlib
import dataclasses
import threading
from collections import deque

import relationship_quest_chat.adapters.http.app as app_module
from relationship_quest_chat.adapters.http.bounded_calls import BoundedCallRunner
from relationship_quest_chat.adapters.storage.postgres.lifecycle import LifecycleProgress

CONTROL = app_module.LIFECYCLE_CONTROL_ROLE
EXECUTION = app_module.LIFECYCLE_EXECUTION_ROLE


async def _until(predicate, *, timeout: float = 10.0) -> None:
    """Wait for a state the runner publishes instead of guessing a delay."""

    async def spin() -> None:
        while not predicate():
            await asyncio.sleep(0)

    await asyncio.wait_for(spin(), timeout)


def _runner(limit: int = 2, **kwargs) -> BoundedCallRunner:
    return BoundedCallRunner(
        limit,
        thread_name_prefix="rqc-lifecycle-test",
        roles=app_module.LIFECYCLE_RUNNER_ROLES,
        reservations=app_module._lifecycle_role_reservations(limit),
        default_role=CONTROL,
        **kwargs,
    )


class _FakeStore:
    """Ready commands whose execution finishes when the test says so.

    It answers both the batch contract and the single-claim contract, so one
    scenario can be pointed at either without changing the assertions.
    """

    def __init__(self, commands, *, hold=()) -> None:
        self._pending = deque(commands)
        self._lock = threading.Lock()
        self.started = {name: threading.Event() for name in commands}
        self.holds = {name: threading.Event() for name in hold}
        # Entries into the claim path, including scans that found nothing. Zero
        # means no durable claim was even attempted.
        self.claims = 0
        self.recoveries = 0
        self.in_flight = 0
        self.peak_in_flight = 0

    def _take(self):
        with self._lock:
            self.claims += 1
            return self._pending.popleft() if self._pending else None

    def _execute(self, name: str) -> None:
        with self._lock:
            self.in_flight += 1
            self.peak_in_flight = max(self.peak_in_flight, self.in_flight)
        self.started[name].set()
        try:
            hold = self.holds.get(name)
            if hold is not None:
                assert hold.wait(30), "a held execution was never released"
        finally:
            with self._lock:
                self.in_flight -= 1

    def run_one_ready(
        self, *, recover_expired: bool = False, pass_id: str | None = None
    ) -> LifecycleProgress:
        if recover_expired:
            self.recoveries += 1
        name = self._take()
        if name is None:
            return LifecycleProgress()
        self._execute(name)
        return LifecycleProgress(claimed=1, succeeded=1)

    def run_ready(self, *, limit: int = 20) -> LifecycleProgress:
        names = []
        for _ in range(limit):
            name = self._take()
            if name is None:
                break
            names.append(name)
        for name in names:
            self._execute(name)
        return LifecycleProgress(claimed=len(names), succeeded=len(names))


@contextlib.asynccontextmanager
async def _drain(monkeypatch, store, runner, *, poll: float = 300.0, limit: int = 2):
    monkeypatch.setattr(app_module, "_lifecycle_store", store)
    monkeypatch.setattr(app_module, "_lifecycle_calls", runner)
    monkeypatch.setattr(
        app_module,
        "_inline_settings",
        dataclasses.replace(
            app_module._inline_settings,
            worker_poll_seconds=poll,
            lifecycle_max_concurrency=limit,
        ),
    )
    tasks = app_module._start_lifecycle_drain()
    try:
        yield tasks
    finally:
        await app_module._stop_lifecycle_drain(tasks)


def test_a_held_execution_does_not_stop_another_ready_command_from_starting(monkeypatch):
    """The R00 reproduction at the drain level, now asked of the new consumers.

    One ready command is held inside its execution. A second, independent ready
    command must start anyway, which is exactly what the single batch consumer
    could not do.
    """

    async def scenario() -> None:
        store = _FakeStore(["command-a", "command-b"], hold=["command-a"])
        runner = _runner()
        try:
            async with _drain(monkeypatch, store, runner):
                assert await asyncio.to_thread(store.started["command-a"].wait, 20)
                assert await asyncio.to_thread(store.started["command-b"].wait, 20), (
                    "an independent ready command did not start while another was held"
                )
                assert store.peak_in_flight == 2
                store.holds["command-a"].set()
        finally:
            await runner.close()

    asyncio.run(asyncio.wait_for(scenario(), timeout=90))


def test_the_execution_consumer_count_does_not_grow_with_the_backlog(monkeypatch):
    """A backlog makes more passes, never more tasks."""

    async def scenario() -> None:
        names = [f"command-{index}" for index in range(50)]
        store = _FakeStore(names)
        runner = _runner()
        try:
            async with _drain(monkeypatch, store, runner) as tasks:
                assert len(tasks) == app_module._lifecycle_execution_consumers(2)
                assert await asyncio.to_thread(store.started[names[-1]].wait, 30)
                consumers = [
                    task
                    for task in asyncio.all_tasks()
                    if task.get_name().startswith("lifecycle-execution-")
                ]
                assert len(consumers) == len(tasks)
        finally:
            await runner.close()

    asyncio.run(asyncio.wait_for(scenario(), timeout=90))


def test_a_one_thread_runner_starts_one_consumer_and_executes_serially(monkeypatch):
    """At a limit of one there is no parallelism to have, and none is claimed."""

    async def scenario() -> None:
        store = _FakeStore(["command-a", "command-b"], hold=["command-a"])
        runner = _runner(1)
        try:
            async with _drain(monkeypatch, store, runner, limit=1) as tasks:
                assert len(tasks) == 1
                assert await asyncio.to_thread(store.started["command-a"].wait, 20)
                assert not store.started["command-b"].is_set()
                store.holds["command-a"].set()
                assert await asyncio.to_thread(store.started["command-b"].wait, 20)
                assert store.peak_in_flight == 1
        finally:
            await runner.close()

    asyncio.run(asyncio.wait_for(scenario(), timeout=90))


def test_control_takes_the_next_returned_slot_while_execution_waits():
    """Both slots are busy with execution and one comes back: control gets it."""

    async def scenario() -> None:
        runner = _runner()
        holds = [threading.Event(), threading.Event()]
        entered = threading.Barrier(3, timeout=30)
        order: list[str] = []
        lock = threading.Lock()

        def blocking(index: int) -> None:
            entered.wait()
            assert holds[index].wait(30)

        def record(name: str) -> None:
            with lock:
                order.append(name)

        try:
            running = [
                asyncio.create_task(runner.run(blocking, index, role=EXECUTION))
                for index in range(2)
            ]
            await asyncio.to_thread(entered.wait)
            control = asyncio.create_task(runner.run(record, "control", role=CONTROL))
            queued = asyncio.create_task(runner.run(record, "execution", role=EXECUTION))
            await _until(lambda: runner.waiting == 2)
            holds[0].set()
            await asyncio.wait_for(control, 20)
            assert order[0] == "control"
            holds[1].set()
            await asyncio.wait_for(asyncio.gather(queued, *running), 20)
            assert order == ["control", "execution"]
        finally:
            await runner.close()

    asyncio.run(asyncio.wait_for(scenario(), timeout=90))


def test_execution_starts_within_a_finite_number_of_returned_slots_under_control_load():
    """Control keeps arriving, so execution must still be admitted, and soon.

    Both slots hold control work and four more control calls are queued behind one
    waiting execution. Exactly one slot is returned, and that one has to go to
    execution: the bound is one returned slot, not "eventually".
    """

    async def scenario() -> None:
        runner = _runner()
        holds = [threading.Event(), threading.Event()]
        entered = threading.Barrier(3, timeout=30)
        started = threading.Event()
        order: list[str] = []
        lock = threading.Lock()

        def blocking(index: int) -> None:
            entered.wait()
            assert holds[index].wait(30)

        def record(name: str) -> None:
            with lock:
                order.append(name)
            if name == "execution":
                started.set()

        try:
            busy = [
                asyncio.create_task(runner.run(blocking, index, role=CONTROL))
                for index in range(2)
            ]
            await asyncio.to_thread(entered.wait)
            execution = asyncio.create_task(runner.run(record, "execution", role=EXECUTION))
            controls = [
                asyncio.create_task(runner.run(record, f"control-{index}", role=CONTROL))
                for index in range(4)
            ]
            await _until(lambda: runner.waiting == 5)
            holds[0].set()
            assert await asyncio.to_thread(started.wait, 20)
            assert order[0] == "execution"
            holds[1].set()
            await asyncio.wait_for(asyncio.gather(execution, *controls, *busy), 20)
        finally:
            await runner.close()

    asyncio.run(asyncio.wait_for(scenario(), timeout=90))


def test_an_execution_consumer_claims_only_after_it_holds_a_runner_slot(monkeypatch):
    """No durable claim is made ahead of the slot that would execute it."""

    async def scenario() -> None:
        store = _FakeStore(["command-a"])
        runner = _runner()
        hold = threading.Event()
        entered = threading.Barrier(3, timeout=30)

        def occupy() -> None:
            entered.wait()
            assert hold.wait(30)

        try:
            busy = [
                asyncio.create_task(runner.run(occupy, role=CONTROL)) for _ in range(2)
            ]
            await asyncio.to_thread(entered.wait)
            async with _drain(monkeypatch, store, runner):
                # Both consumers are registered waiters, so each has reached the
                # point where a slot is requested. Neither has touched the store.
                await _until(lambda: runner.waiting == 2)
                assert store.claims == 0
                hold.set()
                assert await asyncio.to_thread(store.started["command-a"].wait, 20)
            await asyncio.wait_for(asyncio.gather(*busy), 20)
        finally:
            await runner.close()

    asyncio.run(asyncio.wait_for(scenario(), timeout=90))


def test_a_wake_published_during_a_scan_survives_another_consumer_consuming_it():
    """One shared bit would be cleared by whichever consumer woke first.

    Consumer A reads the revision and starts scanning. A commit publishes the wake
    while A is still inside that scan, and consumer B, which was already waiting,
    consumes it. A then finishes a scan that never saw the new command and waits.
    The signal is newer than what A read, so A must not sleep on it.
    """

    async def scenario() -> None:
        wake = app_module._LifecycleWake()
        seen_by_a = wake.revision
        waiting_b = asyncio.create_task(wake.wait(wake.revision, timeout=60))
        await _until(lambda: wake.waiting == 1)
        wake.signal()
        assert await asyncio.wait_for(waiting_b, 10) == 1
        assert await asyncio.wait_for(wake.wait(seen_by_a, timeout=60), 5) == 1

    asyncio.run(asyncio.wait_for(scenario(), timeout=60))


def test_a_wake_with_nothing_new_still_waits_for_the_fallback_poll():
    """The revision only suppresses the wait when something really was published."""

    async def scenario() -> None:
        wake = app_module._LifecycleWake()
        seen = wake.revision
        waiting = asyncio.create_task(wake.wait(seen, timeout=60))
        await _until(lambda: wake.waiting == 1)
        assert not waiting.done()
        wake.signal()
        assert await asyncio.wait_for(waiting, 10) == 1

    asyncio.run(asyncio.wait_for(scenario(), timeout=60))


class _CommitAfterScanStore:
    """A command that becomes ready the instant after a scan found nothing."""

    def __init__(self) -> None:
        self.scanned = threading.Event()
        self.started = threading.Event()
        self._lock = threading.Lock()
        self._ready = False

    def arm(self) -> None:
        with self._lock:
            self._ready = True

    def run_one_ready(
        self, *, recover_expired: bool = False, pass_id: str | None = None
    ) -> LifecycleProgress:
        with self._lock:
            ready = self._ready
            self._ready = False
        if not ready:
            self.scanned.set()
            return LifecycleProgress()
        self.started.set()
        return LifecycleProgress(claimed=1, succeeded=1)

    def run_ready(self, *, limit: int = 20) -> LifecycleProgress:
        return self.run_one_ready()


def test_a_commit_right_after_a_scan_is_picked_up_without_waiting_for_the_poll(monkeypatch):
    """The fallback poll is 300 seconds here, so only the signal can explain this."""

    async def scenario() -> None:
        store = _CommitAfterScanStore()
        runner = _runner()
        try:
            async with _drain(monkeypatch, store, runner, poll=300.0):
                assert await asyncio.to_thread(store.scanned.wait, 20)
                store.arm()
                app_module._wake_lifecycle_drain()
                assert await asyncio.to_thread(store.started.wait, 20)
        finally:
            await runner.close()

    asyncio.run(asyncio.wait_for(scenario(), timeout=90))


def test_shutdown_returns_no_permit_before_the_executor_future_finishes(monkeypatch):
    """Cancelling a consumer cancels its await, not the work already handed over."""

    async def scenario() -> None:
        store = _FakeStore(["command-a"], hold=["command-a"])
        runner = _runner()
        monkeypatch.setattr(app_module, "_lifecycle_store", store)
        monkeypatch.setattr(app_module, "_lifecycle_calls", runner)
        monkeypatch.setattr(
            app_module,
            "_inline_settings",
            dataclasses.replace(app_module._inline_settings, worker_poll_seconds=300.0),
        )
        tasks = app_module._start_lifecycle_drain()
        assert await asyncio.to_thread(store.started["command-a"].wait, 20)
        await app_module._stop_lifecycle_drain(tasks)
        # The permit is released in this future's done callback, so a retained
        # future is a permit still held.
        # A control scan may still be finishing; the held execution must retain
        # at least one permit until its executor future actually completes.
        assert runner.running >= 1
        assert store.in_flight == 1
        closing = asyncio.create_task(runner.close())
        await _until(lambda: runner.closed)
        assert not closing.done()
        assert runner.running >= 1
        store.holds["command-a"].set()
        await asyncio.wait_for(closing, 20)
        assert runner.running == 0
        assert store.in_flight == 0

    asyncio.run(asyncio.wait_for(scenario(), timeout=90))


def test_cancelling_the_drain_while_control_and_execution_run_drains_both(monkeypatch):
    """Shutdown with work in both roles waits for both before it reports done."""

    async def scenario() -> None:
        store = _FakeStore(["command-a"], hold=["command-a"])
        runner = _runner()
        control_started = threading.Event()
        control_hold = threading.Event()

        def control_call() -> None:
            control_started.set()
            assert control_hold.wait(30)

        monkeypatch.setattr(app_module, "_lifecycle_store", store)
        monkeypatch.setattr(app_module, "_lifecycle_calls", runner)
        monkeypatch.setattr(
            app_module,
            "_inline_settings",
            dataclasses.replace(app_module._inline_settings, worker_poll_seconds=300.0),
        )
        tasks = app_module._start_lifecycle_drain()
        assert await asyncio.to_thread(store.started["command-a"].wait, 20)
        control = asyncio.create_task(runner.run(control_call, role=CONTROL))
        assert await asyncio.to_thread(control_started.wait, 20)
        await app_module._stop_lifecycle_drain(tasks)
        assert runner.running == 2
        closing = asyncio.create_task(runner.close())
        await _until(lambda: runner.closed)
        assert not closing.done()
        control_hold.set()
        store.holds["command-a"].set()
        await asyncio.wait_for(closing, 20)
        await asyncio.wait_for(control, 20)
        assert runner.running == 0

    asyncio.run(asyncio.wait_for(scenario(), timeout=90))


def test_only_one_idle_waiter_holds_the_fallback_poll():
    """Execution slots are not scan frequency (dev 2026-12-02: 4 consumers x 0.5 s).

    Three consumers wait with the same poll interval. Only one holds the timeout
    at a time: when its poll fires it hands the poll to one remaining waiter, so
    the polls come one interval apart instead of all at once. A signal still wakes
    everyone.
    """

    async def scenario() -> None:
        loop = asyncio.get_running_loop()
        wake = app_module._LifecycleWake()
        seen = wake.revision
        waits = [asyncio.create_task(wake.wait(seen, timeout=0.5)) for _ in range(3)]
        await _until(lambda: wake.waiting == 3)
        assert wake.poller_present

        done, pending = await asyncio.wait(waits, return_when=asyncio.FIRST_COMPLETED)
        first_at = loop.time()
        assert len(done) == 1 and done.pop().result() == seen
        assert len(pending) == 2, "more than one waiter held the poll"
        assert wake.poller_present, "the poll was not handed to a remaining waiter"

        done, pending = await asyncio.wait(pending, return_when=asyncio.FIRST_COMPLETED)
        assert loop.time() - first_at >= 0.4, "the handed-off poll fired early"
        assert len(done) == 1 and len(pending) == 1

        wake.signal()
        assert await asyncio.wait_for(pending.pop(), 5) == seen + 1
        assert not wake.poller_present

    asyncio.run(asyncio.wait_for(scenario(), timeout=60))


class _LateCommandsStore(_FakeStore):
    """Commands that appear without a local wake, as another process commits them."""

    def __init__(self, commands, *, hold=()) -> None:
        super().__init__(commands, hold=hold)
        self._late = deque(self._pending)
        self._pending.clear()
        self.idle_scans = threading.Event()

    def publish_without_wake(self) -> None:
        with self._lock:
            self._pending.extend(self._late)
            self._late.clear()

    def _take(self):
        name = super()._take()
        if name is None:
            self.idle_scans.set()
        return name


def test_a_command_found_by_the_poll_wakes_idle_peers_for_the_next_one(monkeypatch):
    """Peers without the poll must not sleep while the poller executes.

    Two commands appear with no local wake. The poller claims the first and holds
    it. The second can start only if that claim woke the idle peer, because the
    peer has no timeout of its own and the poller is busy.
    """

    async def scenario() -> None:
        store = _LateCommandsStore(["command-a", "command-b"], hold=["command-a"])
        runner = _runner()
        try:
            async with _drain(monkeypatch, store, runner, poll=0.05):
                assert await asyncio.to_thread(store.idle_scans.wait, 20)
                await _until(lambda: app_module._lifecycle_wake.waiting == 2)
                store.publish_without_wake()
                assert await asyncio.to_thread(store.started["command-a"].wait, 20)
                assert await asyncio.to_thread(store.started["command-b"].wait, 20), (
                    "the idle peer was not woken while the poller executed"
                )
                store.holds["command-a"].set()
        finally:
            await runner.close()

    asyncio.run(asyncio.wait_for(scenario(), timeout=90))


def test_idle_consumers_scan_once_per_poll_not_once_each(monkeypatch):
    """Four idle consumers make about as many empty scans as one."""

    async def scenario() -> None:
        store = _FakeStore([])
        runner = _runner(limit=4)
        try:
            async with _drain(monkeypatch, store, runner, poll=0.05, limit=4):
                await _until(lambda: app_module._lifecycle_wake.waiting == 4)
                start = store.claims
                await asyncio.sleep(1.0)
                scans = store.claims - start
        finally:
            await runner.close()
        # One poller at 0.05 s makes about 20 scans a second; four would make 80.
        assert scans <= 40, scans

    asyncio.run(asyncio.wait_for(scenario(), timeout=90))
