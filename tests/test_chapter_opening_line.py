from relationship_quest_chat.adapters.http.service import RunStore, opening_line_for
from relationship_quest_chat.application.run_support import CHAPTER_OPENING_LINE
from tests.content_contracts import ACTIVE_CH1, ACTIVE_CHARACTER_ID
from tests.test_poc_live_generation import ScriptedPipeline, ScriptedPipelineFactory

OPENING = {"turnNo": 0, "role": "character", "text": CHAPTER_OPENING_LINE}


def test_opening_line_without_a_module_uses_the_shared_greeting() -> None:
    assert opening_line_for("WANG_FIRST_MEETING_NIGHT_STORE") == CHAPTER_OPENING_LINE
    assert opening_line_for("FIRST_MEETING_CAFE") == CHAPTER_OPENING_LINE
    assert opening_line_for(ACTIVE_CH1) == CHAPTER_OPENING_LINE


def _store() -> RunStore:
    store = RunStore(pipeline_factory=ScriptedPipelineFactory(ScriptedPipeline()))
    return store


def test_new_session_starts_with_pinned_character_opening() -> None:
    store = _store()
    created = store.create(
        character_id=ACTIVE_CHARACTER_ID,
        chapter_id=ACTIVE_CH1,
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


def test_resumed_session_does_not_duplicate_the_opening() -> None:
    store = _store()
    store.create(
        character_id=ACTIVE_CHARACTER_ID,
        chapter_id=ACTIVE_CH1,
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
        character_id=ACTIVE_CHARACTER_ID,
        chapter_id=ACTIVE_CH1,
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
