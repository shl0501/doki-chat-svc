"""The Chat child rejects any capacity key it does not know.

A key emitted by capacity_environment() but missing from the fake provider's
allowlist aborts the fixture before the first request, so the two must agree.
"""

import pytest

from scripts.capacity.fake_provider import CAPACITY_KEYS
from scripts.capacity.profiles import load_profile
from scripts.capacity.runtime import capacity_environment


@pytest.mark.parametrize("worker", [False, True])
def test_chat_environment_keys_are_all_accepted_by_the_fixture(worker):
    profile = load_profile(
        "normal-1000-probe",
        workers=1,
    )
    profile.update(
        process_owned_generation=True,
        run_events=True,
        session_heads=True,
        execution_state=True,
    )
    emitted = set(capacity_environment(profile, worker=worker))
    assert emitted <= CAPACITY_KEYS, sorted(emitted - CAPACITY_KEYS)
