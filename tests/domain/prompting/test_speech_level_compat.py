"""새 중립 토큰은 읽되 과거 pinned 토큰의 렌더링 spelling은 보존한다."""

import json

import pytest

from relationship_quest_chat.domain.prompting.frame import PromptFrameError, parse_prompt_frame
from relationship_quest_chat.domain.prompting.models import SpeechLevel
from tests.support.paths import DATA_DIR


@pytest.mark.parametrize("old,new", [("POLITE_KOREAN", "POLITE"), ("CASUAL_KOREAN", "CASUAL")])
def test_legacy_spelling_is_preserved_and_semantics_are_canonical(old, new):
    assert SpeechLevel(old).value == old
    assert SpeechLevel(old).canonical == SpeechLevel(new)
    assert SpeechLevel(new).value == new


def test_both_complete_frame_key_sets_work_and_mixing_is_rejected():
    payload = json.loads((DATA_DIR / "prompt_frames/split-frame-r5-v31.json").read_text())
    old = parse_prompt_frame(payload["promptFrameRevision"], payload, "digest")
    assert old.context.character_context.speech_level_block(
        "POLITE"
    ) == old.context.character_context.speech_level_block("POLITE_KOREAN")
    blocks = payload["context"]["characterContext"]["speechLevelBlocks"]
    payload["context"]["characterContext"]["speechLevelBlocks"] = {
        k.removesuffix("_KOREAN"): v for k, v in blocks.items()
    }
    new = parse_prompt_frame(payload["promptFrameRevision"], payload, "digest")
    assert new.context.character_context.speech_level_block(
        "CASUAL_KOREAN"
    ) == old.context.character_context.speech_level_block("CASUAL_KOREAN")
    payload["context"]["characterContext"]["speechLevelBlocks"]["POLITE_KOREAN"] = blocks[
        "POLITE_KOREAN"
    ]
    with pytest.raises(PromptFrameError, match="exactly"):
        parse_prompt_frame(payload["promptFrameRevision"], payload, "digest")


def test_historic_pinned_revision_wire_survives_neutral_tokens(monkeypatch):
    from dataclasses import replace
    from uuid import UUID

    import tests.support.served_wire as support
    from relationship_quest_chat.content_cli.loader import LoadedTreeContentSource, load_data_tree
    from tests.support.paths import FIXTURES_DIR

    frozen = json.loads((FIXTURES_DIR / "prompt_hashes/legacy-speech-wire.json").read_text())
    tree = replace(load_data_tree(DATA_DIR), pointers=tuple(tuple(p) for p in frozen["pointers"]))
    monkeypatch.setattr(support, "_SOURCE", LoadedTreeContentSource(tree))
    for pair, expected in frozen["wire"].items():
        character, chapter = (UUID(part) for part in pair.split("/"))
        actual = support.served_wire_hashes(character, chapter)
        # 동결 당시 존재하던 역할의 wire를 비교한다. 추천 답변은 이후 추가된 별도 역할이다.
        assert {role: actual[role] for role in expected} == expected
