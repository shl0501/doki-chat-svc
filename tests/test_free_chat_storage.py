"""태스크 7 — 통화 run의 background pin과 COMPLETED playthrough 부착.

저장소가 분기하는 기준은 **부재값**이다: `contract.gate_table is None`이면 gate 없는
run(=통화)이고, 그 run만 COMPLETED playthrough에 붙거나 playthrough와 다른 release를
쓸 수 있다. `mode` 같은 열거형은 어느 adapter도 읽지 않는다.
"""

from __future__ import annotations

import pytest

from relationship_quest_chat.adapters.storage.in_memory import InMemoryChapterRunRepository
from relationship_quest_chat.ports.chapter_run_repository import ChapterRepositoryError
from tests.free_chat_contracts import PARK_SERA_CH1_UID, PARK_SERA_CHARACTER_UID
from tests.support.free_chat_storage import (
    completed_playthrough,
    free_chat_content,
    gated_content,
    new_run,
)


def test_free_chat_run_joins_a_completed_playthrough_with_its_background() -> None:
    repo = InMemoryChapterRunRepository()
    playthrough_id = completed_playthrough(repo, user_id="u1")
    content = free_chat_content(repo)

    new_run(
        repo,
        "run_call1",
        playthrough_id,
        content,
        background="CLUB",
        carryover_from_run_id=None,
        user_id="u1",
    )

    persisted = repo.load_run("run_call1", user_id="u1")
    assert persisted.background == "CLUB"
    assert persisted.assessor_version is None
    latest = repo.find_latest_completed_playthrough(
        user_id="u1", character_uid=PARK_SERA_CHARACTER_UID
    )
    assert latest is not None
    assert latest.playthrough_id == playthrough_id


def test_gated_run_still_cannot_join_a_completed_playthrough() -> None:
    repo = InMemoryChapterRunRepository()
    playthrough_id = completed_playthrough(repo, user_id="u1")
    content = gated_content(repo, PARK_SERA_CH1_UID)

    with pytest.raises(ChapterRepositoryError, match="not active"):
        new_run(
            repo,
            "run_again",
            playthrough_id,
            content,
            background=None,
            carryover_from_run_id=None,
            user_id="u1",
        )


def test_free_chat_run_may_use_a_newer_release_than_its_playthrough() -> None:
    """옛 release로 완주한 사용자도 새 release의 통화 챕터를 열 수 있다."""

    repo = InMemoryChapterRunRepository()
    playthrough_id = completed_playthrough(repo, user_id="u1", release_id="release-old")
    content = free_chat_content(repo)
    assert content.ref.release_id != "release-old"

    new_run(
        repo,
        "run_call_new",
        playthrough_id,
        content,
        background="CLUB",
        carryover_from_run_id=None,
        user_id="u1",
    )

    persisted = repo.load_run("run_call_new", user_id="u1")
    assert persisted.quest_session_id == playthrough_id
    assert persisted.content.ref.release_id == content.ref.release_id


def test_a_gated_run_still_cannot_cross_releases() -> None:
    """부재값 분기의 반대 방향 — gate가 있으면 release 계보 검사가 그대로 산다."""

    repo = InMemoryChapterRunRepository()
    completed_playthrough(
        repo,
        user_id="u2",
        release_id="release-old",
        playthrough_id="pt_active",
        run_id="run_ch1_other",
    )
    content = gated_content(repo, PARK_SERA_CH1_UID)

    with pytest.raises(ChapterRepositoryError, match="another lineage"):
        new_run(
            repo,
            "run_lineage",
            "pt_active",
            content,
            user_id="u2",
        )


def test_free_chat_run_still_cannot_open_beside_another_open_run() -> None:
    """COMPLETED playthrough에 붙어도 "playthrough당 열린 run 하나"는 그대로다."""

    from relationship_quest_chat.ports.chapter_run_repository import OpenRunExists

    repo = InMemoryChapterRunRepository()
    playthrough_id = completed_playthrough(repo, user_id="u1")
    content = free_chat_content(repo)
    new_run(repo, "run_call_open", playthrough_id, content, background="CLUB", user_id="u1")

    with pytest.raises(OpenRunExists):
        new_run(repo, "run_call_second", playthrough_id, content, background="CLUB", user_id="u1")


def test_playthrough_runs_are_listed_in_start_order() -> None:
    """정렬 기준은 `(started_at, run_id)`이지 dict 삽입 순서가 아니다.

    시계를 되감아 **나중에 삽입된 run이 더 이른 started_at**을 갖게 만든다 — 삽입 순서로
    답하는 구현이면 이 순서가 뒤집힌다.
    """

    now = [1_000.0]
    repo = InMemoryChapterRunRepository(clock=lambda: now[0])
    playthrough_id = completed_playthrough(repo, user_id="u1")

    now[0] = 500.0
    new_run(
        repo,
        "run_call_early",
        playthrough_id,
        free_chat_content(repo),
        background="CLUB",
        carryover_from_run_id=None,
        user_id="u1",
    )

    listed = repo.list_playthrough_runs(playthrough_id=playthrough_id, user_id="u1")
    assert [run.run_id for run in listed] == ["run_call_early", "run_ch1_pass"]
    assert [run.started_at for run in listed] == sorted(run.started_at for run in listed)


@pytest.mark.pg
def test_postgres_persists_background_and_null_assessor(pg_clean, pg_content_clean) -> None:
    from relationship_quest_chat.adapters.storage.postgres.repository import (
        PostgresChapterRunRepository,
    )
    from relationship_quest_chat.content_cli.publish import publish
    from tests.support.free_chat_storage import DATA

    publish(data_dir=DATA, engine=pg_content_clean)
    repo = PostgresChapterRunRepository(pg_clean)

    playthrough_id = completed_playthrough(repo, user_id="u1")
    content = free_chat_content(repo)
    new_run(
        repo,
        "run_call_pg",
        playthrough_id,
        content,
        background="CLUB",
        carryover_from_run_id=None,
        user_id="u1",
    )

    # 재기동 — 같은 엔진 위의 새 adapter는 프로세스 캐시를 하나도 물려받지 않는다.
    reopened = PostgresChapterRunRepository(pg_clean)
    persisted = reopened.load_run("run_call_pg", user_id="u1")
    assert persisted.background == "CLUB"
    assert persisted.assessor_version is None
    latest = reopened.find_latest_completed_playthrough(
        user_id="u1", character_uid=PARK_SERA_CHARACTER_UID
    )
    assert latest is not None
    assert latest.playthrough_id == playthrough_id
    listed = reopened.list_playthrough_runs(playthrough_id=playthrough_id, user_id="u1")
    assert [run.run_id for run in listed] == ["run_ch1_pass", "run_call_pg"]
