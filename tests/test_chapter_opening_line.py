from dataclasses import replace

import pytest

from relationship_quest_chat.adapters.storage import chapter_assets as chapter_assets_module
from relationship_quest_chat.application import journey as journey_module
from relationship_quest_chat.application.errors import SessionCreateFailed
from relationship_quest_chat.application.run_support import (
    CHAPTER_OPENING_LINE,
    opening_line_for,
)
from relationship_quest_chat.domain.prompting.frame import parse_prompt_frame
from tests.content_contracts import ACTIVE_CH1, ACTIVE_CH1_UID, ACTIVE_CHARACTER_UID
from tests.support.uid_run_store import UidRunStore as RunStore
from tests.test_poc_live_generation import ScriptedPipeline, ScriptedPipelineFactory

OPENING = {"turnNo": 0, "role": "character", "text": CHAPTER_OPENING_LINE}


def test_opening_line_without_a_module_uses_the_shared_greeting() -> None:
    assert opening_line_for("WANG_FIRST_MEETING_NIGHT_STORE") == CHAPTER_OPENING_LINE
    assert opening_line_for("FIRST_MEETING_CAFE") == CHAPTER_OPENING_LINE
    assert opening_line_for(ACTIVE_CH1) == CHAPTER_OPENING_LINE


def _store() -> RunStore:
    store = RunStore(pipeline_factory=ScriptedPipelineFactory(ScriptedPipeline()))
    return store


def _generated_store() -> RunStore:
    return RunStore(
        pipeline_factory=ScriptedPipelineFactory(ScriptedPipeline()),
        generated_session_opening_enabled=True,
    )


def _resolve_with_frame(frame_revision: str):
    """활성 콘텐츠를 지정 프레임으로 치환해 resolve하는 monkeypatch 헬퍼.

    저장 경로(journey)와 재수화 경로(chapter_assets)가 같은 프레임을 보도록 양쪽에 건다.
    """
    original = journey_module.resolve_quest_chapter

    def resolve(source, quest, chapter_uid):
        content = original(source, quest, chapter_uid)
        payload, digest = source.raw("prompt_frame", frame_revision)
        frame = parse_prompt_frame(frame_revision, payload, digest)
        return replace(
            content,
            prompt_bundle=replace(
                content.prompt_bundle,
                frame_revision=frame_revision,
            ),
            prompt_frame=frame,
        )

    return resolve


def test_new_session_starts_with_pinned_character_opening() -> None:
    store = _store()
    created = store.create(
        character_uid=ACTIVE_CHARACTER_UID,
        chapter_uid=ACTIVE_CH1_UID,
        run_id="run_open",
        user_id="user_1",
    )

    assert created["messages"] == [OPENING]
    assert created["turn"]["used"] == 0
    loaded = store.get("run_open", user_id="user_1")
    assert loaded["messages"] == [OPENING]
    rec = store._repository.load_run("run_open")
    assert rec.snapshot.opening_dialogue == CHAPTER_OPENING_LINE
    assert rec.snapshot.dialogue_turns == ()


def test_generated_opening_mode_rejects_v8_before_run_insert(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # 활성 콘텐츠는 이제 v9(오프닝 블록 보유)라 활성 데이터로는 이 실패를 재현할 수 없다.
    # 오프닝 블록이 없는 v8 프레임을 주입해, 플래그가 켜졌지만 오프닝을 만들 수 없는
    # 콘텐츠에서는 run insert 전에 안전하게 실패한다는 계약을 그대로 고정한다.
    store = _generated_store()
    resolve_v8 = _resolve_with_frame("split-frame-r5-v8")
    monkeypatch.setattr(journey_module, "resolve_quest_chapter", resolve_v8)
    monkeypatch.setattr(chapter_assets_module, "resolve_quest_chapter", resolve_v8)

    with pytest.raises(
        SessionCreateFailed,
        match="^generated opening prompt is unavailable$",
    ):
        store.create(
            character_uid=ACTIVE_CHARACTER_UID,
            chapter_uid=ACTIVE_CH1_UID,
            run_id="run_v8_rejected",
            user_id="user_1",
        )

    assert store._repository.list_runs(
        user_id="user_1", character_uid=ACTIVE_CHARACTER_UID
    ) == ()


def test_generated_opening_mode_with_v9_creates_empty_turn_zero_session() -> None:
    # 활성 콘텐츠가 v9(오프닝 블록 보유)이므로 프레임 주입 없이 활성 데이터로 검증한다.
    store = _generated_store()

    created = store.create(
        character_uid=ACTIVE_CHARACTER_UID,
        chapter_uid=ACTIVE_CH1_UID,
        run_id="run_v9_generated",
        user_id="user_1",
    )

    assert created["messages"] == []
    assert created["turn"]["used"] == 0
    persisted = store._repository.load_run("run_v9_generated")
    assert persisted.snapshot.opening_dialogue is None
    assert persisted.snapshot.dialogue_turns == ()


def test_resumed_session_does_not_duplicate_the_opening() -> None:
    store = _store()
    store.create(
        character_uid=ACTIVE_CHARACTER_UID,
        chapter_uid=ACTIVE_CH1_UID,
        run_id="run_open",
        user_id="user_1",
    )
    # Resume is GET, not a second create of the same open run.
    again = store.get("run_open", user_id="user_1")
    assert again["messages"] == [OPENING]


def test_committed_turn_follows_the_opening() -> None:
    """Catch an opening that is dropped when dialogue_turns become non-empty."""
    store = _store()
    store.create(
        character_uid=ACTIVE_CHARACTER_UID,
        chapter_uid=ACTIVE_CH1_UID,
        run_id="run_open",
        user_id="user_1",
    )
    rec = store._repository.load_run("run_open")
    after = store._runtime.commit_dialogue(
        rec.snapshot, user_message="안녕", character_dialogue="네, 반가워요."
    )
    store._repository.commit_turn(
        "run_open",
        before=rec.snapshot,
        after=after,
        expected_state_version=rec.state_version,
        client_message_id=None,
        enqueue_assessment=False,
    )
    body = store.get("run_open", user_id="user_1")
    assert body["messages"][0] == OPENING
    assert body["messages"][1] == {"turnNo": 1, "role": "user", "text": "안녕"}
    assert body["messages"][2]["role"] == "character"
    assert body["turn"]["used"] == 1
