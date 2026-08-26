from __future__ import annotations

from typing import Protocol

from relationship_quest_chat.domain.draft_stream import DraftEvent


class DraftEventPublisher(Protocol):
    def publish(self, event: DraftEvent) -> None: ...
