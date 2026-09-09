from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

import pytest

from relationship_quest_chat.adapters.storage.in_memory import InMemoryChapterRunRepository
from relationship_quest_chat.domain.turn_output import GenerationExecutionMode
from relationship_quest_chat.ports.chapter_run_repository import (
    AdmissionPolicy,
    AssessmentCapacityExceeded,
)
from tests.test_split_run_repository_contract import _created, _enqueue_turns


def start(repo, run, message="m"):
    return repo.start_generation_attempt(
        run,
        message,
        "hello",
        execution_mode=GenerationExecutionMode.INLINE,
        tts_client_id=None,
        lease_seconds=60,
    )


def configure(repo, *, mode="enforce", global_limit=2, member_limit=2, members=("member",)):
    return repo.configure_assessment_admission(
        AdmissionPolicy(
            mode=mode, global_limit=global_limit, member_limit=member_limit, enforce_members=members
        ),
        actor="test",
        reason="capacity verification",
        expected_version=0,
    )


def test_simultaneous_members_cannot_oversell_global_budget():
    repo = InMemoryChapterRunRepository()
    for i in range(8):
        _created(repo, f"r{i}", user_id=f"u{i}")
    configure(repo, members=tuple(f"u{i}" for i in range(8)))

    def attempt(i):
        try:
            start(repo, f"r{i}")
            return True
        except AssessmentCapacityExceeded:
            return False

    with ThreadPoolExecutor(max_workers=8) as pool:
        assert sum(pool.map(attempt, range(8))) == 2
    assert repo.assessment_admission_snapshot()["outstanding"] == 2


def test_failed_generation_releases_but_retry_reserves_new_attempt():
    repo = InMemoryChapterRunRepository()
    _created(repo, "r", user_id="member")
    configure(repo, global_limit=1, member_limit=1)
    first = start(repo, "r")
    repo.fail_generation(
        first.job.job_id,
        error_code="TIMEOUT",
        message="test failure",
        retryable=True,
        claim_attempt=1,
    )
    assert repo.assessment_admission_snapshot()["outstanding"] == 0
    second = start(repo, "r")
    assert second.job.attempts == 2
    assert repo.assessment_admission_snapshot()["outstanding"] == 1


def test_shadow_keeps_legacy_limit_and_enforced_cohort_can_pass_three():
    repo = InMemoryChapterRunRepository()
    _enqueue_turns(repo, "r", 3, user_id="member")
    configure(repo, global_limit=8, member_limit=8)
    start(repo, "r")
    assert repo.assessment_admission_snapshot()["outstanding"] == 4


def test_policy_change_uses_version_fencing():
    repo = InMemoryChapterRunRepository()
    configure(repo)
    with pytest.raises(ValueError, match="version"):
        configure(repo)


def test_policy_does_not_allow_empty_enforcement_cohort():
    with pytest.raises(ValueError):
        AdmissionPolicy(mode="enforce", global_limit=10, member_limit=3, enforce_members=())


def test_capacity_error_preserves_public_retry_contract():
    import asyncio

    from starlette.requests import Request

    from relationship_quest_chat.adapters.http.http_errors import HTTP_EXCEPTION_TABLE, _handler_for

    mapping = next(
        value for kind, value in HTTP_EXCEPTION_TABLE if kind is AssessmentCapacityExceeded
    )
    response = asyncio.run(
        _handler_for(mapping)(
            Request({"type": "http", "path": "/v1/runs/r/messages:stream"}),
            AssessmentCapacityExceeded("full"),
        )
    )
    assert response.status_code == 503
    assert response.headers["Retry-After"] == "1"
    import json

    assert json.loads(response.body)["detail"]["error"] == {
        "code": "ASSESSMENT_CAPACITY_EXCEEDED",
        "retryable": True,
        "message": "full",
    }


@pytest.mark.parametrize("value", [True, 1.5, 0, -1])
def test_policy_rejects_invalid_limits(value):
    with pytest.raises(ValueError):
        AdmissionPolicy(global_limit=value, member_limit=1)
