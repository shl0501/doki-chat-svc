from scripts.capacity.trends import check_trends


def samples(values):
    return [
        {
            "elapsed_seconds": 300 + index * 300 + second,
            "processes": {"chat": {"rss_kib": rss, "cpu_percent": 4}},
            "database": {
                "chat": {
                    "counts": {
                        "outstanding_credits": backlog,
                        "assessment_cursor_gap": backlog,
                        "oldest_outstanding_credit_seconds": age,
                    }
                },
                "api": {"counts": {"oldest_due_finalization_seconds": 0}},
            },
        }
        for index, (rss, backlog, age) in enumerate(values)
        for second in range(0, 300, 5)
    ]


def check(rows, duration=1800):
    return check_trends(rows, ["chat"], duration=duration, workload_start=0)


def test_rising_memory_under_absolute_ceiling_is_not_a_soak_pass():
    report = check(samples([(100, 2, 1), (110, 2, 1), (120, 2, 1), (130, 2, 1), (140, 2, 1)]))
    assert not report["ok"]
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
    cleanup = {**warmup, "elapsed_seconds": 1801}
    assert check([warmup, *rows, cleanup])["ok"]


def test_short_run_explicitly_does_not_claim_soak_coverage():
    report = check([], duration=120)
    assert report["ok"]
    assert report["applicable"] is False
