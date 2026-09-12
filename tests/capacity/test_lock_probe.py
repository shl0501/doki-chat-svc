"""Barrier-controlled lock reproduction. Real PostgreSQL only; skip is not a pass."""

import os

import pytest

from scripts.capacity.db_timing import lock_probe, observe_blocked_session

DSN = os.environ.get("RQC_LOCK_PROBE_DSN")
pytestmark = pytest.mark.pg


class StubConnection:
    """Returns one fixed row so the projection can be checked without a server."""

    def __init__(self, row):
        self.row = row
        self.statements = []

    def execute(self, sql, params=None):
        self.statements.append(sql)
        return self

    def fetchone(self):
        return self.row


def test_observation_projects_lock_identity_and_never_statement_text():
    stub = StubConnection(
        ("active", "Lock", "transactionid", 1, "transactionid", None, "ShareLock", 0.31)
    )
    evidence = observe_blocked_session(stub, 4242)
    assert evidence["wait_event_type"] == "Lock"
    assert evidence["blocker_count"] == 1
    assert evidence["awaited_modes"] == "ShareLock"
    assert evidence["blocker_transaction_age_seconds"] == 0.31
    assert "query" not in evidence and "a.query" not in stub.statements[0]


def test_missing_backend_reports_nothing_rather_than_an_empty_sample():
    assert observe_blocked_session(StubConnection(None), 4242) is None


@pytest.mark.skipif(not DSN, reason="RQC_LOCK_PROBE_DSN is unset")
@pytest.mark.parametrize("mode", ["row", "advisory"])
def test_same_key_blocks_and_different_keys_do_not(mode):
    same = lock_probe(DSN, mode=mode, same_key=True, lock_timeout_seconds=1.0)
    other = lock_probe(DSN, mode=mode, same_key=False, lock_timeout_seconds=1.0)
    assert same["blocked"] is True and same["blocker_failures"] == []
    assert same["waiter_evidence"]["wait_event_type"] == "Lock"
    assert same["waiter_evidence"]["blocker_count"] == 1
    assert same["waiter_evidence"]["blocker_transaction_age_seconds"] > 0
    assert other["blocked"] is False and other["waiter_evidence"]["blocker_count"] == 0
