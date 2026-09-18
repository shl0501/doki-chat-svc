"""Short, exact-token delivery transactions. No consumer high-water mark."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from uuid import NAMESPACE_URL, uuid4, uuid5

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert

from relationship_quest_chat.domain.run_event import RunEventV1, canonical_json

from . import schema
from .capacity_accounting import release


@dataclass(frozen=True, slots=True)
class ClaimedRunEvent:
    event: RunEventV1
    claim_token: str
    claim_deadline: datetime

    def reference(self) -> dict:
        value = self.event.to_wire()
        return {k: value[k] for k in ("eventId", "schemaVersion", "digest")} | {
            "claimToken": self.claim_token
        }

    def to_wire(self) -> dict:
        return {
            "event": self.event.to_wire(),
            "claimToken": self.claim_token,
            "claimDeadline": self.claim_deadline.isoformat().replace("+00:00", "Z"),
        }


class PostgresRunEventStore:
    def __init__(self, engine):
        self._engine = engine

    @staticmethod
    def persist(conn, event: RunEventV1, reservation_id: str) -> None:
        value = event.to_wire()
        tombstone = conn.execute(
            sa.select(schema.run_event_tombstones.c.digest).where(
                schema.run_event_tombstones.c.event_id == value["eventId"]
            )
        ).scalar_one_or_none()
        if tombstone is not None:
            if tombstone != value["digest"]:
                raise ValueError("event identity conflicts with acknowledged fact")
            return
        conn.execute(
            insert(schema.run_events)
            .values(
                event_id=value["eventId"],
                run_id=value["runId"],
                event_kind=value["eventKind"],
                state_version=value["stateVersion"],
                payload=value,
                digest=value["digest"],
                payload_bytes=len(canonical_json(value).encode()),
                reservation_id=reservation_id,
            )
            .on_conflict_do_nothing(index_elements=["event_id"])
        )
        stored = conn.execute(
            sa.select(schema.run_events.c.digest).where(
                schema.run_events.c.event_id == value["eventId"]
            )
        ).scalar_one()
        if stored != value["digest"]:
            raise ValueError("event identity conflicts with immutable fact")

    @staticmethod
    def persist_state(conn, event: RunEventV1) -> None:
        """Coalesce only an unclaimed successor under a per-run transaction lock.

        Call at admission or with guaranteed capacity; projector admission wiring
        must reserve its future state space before enabling state production.
        """
        from .capacity_accounting import reserve

        value = event.to_wire()
        if value["eventKind"] != "RUN_STATE":
            raise ValueError("state publication requires a RUN_STATE event")
        conn.execute(
            sa.text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
            {"key": "rqc.run-state.v1:" + value["runId"]},
        )
        events = schema.run_events
        rows = (
            conn.execute(
                sa.select(events)
                .where(events.c.run_id == value["runId"], events.c.event_kind == "RUN_STATE")
                .with_for_update()
            )
            .mappings()
            .all()
        )
        acknowledged_digest = conn.execute(
            sa.select(schema.run_event_tombstones.c.digest).where(
                schema.run_event_tombstones.c.event_id == value["eventId"]
            )
        ).scalar_one_or_none()
        if acknowledged_digest is not None:
            if acknowledged_digest != value["digest"]:
                raise ValueError("state identity conflicts with acknowledged fact")
            return
        if any(row["state_version"] > value["stateVersion"] for row in rows):
            return
        for row in rows:
            if row["state_version"] == value["stateVersion"]:
                if row["digest"] != value["digest"]:
                    raise ValueError("state version conflicts with immutable fact")
                return
        successor = next((row for row in rows if not row["claimed_once"]), None)
        if successor is not None:
            reservation_id = successor["reservation_id"]
            conn.execute(sa.delete(events).where(events.c.event_id == successor["event_id"]))
        else:
            if len(rows) >= 2:
                raise RuntimeError("run state two-slot invariant violated")
            reservation_id = reserve(conn, "run_state_delivery", value["eventId"]).reservation_id
        PostgresRunEventStore.persist(conn, event, reservation_id)

    def claim(self, *, limit: int = 20) -> tuple[ClaimedRunEvent, ...]:
        if type(limit) is not int or not 1 <= limit <= 20:
            raise ValueError("claim limit must be 1..20")
        events = schema.run_events
        earlier = events.alias("earlier_state")
        state_predecessor = sa.exists(
            sa.select(earlier.c.event_id).where(
                earlier.c.run_id == events.c.run_id,
                earlier.c.event_kind == "RUN_STATE",
                earlier.c.state_version < events.c.state_version,
            )
        )
        with self._engine.begin() as conn:
            conn.exec_driver_sql("SET LOCAL statement_timeout = '2000ms'")
            conn.exec_driver_sql("SET LOCAL lock_timeout = '500ms'")
            now = conn.execute(sa.select(sa.func.clock_timestamp())).scalar_one()
            rows = (
                conn.execute(
                    sa.select(events)
                    .where(
                        events.c.available_at <= now,
                        sa.or_(events.c.event_kind != "RUN_STATE", ~state_predecessor),
                        sa.or_(events.c.claim_until.is_(None), events.c.claim_until <= now),
                    )
                    .order_by(events.c.available_at, events.c.event_id)
                    .limit(limit)
                    .with_for_update(skip_locked=True)
                )
                .mappings()
                .all()
            )
            claimed = []
            total = 0
            for row in rows:
                token = str(uuid4())
                until = conn.execute(
                    sa.update(events)
                    .where(events.c.event_id == row["event_id"])
                    .values(
                        claim_token=token,
                        claimed_once=True,
                        claim_until=sa.func.clock_timestamp() + sa.text("interval '120 seconds'"),
                    )
                    .returning(events.c.claim_until)
                ).scalar_one()
                item = ClaimedRunEvent(RunEventV1.create(row["payload"]), token, until)
                size = len(canonical_json(item.to_wire()).encode())
                total += size
                if total > 384 * 1024:
                    raise RuntimeError("bounded event batch invariant violated")
                claimed.append(item)
            return tuple(claimed)

    @staticmethod
    def _matches(row, ref):
        return (
            ref.get("schemaVersion") == 1
            and type(ref.get("schemaVersion")) is int
            and row["claim_token"] == ref.get("claimToken")
            and row["digest"] == ref.get("digest")
        )

    def ack(self, ref: dict) -> bool:
        events = schema.run_events
        tombstones = schema.run_event_tombstones
        with self._engine.begin() as conn:
            conn.exec_driver_sql("SET LOCAL statement_timeout = '2000ms'")
            conn.exec_driver_sql("SET LOCAL lock_timeout = '500ms'")
            from .run_state_delivery import cleanup_channel, lock_channel

            observed = conn.execute(
                sa.select(events.c.run_id, events.c.event_kind).where(
                    events.c.event_id == ref.get("eventId")
                )
            ).one_or_none()
            channel = None
            if observed is not None and observed.event_kind == "RUN_STATE":
                channel = lock_channel(conn, observed.run_id)
            row = (
                conn.execute(
                    sa.select(events)
                    .where(events.c.event_id == ref.get("eventId"))
                    .with_for_update()
                )
                .mappings()
                .one_or_none()
            )
            if row is None:
                old = (
                    conn.execute(
                        sa.select(tombstones).where(tombstones.c.event_id == ref.get("eventId"))
                    )
                    .mappings()
                    .one_or_none()
                )
                return old is not None and self._matches(old, ref)
            now = conn.execute(sa.select(sa.func.clock_timestamp())).scalar_one()
            if (
                not self._matches(row, ref)
                or row["claim_until"] is None
                or row["claim_until"] <= now
            ):
                return False
            conn.execute(
                sa.insert(tombstones).values(
                    event_id=row["event_id"],
                    claim_token=row["claim_token"],
                    schema_version=1,
                    digest=row["digest"],
                )
            )
            conn.execute(sa.delete(events).where(events.c.event_id == row["event_id"]))
            if channel is None:
                release(conn, row["reservation_id"])
            else:
                cleanup_channel(conn, row["run_id"])
            return True

    def ack_batch(self, refs: list[dict] | tuple[dict, ...]) -> tuple[str, ...]:
        """Acknowledge up to 20 receipts in one connection without relaxing per-event fencing.

        Each reference keeps the exact token/digest/schema checks that `ack` applies.
        Only the references this call proves acknowledged are returned, so a caller
        must never treat an absent event id as acknowledged.
        """
        if len(refs) > 20:
            raise ValueError("at most 20 run events can be acknowledged at once")
        acknowledged: list[str] = []
        for ref in refs:
            if self.ack(ref):
                acknowledged.append(ref.get("eventId"))
        return tuple(acknowledged)

    def release(self, ref: dict, *, retry_after_seconds: int = 1) -> bool:
        if type(retry_after_seconds) is not int or not 1 <= retry_after_seconds <= 60:
            raise ValueError("retry delay must be 1..60 seconds")
        events = schema.run_events
        with self._engine.begin() as conn:
            conn.exec_driver_sql("SET LOCAL statement_timeout = '2000ms'")
            conn.exec_driver_sql("SET LOCAL lock_timeout = '500ms'")
            row = (
                conn.execute(
                    sa.select(events)
                    .where(events.c.event_id == ref.get("eventId"))
                    .with_for_update()
                )
                .mappings()
                .one_or_none()
            )
            now = conn.execute(sa.select(sa.func.clock_timestamp())).scalar_one()
            if (
                row is None
                or not self._matches(row, ref)
                or row["claim_until"] is None
                or row["claim_until"] <= now
            ):
                return False
            conn.execute(
                sa.update(events)
                .where(events.c.event_id == row["event_id"])
                .values(
                    claim_token=None,
                    claim_until=None,
                    available_at=sa.func.clock_timestamp()
                    + sa.func.make_interval(0, 0, 0, 0, 0, 0, retry_after_seconds),
                )
            )
            return True


def reserve_generation_receipt(conn, job_id: str, attempt: int):
    from .capacity_accounting import reserve

    return reserve(conn, "generation_delivery", f"{job_id}:{attempt}")


def persist_assessment_ready(conn, run_id: str, *, turn_no: int) -> RunEventV1 | None:
    """Deliver the immutable SSE chip using the existing outbox and capacity pool."""
    from .capacity_accounting import reserve

    # Serialize the existing check and reservation for concurrent publishers of a turn.
    run = (
        conn.execute(
            sa.select(schema.chapter_runs)
            .where(schema.chapter_runs.c.id == run_id)
            .with_for_update()
        )
        .mappings()
        .one_or_none()
    )
    if run is None:
        return None
    events = schema.run_events
    existing = conn.execute(
        sa.select(events.c.event_id)
        .where(
            events.c.run_id == run_id,
            events.c.event_kind == "ASSESSMENT_READY",
            events.c.payload["turnNo"].as_integer() == turn_no,
        )
        .limit(1)
    ).first()
    if existing is not None:
        return None
    event_id = "assessment:" + str(uuid5(NAMESPACE_URL, f"{run_id}:{turn_no}:ASSESSMENT_READY"))
    acknowledged = conn.execute(
        sa.select(schema.run_event_tombstones.c.event_id).where(
            schema.run_event_tombstones.c.event_id == event_id
        )
    ).first()
    if acknowledged is not None:
        return None
    chips = schema.generation_events
    jobs = schema.generation_jobs
    chip = (
        conn.execute(
            sa.select(chips, jobs.c.attempts)
            .join(jobs, jobs.c.job_id == chips.c.job_id)
            .where(
                chips.c.run_id == run_id,
                chips.c.turn_no == turn_no,
                chips.c.event_type == "assessment_ready",
            )
            .order_by(chips.c.event_id)
            .limit(1)
        )
        .mappings()
        .one_or_none()
    )
    if chip is None:
        return None
    event = RunEventV1.create(dict(
        eventId=event_id,
        eventKind="ASSESSMENT_READY",
        schemaVersion=1,
        ownerId=run["user_id"],
        runId=run_id,
        characterUid=str(run["character_uid"]),
        chapterUid=str(run["chapter_uid"]),
        stateVersion=int(
            run["control_version"] if run["control_version"] is not None else run["state_version"]
        ),
        committedAt=chip["created_at"].isoformat().replace("+00:00", "Z"),
        jobId=chip["job_id"],
        attempt=int(chip["attempts"]),
        turnNo=turn_no,
        affinity=chip["payload"]["affinity"],
    ))
    # Give the chip its own receipt reservation; ACK must not release the generation's.
    reservation = reserve(conn, "generation_delivery", event_id)
    PostgresRunEventStore.persist(conn, event, reservation.reservation_id)
    return event


def persist_generation_receipt(conn, terminal) -> RunEventV1 | None:
    attempt = int(terminal["payload"]["attempt"])
    reservation = conn.execute(
        sa.select(schema.capacity_reservations.c.reservation_id).where(
            schema.capacity_reservations.c.scope == "generation_delivery",
            schema.capacity_reservations.c.identity == f"{terminal['job_id']}:{attempt}",
        )
    ).scalar_one_or_none()
    if reservation is None:
        return None
    run = (
        conn.execute(
            sa.select(schema.chapter_runs).where(schema.chapter_runs.c.id == terminal["run_id"])
        )
        .mappings()
        .one()
    )
    job = (
        conn.execute(
            sa.select(schema.generation_jobs).where(
                schema.generation_jobs.c.job_id == terminal["job_id"]
            )
        )
        .mappings()
        .one()
    )
    if int(job["attempts"]) != attempt:
        raise ValueError("terminal attempt does not match current generation")
    ready = terminal["event_type"] == "output_ready"
    terminal_id = str(terminal["event_id"])
    value = dict(
        eventId=f"generation:{terminal_id}",
        eventKind="GENERATION_TERMINAL",
        schemaVersion=1,
        ownerId=run["user_id"],
        runId=run["id"],
        characterUid=str(run["character_uid"]),
        chapterUid=str(run["chapter_uid"]),
        stateVersion=int(
            run["control_version"] if run["control_version"] is not None else run["state_version"]
        ),
        committedAt=terminal["created_at"].isoformat().replace("+00:00", "Z"),
        jobId=job["job_id"],
        attempt=attempt,
        turnNo=int(job["turn_no"]),
        terminalEventId=terminal_id,
        outcome="READY" if ready else "FAILED",
        segmentCount=len(job["committed_segments"] or []),
        canonicalResultRef=None,
    )
    if ready or job["committed_turn_no"] is not None:
        value["canonicalResultRef"] = {
            k: value[k] for k in ("ownerId", "runId", "jobId", "attempt", "terminalEventId")
        }
    if not ready:
        value.update(
            errorCode=terminal["payload"]["errorCode"],
            retryable=bool(terminal["payload"]["retryable"]),
            committedTurnNo=job["committed_turn_no"],
        )
    event = RunEventV1.create(value)
    PostgresRunEventStore.persist(conn, event, reservation)
    return event
