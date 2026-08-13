from __future__ import annotations

import os
from pathlib import Path

import pytest

from relationship_quest_chat.domain.objective.models import (
    ObjectiveAct,
    ObjectiveActivity,
    ObjectiveActor,
    ObjectiveEventCandidate,
)
from relationship_quest_chat.domain.relationship.models import (
    CoreTurnProposal,
    Direction,
    ImpactProposal,
    Magnitude,
    RelationshipAxis,
)

_REPO_ROOT = Path(__file__).resolve().parents[1]


class ExternalCallSentinel:
    """Shared fail-fast double for Phase 2 local-only evaluation tests."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, tuple[object, ...], dict[str, object]]] = []

    def forbidden(self, name: str):
        def _fail(*args: object, **kwargs: object) -> None:
            self.calls.append((name, args, kwargs))
            raise AssertionError(f"external call forbidden during local evaluation: {name}")

        return _fail


@pytest.fixture
def external_call_sentinel() -> ExternalCallSentinel:
    return ExternalCallSentinel()


def impact(
    axis: RelationshipAxis,
    reason_code: str,
    *,
    direction: Direction = Direction.UP,
    magnitude: Magnitude = Magnitude.MEDIUM,
) -> ImpactProposal:
    return ImpactProposal(
        axis=axis,
        direction=direction,
        magnitude=magnitude,
        reason_code=reason_code,
        evidence=f"evidence for {reason_code}",
    )


def no_op(turn_no: int) -> CoreTurnProposal:
    return CoreTurnProposal(dialogue=f"자유 대화 {turn_no}")


@pytest.fixture
def passing_proposals() -> tuple[CoreTurnProposal, ...]:
    axis = RelationshipAxis
    meaningful = (
        CoreTurnProposal(
            dialogue="뮤지컬을 좋아한다는 공통점을 발견한다.",
            impacts=(
                impact(axis.FAMILIARITY, "SHARED_INTEREST"),
                impact(axis.COMFORT, "SHARED_INTEREST"),
            ),
            flag_candidates=frozenset({"SHARED_INTEREST_DISCOVERED"}),
            meaningful=True,
        ),
        CoreTurnProposal(
            dialogue="취향을 존중하며 궁금한 점을 묻는다.",
            impacts=(
                impact(axis.TRUST, "RESPECTFUL_CURIOSITY"),
                impact(axis.COMFORT, "RESPECTFUL_CURIOSITY"),
            ),
            meaningful=True,
        ),
        CoreTurnProposal(
            dialogue="상대의 이야기에 공감한다.",
            impacts=(
                impact(axis.TRUST, "EMPATHETIC_RESPONSE"),
                impact(axis.COMFORT, "EMPATHETIC_RESPONSE"),
            ),
            meaningful=True,
        ),
        CoreTurnProposal(
            dialogue="서로 편안하게 농담을 주고받는다.",
            impacts=(
                impact(axis.COMFORT, "PLAYFUL_BANTER"),
                impact(axis.ATTRACTION, "PLAYFUL_BANTER"),
            ),
            meaningful=True,
        ),
        CoreTurnProposal(
            dialogue="그럼 다음에는 저랑 소극장 뮤지컬 같이 보러 가요.",
            impacts=(
                impact(axis.FAMILIARITY, "THOUGHTFUL_PROPOSAL"),
                impact(axis.ATTRACTION, "THOUGHTFUL_PROPOSAL"),
            ),
            flag_candidates=frozenset({"NEXT_DATE_PROPOSAL_SUPPORTED"}),
            objective_event_candidates=(
                ObjectiveEventCandidate(
                    activity=ObjectiveActivity.MUSICAL,
                    act=ObjectiveAct.PROPOSE,
                    actor=ObjectiveActor.CHARACTER,
                    evidence="저랑 소극장 뮤지컬 같이 보러 가요",
                ),
            ),
            meaningful=True,
        ),
        CoreTurnProposal(
            dialogue="자신의 경험도 솔직하게 나눈다.",
            impacts=(
                impact(axis.FAMILIARITY, "THOUGHTFUL_SELF_DISCLOSURE"),
                impact(axis.TRUST, "THOUGHTFUL_SELF_DISCLOSURE"),
            ),
            meaningful=True,
        ),
        CoreTurnProposal(
            dialogue="부담스럽지 않은 칭찬을 건넨다.",
            impacts=(
                impact(
                    axis.ATTRACTION,
                    "GENERIC_COMPLIMENT",
                    magnitude=Magnitude.SMALL,
                ),
            ),
            meaningful=True,
        ),
        CoreTurnProposal(
            dialogue="앞선 농담을 자연스럽게 이어간다.",
            impacts=(impact(axis.ATTRACTION, "PLAYFUL_BANTER"),),
            meaningful=True,
        ),
    )
    return (*meaningful, *(no_op(turn_no) for turn_no in range(9, 16)))


@pytest.fixture
def hold_proposals() -> tuple[CoreTurnProposal, ...]:
    axis = RelationshipAxis
    meaningful = (
        CoreTurnProposal(
            dialogue="공통 취향을 발견한다.",
            impacts=(impact(axis.COMFORT, "SHARED_INTEREST"),),
            flag_candidates=frozenset({"SHARED_INTEREST_DISCOVERED"}),
            meaningful=True,
        ),
        CoreTurnProposal(
            dialogue="존중하며 질문한다.",
            impacts=(impact(axis.TRUST, "RESPECTFUL_CURIOSITY"),),
            meaningful=True,
        ),
        CoreTurnProposal(
            dialogue="공통 취향 이야기를 더 한다.",
            impacts=(impact(axis.FAMILIARITY, "SHARED_INTEREST"),),
            meaningful=True,
        ),
        CoreTurnProposal(
            dialogue="관심을 갖고 한 번 더 묻는다.",
            impacts=(impact(axis.FAMILIARITY, "RESPECTFUL_CURIOSITY"),),
            meaningful=True,
        ),
    )
    return (*meaningful, *(no_op(turn_no) for turn_no in range(5, 16)))


@pytest.fixture(scope="session")
def pg_engine():
    """Session-scoped engine against a live PostgreSQL, migrated to head.

    Tests using it must carry the ``pg`` marker. Skips (never errors) when
    ``RQC_DATABASE_URL`` is unset or points at an unreachable server.
    """

    url = os.environ.get("RQC_DATABASE_URL")
    if not url:
        pytest.skip("RQC_DATABASE_URL is not set; start compose postgres to run pg tests")
    import sqlalchemy as sa
    from alembic import command
    from alembic.config import Config

    engine = sa.create_engine(url, future=True)

    @sa.event.listens_for(engine, "checkout")
    def _test_search_path(dbapi_connection, _connection_record, _connection_proxy) -> None:
        # Legacy SQL fixtures can address one table name unqualified while production
        # code remains schema-qualified. During 0001, nonexistent schemas are skipped
        # and objects still land in public until 0005 moves them.
        with dbapi_connection.cursor() as cursor:
            cursor.execute("SET search_path TO runtime, content, public")
    try:
        with engine.connect():
            pass
    except Exception:  # noqa: BLE001 - unreachable DB must skip, not error
        engine.dispose()
        pytest.skip("RQC_DATABASE_URL is set but unreachable")
    command.upgrade(Config(str(_REPO_ROOT / "alembic.ini")), "head")
    yield engine
    engine.dispose()


@pytest.fixture()
def pg_clean(pg_engine):
    """`pg_engine` with every chat table truncated before and after the test."""

    import sqlalchemy as sa

    from relationship_quest_chat.adapters.storage.postgres.schema import metadata

    tables = ", ".join(f'"{table.schema}"."{table.name}"' for table in metadata.sorted_tables)
    with pg_engine.begin() as conn:
        conn.execute(sa.text(f"TRUNCATE {tables} CASCADE"))
    yield pg_engine
    with pg_engine.begin() as conn:
        conn.execute(sa.text(f"TRUNCATE {tables} CASCADE"))


def truncate_content_tables(engine) -> None:
    """Mutable test content/release state only; registry rows remain seeded.

    설계 §5.1의 "UPDATE·DELETE 없음"은 **애플리케이션과 publish 경로의 규약**이며 테스트
    하네스에는 적용되지 않는다(§11.3).
    """

    import sqlalchemy as sa

    with engine.begin() as conn:
        conn.execute(sa.text("DELETE FROM content.content_pointers"))
        conn.execute(sa.text("DELETE FROM content.content_release_head"))
        conn.execute(sa.text("DELETE FROM content.content_release_pointers"))
        conn.execute(sa.text("DELETE FROM content.content_release_definitions"))
        conn.execute(sa.text("DELETE FROM content.content_releases"))
        conn.execute(sa.text("DELETE FROM content.content_definitions"))


@pytest.fixture()
def pg_content_clean(pg_engine):
    """`pg_engine` with the content store emptied before *and after* the test body runs.

    `pg_clean`(chat metadata)과 담당이 겹치지 않으므로 함께 요청해도 된다. 세션 스코프
    `pg_engine`을 여러 테스트가 공유하므로, teardown 정리가 없으면 세션의 마지막 pg 테스트가
    남긴 행이 다음 실행(또는 실제 `data/` 트리 publish)까지 그대로 남는다.
    """

    truncate_content_tables(pg_engine)
    yield pg_engine
    truncate_content_tables(pg_engine)
