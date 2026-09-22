"""Short run-first transactions for suggestion claims and fenced result writes."""

from __future__ import annotations

from dataclasses import asdict
from datetime import timedelta
from uuid import uuid4

import sqlalchemy as sa

from relationship_quest_chat.ports.reply_suggestion_repository import (
    ReplySuggestionClaim,
    ReplySuggestionNotFound,
    ReplySuggestionPins,
    ReplySuggestionRecord,
    ReplySuggestionStale,
    ReplySuggestionStatus,
    validate_lease_seconds,
    validate_reply_suggestion_replies,
)

from .schema import chapter_runs
from .schema import reply_suggestion_sets as sets


def _timeouts(conn):
    conn.execute(sa.text("SET LOCAL lock_timeout='100ms'"))
    conn.execute(sa.text("SET LOCAL statement_timeout='500ms'"))


def _now(conn):
    return conn.scalar(sa.select(sa.func.clock_timestamp()))


def _pins(row):
    return ReplySuggestionPins(
        **{
            key: row[key]
            for key in (
                "generation_profile_version_id",
                "prompt_version",
                "input_policy_version",
                "model_config_revision",
            )
        }
    )


def _claim(row):
    return ReplySuggestionClaim(
        **{
            key: row[key]
            for key in (
                "run_id",
                "set_id",
                "based_on_turn_no",
                "attempt",
                "claim_token",
                "response_digest",
                "input_digest",
                "lease_expires_at",
            )
        }
    )


def _record(row, context, now):
    status = ReplySuggestionStatus(row["status"])
    failure = row["failure_code"]
    if not context.eligible or context.response_digest != row["response_digest"]:
        status = ReplySuggestionStatus.STALE
        failure = context.stale_failure_code
    elif status is ReplySuggestionStatus.GENERATING and row["lease_expires_at"] <= now:
        status = ReplySuggestionStatus.UNAVAILABLE
        failure = "EXECUTION_LOST"
    return ReplySuggestionRecord(
        set_id=row["set_id"],
        run_id=row["run_id"],
        based_on_turn_no=row["based_on_turn_no"],
        status=status,
        attempt=row["attempt"],
        response_digest=row["response_digest"],
        input_digest=row["input_digest"],
        pins=_pins(row),
        suggestions=tuple(row["suggestions"]) if status is ReplySuggestionStatus.READY else (),
        failure_code=failure,
        created_at=row["created_at"],
        completed_at=row["completed_at"],
    )


class ReplySuggestionWrites:
    """Mixed into the bounded reader; `context_on` never opens a nested connection."""

    def read(self, *, run_id, user_id, based_on_turn_no):
        with self._engine.begin() as conn:
            _timeouts(conn)
            context = self.context_on(
                conn, run_id=run_id, user_id=user_id, based_on_turn_no=based_on_turn_no
            )
            row = (
                conn.execute(
                    sa.select(sets).where(
                        sets.c.run_id == run_id, sets.c.based_on_turn_no == based_on_turn_no
                    )
                )
                .mappings()
                .first()
            )
            return None if row is None else _record(row, context, _now(conn))

    def _lock_run(self, conn, run_id, user_id=None):
        query = sa.select(chapter_runs.c.user_id).where(chapter_runs.c.id == run_id)
        if user_id is not None:
            query = query.where(chapter_runs.c.user_id == user_id)
        owner = conn.scalar(query.with_for_update())
        if owner is None:
            raise ReplySuggestionNotFound("run not found")
        return owner

    def claim(self, *, context, pins, input_digest, lease_seconds):
        lease_seconds = validate_lease_seconds(lease_seconds)
        with self._engine.begin() as conn:
            _timeouts(conn)
            self._lock_run(conn, context.run_id, context.user_id)
            current = self.context_on(
                conn,
                run_id=context.run_id,
                user_id=context.user_id,
                based_on_turn_no=context.based_on_turn_no,
            )
            if not current.eligible or current.response_digest != context.response_digest:
                raise ReplySuggestionStale(
                    "basis no longer eligible", failure_code=current.stale_failure_code
                )
            if (
                pins.generation_profile_version_id
                != current.content_ref.generation_profile_version_id
            ):
                raise ValueError("profile pin differs from run")
            row = (
                conn.execute(
                    sa.select(sets)
                    .where(
                        sets.c.run_id == context.run_id,
                        sets.c.based_on_turn_no == context.based_on_turn_no,
                    )
                    .with_for_update()
                )
                .mappings()
                .first()
            )
            now = _now(conn)
            if row is not None:
                if row["status"] != "GENERATING" or row["lease_expires_at"] > now:
                    return _record(row, current, now)
                if row["attempt"] >= 2 or row["input_digest"] != input_digest or _pins(row) != pins:
                    row = (
                        conn.execute(
                            sa.update(sets)
                            .where(sets.c.set_id == row["set_id"])
                            .values(
                                status="UNAVAILABLE",
                                failure_code="EXECUTION_LOST",
                                completed_at=now,
                            )
                            .returning(sets)
                        )
                        .mappings()
                        .one()
                    )
                    return _record(row, current, now)
                row = (
                    conn.execute(
                        sa.update(sets)
                        .where(sets.c.set_id == row["set_id"])
                        .values(
                            attempt=row["attempt"] + 1,
                            claim_token=uuid4().hex,
                            lease_expires_at=now + timedelta(seconds=lease_seconds),
                            result_deadline=now + timedelta(seconds=3),
                        )
                        .returning(sets)
                    )
                    .mappings()
                    .one()
                )
            else:
                values = dict(
                    set_id=str(uuid4()),
                    run_id=context.run_id,
                    based_on_turn_no=context.based_on_turn_no,
                    status="GENERATING",
                    attempt=1,
                    claim_token=uuid4().hex,
                    response_digest=context.response_digest,
                    input_digest=input_digest,
                    lease_expires_at=now + timedelta(seconds=lease_seconds),
                    result_deadline=now + timedelta(seconds=3),
                    created_at=now,
                    **asdict(pins),
                )
                # Validate before issuing even a transactional insert.
                _claim(values)
                row = (
                    conn.execute(sa.insert(sets).values(**values).returning(sets)).mappings().one()
                )
            return _claim(row)

    def _terminal(self, claim, *, replies=None, failure_code=None):
        with self._engine.begin() as conn:
            _timeouts(conn)
            owner = self._lock_run(conn, claim.run_id)
            context = self.context_on(
                conn, run_id=claim.run_id, user_id=owner, based_on_turn_no=claim.based_on_turn_no
            )
            row = (
                conn.execute(
                    sa.select(sets)
                    .where(
                        sets.c.set_id == claim.set_id,
                        sets.c.run_id == claim.run_id,
                        sets.c.based_on_turn_no == claim.based_on_turn_no,
                    )
                    .with_for_update()
                )
                .mappings()
                .first()
            )
            if (
                row is None
                or row["status"] != "GENERATING"
                or any(
                    (
                        row["claim_token"] != claim.claim_token,
                        row["attempt"] != claim.attempt,
                        row["input_digest"] != claim.input_digest,
                        row["response_digest"] != claim.response_digest,
                    )
                )
            ):
                return False
            now = _now(conn)
            if not context.eligible or context.response_digest != row["response_digest"]:
                status = "STALE"
                failure_code = context.stale_failure_code
            elif row["lease_expires_at"] <= now:
                return False
            elif replies is not None and row["result_deadline"] <= now:
                status = "UNAVAILABLE"
                failure_code = "TIMEOUT"
            else:
                status = "READY" if replies is not None else "UNAVAILABLE"
            conn.execute(
                sa.update(sets)
                .where(sets.c.set_id == claim.set_id)
                .values(
                    status=status,
                    failure_code=failure_code,
                    suggestions=list(replies) if status == "READY" else [],
                    completed_at=now,
                )
            )
            return status == "READY" if replies is not None else status == "UNAVAILABLE"

    def finish(self, *, claim, replies):
        validate_reply_suggestion_replies(replies)
        return self._terminal(claim, replies=replies)

    def fail(self, *, claim, failure_code):
        return self._terminal(claim, failure_code=failure_code)
