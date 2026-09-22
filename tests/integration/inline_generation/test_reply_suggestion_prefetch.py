import asyncio

import pytest

from relationship_quest_chat.application.inline_generation import InlineGenerationService
from tests.support.inline_fakes import Calls, Capacity, OpeningText, opening_repository


@pytest.mark.parametrize("opening", [True, False])
@pytest.mark.parametrize("broken_hook", [True, False])
def test_prefetch_observes_only_committed_response_and_preserves_terminal(opening, broken_hook):
    async def scenario():
        repo = opening_repository()
        notifications = []

        class Text(OpeningText):
            stream = OpeningText.stream_opening

        def hook(run_id, turn_no):
            snapshot = repo.load_run(run_id).snapshot
            assert (
                snapshot.opening_dialogue
                if turn_no == 0
                else len(snapshot.dialogue_turns) == turn_no
            )
            notifications.append((run_id, turn_no))
            if broken_hook:
                raise RuntimeError("hook failed")

        service = InlineGenerationService(
            repo,
            text=Text(repo, "안녕하세요."),
            calls=Calls(),
            capacity=Capacity(),
            lease_seconds=10,
            provider_timeout_seconds=5,
            on_reply_committed=hook,
        )
        session = await (
            service.open_opening("run-opening-inline", "opening")
            if opening
            else service.open("run-opening-inline", "message", "안녕하세요")
        )
        events = [e async for e in session.events()]
        assert any(e.event == "output_ready" for e in events)
        assert notifications == [("run-opening-inline", 0 if opening else 1)]
        replay = await (
            service.open_opening("run-opening-inline", "opening")
            if opening
            else service.open("run-opening-inline", "message", "안녕하세요")
        )
        assert notifications[-1] == ("run-opening-inline", 0 if opening else 1)
        await replay.aclose()
        await service.aclose()

    asyncio.run(scenario())
