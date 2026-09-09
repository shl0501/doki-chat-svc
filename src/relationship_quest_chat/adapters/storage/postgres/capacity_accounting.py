"""Transaction-owned bounded reservations for durable delivery.

This is the delivery portion of C5; assessment/lifecycle conversion is separate.
No historical COUNT participates in admission. Policy reduction preserves debt.
"""

from dataclasses import dataclass

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert

from . import schema


class CapacityFull(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class Reservation:
    reservation_id: str
    scope: str
    identity: str
    state: str
    policy_version: int
    member_id: str | None = None


def reserve(conn, scope: str, identity: str, member_id: str | None = None) -> Reservation:
    counters = schema.capacity_counters
    reservations = schema.capacity_reservations
    if scope in {"generation_delivery", "run_state_delivery"}:
        conn.execute(
            insert(counters).values(scope=scope, hard_limit=10000).on_conflict_do_nothing()
        )
    rid = conn.scalar(
        sa.text("SELECT runtime.reserve_capacity(:scope,:identity,:member,false)"),
        {"scope": scope, "identity": identity, "member": member_id},
    )
    if rid is None:
        raise CapacityFull(f"{scope} capacity exhausted")
    row = (
        conn.execute(sa.select(reservations).where(reservations.c.reservation_id == rid))
        .mappings()
        .one()
    )
    return Reservation(**dict(row))


def release(conn, reservation_id: str, expected_state: str = "RESERVED") -> bool:
    return bool(
        conn.scalar(
            sa.text("SELECT runtime.release_capacity(:identity,:state)"),
            {"identity": reservation_id, "state": expected_state},
        )
    )


def backfill_lifecycle(engine, *, batch: int = 100) -> int:
    """Restartable bounded cutover; debt preserves every previously accepted command."""
    if not 1 <= batch <= 1000:
        raise ValueError("batch must be 1..1000")
    with engine.begin() as conn:
        conn.exec_driver_sql("SET LOCAL lock_timeout='500ms'")
        conn.exec_driver_sql("SET LOCAL statement_timeout='2s'")
        return int(
            conn.scalar(
                sa.text("SELECT runtime.backfill_lifecycle_capacity(:batch)"), {"batch": batch}
            )
        )
