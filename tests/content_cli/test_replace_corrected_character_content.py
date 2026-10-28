from pathlib import Path

from relationship_quest_chat.content_cli.publish import _compile
from relationship_quest_chat.domain.content.aggregates import GenerationModelConfigSelection
from scripts.db_ops.replace_corrected_character_content import _selected


def test_selective_publish_targets_all_corrected_characters_and_locales() -> None:
    compiled = _compile(Path("data"), GenerationModelConfigSelection.application_policy())
    uids, characters, chapters = _selected(compiled)

    assert len(uids) == 4
    assert len(characters) == 17
    assert len(chapters) == 27
    assert {item.locale for item in characters} == {"ko", "en", "ja", "hi", "es"}
