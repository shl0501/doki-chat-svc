"""FREE_CHAT 런타임: 턴 예산·정산·assessment가 모두 없는 챕터의 거동."""

from __future__ import annotations

from dataclasses import replace

import pytest

from relationship_quest_chat.adapters.content.file_source import FileContentSource
from relationship_quest_chat.application.chapter_runtime import (
    ChapterRuntime,
    ChapterRuntimeViolation,
)
from relationship_quest_chat.domain.chapter.models import ChapterStatus
from relationship_quest_chat.domain.content.resolvers import (
    quest_for_character_uid,
    resolve_quest_chapter,
)
from tests.content_contracts import DATA
from tests.free_chat_contracts import (
    PARK_SERA_CH3_UID,
    PARK_SERA_CHARACTER_UID,
    PARK_SERA_VIDEO_CALL_UID,
)


class _AnyClient:
    """조립만 검증한다 — 어떤 역할로 쓰이든 provider는 호출되지 않는다."""

    def complete_structured(self, request):
        raise AssertionError("provider must not be called during pipeline assembly")

    def complete_text_stream(self, request, on_text_delta=None):
        raise AssertionError("provider must not be called during pipeline assembly")


def _start(chapter_uid):
    source = FileContentSource(DATA)
    quest = quest_for_character_uid(source, PARK_SERA_CHARACTER_UID)
    content = resolve_quest_chapter(source, quest, chapter_uid)
    runtime = ChapterRuntime()
    snapshot = runtime.start(
        "run_x",
        contract=content.contract,
        initial_state=content.definition.initial_state,
        assets=content.assets,
    )
    return runtime, snapshot


def test_free_chat_never_resolves_on_turn_count() -> None:
    runtime, snap = _start(PARK_SERA_VIDEO_CALL_UID)
    for turn in range(1, 26):
        snap = runtime.commit_dialogue(
            snap, user_message=f"u{turn}", character_dialogue=f"c{turn}"
        )
        assert snap.status is ChapterStatus.ACTIVE
    assert len(snap.dialogue_turns) == 25
    assert snap.settlement_cutoff_turn is None


def test_gated_chapter_still_resolves_at_its_budget() -> None:
    runtime, snap = _start(PARK_SERA_CH3_UID)
    for turn in range(1, 11):
        snap = runtime.commit_dialogue(
            snap, user_message=f"u{turn}", character_dialogue=f"c{turn}"
        )
    assert snap.status is ChapterStatus.RESOLVING


def test_end_without_settlement_closes_an_active_free_chat() -> None:
    runtime, snap = _start(PARK_SERA_VIDEO_CALL_UID)
    snap = runtime.commit_dialogue(snap, user_message="u", character_dialogue="c")
    ended = runtime.end_without_settlement(snap)
    assert ended.status is ChapterStatus.COMPLETED
    assert ended.settlement is None
    assert runtime.end_without_settlement(ended).status is ChapterStatus.COMPLETED


def test_end_without_settlement_refuses_gated_chapters() -> None:
    runtime, snap = _start(PARK_SERA_CH3_UID)
    with pytest.raises(ChapterRuntimeViolation, match="requires a settlement"):
        runtime.end_without_settlement(snap)


def test_abandon_without_settlement_discards_an_exhausted_chapter_cutoff() -> None:
    runtime, snap = _start(PARK_SERA_CH3_UID)
    for turn in range(1, 11):
        snap = runtime.commit_dialogue(
            snap, user_message=f"u{turn}", character_dialogue=f"c{turn}"
        )
    assert snap.status is ChapterStatus.RESOLVING
    assert snap.settlement_cutoff_turn == 10

    abandoned = runtime.abandon_without_settlement(snap)

    assert abandoned.status is ChapterStatus.ABANDONED
    assert abandoned.settlement_cutoff_turn is None
    assert abandoned.settlement is None


def test_abandon_without_settlement_refuses_free_chat() -> None:
    runtime, snap = _start(PARK_SERA_VIDEO_CALL_UID)

    with pytest.raises(ChapterRuntimeViolation, match="free chat uses /end"):
        runtime.abandon_without_settlement(snap)


def test_abandon_without_settlement_refuses_a_started_terminal_proposal() -> None:
    runtime, snap = _start(PARK_SERA_CH3_UID)
    resolving = runtime.begin_final_proposal(
        snap,
        user_message="우리 사귈래?",
        evidence="사귈래",
    )

    with pytest.raises(ChapterRuntimeViolation, match="terminal resolution has started"):
        runtime.abandon_without_settlement(resolving)


def test_pipeline_factory_builds_a_free_chat_pipeline_without_assessor(monkeypatch) -> None:
    """Task 9의 통화 턴이 지나갈 조립 경로 — assessor·final 없이도 끝까지 만들어져야 한다."""

    from relationship_quest_chat.adapters.llm import role_clients as role_clients_mod
    from relationship_quest_chat.adapters.llm.role_clients import EnvRoleClientFactory
    from relationship_quest_chat.application.pipeline import PipelineFactory
    from tests.test_role_client_factory import _matching_generation, free_chat_content

    content = free_chat_content()
    generation = _matching_generation(content)
    content = replace(content, generation=generation)
    monkeypatch.setattr(role_clients_mod, "load_dotenv", lambda *args, **kwargs: None)
    for config in generation.model_configs.values():
        monkeypatch.setenv(config.api_key_env, f"key-for-{config.config_version}")
    monkeypatch.setattr(
        role_clients_mod, "build_author_client", lambda **_kwargs: _AnyClient()
    )

    pipeline = PipelineFactory(EnvRoleClientFactory()).make(
        content=content, prior_archives=()
    )

    assert pipeline is not None
    with pytest.raises(ValueError, match="no assessor"):
        _ = pipeline.assessment_rule_set_version


def test_free_chat_turn_routes_nothing_and_enqueues_no_assessment() -> None:
    """통화 턴은 종단 라우팅도 assessment 적재도 하지 않는다.

    고백 문장을 그대로 보내도 게이트 없는 챕터에는 판정할 terminal action이 없으므로
    일반 턴으로 커밋되고(`NORMAL_CHAT`), 정산도 outbox 잡도 생기지 않는다.
    """

    from tests.support.free_chat_journey import (
        completed_park_sera_playthrough,
        free_chat_store,
    )
    from tests.test_poc_live_generation import ScriptedPipeline, StubDialogue

    user_id = "oauth-user"
    store = free_chat_store()
    completed_park_sera_playthrough(store, user_id)
    store._pipeline_factory.pipeline = ScriptedPipeline(
        dialogue_script=[StubDialogue("응, 나도 그래.")]
    )
    run = store.resume_or_create_session(
        PARK_SERA_CHARACTER_UID,
        PARK_SERA_VIDEO_CALL_UID,
        user_id=user_id,
        idempotency_key="call-1",
        background="CLUB",
    )

    dto = store.send_message(
        run["runId"], "사귀자, 우리 진짜 사귀는 거지?", user_id=user_id
    )

    assert dto["debug"]["route"] == "NORMAL_CHAT"
    assert dto["settlement"] is None
    assert dto["chapter"]["status"] == "ACTIVE"
    # outbox에 잡이 하나도 안 실린다 — 통화에는 평가할 계약 자체가 없다.
    # (스냅샷의 `pendingAssessmentTurns`는 "아직 project되지 않은 턴"이라 통화에서는
    #  영원히 남지만, 게이트가 없어 그 커서를 기다리는 barrier도 없다.)
    assert store._repository.pending_assessment_count(run["runId"]) == 0
