from scripts.capacity.acceptance import request_failures


def row(**overrides):
    return {
        "ok": False,
        "phase": "paced",
        "operation": "message",
        "status": 503,
        "code": "ASSESSMENT_CAPACITY_EXCEEDED",
        "retryable": True,
        "retry_after": "1",
        **overrides,
    }


def test_overload_only_accepts_explicit_retryable_admission_rejection():
    assert request_failures([row()], expected_overload=True)["expected_rejections"] == 1
    for invalid in [
        row(retryable=False),
        row(code="HTTP_503"),
        row(phase="recovery"),
        row(status=500),
        row(retry_after=None),
    ]:
        assert request_failures([invalid], expected_overload=True)["unexpected"]


def test_normal_workload_and_post_accept_failure_are_not_disguised_as_overload():
    assert request_failures([row()], expected_overload=False)["unexpected"]
    assert request_failures(
        [row(status=200, code="PROVIDER_CAPACITY_EXCEEDED")], expected_overload=True
    )["unexpected"]
