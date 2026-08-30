"""Serving-lane regression guards for the legacy-content-path retirement (2026-08-15).

These tests only ever exercised `relationship_quest_chat` behavior — quest-v1 rejection,
pin-only rehydration, worker pin enforcement, catalog filtering, cross-chapter
progression, the split prompt compiler's bundle guard, and the product-module import
fence. They used to share a file with `test_run_live_command_is_retired`, whose only
real evaluation-package dependency (`evaluation_cli.main`) has since moved to
`packages/relationship-quest-eval/tests/test_retired_live_commands.py`. These eight stay
in the deploy gate (`tests/`) so the serving package keeps its own regression coverage
without depending on the evaluation distribution.
"""

import ast
import hashlib
import json
from dataclasses import replace
from pathlib import Path

import pytest

from relationship_quest_chat.adapters.content.chapter_files import load_chapter_assets
from relationship_quest_chat.adapters.content.file_source import FileContentSource
from relationship_quest_chat.adapters.http.service import RunStore
from relationship_quest_chat.application.chapter_progression import ChapterProgressionStore
from relationship_quest_chat.application.chapter_runtime import ChapterRuntime
from relationship_quest_chat.application.errors import BadRequest, RuntimeUseCaseError
from relationship_quest_chat.assessment_worker.loop import AssessmentWorker
from relationship_quest_chat.chat_generation_worker.dialogue import PipelineTextGenerator
from relationship_quest_chat.domain.assessment.models import TurnAssessment
from relationship_quest_chat.domain.chapter.models import ChapterOutcome, ChapterStatus
from relationship_quest_chat.domain.prompting.split import SplitPromptCompiler
from relationship_quest_chat.domain.quest.models import parse_quest
from relationship_quest_chat.domain.relationship.models import (
    Direction,
    ImpactProposal,
    Magnitude,
    RelationshipAxis,
    RelationshipState,
)
from tests.content_contracts import (
    ACTIVE_CH1,
    ACTIVE_CHARACTER_ID,
    archived_quest_spec,
    chapter_contract,
)
from tests.test_poc_live_generation import ScriptedPipeline, ScriptedPipelineFactory

DATA = Path(__file__).resolve().parents[1] / "data"

# Archive-only quest-v1 payload. The publishable content tree now carries only the
# two active quest-v2 revisions, so these regression guards author the historical
# shape here instead of reading a deleted `data/quests` document. What they pin is
# serving behavior against a binding with no `chapterRevision`, not the presence of
# any particular archived file.
_ARCHIVE_QUEST_V1_REVISION = "fixture-archive-han-seoyun-quest-v1"
_ARCHIVE_QUEST_V1_PAYLOAD: dict = {
    "schemaVersion": "character-quest-v1",
    "questRevision": _ARCHIVE_QUEST_V1_REVISION,
    "characterId": "han-seoyun",
    "display": {"name": "한서윤", "tagline": "뮤지컬을 좋아하는 북 디자이너", "order": 1},
    "personaRevision": "han-seoyun-musical-r5",
    "chapters": [
        {"chapterId": "FIRST_MEETING_CAFE", "profileRevision": "han-seoyun-first-meeting-r1"},
        {"chapterId": "FIRST_DATE_MUSICAL", "profileRevision": "han-seoyun-first-date-r1"},
        {"chapterId": "SOME_DATE_YAJANG", "profileRevision": "han-seoyun-some-date-r1"},
    ],
}


def _archive_quest_v1():
    payload = json.loads(json.dumps(_ARCHIVE_QUEST_V1_PAYLOAD))
    digest = hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    return parse_quest(_ARCHIVE_QUEST_V1_REVISION, payload, digest)


def test_compiler_requires_a_prompt_bundle():
    with pytest.raises(ValueError, match="prompt bundle"):
        SplitPromptCompiler()


def test_han_first_meeting_contract_matches_chapter_definition():
    contract = chapter_contract("han-seoyun-quest-v10", "FIRST_MEETING_CAFE")
    assert contract.turn_limit == 10
    assert contract.gate_table.min_positive_meaningful == 4
    assert contract.gate_table.min_distinct_reasons == 2


def test_create_rejects_quest_v1_chapter_without_definition(tmp_path, monkeypatch):
    quest = _archive_quest_v1()
    assert quest.chapters[0].chapter_revision is None

    store = RunStore(pipeline_factory=ScriptedPipelineFactory(ScriptedPipeline()))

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
    store = RunStore(pipeline_factory=ScriptedPipelineFactory(ScriptedPipeline()))
    created = store.create(
        character_id=ACTIVE_CHARACTER_ID,
        chapter_id=ACTIVE_CH1,
        run_id="run_pinless",
        user_id="user_pinless",
    )
    loaded = store._handle._repository.load_run(created["runId"], user_id="user_pinless")
    # 기대값은 resolver 모듈(quest_for_character)을 거치지 않고 pointer manifest 원문을
    # 직접 읽어 만든다 — resolver 안의 버그가 store가 실제로 쓰는 값과 기대값 양쪽에
    # 똑같이 반영돼 테스트가 이를 못 잡는 것을 막기 위한 독립 oracle이다. pointer-현행
    # revision을 리터럴로 박지 않으므로 다음 콘텐츠 재발급이 이 테스트를 다시 건드리지
    # 않아도 된다.
    pointer_manifest = json.loads(
        (DATA / "pointers" / "content-pointers-v1.json").read_text(encoding="utf-8")
    )
    expected_quest_revision = next(
        item["revision"]
        for item in pointer_manifest["pointers"]
        if item["kind"] == "quest"
        and item["key"] == ACTIVE_CHARACTER_ID
        and item["state"] == "ACTIVE"
    )
    assert loaded.content_revisions.get("quest") == expected_quest_revision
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
    store = RunStore(pipeline_factory=ScriptedPipelineFactory(ScriptedPipeline()))
    quest = _archive_quest_v1()

    monkeypatch.setattr(store._handle, "quest_with_release", lambda _cid: (quest, None))
    body = store.character_catalog("han-seoyun")
    assert body["chapters"] == []


def _wang_night_store_pass_snapshot():
    """PASS snapshot in the same runtime style as tests/test_cross_chapter_carryover.py."""

    contract = chapter_contract("wang-dagyeong-quest-v11", "WANG_FIRST_MEETING_NIGHT_STORE")
    runtime = ChapterRuntime()
    snapshot = runtime.start(
        "wang-night-store-pass",
        contract=contract,
        assets=load_chapter_assets(contract.chapter_key),
        initial_state=RelationshipState(stage=contract.entry_stage),
    )
    signals = (
        ("SHARED_INTEREST", RelationshipAxis.FAMILIARITY),
        ("THOUGHTFUL_SELF_DISCLOSURE", RelationshipAxis.TRUST),
        ("EMPATHETIC_RESPONSE", RelationshipAxis.COMFORT),
        ("RESPECTFUL_CURIOSITY", RelationshipAxis.TRUST),
    )
    for turn_no, (reason_code, axis) in enumerate(signals, start=1):
        user_message = f"왕다경 첫 만남 긍정 신호 {turn_no}"
        snapshot = runtime.commit_dialogue(
            snapshot,
            user_message=user_message,
            character_dialogue=f"왕다경 응답 {turn_no}",
        )
        snapshot = runtime.submit_assessment(
            snapshot,
            turn_no=turn_no,
            assessment=TurnAssessment(
                impacts=(
                    ImpactProposal(
                        axis=axis,
                        direction=Direction.UP,
                        magnitude=Magnitude.SMALL,
                        reason_code=reason_code,
                        evidence=user_message,
                    ),
                ),
            ),
        )
    snapshot = runtime.begin_final_proposal(
        snapshot,
        user_message="다음에 같이 사진 찍으러 갈래요?",
        evidence="같이 사진 찍으러",
    )
    snapshot = runtime.settle(snapshot)
    assert snapshot.settlement is not None
    assert snapshot.settlement.outcome is ChapterOutcome.PASS
    # complete() still keys confirmation on NEXT_DATE_CONFIRMED:MUSICAL, so a
    # PHOTO chapter cannot finish through that method. The archive builder only
    # needs COMPLETED + terminal dialogue on the same snapshot type.
    return replace(
        snapshot,
        status=ChapterStatus.COMPLETED,
        final_character_dialogue="좋아. 일정은 같이 맞춰보자.",
    )


def test_progression_accepts_wang_night_store_from_quest_array():
    # 아카이브된 왕다경 revision을 exact로 해석한다 — 활성 pointer가 아니라 이 고정
    # revision의 저작 챕터 의미를 그대로 검증하는 backward-compatibility 테스트다.
    quest = archived_quest_spec("wang-dagyeong-quest-v11")
    store = ChapterProgressionStore()
    snapshot = _wang_night_store_pass_snapshot()
    store.record(snapshot, "quest-wang", quest=quest)
    archives = store.archive_for_next_chapter(
        "quest-wang",
        "WANG_FIRST_DATE_PHOTO_BOOTH",
        quest=quest,
    )
    assert tuple(archive.chapter_id for archive in archives) == (
        "WANG_FIRST_MEETING_NIGHT_STORE",
    )


PRODUCT = (
    "application",
    "adapters/http",
    "assessment_worker",
    "chat_generation_worker",
)
FORBIDDEN = {
    "first_meeting_contract",
    "first_date_contract",
    "some_date_contract",
    "chapter_module",
    "chapter_assets_for_chapter",
}


def test_product_modules_do_not_import_legacy_content_fallbacks():
    root = Path(__file__).resolve().parents[1] / "src" / "relationship_quest_chat"
    hits: list[str] = []
    for package in PRODUCT:
        for path in (root / package).rglob("*.py"):
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            for node in ast.walk(tree):
                if isinstance(node, ast.ImportFrom):
                    for alias in node.names:
                        if alias.name in FORBIDDEN:
                            hits.append(f"{path}:{alias.name}")
    assert hits == []
