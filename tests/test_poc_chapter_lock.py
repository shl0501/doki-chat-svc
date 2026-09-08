"""챕터 잠금은 create 경로에서 서버가 집행한다.

선행 챕터 PASS 없이 후속 챕터를 여는 것은 carryover를 고르지 않은 경우에도
거절해야 한다. 잠금이 풀린 뒤에는 canonical playthrough에 이어 붙이며 선행 PASS
archive를 복원한다.
"""

from __future__ import annotations

import pytest

from relationship_quest_chat.adapters.http.service import CHAPTER_LOCKED
from relationship_quest_chat.application.assessment_input import (
    lineage_archives_for,
)
from tests.content_contracts import (
    ACTIVE_CH1_UID,
    ACTIVE_CH2_UID,
    ACTIVE_CH3_UID,
    ACTIVE_CHARACTER_UID,
)
from tests.support.uid_run_store import UidRunStore as RunStore
from tests.test_poc_carryover_lineage import _pass_ch1_run, _store_for_ch1_pass
from tests.test_poc_live_generation import ScriptedPipeline, ScriptedPipelineFactory


def test_create_rejects_later_chapter_when_predecessors_are_not_cleared() -> None:
    store = RunStore(pipeline_factory=ScriptedPipelineFactory(ScriptedPipeline()))

    with pytest.raises(ValueError, match="locked"):
        store.create(character_uid=ACTIVE_CHARACTER_UID, chapter_uid=ACTIVE_CH3_UID)


def test_create_rejects_chapter_two_without_a_cleared_chapter_one() -> None:
    store = RunStore(pipeline_factory=ScriptedPipelineFactory(ScriptedPipeline()))

    with pytest.raises(ValueError, match="locked"):
        store.create(character_uid=ACTIVE_CHARACTER_UID, chapter_uid=ACTIVE_CH2_UID)


def test_create_allows_chapter_one_with_no_history() -> None:
    store = RunStore(pipeline_factory=ScriptedPipelineFactory(ScriptedPipeline()))

    run = store.create(character_uid=ACTIVE_CHARACTER_UID, chapter_uid=ACTIVE_CH1_UID)

    assert run["chapterUid"] == str(ACTIVE_CH1_UID)
    assert run["chapter"]["status"] == "ACTIVE"


def test_create_without_carryover_reassembles_and_stores_the_ancestor() -> None:
    """조상을 지정하지 않은 재시도도 기억을 이어받고, 그 조상을 **저장까지** 한다.

    저장이 빠지면 기억이 이 프로세스 안에만 있고 워커·재기동은 계보를 못 걷는다.
    """

    store = _store_for_ch1_pass()
    ch1 = _pass_ch1_run(store)

    ch2 = store.create(character_uid=ACTIVE_CHARACTER_UID, chapter_uid=ACTIVE_CH2_UID)

    rec = store._handle.require(ch2["runId"])
    assert [archive.chapter_uid for archive in rec.prior_archives] == [
        ACTIVE_CH1_UID
    ]
    assert rec.carryover_from_run_id == ch1["runId"]
    persisted = store._handle._repository.load_run(ch2["runId"])
    assert persisted.carryover_from_run_id == ch1["runId"]
    assert [
        archive.chapter_uid
        for archive in lineage_archives_for(store._handle._repository, persisted)
    ] == [ACTIVE_CH1_UID]


def test_application_create_reports_locked_chapter_contract() -> None:
    store = RunStore(pipeline_factory=ScriptedPipelineFactory(ScriptedPipeline()))

    with pytest.raises(ValueError) as exc_info:
        store.create(character_uid=ACTIVE_CHARACTER_UID, chapter_uid=ACTIVE_CH3_UID)

    assert str(exc_info.value) == CHAPTER_LOCKED
