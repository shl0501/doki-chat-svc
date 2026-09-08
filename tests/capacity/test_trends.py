from scripts.capacity.telemetry import MONOTONIC_FIELD
from scripts.capacity.trends import check_trends


def samples(values):
    return [
        {
            "elapsed_seconds": 300 + index * 300 + second,
            "processes": {"chat": {"rss_kib": rss, "cpu_percent": 4}},
            "database": {
                "chat": {
                    "generation": [{"state": "READY", "count": index * 300 + second}],
                    "assessment": [{"state": "DONE", "count": index * 300 + second}],
                    "counts": {
                        "outstanding_credits": backlog,
                        "assessment_cursor_gap": backlog,
                        "oldest_outstanding_credit_seconds": age,
                    },
                },
                "api": {"counts": {"oldest_due_finalization_seconds": 0}},
            },
        }
        for index, (rss, backlog, age) in enumerate(values)
        for second in range(0, 300, 5)
    ]


def check(rows, duration=1800):
    events = []
    for row in rows:
        timestamp = 1000 + row["elapsed_seconds"]
        for event, fields in (
            ("capacity.loop_lag", {"lagMs": 1}),
            ("db.pool_checkout", {"queueWaitMs": 1}),
            ("provider.admitted", {"queueWaitMs": 1}),
            ("capacity.wait", {"metric": "http_pool_wait_ms", "elapsedMs": 1}),
        ):
            events.append({"event": event, MONOTONIC_FIELD: timestamp, **fields})
    return check_trends(
        rows,
        ["chat"],
        duration=duration,
        workload_start=0,
        telemetry_events={"chat": events},
        workload_started_monotonic=1000,
    )


def test_tiny_rising_memory_warns_while_preserving_exact_legacy_failure():
    report = check(samples([(100, 2, 1), (110, 2, 1), (120, 2, 1), (130, 2, 1), (140, 2, 1)]))
    assert report["ok"]
    assert not report["legacy_v1"]["ok"]
    assert any(item["metric"] == "chat.rss_kib" for item in report["growth"])


def test_growing_queue_is_not_erased_by_eventual_cleanup():
    report = check(samples([(100, i, i) for i in [1, 2, 3, 4, 0]]))
    assert not report["ok"]
    assert any(item["metric"] == "outstanding_credits" for item in report["growth"])


def test_stable_windows_pass_but_missing_window_cannot_pass():
    rows = samples([(100, 2, 1)] * 5)
    assert check(rows)["ok"]
    assert not check(rows[:180])["ok"]


def test_warmup_and_cleanup_do_not_change_sustained_verdict():
    rows = samples([(100, 2, 1)] * 5)
    warmup = {
        **rows[0],
        "elapsed_seconds": 0,
        "processes": {"chat": {"rss_kib": 900, "cpu_percent": 90}},
    }
    cleanup = {**warmup, "elapsed_seconds": 1801, "database": rows[-1]["database"]}
    assert check([warmup, *rows, cleanup])["ok"]


def test_short_run_explicitly_does_not_claim_soak_coverage():
    report = check([], duration=120)
    assert not report["ok"]  # No RSS observations is not zero memory.
    assert report["legacy_v1"]["ok"]
    assert report["applicable"] is False


def test_resource_stability_without_time_window_signals_cannot_pass_soak():
    report = check_trends(samples([(100, 2, 1)] * 5), ["chat"], duration=1800, workload_start=0)
    assert not report["ok"]
    assert not report["telemetry"]["ok"]


def test_resource_and_telemetry_windows_share_boundaries():
    report = check(samples([(100, 2, 1)] * 5))
    assert report["ok"]
    for resource_window, timing_window in zip(
        report["windows"], report["telemetry"]["windows"], strict=True
    ):
        assert resource_window["start_seconds"] + 1000 == timing_window["start_monotonic"]


def test_exact_legacy_result_including_growth_is_retained():
    from scripts.capacity.trends import _check_trends_v1

    rows = samples([(100 + i, 2, 1) for i in range(5)])
    # No timing events: both legacy and combined remain failed for coverage.
    legacy = _check_trends_v1(rows, ["chat"], duration=1800, workload_start=0)
    combined = check_trends(rows, ["chat"], duration=1800, workload_start=0)
    assert combined["legacy_v1"] == legacy
    assert combined["growth"] == legacy["growth"]
    assert not combined["ok"]


def test_queue_failure_remains_strict_even_when_rss_only_warns():
    report = check(samples([(100 + i, i, i) for i in range(5)]))
    assert not report["ok"]
    assert report["rss_v2"]["ok"]
    assert all(not x["metric"].endswith(".rss_kib") for x in report["blocking_growth"])
    assert {x["metric"] for x in report["blocking_growth"]} >= {
        "outstanding_credits",
        "assessment_cursor_gap",
        "oldest_outstanding_credit_seconds",
    }


def test_malformed_input_does_not_invent_legacy_success():
    rows = samples([(100, 2, 1)] * 5)
    del rows[0]["elapsed_seconds"]
    report = check_trends(rows, ["chat"], duration=1800, workload_start=0)
    assert not report["ok"]
    assert report["legacy_v1"] is None and report["legacy_v1_error"] == "KeyError"
