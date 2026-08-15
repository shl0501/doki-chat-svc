from pathlib import Path

import pytest

from relationship_quest_chat.adapters.content.file_source import FileContentSource
from relationship_quest_chat.application.errors import BadRequest
from relationship_quest_chat.domain.quest.models import parse_quest
from relationship_quest_chat.poc_api.service import PocRunStore
from tests.test_poc_live_generation import ScriptedPipeline, ScriptedPipelineFactory

DATA = Path(__file__).resolve().parents[1] / "data"


def test_create_rejects_quest_v1_chapter_without_definition(tmp_path, monkeypatch):
    source = FileContentSource(DATA)
    payload, digest = source.raw("quest", "han-seoyun-quest-v1")
    quest = parse_quest("han-seoyun-quest-v1", payload, digest)
    assert quest.binding_for("FIRST_MEETING_CAFE").chapter_revision is None

    store = PocRunStore(pipeline_factory=ScriptedPipelineFactory(ScriptedPipeline()))

    def fake_quest(_character_id: str):
        return quest, None

    monkeypatch.setattr(store._handle, "quest_with_release", fake_quest)
    with pytest.raises(BadRequest, match="chapter definition"):
        store.create(
            character_id="han-seoyun",
            chapter_id="FIRST_MEETING_CAFE",
            run_id="run_legacy_create",
            user_id="user_legacy",
        )
