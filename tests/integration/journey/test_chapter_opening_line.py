"""첫 마디(turn 0)의 정본은 챕터 콘텐츠다 — run 생성이 그것을 pin한다."""

from __future__ import annotations

from dataclasses import replace

import pytest

from relationship_quest_chat.adapters.content.file_source import FileContentSource
from relationship_quest_chat.adapters.http.service import default_content_repository
from relationship_quest_chat.application.errors import SessionCreateFailed
from relationship_quest_chat.domain.prompting.frame import parse_prompt_frame
from tests.support.authored_opening import WithoutAuthoredOpening
from tests.support.content import ACTIVE_CH1_UID, ACTIVE_CHARACTER_UID
from tests.support.paths import DATA_DIR
from tests.support.scripted_pipeline import ScriptedPipeline, ScriptedPipelineFactory
from tests.support.uid_run_store import UidRunStore as RunStore


def _authored_opening():
    content = default_content_repository().run_content(
        character_uid=ACTIVE_CHARACTER_UID, chapter_uid=ACTIVE_CH1_UID,
        locale="ko"
    )
    opening = content.chapter.definition.opening
    assert opening is not None, "active ch1 must carry an authored opening"
    return opening


OPENING_TEXT = _authored_opening().text
OPENING = {"turnNo": 0, "role": "character", "text": OPENING_TEXT}


def _store(*, content_repository=None) -> RunStore:
    return RunStore(
        pipeline_factory=ScriptedPipelineFactory(ScriptedPipeline()),
        content_repository=content_repository,
    )


class _FrameRepository(WithoutAuthoredOpening):
    """저작 첫 마디를 지우고 지정한 프롬프트 프레임을 주입한다."""

    def __init__(self, frame_revision: str) -> None:
        super().__init__(default_content_repository())
        source = FileContentSource(DATA_DIR)
        payload, digest = source.raw("prompt_frame", frame_revision)
        self._frame_revision = frame_revision
        self._frame = parse_prompt_frame(frame_revision, payload, digest)

    def run_content(self, **kwargs):
        content = super().run_content(**kwargs)
        return replace(
            content,
            chapter=replace(
                content.chapter,
                prompt_bundle=replace(
                    content.chapter.prompt_bundle,
                    frame_revision=self._frame_revision,
                ),
            ),
            generation=replace(content.generation, prompt_frame=self._frame),
        )


def test_new_session_starts_with_the_authored_character_opening() -> None:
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
    assert rec.snapshot.opening_dialogue == OPENING_TEXT
    assert rec.snapshot.dialogue_turns == ()


def test_create_has_no_opening_line_parameter() -> None:
    """플랫폼이 첫 마디를 넘기던 `opening_line` 인자는 없다 — 정본은 콘텐츠뿐이다.

    HTTP 경계에서 옛 `openingLine` 을 버리는 것은 `test_poc_api_app` 이 고정하고,
    여기서는 application 시그니처에 되살아나지 않는 것을 잠근다.
    """
    store = _store()
    with pytest.raises(TypeError):
        store.create(
            character_uid=ACTIVE_CHARACTER_UID,
            chapter_uid=ACTIVE_CH1_UID,
            run_id="run_open_platform",
            user_id="user_1",
            opening_line="플랫폼이 보낸 옛 문구",
        )


def test_chapter_without_authored_opening_rejects_v8_before_run_insert() -> None:
    # 저작 첫 마디도, 오프닝 프롬프트 블록(v8 프레임)도 없으면 turn 0을 낼 수 없다 —
    # run insert 전에 안전하게 실패한다.
    store = _store(content_repository=_FrameRepository("split-frame-r5-v8"))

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


def test_chapter_without_authored_opening_creates_an_empty_turn_zero_session() -> None:
    # 저작 첫 마디가 없고 활성 프레임(v9, 오프닝 블록 보유)이면 생성 경로다.
    store = _store(content_repository=WithoutAuthoredOpening(default_content_repository()))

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
