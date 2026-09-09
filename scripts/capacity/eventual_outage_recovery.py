"""Opt-in observation after a failed end; never upgrades the original verdict."""

from __future__ import annotations

import asyncio
import time
from datetime import datetime


def validate_option(enabled, fault):
    if enabled and fault != "control-ack-db-outage":
        raise ValueError("eventual observation requires control-ack-db-outage")


def snapshot(runtime_path, original):
    from scripts.capacity.audit import _connection, _rows

    with _connection(runtime_path, "chat") as conn:
        rows = _rows(
            conn,
            """
            SELECT a.run_id,a.turn_no,a.status,a.claim_version,a.lease_expires_at,
                   c.generation_job_id,c.generation_attempt,c.state AS credit_state,
                   r.assessed_through_turn,clock_timestamp() AS observed_at
            FROM runtime.assessment_jobs a
            JOIN runtime.assessment_admission_credits c USING(run_id,turn_no)
            JOIN runtime.chapter_runs r ON r.id=a.run_id
            WHERE a.run_id=%s AND a.turn_no=%s
        """,
            (original["run_id"], original["turn_no"]),
        )
    if len(rows) != 1:
        raise ValueError("exact target assessment unavailable")
    row = rows[0]
    if (row["generation_job_id"], row["generation_attempt"]) != (
        original["job_id"],
        original["attempt"],
    ):
        raise ValueError("assessment generation identity changed")
    return row


def validate_claim(before):
    if not (
        before["status"] == "RUNNING"
        and before["claim_version"] > 0
        and before["lease_expires_at"] is not None
        and before["lease_expires_at"] > before["observed_at"]
        and before["credit_state"] == "ASSESSMENT"
    ):
        raise ValueError("NOT_EXERCISED: live assessment claim missing before outage")


def recovered(before, after):
    return (
        all(
            after.get(k) == before[k]
            for k in ("run_id", "turn_no", "generation_job_id", "generation_attempt")
        )
        and after["status"] == "DONE"
        and after["claim_version"] > before["claim_version"]
        and after["observed_at"] >= before["lease_expires_at"]
        and after["lease_expires_at"] is None
        and after["credit_state"] == "RELEASED"
        and after["assessed_through_turn"] >= before["turn_no"]
    )


def load_claim(path):
    import json

    value = json.loads(path.read_text())
    for key in ("lease_expires_at", "observed_at"):
        if value[key] is not None:
            value[key] = datetime.fromisoformat(value[key])
    validate_claim(value)
    return value


async def observe(*, errors, before, deadline, read, retry):
    initial_failure = dict(error_type="RuntimeError", code="end failed")
    if initial_failure not in errors:
        errors.append(initial_failure)
    validate_claim(before)
    if time.monotonic() >= deadline:
        raise TimeoutError("eventual recovery deadline exhausted")
    async with asyncio.timeout_at(deadline):
        while True:
            after = await read()
            if recovered(before, after):
                outcomes = await retry()
                if not outcomes or not all(outcomes):
                    raise RuntimeError("eventual end retry failed")
                return dict(
                    assessment_recovered=True,
                    retry_end_ok=True,
                    initial_end_failed=True,
                    before=before,
                    after=after,
                    final_audits_ok=False,
                )
            await asyncio.sleep(min(0.5, max(0, deadline - time.monotonic())))
