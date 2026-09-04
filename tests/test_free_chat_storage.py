"""태스크 7 — 통화 run의 background pin과 COMPLETED playthrough 부착.

저장소가 분기하는 기준은 **부재값**이다: `contract.gate_table is None`이면 gate 없는
run(=통화)이고, 그 run만 COMPLETED playthrough에 붙거나 playthrough와 다른 release를
쓸 수 있다. `mode` 같은 열거형은 어느 adapter도 읽지 않는다.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from relationship_quest_chat.adapters.storage.in_memory import InMemoryChapterRunRepository
from relationship_quest_chat.content_cli.loader import load_data_tree
from relationship_quest_chat.ports.chapter_run_repository import (
    ChapterRepositoryError,
    OpenRunExists,
)
from tests.free_chat_contracts import PARK_SERA_CH1_UID, PARK_SERA_CHARACTER_UID
from tests.support.free_chat_storage import (
    completed_playthrough,
    free_chat_content,
    gated_content,
    new_run,
)

LEE_SEOYEON_UID = "c6fca6ba-406f-4ec2-a3dd-9677f7215dfe"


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


# ---------------------------------------------------------------------------
# PostgreSQL — 같은 규칙을 실제 스키마 위에서 다시 본다.
#
# in-memory만 검증하면 adapter가 갈라져도 스위트가 조용하다. 특히 "release가 달라도
# 된다"는 규칙은 DB 제약(구 복합 FK `fk_chapter_runs_playthrough_release`)이 금지하던
# 것이라, PG lane이 없으면 프로덕션이 지킬 수 없는 규칙을 in-memory가 증명하게 된다.
# ---------------------------------------------------------------------------


def _postgres_repository(engine):
    from relationship_quest_chat.adapters.storage.postgres.repository import (
        PostgresChapterRunRepository,
    )

    return PostgresChapterRunRepository(engine)


def _publish_real_tree(engine) -> str:
    from relationship_quest_chat.content_cli.publish import publish
    from tests.support.free_chat_storage import DATA

    return publish(data_dir=DATA, engine=engine).release_id


def _publish_two_releases(engine, tmp_path: Path) -> tuple[str, str]:
    """실제 `data/` 트리를 발행한 뒤 persona revision 하나만 올려 두 번째 릴리스를 만든다.

    `tests/test_content_publish.py::test_persona_revision_creates_only_a_new_character_version`
    과 같은 조작이다. 박세라의 version은 두 릴리스에서 동일하고 **release_id만** 다르다 —
    "옛 release로 완주하고 새 release로 통화를 연다"가 정확히 이 모양이다.
    """

    from relationship_quest_chat.content_cli.publish import publish
    from tests.support.free_chat_storage import DATA

    tree = tmp_path / "data"
    shutil.copytree(DATA, tree, ignore=shutil.ignore_patterns("evaluation", "evaluators"))
    first = publish(data_dir=tree, engine=engine)

    active_tree = load_data_tree(tree)
    quest_revision = next(
        revision
        for kind, key, revision in active_tree.pointers
        if kind == "quest" and key == LEE_SEOYEON_UID
    )
    quest_path = tree / "quests" / f"{quest_revision}.json"
    quest = json.loads(quest_path.read_text())
    old_revision = quest["personaRevision"]
    new_revision = f"{old_revision}-freechat-task7"
    persona = json.loads((tree / "personas" / f"{old_revision}.json").read_text())
    persona["revision"] = new_revision
    (tree / "personas" / f"{new_revision}.json").write_text(
        json.dumps(persona, ensure_ascii=False, indent=2) + "\n"
    )
    quest["personaRevision"] = new_revision
    quest_path.write_text(json.dumps(quest, ensure_ascii=False, indent=2) + "\n")

    second = publish(
        data_dir=tree,
        engine=engine,
        expected_release_id=first.release_id,
    )
    assert second.release_id != first.release_id
    return first.release_id, second.release_id


@pytest.mark.pg
def test_postgres_persists_background_and_null_assessor(pg_clean, pg_content_clean) -> None:
    _publish_real_tree(pg_content_clean)
    repo = _postgres_repository(pg_clean)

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
    reopened = _postgres_repository(pg_clean)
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


@pytest.mark.pg
def test_postgres_free_chat_run_may_use_a_newer_release_than_its_playthrough(
    pg_clean, pg_content_clean, tmp_path: Path
) -> None:
    """구 복합 FK가 금지하던 조합 — 스키마가 아니라 애플리케이션이 release를 판단한다."""

    old_release, new_release = _publish_two_releases(pg_content_clean, tmp_path)
    repo = _postgres_repository(pg_clean)

    playthrough_id = completed_playthrough(
        repo,
        user_id="u1",
        content=gated_content(repo, PARK_SERA_CH1_UID, release_id=old_release),
    )
    content = free_chat_content(repo, release_id=new_release)
    new_run(
        repo,
        "run_call_new_release",
        playthrough_id,
        content,
        background="CLUB",
        user_id="u1",
    )

    persisted = _postgres_repository(pg_clean).load_run("run_call_new_release", user_id="u1")
    assert persisted.content.ref.release_id == new_release
    assert persisted.background == "CLUB"
    summary = repo.find_latest_completed_playthrough(
        user_id="u1", character_uid=PARK_SERA_CHARACTER_UID
    )
    assert summary is not None
    assert summary.content_release_id == old_release


@pytest.mark.pg
def test_postgres_free_chat_run_still_cannot_open_beside_another_open_run(
    pg_clean, pg_content_clean
) -> None:
    _publish_real_tree(pg_content_clean)
    repo = _postgres_repository(pg_clean)
    playthrough_id = completed_playthrough(repo, user_id="u1")
    content = free_chat_content(repo)
    new_run(repo, "run_call_open", playthrough_id, content, background="CLUB", user_id="u1")

    with pytest.raises(OpenRunExists):
        new_run(repo, "run_call_second", playthrough_id, content, background="CLUB", user_id="u1")


@pytest.mark.pg
def test_postgres_free_chat_run_rejects_another_owner(pg_clean, pg_content_clean) -> None:
    _publish_real_tree(pg_content_clean)
    repo = _postgres_repository(pg_clean)
    playthrough_id = completed_playthrough(repo, user_id="u1")

    with pytest.raises(ChapterRepositoryError, match="another owner or character"):
        new_run(
            repo,
            "run_call_other",
            playthrough_id,
            free_chat_content(repo),
            background="CLUB",
            user_id="u2",
        )


@pytest.mark.pg
def test_postgres_gated_run_still_cannot_join_a_completed_playthrough(
    pg_clean, pg_content_clean
) -> None:
    _publish_real_tree(pg_content_clean)
    repo = _postgres_repository(pg_clean)
    playthrough_id = completed_playthrough(repo, user_id="u1")

    with pytest.raises(ChapterRepositoryError, match="is not active"):
        new_run(
            repo,
            "run_gated_again",
            playthrough_id,
            gated_content(repo, PARK_SERA_CH1_UID),
            user_id="u1",
        )


@pytest.mark.pg
def test_postgres_gated_run_still_cannot_cross_releases(
    pg_clean, pg_content_clean, tmp_path: Path
) -> None:
    """release 일치는 이제 애플리케이션 규칙이다 — gate가 있으면 그대로 산다."""

    old_release, new_release = _publish_two_releases(pg_content_clean, tmp_path)
    repo = _postgres_repository(pg_clean)

    new_run(
        repo,
        "run_ch1_open",
        "pt_active",
        gated_content(repo, PARK_SERA_CH1_UID, release_id=old_release),
        user_id="u2",
        new_quest_session=True,
        meeting_context="CHANCE_ENCOUNTER",
    )

    with pytest.raises(ChapterRepositoryError, match="another owner, character, or release"):
        new_run(
            repo,
            "run_ch1_cross",
            "pt_active",
            gated_content(repo, PARK_SERA_CH1_UID, release_id=new_release),
            user_id="u2",
        )
