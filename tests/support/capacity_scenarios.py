from __future__ import annotations

from scripts.assessment_capacity_probe import CapacityReport, run_probe


def verified_local_assessment_capacity(
    *, jobs: int, max_in_flight: int, timeout_seconds: float = 5.0
) -> CapacityReport:
    """Run the local long-first scenario and assert its scheduler guarantees."""

    report = run_probe(
        jobs=jobs,
        max_in_flight=max_in_flight,
        timeout_seconds=timeout_seconds,
    )
    assert report.provider_mode == "LOCAL_FAKE_EVENT_CONTROLLED"
    assert report.real_provider_calls == 0
    assert report.completed_jobs == jobs
    assert report.distinct_runs == jobs
    assert report.observed_provider_in_flight_peak == max_in_flight
    assert report.provider_bound_respected
    assert report.short_calls_started_before_long_release >= max_in_flight
    assert report.refill_observed_while_long_active
    assert report.passed
    return report


FAKE_PG_PORT = 1003


def fake_pg_dsn(database: str, *, user: str = "fixture", driver: str = "postgresql") -> str:
    """A syntactically valid DSN that no test ever connects to."""

    return f"{driver}://{user}@127.0.0.1:{FAKE_PG_PORT}/{database}"
