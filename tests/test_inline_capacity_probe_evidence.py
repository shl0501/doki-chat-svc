"""The probe must not convert partial connection counts into a capacity PASS."""

from scripts.probe_inline_sse_capacity import summarize


def sample(connections=25, owners=25):
    return dict(
        workload_sse=connections,
        client_accepted_open=connections,
        owner_active=owners,
        rss_peak_bytes=100,
        file_descriptors=30,
        cpu_one_core_percent=10,
        queued_bytes=0,
    )


def final():
    return dict(
        ready_workload=25,
        canonical_workload=25,
        owner_active=0,
        owner_tasks=0,
        capacity_active=0,
        queued_bytes=0,
    )


def test_peak_target_does_not_replace_sustained_actual_connections():
    report = summarize(25, [sample(), sample(24)], [], None, 0.1, final())
    assert report["result"] == "TARGET_NOT_SUSTAINED"
    assert report["peak_sse"] == 25
    assert report["sustained_sse_min"] == 24


def test_shared_generation_owners_cannot_claim_distinct_generation_target():
    assert (
        summarize(25, [sample(25, 1)], [], None, 0.1, final())["result"] == "TARGET_NOT_SUSTAINED"
    )


def test_resource_stop_and_missing_canonical_commit_never_pass():
    assert summarize(25, [sample()], [], "RSS", 0.1, final())["result"] == "RESOURCE_GUARD"
    state = final()
    state["canonical_workload"] = 24
    assert summarize(25, [sample()], [], None, 0.1, state)["result"] == "CANONICAL_FAILURE"


def test_sustained_connections_require_ownership_release():
    state = final()
    state["owner_tasks"] = 1
    assert summarize(25, [sample()], [], None, 0.1, state)["result"] == "OWNER_NOT_RELEASED"
    assert summarize(25, [sample()], [], None, 0.1, final())["result"] == "OBSERVED"
