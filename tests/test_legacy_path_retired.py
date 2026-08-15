from dataclasses import replace
from pathlib import Path

import pytest

from relationship_quest_chat.adapters.content.file_source import FileContentSource
from relationship_quest_chat.application.errors import BadRequest, RuntimeUseCaseError
from relationship_quest_chat.chat_generation_worker.dialogue import PipelineTextGenerator
from relationship_quest_chat.chat_worker.loop import AssessmentWorker
from relationship_quest_chat.domain.quest.models import parse_quest
from relationship_quest_chat.poc_api.service import PocRunStore
from tests.content_contracts import chapter_contract
from tests.test_poc_live_generation import ScriptedPipeline, ScriptedPipelineFactory

DATA = Path(__file__).resolve().parents[1] / "data"


def test_han_first_meeting_contract_matches_chapter_definition():
    contract = chapter_contract("han-seoyun", "FIRST_MEETING_CAFE")
    assert contract.turn_limit == 15
    assert contract.gate_table.min_positive_meaningful == 4
    assert contract.gate_table.min_distinct_reasons == 2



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


def test_rehydrate_does_not_fill_empty_pins_from_current_pointer():
    store = PocRunStore(pipeline_factory=ScriptedPipelineFactory(ScriptedPipeline()))
    created = store.create(
        character_id="han-seoyun",
        chapter_id="FIRST_MEETING_CAFE",
        run_id="run_pinless",
        user_id="user_pinless",
    )
    loaded = store._handle._repository.load_run(created["runId"], user_id="user_pinless")
    assert loaded.content_revisions.get("quest") == "han-seoyun-quest-v2"
    pinless = replace(loaded, content_revisions={})
    with pytest.raises(RuntimeUseCaseError, match="content pin"):
        store._handle.rehydrate(pinless)


def test_worker_pins_reject_empty_content_revisions():
    class _Empty:
        content_revisions = {}
        character_id = "han-seoyun"
        chapter_id = "FIRST_MEETING_CAFE"

    source = FileContentSource(DATA)
    for worker_cls in (AssessmentWorker, PipelineTextGenerator):
        worker = worker_cls.__new__(worker_cls)
        worker._content_source = source
        with pytest.raises((RuntimeUseCaseError, ValueError), match="content pin"):
            worker._pins(_Empty())


def test_catalog_omits_quest_v1_bindings_without_definitions(monkeypatch):
    store = PocRunStore(pipeline_factory=ScriptedPipelineFactory(ScriptedPipeline()))
    source = FileContentSource(DATA)
    payload, digest = source.raw("quest", "han-seoyun-quest-v1")
    quest = parse_quest("han-seoyun-quest-v1", payload, digest)

    monkeypatch.setattr(store._handle, "quest_with_release", lambda _cid: (quest, None))
    body = store.character_catalog("han-seoyun")
    assert body["chapters"] == []
