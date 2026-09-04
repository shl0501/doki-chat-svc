"""태스크 8 — 통화 전사를 계보 archive로 투영한다.

분기 기준은 부재값이다: `contract.gate_table is None`이면 정산이 없는 통화 run이고,
그 run의 계보 기여분은 PASS 정산이 아니라 **주고받은 일반 턴 그대로**다. `mode` 열거형은
어느 경로도 읽지 않는다.

serde·저장소 테스트가 같이 있는 이유는 투영이 저장을 전제하기 때문이다 — 통화 run이
COMPLETED로 영속되지 않으면 계보에 올라갈 수도, 같은 playthrough에 다음 통화를 열 수도
없다(태스크 7 리포트 §6-1).
"""

from __future__ import annotations

from dataclasses import replace

import pytest

from relationship_quest_chat.adapters.storage.chapter_serde import (
    snapshot_from_rows,
    snapshot_to_rows,
)
from relationship_quest_chat.adapters.storage.in_memory import InMemoryChapterRunRepository
from relationship_quest_chat.application.assessment_input import (
    lineage_archive_of,
    lineage_archives_for,
)
from relationship_quest_chat.application.chapter_runtime import ChapterRuntime
from relationship_quest_chat.domain.chapter.models import ChapterStatus
from relationship_quest_chat.domain.chapter.transcript import (
    ChapterTranscriptViolation,
    build_free_chat_archive,
)
from relationship_quest_chat.domain.relationship.models import Stage
from tests.free_chat_contracts import PARK_SERA_CH1_UID, PARK_SERA_VIDEO_CALL_UID
from tests.support.free_chat_storage import (
    completed_playthrough,
    free_chat_content,
    new_run,
)
from tests.test_free_chat_runtime import _start


def _ended_call(turns: int):
    runtime, snap = _start(PARK_SERA_VIDEO_CALL_UID)
    for i in range(turns):
        snap = runtime.commit_dialogue(snap, user_message=f"u{i}", character_dialogue=f"c{i}")
    return runtime.end_without_settlement(snap)


def test_free_chat_archive_keeps_every_turn_and_resulting_stage_dating() -> None:
    archive = build_free_chat_archive(
        _ended_call(3), "quest_1", chapter_uid=PARK_SERA_VIDEO_CALL_UID
    )
    assert archive.resulting_stage is Stage.DATING
    assert len(archive.messages) == 6 and archive.messages[0].content == "u0"


def test_free_chat_archive_rejects_open_or_empty_calls() -> None:
    runtime, active = _start(PARK_SERA_VIDEO_CALL_UID)
    with pytest.raises(ChapterTranscriptViolation, match="COMPLETED"):
        build_free_chat_archive(active, "q", chapter_uid=PARK_SERA_VIDEO_CALL_UID)
    with pytest.raises(ChapterTranscriptViolation, match="ordinary dialogue"):
        build_free_chat_archive(_ended_call(0), "q", chapter_uid=PARK_SERA_VIDEO_CALL_UID)


def test_free_chat_archive_rejects_a_gated_chapter() -> None:
    """게이트가 있으면 계보 기여분은 PASS 정산 전사다 — 이 투영이 대신 만들지 않는다."""

    runtime, snap = _start(PARK_SERA_CH1_UID)
    snap = runtime.commit_dialogue(snap, user_message="u1", character_dialogue="c1")
    completed = replace(snap, status=ChapterStatus.COMPLETED)
    with pytest.raises(ChapterTranscriptViolation, match="PASS settlement"):
        build_free_chat_archive(completed, "q", chapter_uid=PARK_SERA_CH1_UID)


def test_free_chat_archive_rejects_non_contiguous_turns() -> None:
    """턴 하나가 사라진 전사는 "짧은 통화"가 아니라 저장 손상이다."""

    ended = _ended_call(2)
    corrupted = replace(ended, dialogue_turns=ended.dialogue_turns[1:])
    with pytest.raises(ChapterTranscriptViolation, match="not contiguous"):
        build_free_chat_archive(corrupted, "q", chapter_uid=PARK_SERA_VIDEO_CALL_UID)


def test_lineage_archive_of_dispatches_on_gate_absence() -> None:
    assert lineage_archive_of(_ended_call(2), "q", chapter_uid=PARK_SERA_VIDEO_CALL_UID) is not None
    assert lineage_archive_of(_ended_call(0), "q", chapter_uid=PARK_SERA_VIDEO_CALL_UID) is None
    _runtime, active = _start(PARK_SERA_VIDEO_CALL_UID)
    assert lineage_archive_of(active, "q", chapter_uid=PARK_SERA_VIDEO_CALL_UID) is None


# ---------------------------------------------------------------------------
# serde — 정산 없는 완료 스냅샷도 무손실로 왕복해야 계보가 재기동을 넘는다.
# ---------------------------------------------------------------------------


def test_ended_call_snapshot_round_trips_through_the_serde() -> None:
    snapshot = _ended_call(2)
    rows = snapshot_to_rows(snapshot)
    assert rows.settlement is None
    assert rows.final_proposal is None

    rebuilt = snapshot_from_rows(
        run_id=snapshot.run_id,
        chapter_key=snapshot.contract.chapter_key,
        rows=rows,
        contract=snapshot.contract,
        assets=snapshot.assets,
        initial_state=snapshot.state,
    )
    assert rebuilt == snapshot
    assert rebuilt.settlement_cutoff_turn is None
    assert rebuilt.completion_events == ()
    assert snapshot_to_rows(rebuilt) == rows


# ---------------------------------------------------------------------------
# 저장소 — 통화가 COMPLETED로 남고, 그 다음 통화를 같은 playthrough에 열 수 있다.
# ---------------------------------------------------------------------------


def _play_and_end_call(
    repository,
    run_id: str,
    playthrough_id: str,
    content,
    *,
    user_id="u1",
    carryover_from_run_id: str | None = None,
):
    """통화 run 하나를 열어 2턴 주고받고 끊는다. assessor가 없어 job은 만들지 않는다."""

    snapshot = new_run(
        repository,
        run_id,
        playthrough_id,
        content,
        background="CLUB",
        carryover_from_run_id=carryover_from_run_id,
        user_id=user_id,
    )
    runtime = ChapterRuntime()
    version = repository.load_run(run_id, user_id=user_id).state_version
    for turn in range(1, 3):
        before = snapshot
        snapshot = runtime.commit_dialogue(
            before, user_message=f"u{turn}", character_dialogue=f"c{turn}"
        )
        version = repository.commit_turn(
            run_id,
            expected_state_version=version,
            before=before,
            after=snapshot,
            client_message_id=None,
            enqueue_assessment=False,
        )
    before = snapshot
    snapshot = runtime.end_without_settlement(before)
    repository.record_completion(
        run_id,
        expected_state_version=version,
        before=before,
        after=snapshot,
    )
    return snapshot


def _assert_call_lineage(repository, playthrough_id: str, content) -> None:
    persisted = repository.load_run("run_call_end", user_id="u1")
    assert persisted.snapshot.status is ChapterStatus.COMPLETED
    assert persisted.snapshot.settlement is None

    archive = lineage_archive_of(
        persisted.snapshot,
        persisted.quest_session_id,
        chapter_uid=persisted.chapter_uid,
    )
    assert archive is not None
    assert len(archive.messages) == 4
    assert archive.resulting_stage is Stage.DATING

    # 끊긴 통화는 더 이상 "열린 run"이 아니다 — 다음 통화를 같은 playthrough에 연다.
    new_run(
        repository,
        "run_call_second",
        playthrough_id,
        content,
        background="CLUB",
        user_id="u1",
    )


def test_ended_call_persists_as_completed_and_frees_the_playthrough() -> None:
    repo = InMemoryChapterRunRepository()
    playthrough_id = completed_playthrough(repo, user_id="u1")
    content = free_chat_content(repo)
    _play_and_end_call(repo, "run_call_end", playthrough_id, content)
    _assert_call_lineage(repo, playthrough_id, content)


def test_the_shared_lineage_walk_carries_a_call_ancestor() -> None:
    """두 워커가 공유하는 사슬 걷기 — 통화 조상은 PASS 챕터와 나란히 계보에 선다.

    `pass_archive_of`를 쓰던 시절 이 사슬은 통화 조상에서 죽었다("is not a PASS run").
    """

    repo = InMemoryChapterRunRepository()
    playthrough_id = completed_playthrough(repo, user_id="u1")
    content = free_chat_content(repo)
    _play_and_end_call(
        repo,
        "run_call_end",
        playthrough_id,
        content,
        carryover_from_run_id="run_ch1_pass",
    )
    new_run(
        repo,
        "run_call_second",
        playthrough_id,
        content,
        background="CLUB",
        carryover_from_run_id="run_call_end",
        user_id="u1",
    )

    archives = lineage_archives_for(repo, repo.load_run("run_call_second", user_id="u1"))

    assert [archive.run_id for archive in archives] == ["run_ch1_pass", "run_call_end"]
    assert [archive.resulting_stage for archive in archives] == [
        Stage.ACQUAINTANCE,
        Stage.DATING,
    ]
    assert len(archives[1].messages) == 4


@pytest.mark.pg
def test_postgres_ended_call_persists_as_completed(pg_clean, pg_content_clean) -> None:
    from relationship_quest_chat.adapters.storage.postgres.repository import (
        PostgresChapterRunRepository,
    )
    from relationship_quest_chat.content_cli.publish import publish
    from tests.support.free_chat_storage import DATA

    publish(data_dir=DATA, engine=pg_content_clean, allow_placeholder_uids=True)
    repo = PostgresChapterRunRepository(pg_clean)
    playthrough_id = completed_playthrough(repo, user_id="u1")
    content = free_chat_content(repo)
    _play_and_end_call(repo, "run_call_end", playthrough_id, content)

    # 재기동 — 새 adapter는 프로세스 캐시를 물려받지 않는다.
    reopened = PostgresChapterRunRepository(pg_clean)
    _assert_call_lineage(reopened, playthrough_id, content)
