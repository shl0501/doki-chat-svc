"""Compose the optional suggestion runtime without loading model credentials."""

from __future__ import annotations

from relationship_quest_chat.adapters.http.bounded_calls import BoundedCallRunner
from relationship_quest_chat.application.reply_suggestions import ReplySuggestionService


class LazyReplySuggestionPreparer:
    def __init__(self):
        self._delegate = None

    def __call__(self, source, based_on_turn_no):
        if self._delegate is None:
            from relationship_quest_chat.adapters.llm.reply_suggestions import (
                EnvReplySuggestionPreparer,
            )

            self._delegate = EnvReplySuggestionPreparer()
        return self._delegate(source, based_on_turn_no)

    async def aclose(self):
        if self._delegate is not None:
            await self._delegate.aclose()


def build_reply_suggestion_runtime(repository, *, engine, enabled):
    if engine is None:
        from relationship_quest_chat.adapters.storage.reply_suggestions_memory import (
            InMemoryReplySuggestionRepository,
        )

        storage = InMemoryReplySuggestionRepository(repository)
    else:
        from relationship_quest_chat.adapters.storage.postgres.reply_suggestions import (
            PostgresReplySuggestionRepository,
        )

        storage = PostgresReplySuggestionRepository(engine)
    calls = BoundedCallRunner(
        4, max_waiters=8, wait_timeout=0.1, thread_name_prefix="rqc-suggestions"
    )
    preparer = LazyReplySuggestionPreparer()
    service = ReplySuggestionService(storage, calls, prepare=preparer, enabled=enabled)
    return service, calls, preparer
