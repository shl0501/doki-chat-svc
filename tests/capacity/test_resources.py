from scripts.capacity.resource_limits import check_resources


def sample():
    return {
        "processes": {"api": {"rss_kib": 100}, "chat": {"rss_kib": 100}},
        "database": {
            "api": {"database_activity": [{"count": 2}]},
            "chat": {
                "database_activity": [{"count": 4}],
                "counts": {"outstanding_credits": 5, "max_member_outstanding": 1},
            },
        },
    }


def profile():
    return {
        "process_rss_mib": 512,
        "fleet_rss_mib": 4096,
        "db_connection_budget": 80,
        "global_limit": 24,
        "member_limit": 4,
    }


def test_every_expected_process_and_database_counter_is_required():
    assert check_resources([sample()], ["api", "chat"], profile())["ok"]
    assert not check_resources([sample()], ["api", "chat", "worker0"], profile())["ok"]
    row = sample()
    del row["database"]["chat"]["counts"]["max_member_outstanding"]
    assert not check_resources([row], ["api", "chat"], profile())["ok"]


def test_sampled_memory_and_database_excess_fail():
    for field, value in [("outstanding_credits", 25), ("max_member_outstanding", 5)]:
        row = sample()
        row["database"]["chat"]["counts"][field] = value
        assert not check_resources([row], ["api", "chat"], profile())["ok"]
    row = sample()
    row["processes"]["api"]["rss_kib"] = 513 * 1024
    assert not check_resources([row], ["api", "chat"], profile())["ok"]
