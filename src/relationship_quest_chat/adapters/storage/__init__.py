"""Storage adapters for the chapter runtime. The combined-turn Core in-memory repository
lives at `relationship_quest_eval.legacy.in_memory`."""

from relationship_quest_chat.adapters.storage.in_memory import (
    InMemoryChapterRunRepository,
)

__all__ = ["InMemoryChapterRunRepository"]
