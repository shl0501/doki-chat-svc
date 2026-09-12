"""Acceptance coverage for the standalone end-path probe."""

import pytest

from scripts.capacity.lifecycle_end_probe import profile_for


def test_probe_stays_on_a_standalone_api_and_chat_pair():
    profile = profile_for(users=50, rate=1.0, duration=10)
    assert "api_http_replicas" not in profile
    assert "chat_replicas" not in profile
    assert profile["users"] == profile["active_users"] == 50
    assert profile["workload"] == "end_throughput"


def test_probe_rejects_unbounded_parameters():
    for kwargs in (
        {"users": 0},
        {"users": 1001},
        {"rate": 0},
        {"rate": 21},
        {"duration": 4},
        {"duration": 121},
    ):
        with pytest.raises(ValueError):
            profile_for(**kwargs)
