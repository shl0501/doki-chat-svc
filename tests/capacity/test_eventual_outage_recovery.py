import asyncio
from datetime import UTC, datetime, timedelta

import pytest


def functions():
    from scripts.capacity import eventual_outage_recovery as m

    return m


def claim():
    now = datetime.now(UTC)
    return dict(
        run_id="r",
        turn_no=1,
        generation_job_id="j",
        generation_attempt=2,
        status="RUNNING",
        claim_version=1,
        lease_expires_at=now + timedelta(seconds=1),
        observed_at=now,
        credit_state="ASSESSMENT",
        assessed_through_turn=0,
    )


def test_option_only_valid_for_database_outage():
    m = functions()
    m.validate_option(False, None)
    m.validate_option(True, "control-ack-db-outage")
    with pytest.raises(ValueError):
        m.validate_option(True, "control-after-apply-kill")


def test_done_requires_natural_expiry_new_claim_exact_identity_credit_and_projection():
    m = functions()
    before = claim()
    after = before | dict(
        status="DONE",
        claim_version=2,
        lease_expires_at=None,
        observed_at=before["lease_expires_at"] + timedelta(seconds=1),
        credit_state="RELEASED",
        assessed_through_turn=1,
    )
    assert m.recovered(before, after)
    for changed in [
        dict(generation_attempt=3),
        dict(claim_version=1),
        dict(credit_state="ASSESSMENT"),
        dict(assessed_through_turn=0),
        dict(observed_at=before["observed_at"]),
    ]:
        assert not m.recovered(before, after | changed)


def test_deadline_rejects_without_retry_and_preserves_initial_failure():
    m = functions()

    async def run():
        errors = []

        async def read():
            raise AssertionError("expired observation must not query")

        async def retry():
            raise AssertionError("expired observation must not retry")

        with pytest.raises(TimeoutError):
            await m.observe(errors=errors, before=claim(), deadline=0, read=read, retry=retry)
        assert errors == [{"error_type": "RuntimeError", "code": "end failed"}]

    asyncio.run(run())


def test_eventual_success_does_not_clear_failure_or_retry_before_recovery():
    m = functions()

    async def run():
        before = claim()
        errors = []
        done = before | dict(
            status="DONE",
            claim_version=2,
            lease_expires_at=None,
            observed_at=before["lease_expires_at"] + timedelta(seconds=1),
            credit_state="RELEASED",
            assessed_through_turn=1,
        )

        async def read():
            return done

        async def retry():
            return [True]

        proof = await m.observe(
            errors=errors,
            before=before,
            deadline=asyncio.get_running_loop().time() + 1,
            read=read,
            retry=retry,
        )
        assert proof["assessment_recovered"] and proof["retry_end_ok"]
        assert errors == [{"error_type": "RuntimeError", "code": "end failed"}]

    asyncio.run(run())


def test_inflight_wait_uses_shared_deadline_and_never_retries_unfinished_assessment():
    m = functions()

    async def run():
        errors = []

        async def read():
            await asyncio.Event().wait()

        async def retry():
            raise AssertionError("unfinished assessment cannot retry end")

        with pytest.raises(TimeoutError):
            await m.observe(
                errors=errors,
                before=claim(),
                deadline=asyncio.get_running_loop().time() + 0.01,
                read=read,
                retry=retry,
            )
        assert errors == [{"error_type": "RuntimeError", "code": "end failed"}]

    asyncio.run(run())


def test_finished_before_outage_is_not_a_reclaimed_assessment():
    m = functions()
    with pytest.raises(ValueError):
        m.validate_claim(claim() | dict(status="DONE", lease_expires_at=None))
