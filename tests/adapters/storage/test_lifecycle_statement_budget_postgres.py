"""How many statements one finalize costs. The number only goes down."""

from __future__ import annotations

import pytest
import sqlalchemy as sa

from relationship_quest_chat.adapters.storage.postgres.lifecycle import LifecycleCommandState
from relationship_quest_chat.adapters.storage.postgres.run_state_delivery import register_producer
from tests.support.lifecycle_commands import finalize_command, lifecycle_store
from tests.support.run_scenarios import created_run
from tests.support.statement_counter import count_statements

pytestmark = pytest.mark.pg

# R05 measured 57 after the content cache. Each task that lowers the real cost
# lowers this number in the same commit, so a regression cannot hide.
STATEMENT_BUDGET = 44


def _ready_runs(pg_clean, names):
    lifecycle, repository = lifecycle_store(pg_clean)
    with pg_clean.begin() as conn:
        conn.execute(sa.text(
            "INSERT INTO runtime.capacity_counters(scope,hard_limit) "
            "VALUES('lifecycle',10000),('run_state_delivery',10000) ON CONFLICT DO NOTHING"
        ))
    for name in names:
        created_run(repository, name, user_id=f"user_{name}")
        # Production runs have a channel from their opening; create it here so the
        # counted transaction is the finalize alone.
        with pg_clean.begin() as conn:
            register_producer(conn, name, "generation:seed", kind="generation", enable=True)
    return lifecycle


def test_a_ready_finalize_stays_within_the_statement_budget(pg_clean):
    lifecycle = _ready_runs(pg_clean, ["budget-warm", "budget-run"])
    # The first call fills the content cache; the budget is for the steady state.
    lifecycle.accept_and_execute(
        finalize_command("budget-warm-op", "budget-warm", user_id="user_budget-warm")
    )

    with count_statements(pg_clean) as counted:
        acceptance = lifecycle.accept_and_execute(
            finalize_command("budget-op", "budget-run", user_id="user_budget-run")
        )

    assert acceptance.status.state is LifecycleCommandState.SUCCEEDED
    assert counted.total <= STATEMENT_BUDGET, counted.by_verb
