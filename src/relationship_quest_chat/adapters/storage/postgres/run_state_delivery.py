"""Two durable slots per run, retained across every accepted future publisher.

Lock order: caller's run lock -> channel -> state events -> capacity release.
ACK takes channel -> event and never waits for the run, avoiding a reverse edge.
"""

from uuid import NAMESPACE_URL, uuid5

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert

from relationship_quest_chat.domain.run_event import RunEventV1

from . import schema
from .capacity_accounting import release, reserve
from .run_control_read import read_run_control


def lock_channel(conn, run_id):
    return (
        conn.execute(
            sa.select(schema.run_state_channels)
            .where(schema.run_state_channels.c.run_id == run_id)
            .with_for_update()
        )
        .mappings()
        .one_or_none()
    )


def register_producer(conn, run_id, producer_key, *, kind, turn_no=None, enable=False):
    channel = lock_channel(conn, run_id)
    if channel is None:
        if not enable:
            return False
        # Enrollment is one server-side statement, with no Python list or
        # per-assessment round trip. Preserve stricter caller deadlines.
        previous_timeout = conn.scalar(sa.text("SHOW statement_timeout"))
        conn.execute(
            sa.text(
                "SELECT set_config('statement_timeout', "
                "COALESCE(LEAST(NULLIF(setting::bigint,0),2000),2000)::text,true) "
                "FROM pg_settings WHERE name='statement_timeout'"
            )
        )
        first = reserve(conn, "run_state_delivery", run_id + ":slot:0")
        second = reserve(conn, "run_state_delivery", run_id + ":slot:1")
        conn.execute(
            sa.insert(schema.run_state_channels).values(
                run_id=run_id, slot_one=first.reservation_id, slot_two=second.reservation_id
            )
        )
        conn.execute(
            sa.text(
                "INSERT INTO runtime.run_state_producers(run_id,producer_key,kind,turn_no) "
                "SELECT jobs.run_id,'assessment:' || jobs.turn_no::text,'assessment',jobs.turn_no "
                "FROM runtime.assessment_jobs jobs "
                "JOIN runtime.chapter_runs runs ON runs.id=jobs.run_id "
                "WHERE jobs.run_id=:run AND jobs.turn_no>runs.assessed_through_turn "
                "ON CONFLICT DO NOTHING"
            ),
            {"run": run_id},
        )
        conn.execute(
            sa.text("SELECT set_config('statement_timeout',:value,true)"),
            {"value": previous_timeout},
        )

    conn.execute(
        insert(schema.run_state_producers)
        .values(run_id=run_id, producer_key=producer_key, kind=kind, turn_no=turn_no)
        .on_conflict_do_nothing()
    )
    return True


def cleanup_channel(conn, run_id):
    channel = lock_channel(conn, run_id)
    if channel is None:
        return
    active = conn.execute(
        sa.select(sa.exists().where(schema.run_state_producers.c.run_id == run_id))
    ).scalar_one()
    facts = conn.execute(
        sa.select(
            sa.exists().where(
                schema.run_events.c.run_id == run_id, schema.run_events.c.event_kind == "RUN_STATE"
            )
        )
    ).scalar_one()
    if active or facts:
        return
    conn.execute(
        sa.delete(schema.run_state_channels).where(schema.run_state_channels.c.run_id == run_id)
    )
    release(conn, channel["slot_one"])
    release(conn, channel["slot_two"])


def finish_producer(conn, run_id, producer_key):
    if lock_channel(conn, run_id) is None:
        return
    conn.execute(
        sa.delete(schema.run_state_producers).where(
            schema.run_state_producers.c.run_id == run_id,
            schema.run_state_producers.c.producer_key == producer_key,
        )
    )
    cleanup_channel(conn, run_id)


def finish_assessments(conn, run_id, through_turn):
    if lock_channel(conn, run_id) is None:
        return
    conn.execute(
        sa.delete(schema.run_state_producers).where(
            schema.run_state_producers.c.run_id == run_id,
            schema.run_state_producers.c.kind == "assessment",
            schema.run_state_producers.c.turn_no <= through_turn,
        )
    )
    publish_state(conn, run_id)
    cleanup_channel(conn, run_id)


def publish_state(conn, run_id):
    from .run_events import PostgresRunEventStore

    channel = lock_channel(conn, run_id)
    if channel is None:
        return
    owner = conn.execute(
        sa.select(schema.chapter_runs.c.user_id).where(schema.chapter_runs.c.id == run_id)
    ).scalar_one()
    state = read_run_control(conn, run_id, owner)
    if (
        channel["published_version"] is not None
        and channel["published_version"] >= state.state_version
    ):
        return
    event_id = "state:" + str(uuid5(NAMESPACE_URL, f"{run_id}:{state.state_version}"))
    acknowledged = conn.execute(
        sa.select(schema.run_event_tombstones.c.event_id).where(
            schema.run_event_tombstones.c.event_id == event_id
        )
    ).scalar_one_or_none()
    if acknowledged is not None:
        conn.execute(
            sa.update(schema.run_state_channels)
            .where(schema.run_state_channels.c.run_id == run_id)
            .values(published_version=state.state_version)
        )
        return
    now = conn.execute(sa.select(sa.func.clock_timestamp())).scalar_one()
    event = RunEventV1.create(
        dict(
            eventId=event_id,
            eventKind="RUN_STATE",
            schemaVersion=1,
            ownerId=state.owner_id,
            runId=run_id,
            characterUid=str(state.character_uid),
            chapterUid=str(state.chapter_uid),
            stateVersion=state.state_version,
            committedAt=now.isoformat().replace("+00:00", "Z"),
            admissionClosed=state.admission_closed,
            status=state.status.value,
            turnLimit=state.turn_limit,
            usedTurns=state.used_turns,
            assessedThroughTurn=state.assessed_through_turn,
            cutoffTurn=state.cutoff_turn,
            contentRef=state.content_ref.release_id,
        )
    )
    events = schema.run_events
    rows = (
        conn.execute(
            sa.select(events)
            .where(events.c.run_id == run_id, events.c.event_kind == "RUN_STATE")
            .with_for_update()
        )
        .mappings()
        .all()
    )
    successor = next((row for row in rows if not row["claimed_once"]), None)
    if successor is not None:
        slot = successor["reservation_id"]
        conn.execute(sa.delete(events).where(events.c.event_id == successor["event_id"]))
    else:
        used = {row["reservation_id"] for row in rows}
        slot = next(
            (key for key in (channel["slot_one"], channel["slot_two"]) if key not in used), None
        )
        if slot is None:
            raise RuntimeError("both run-state slots claimed: delivery invariant violated")
    PostgresRunEventStore.persist(conn, event, slot)
    conn.execute(
        sa.update(schema.run_state_channels)
        .where(schema.run_state_channels.c.run_id == run_id)
        .values(published_version=state.state_version)
    )


def backfill_control_versions(engine, *, batch=100, after_id=None):
    """Keyset migration; a failed batch never advances the caller's resume cursor."""
    if type(batch) is not int or not 1 <= batch <= 1000:
        raise ValueError("backfill batch must be 1..1000")
    runs = schema.chapter_runs
    with engine.begin() as conn:
        conn.exec_driver_sql("SET LOCAL statement_timeout='2000ms'")
        conn.exec_driver_sql("SET LOCAL lock_timeout='500ms'")
        query = sa.select(runs.c.id).where(runs.c.control_version.is_(None))
        if after_id is not None:
            query = query.where(runs.c.id > after_id)
        ids = conn.execute(query.order_by(runs.c.id).limit(batch).with_for_update()).scalars().all()
        if not ids:
            return 0, None
        count = conn.execute(
            sa.update(runs)
            .where(runs.c.id.in_(ids), runs.c.control_version.is_(None))
            .values(control_version=runs.c.state_version)
        ).rowcount
        return count, ids[-1]
