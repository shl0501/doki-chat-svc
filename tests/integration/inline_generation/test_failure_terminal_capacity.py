"""A rejected preparation must still publish its durable failure to its observer."""
import asyncio

import pytest

from relationship_quest_chat.adapters.http.bounded_calls import BoundedCallCapacityExceeded
from relationship_quest_chat.application.inline_generation import InlineGenerationService
from relationship_quest_chat.chat_generation_worker.dialogue import PipelineTextGenerator
from tests.support.inline_fakes import Calls as BaseCalls
from tests.support.inline_fakes import Capacity, opening_repository


@pytest.mark.parametrize("boundary", ["generation_terminal_event", "fail_generation"])
def test_rejected_prepare_and_terminal_lookup_deliver_durable_failure(boundary):
    async def scenario():
        repo = opening_repository()
        rejected = []
        preparation_rejected = False

        class Calls(BaseCalls):
            async def run(self, operation, *args, **kwargs):
                nonlocal preparation_rejected
                name = operation.__name__
                if name in ("_prepare", "_prepare_execution") and not preparation_rejected:
                    preparation_rejected = True
                    rejected.append(name)
                    raise BoundedCallCapacityExceeded("injected pre-submission prepare rejection")
                if preparation_rejected and name == boundary and name not in rejected:
                    rejected.append(name)
                    raise BoundedCallCapacityExceeded(
                        "injected pre-submission terminal lookup rejection")
                return await super().run(operation, *args, **kwargs)

        def unused_factory(*args, **kwargs):
            raise AssertionError("provider must not start after preparation rejection")

        calls = Calls()
        capacity = Capacity()
        service = InlineGenerationService(
            repo, text=PipelineTextGenerator(repo, unused_factory, call_runner=calls),
            calls=calls, capacity=capacity, lease_seconds=10,
            provider_timeout_seconds=2, process_owned=True,
            execution_owner_max_executions=1,
        )
        session = await service.open("run-opening-inline", "message", "hello")
        events = [event async for event in session.events()]
        await service._execution_owner.drain()
        await asyncio.sleep(0)  # owner task done callback releases its slot
        terminal = repo.generation_terminal_event(session.job.job_id, claim_attempt=1)
        assert terminal.event_type == "failed"
        assert terminal.payload["errorCode"] == "GENERATION_STORAGE_CAPACITY_EXCEEDED"
        assert len(rejected) == 2
        assert capacity.leases[0].released
        assert service._execution_owner.active_count == 0
        assert not service._sessions
        assert [event.event for event in events] == ["accepted", "failed"]
        assert events[-1].durable == terminal

    asyncio.run(asyncio.wait_for(scenario(), 3))


@pytest.mark.parametrize("mode", ["exhausted", "submitted_unknown", "legacy"])
def test_failure_persistence_budget_and_unknown_write_do_not_escape_cleanup(mode):
    async def scenario():
        repo = opening_repository()
        calls_to_fail = 0
        first_rejection = None

        class Calls(BaseCalls):
            async def run(self, operation, *args, **kwargs):
                nonlocal calls_to_fail, first_rejection
                if operation.__name__ in ("_prepare", "_prepare_execution"):
                    raise BoundedCallCapacityExceeded("prepare rejected")
                if operation.__name__ == "fail_generation":
                    calls_to_fail += 1
                    if mode == "submitted_unknown":
                        await super().run(operation, *args, **kwargs)
                        raise RuntimeError("submitted write committed but acknowledgement lost")
                    if mode == "exhausted":
                        now = asyncio.get_running_loop().time()
                        if first_rejection is None:
                            first_rejection = now
                        # First bounded attempt exhausts; cleanup may later persist.
                        if now - first_rejection < 0.04:
                            raise BoundedCallCapacityExceeded("failure write admission rejected")
                return await super().run(operation, *args, **kwargs)

        calls = Calls()
        capacity = Capacity()
        service = InlineGenerationService(
            repo, text=PipelineTextGenerator(repo, lambda *a: None, call_runner=calls),
            calls=calls, capacity=capacity, lease_seconds=10,
            provider_timeout_seconds=2, process_owned=mode != "legacy",
            terminal_commit_wait_seconds=0.015,
        )
        session = await service.open("run-opening-inline", "message", "hello")
        if mode == "legacy":
            with pytest.raises(BoundedCallCapacityExceeded):
                async for _ in session.events():
                    pass
        else:
            events = [event async for event in session.events()]
            await service._execution_owner.drain()
            await asyncio.sleep(0)
            # Exhaustion/unknown submitted outcome still takes the existing cleanup
            # path. No promise of a terminal wire event under persistent rejection.
            assert [event.event for event in events] == ["accepted"]
            assert service._execution_owner.active_count == 0
        terminal = repo.generation_terminal_event(session.job.job_id, claim_attempt=1)
        assert terminal.event_type == "failed"
        assert capacity.leases[0].released
        assert not service._sessions
        if mode == "submitted_unknown":
            assert calls_to_fail == 1  # cleanup observes the committed terminal
        elif mode == "legacy":
            assert calls_to_fail == 1
        else:
            assert calls_to_fail > 1

    asyncio.run(asyncio.wait_for(scenario(), 3))
