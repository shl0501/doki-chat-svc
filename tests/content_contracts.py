"""Test helper: load ChapterContract from git data/ via FileContentSource.

Prefer this over first_meeting_contract() / first_date_contract() when a test
needs the published chapter definition (turn_limit, gates) rather than the
legacy in-code builder. Production paths resolve the same way through
quest_for_character + resolve_quest_chapter.
"""

from pathlib import Path

from relationship_quest_chat.adapters.content.file_source import FileContentSource
from relationship_quest_chat.domain.chapter.contract import ChapterContract
from relationship_quest_chat.domain.content.resolvers import (
    quest_for_character,
    resolve_quest_chapter,
)

DATA = Path(__file__).resolve().parents[1] / "data"
_SOURCE = FileContentSource(DATA)


def chapter_contract(character_id: str, chapter_id: str) -> ChapterContract:
    return resolve_quest_chapter(
        _SOURCE, quest_for_character(_SOURCE, character_id), chapter_id
    ).contract
