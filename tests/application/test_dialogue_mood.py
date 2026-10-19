"""실행 상태 경로의 지금 마음 — 평가가 끝난 턴까지의 이유 코드로 단계를 정한다."""

from __future__ import annotations

from dataclasses import replace
from types import SimpleNamespace

from relationship_quest_chat.adapters.content.local_registries import (
    LocalRelationshipProfileRegistry,
)
from relationship_quest_chat.application.dialogue import PipelineTextGenerator
from relationship_quest_chat.domain.relationship.mood import MoodStep
from tests.support.content import ACTIVE_CH1_UID, ACTIVE_CHARACTER_UID, chapter_content
from tests.support.legacy_profiles import last_v2_profile
from tests.support.paths import REPO_ROOT

_CHAPTER = chapter_content(ACTIVE_CHARACTER_UID, ACTIVE_CH1_UID)
_CONTRACT = _CHAPTER.contract
_PROFILE = LocalRelationshipProfileRegistry(
    REPO_ROOT / "data" / "relationship_profiles"
).resolve(_CHAPTER.binding.profile_revision)


class _Repository:
    def __init__(self, turns):
        self.turns = turns
        self.calls: list[tuple[str, int]] = []

    def read_turn_reason_codes(self, run_id: str, *, through_turn: int):
        self.calls.append((run_id, through_turn))
        return self.turns

    def read_turn_affinity_inputs(self, run_id: str, *, through_turn: int):
        self.calls.append((run_id, through_turn))
        return tuple((turn_no, codes, None) for turn_no, codes in self.turns)


def _mood(repository, contract, assessed: int):
    generator = PipelineTextGenerator(repository, pipeline_factory=SimpleNamespace())
    state = SimpleNamespace(run_id="run-1", assessed_through_turn=assessed)
    content = SimpleNamespace(
        chapter=SimpleNamespace(contract=contract, relationship_profile=_PROFILE)
    )
    return generator._execution_mood(state, content)


def test_reads_reason_codes_only_through_the_assessed_turn() -> None:
    repository = _Repository(
        ((1, frozenset({"RESPECTFUL_CURIOSITY"})), (2, frozenset({"DISMISSIVE"})))
    )
    assert _mood(repository, _CONTRACT, assessed=2) is MoodStep.DOWN
    assert repository.calls == [("run-1", 2)]


def test_no_assessed_turn_is_the_start_step() -> None:
    assert _mood(_Repository(()), _CONTRACT, assessed=0) is MoodStep.START


def test_chapter_without_affinity_gate_skips_the_read() -> None:
    repository = _Repository(())
    assert _mood(repository, replace(_CONTRACT, gate_table=None), assessed=3) is None
    assert repository.calls == []


def test_run_pinned_to_a_profile_without_mood_skips_the_read() -> None:
    # 옛 v2 관계 설정을 pin한 run은 지금 마음을 쓰지 않으므로 매 턴 DB를 읽지 않는다.
    repository = _Repository(())
    generator = PipelineTextGenerator(repository, pipeline_factory=SimpleNamespace())
    state = SimpleNamespace(run_id="run-1", assessed_through_turn=3)
    content = SimpleNamespace(
        chapter=SimpleNamespace(
            contract=_CONTRACT, relationship_profile=last_v2_profile(_PROFILE)
        )
    )
    assert generator._execution_mood(state, content) is None
    assert repository.calls == []
