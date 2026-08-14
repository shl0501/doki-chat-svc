"""PostgreSQL-only generation persistence behavior."""

from __future__ import annotations

import pytest
import sqlalchemy as sa

from tests.test_split_run_repository_contract import _created, postgres_contract_repository

pytestmark = pytest.mark.pg


def test_generation_lease_recovery_uses_database_clock(pg_clean) -> None:
    """Catch lease recovery that relies on an individual worker's wall clock."""
    repository = postgres_contract_repository(pg_clean)
    _created(repository, "run_1")
    job = repository.enqueue_generation("run_1", "m_1", "hello")
    repository.claim_generation_jobs(batch=1, lease_seconds=300)

    with pg_clean.begin() as conn:
        conn.execute(
            sa.text(
                "UPDATE runtime.generation_jobs "
                "SET lease_expires_at = now() - interval '1 minute' "
                "WHERE job_id = :job_id"
            ),
            {"job_id": job.job_id},
        )

    assert repository.recover_expired_generation_leases() == 1
