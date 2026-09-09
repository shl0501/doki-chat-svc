"""Transaction-owned bounded reservations for durable delivery.

This is the delivery portion of C5; assessment/lifecycle conversion is separate.
No historical COUNT participates in admission. Policy reduction preserves debt.
"""

import hashlib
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
    rid = hashlib.sha256((scope + "\0" + identity).encode()).hexdigest()
    # Serialize this identity first, before taking the global policy row.
    inserted = conn.execute(
        insert(reservations)
        .values(
            reservation_id=rid,
            scope=scope,
            identity=identity,
            member_id=member_id,
            state="RESERVED",
            policy_version=1,
        )
        .on_conflict_do_nothing()
        .returning(reservations.c.reservation_id)
    ).scalar_one_or_none()
    if inserted is not None:
        version = conn.execute(
            sa.update(counters)
            .where(counters.c.scope == scope, counters.c.used < counters.c.hard_limit)
            .values(used=counters.c.used + 1)
            .returning(counters.c.version)
        ).scalar_one_or_none()
        if version is None:
            conn.execute(sa.delete(reservations).where(reservations.c.reservation_id == rid))
            raise CapacityFull(f"{scope} capacity exhausted")
        conn.execute(
            sa.update(reservations)
            .where(reservations.c.reservation_id == rid)
            .values(policy_version=version)
        )
    row = (
        conn.execute(sa.select(reservations).where(reservations.c.reservation_id == rid))
        .mappings()
        .one()
    )
    if row["member_id"] != member_id:
        raise ValueError("reservation identity belongs to another member")
    return Reservation(**dict(row))


def release(conn, reservation_id: str, expected_state: str = "RESERVED") -> bool:
    reservations = schema.capacity_reservations
    scope = conn.execute(
        sa.delete(reservations)
        .where(
            reservations.c.reservation_id == reservation_id, reservations.c.state == expected_state
        )
        .returning(reservations.c.scope)
    ).scalar_one_or_none()
    if scope is None:
        return False
    counters = schema.capacity_counters
    result = conn.execute(
        sa.update(counters)
        .where(counters.c.scope == scope, counters.c.used > 0)
        .values(used=counters.c.used - 1)
    )
    if result.rowcount != 1:
        raise RuntimeError("capacity counter invariant violated")
    return True
