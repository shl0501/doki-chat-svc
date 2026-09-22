"""locale 메타데이터는 일곱 종류의 원문 파서에서 같은 경계를 갖는다."""

from __future__ import annotations

import json

import pytest

from relationship_quest_chat.domain.chapter.definitions import parse_chapter_definition
from relationship_quest_chat.domain.chapter.template_assets import parse_chapter_assets
from relationship_quest_chat.domain.prompting.bundles import parse_split_prompt_bundle
from relationship_quest_chat.domain.prompting.frame import parse_prompt_frame
from relationship_quest_chat.domain.prompting.registry import parse_persona
from relationship_quest_chat.domain.prompting.relationship_profiles import (
    parse_relationship_profile,
)
from relationship_quest_chat.domain.quest.models import parse_quest
from tests.support.paths import DATA_DIR

CASES = [
    ("chapter_definitions/lee-seoyeon-video-call-v14.json", parse_chapter_definition),
    ("chapters/lee-seoyeon-video-call-cafe-context-r2.json", parse_chapter_assets),
    ("relationship_profiles/lee-seoyeon-video-call-r2.json", parse_relationship_profile),
    ("split_prompt_bundles/lee-seoyeon-video-call-r13.json", parse_split_prompt_bundle),
    ("prompt_frames/split-frame-r5-v31.json", parse_prompt_frame),
    ("personas/lee-seoyeon-r9.json", parse_persona),
    ("quests/lee-seoyeon-quest-v31.json", parse_quest),
]


@pytest.mark.parametrize("filename,parse", CASES)
def test_locale_metadata_preserves_parsed_content(filename, parse):
    path = DATA_DIR / filename
    payload = json.loads(path.read_text())
    expected = parse(path.stem, payload, "digest")
    assert parse(path.stem, {**payload, "locale": "en"}, "digest") == expected
    assert "locale" not in payload


@pytest.mark.parametrize("filename,parse", CASES)
@pytest.mark.parametrize("bad_locale", [None, 3, "en\n", "KO"])
def test_malformed_locale_is_rejected(filename, parse, bad_locale):
    path = DATA_DIR / filename
    payload = json.loads(path.read_text())
    with pytest.raises(ValueError, match="locale"):
        parse(path.stem, {**payload, "locale": bad_locale}, "digest")
