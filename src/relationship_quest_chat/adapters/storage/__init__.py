"""Storage adapters for the chapter runtime. The combined-turn Core in-memory repository
moved to `relationship_quest_chat.legacy.in_memory` (hex alignment D)."""

from relationship_quest_chat.adapters.storage.split_in_memory import (
    InMemoryChapterRunRepository,
)

__all__ = ["InMemoryChapterRunRepository"]
