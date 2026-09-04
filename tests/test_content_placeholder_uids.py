"""The active tree binds ledger-owned FREE_CHAT UIDs without publish bypasses."""

from __future__ import annotations

from pathlib import Path
from uuid import UUID

import pytest

from relationship_quest_chat.content_cli.__main__ import main
from relationship_quest_chat.content_cli.compiler import AggregateCompiler
from relationship_quest_chat.content_cli.loader import load_data_tree
from relationship_quest_chat.domain.content.aggregates import GenerationModelConfigSelection

DATA = Path(__file__).parents[1] / "data"
EXPECTED_FREE_CHAT = {
    "lee-seoyeon": UUID("0a7c5ad6-a7a4-42aa-b1a7-f582ee0d6afa"),
    "park-sera": UUID("a7c0f1e2-5d3b-4c9e-9f21-7b6e2d4c8a10"),
    "lee-haeun": UUID("ca9ccf9d-bdf1-428c-b010-9bf2728c06ba"),
    "han-somin": UUID("754c4f04-d557-4b10-a025-9550766b57e7"),
    "seo-jian": UUID("9780c8c6-9beb-4ed8-af13-1bc067105012"),
}


def test_active_tree_binds_each_ledger_owned_free_chat_uid() -> None:
    compiled = AggregateCompiler(DATA).compile(
        load_data_tree(DATA), GenerationModelConfigSelection.defaults()
    )
    slug_by_uid = {
        character.character_uid: character.character_slug for character in compiled.characters
    }
    actual = {
        slug_by_uid[chapter.character_uid]: chapter.chapter_uid
        for chapter in compiled.chapters
        if chapter.number == 4
    }

    assert actual == EXPECTED_FREE_CHAT


def test_publish_help_has_no_placeholder_uid_bypass(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit):
        main(["publish", "--help"])

    assert "--allow-" + "placeholder-uids" not in capsys.readouterr().out
