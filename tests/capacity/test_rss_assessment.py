"""Regression coverage for the declared local release-verification policy."""

import hashlib
import math
from copy import deepcopy

import pytest

from scripts.capacity.rss_assessment import assess_rss, build_memory_sidecar


def observations(values, *, roles=("chat",), duration=1800):
    warmup, width = (600, 1200) if duration >= 7200 else (300, 300)
    return [
        {
            "elapsed_seconds": warmup + index * width + second,
            "processes": {role: {"rss_kib": rss * 1024} for role in roles},
            "database": {
                "chat": {
                    "generation": [{"state": "READY", "count": index * width + second}],
                    "assessment": [{"state": "DONE", "count": index * width + second}],
                }
            },
        }
        for index, rss in enumerate(values)
        for second in range(0, width, 5)
    ]


def assess(rows=None, *, roles=("chat",), duration=1800, **kwargs):
    return assess_rss(
        observations([100] * 5) if rows is None else rows,
        roles,
        duration=duration,
        workload_start=0,
        **kwargs,
    )


def identity(name, comparison="c"):
    return {
        "run_id": name,
        "resources_sha256": hashlib.sha256(name.encode()).hexdigest(),
        "comparison_sha256": hashlib.sha256(comparison.encode()).hexdigest(),
    }


def reasons(report, field="warnings"):
    return {item["reason"] for item in report[field]}


def test_tiny_monotonic_rss_is_warning_and_preserves_unverified_status():
    report = assess(
        observations([100, 100.001, 100.002, 100.003, 100.004]),
        legacy_growth=[{"metric": "chat.rss_kib"}],
    )
    assert report["ok"] and report["memory_ok"]
    assert report["reproducibility"] == "unverified"
    assert reasons(report) == {"legacy_monotonic_rss_increase"}
    assert not report["heap_ownership_proven"]


def test_steady_80_percent_warning_does_not_invent_a_positive_slope():
    report = assess(observations([409.6] * 5))
    metric = report["metrics"]["chat"]
    assert report["ok"]
    assert "steady_rss_at_or_above_80_percent" in reasons(report)
    assert metric["slope_mib_per_hour"] == 0
    assert metric["hours_to_80_percent"] is None
    assert metric["projected_rss_mib"] == {"24": None, "72": None}


def test_one_percent_net_warning_is_budget_relative():
    report = assess(observations([100, 101.28, 102.56, 103.84, 105.12]))
    assert "net_drift_at_least_1_percent_of_budget" in reasons(report)
    assert report["metrics"]["chat"]["net_drift_mib"] == pytest.approx(5.12)


def test_72h_headroom_warning_without_24h_material_risk():
    report = assess(observations([140, 140.5, 141, 141.5, 142]))
    metric = report["metrics"]["chat"]
    assert metric["slope_mib_per_hour"] == pytest.approx(6)
    assert metric["hours_to_80_percent"] == pytest.approx((409.6 - 142) / 6)
    assert "projected_80_percent_headroom_within_72h" in reasons(report)
    assert not metric["headroom_24h_risk"]
    assert report["ok"]


def test_first_material_risk_is_provisional_not_a_stop_all_tests_gate():
    report = assess(observations([100, 110, 120, 130, 140]), run_identity=identity("one"))
    assert report["ok"] and report["metrics"]["chat"]["headroom_24h_risk"]
    assert "provisional_24h_risk_requires_independent_followup" in reasons(report)
    assert not report["release_blockers"]


def test_same_workload_independent_run_upgrades_material_risk_to_release_blocker():
    rows = observations([100, 110, 120, 130, 140])
    first = assess(rows, run_identity=identity("first"))
    second = assess(rows, run_identity=identity("second"), repeat_assessments=[first])
    assert not second["ok"]
    assert second["reproducibility"] == "reproduced"
    assert "reproduced_24h_headroom_risk" in reasons(second, "release_blockers")


@pytest.mark.parametrize(
    "change",
    ["same_run", "same_bytes", "other_workload", "instrumented", "bad_prior", "other_budget"],
)
def test_repeat_evidence_must_be_independent_valid_comparable_and_uninstrumented(change):
    rows = observations([100, 110, 120, 130, 140])
    first = assess(rows, run_identity=identity("first"))
    current = identity("second")
    if change == "same_run":
        current["run_id"] = "first"
    if change == "same_bytes":
        current["resources_sha256"] = first["run_identity"]["resources_sha256"]
    if change == "other_workload":
        current = identity("second", "different")
    if change == "instrumented":
        first["instrumented"] = True
    if change == "bad_prior":
        first["observations_valid"] = False
    if change == "other_budget":
        first["metrics"]["chat"]["budget_mib"] = 1024
    report = assess(rows, run_identity=current, repeat_assessments=[first])
    assert report["ok"] and report["reproducibility"] == "unverified"


def test_prior_nonfinite_rate_cannot_confirm_reproduction():
    rows = observations([100, 110, 120, 130, 140])
    first = assess(rows, run_identity=identity("first"))
    first["metrics"]["chat"]["slope_mib_per_hour"] = math.inf
    report = assess(rows, run_identity=identity("second"), repeat_assessments=[first])
    assert not report["observations_valid"] and not report["ok"]


def test_no_identity_never_claims_reproduction():
    first = assess(observations([100, 110, 120, 130, 140]))
    report = assess(observations([100, 110, 120, 130, 140]), repeat_assessments=[first])
    assert report["ok"] and report["reproducibility"] == "unverified"


def test_instrumented_observations_can_be_valid_but_cannot_qualify():
    report = assess(instrumented=True)
    assert report["observations_valid"] and report["memory_ok"]
    assert not report["qualification_eligible"] and not report["ok"]


def test_confirmed_unbounded_retention_blocks_below_the_absolute_limit():
    report = assess(known_unbounded_retention=True)
    assert report["observations_valid"] and not report["ok"]
    assert "externally_confirmed_unbounded_completed_object_retention" in reasons(
        report, "release_blockers"
    )
    # Missing metrics must not erase the independent known-defect assertion.
    assert assess([], known_unbounded_retention=True)["release_blockers"]


@pytest.mark.parametrize("when", [0, 1801])
def test_absolute_limit_covers_warmup_and_cleanup_not_only_steady_medians(when):
    rows = observations([100] * 5)
    extra = deepcopy(rows[0] if when == 0 else rows[-1])
    extra["elapsed_seconds"] = when
    extra["processes"]["chat"]["rss_kib"] = 513 * 1024
    rows = [extra, *rows] if when == 0 else [*rows, extra]
    report = assess(rows)
    assert not report["ok"]
    assert "absolute_process_rss_ceiling" in reasons(report, "release_blockers")


def test_absolute_ceiling_is_strictly_greater_not_equal():
    assert assess(observations([512] * 5))["memory_ok"]
    assert not assess(observations([512.001] * 5))["memory_ok"]


def test_fleet_limit_uses_simultaneous_totals_not_sum_of_individual_peaks():
    rows = observations([80, 10, 80, 10, 80], roles=("chat", "worker0"))
    for row in rows:
        row["processes"]["worker0"]["rss_kib"] = 90 * 1024 - row["processes"]["chat"]["rss_kib"]
    report = assess(rows, roles=("chat", "worker0"), fleet_budget_mib=100)
    assert report["ok"] and report["peaks"]["fleet_mib"] == 90
    blocked = assess(rows, roles=("chat", "worker0"), fleet_budget_mib=89)
    assert "absolute_fleet_rss_ceiling" in reasons(blocked, "release_blockers")


def test_robust_pairwise_slope_resists_one_window_spike():
    report = assess(observations([100, 100, 300, 100, 100]))
    assert report["metrics"]["chat"]["slope_mib_per_hour"] == 0
    assert report["metrics"]["chat"]["projected_rss_mib"]["24"] is None


def test_positive_robust_slope_with_negative_net_drift_does_not_project_growth():
    report = assess(observations([100, 0, 10, 20, 30]))
    metric = report["metrics"]["chat"]
    assert metric["slope_mib_per_hour"] > 0 and metric["net_drift_mib"] < 0
    assert not metric["positive_growth"] and metric["hours_to_80_percent"] is None


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), -1, True, "100"])
def test_invalid_rss_fails_closed_even_if_median_would_hide_it(bad):
    rows = observations([100] * 5)
    rows[1]["processes"]["chat"]["rss_kib"] = bad
    assert not assess(rows)["observations_valid"]


@pytest.mark.parametrize(
    "change",
    [
        "missing_role",
        "extra_role",
        "duplicate_time",
        "missing_group",
        "decreasing_count",
        "noninteger_count",
        "duplicate_state",
    ],
)
def test_missing_or_inconsistent_evidence_never_defaults_to_zero(change):
    rows = observations([100] * 5)
    if change == "missing_role":
        rows[10]["processes"].clear()
    if change == "extra_role":
        rows[10]["processes"]["extra"] = {"rss_kib": 1}
    if change == "duplicate_time":
        rows[10]["elapsed_seconds"] = rows[9]["elapsed_seconds"]
    if change == "missing_group":
        del rows[10]["database"]["chat"]["assessment"]
    if change == "decreasing_count":
        rows[10]["database"]["chat"]["generation"][0]["count"] = 0
    if change == "noninteger_count":
        rows[10]["database"]["chat"]["generation"][0]["count"] = 1.5
    if change == "duplicate_state":
        rows[10]["database"]["chat"]["generation"] *= 2
    report = assess(rows)
    assert not report["ok"] and not report["observations_valid"]


def test_missing_window_and_fewer_than_four_full_windows_fail_closed():
    assert not assess(observations([100] * 4))["ok"]
    assert not assess(observations([100] * 3))["ok"]


def test_two_hour_windows_use_existing_warmup_and_leave_tail_explicit():
    report = assess(observations([100] * 5, duration=7200), duration=7200)
    assert report["ok"]
    assert report["warmup_seconds"] == 600 and report["window_seconds"] == 1200
    assert report["expected_full_windows"] == 5 and report["uncompared_tail_seconds"] == 600


def test_short_run_is_explicit_and_still_checks_actual_ceiling_and_missing_data():
    row = observations([100])[0]
    row["elapsed_seconds"] = 0
    report = assess([row], duration=60)
    assert report["ok"] and not report["applicable"] and not report["metrics"]
    row["processes"]["chat"]["rss_kib"] = 513 * 1024
    assert not assess([row], duration=60)["ok"]
    assert not assess([], duration=60)["ok"]


def test_completion_association_uses_ready_done_and_labels_worker_fleet_exposure():
    rows = observations([100, 101, 102, 103, 104], roles=("worker0", "worker1"))
    report = assess(rows, roles=("worker0", "worker1"))
    for role in ("worker0", "worker1"):
        exposure = report["metrics"][role]["completed_job_association"]["assessment"]
        assert exposure["mib_per_1000_completed_jobs"] == pytest.approx(1000 / 300)
        assert exposure["source"] == "database.chat.assessment.DONE"
        assert "shared fleet" in exposure["scope"] and "not this process" in exposure["scope"]
        assert exposure["causal_retention_proof"] is False


def test_present_empty_completion_groups_are_zero_but_no_rate_is_fabricated():
    rows = observations([100] * 5)
    for row in rows:
        row["database"]["chat"] = {"generation": [], "assessment": []}
    report = assess(rows)
    assert report["ok"]
    association = report["metrics"]["chat"]["completed_job_association"]["generation"]
    assert association["completed_delta"] == 0
    assert not association["applicable"] and association["mib_per_1000_completed_jobs"] is None


def test_assessment_does_not_mutate_input_and_sidecar_hashes_exact_original_bytes():
    rows = observations([100] * 5)
    original = deepcopy(rows)
    result = assess(rows)
    assert rows == original
    report_bytes = b'{"passed":false,"sustained_trends":{"ok":false}}\n'
    sidecar = build_memory_sidecar(
        result,
        {"report.json": report_bytes},
        assessed_at="2026-09-09T00:00:00Z",
        rationale="User explicitly adopted versioned RSS criteria",
    )
    assert sidecar["inputs"]["report.json"]["sha256"] == hashlib.sha256(report_bytes).hexdigest()
    assert sidecar["original_report_rewritten"] is False
    assert "passed" not in sidecar and "memory only" in sidecar["scope"]
    assert report_bytes.endswith(b"false}}\n")
