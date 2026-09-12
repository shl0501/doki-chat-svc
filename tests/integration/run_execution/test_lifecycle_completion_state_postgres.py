"""Completion snapshots must reuse durable state facts, including delivery races."""

import json
from dataclasses import replace

import pytest
import sqlalchemy as sa

from relationship_quest_chat.adapters.storage.postgres import lifecycle as lifecycle_module
from relationship_quest_chat.adapters.storage.postgres import schema
from relationship_quest_chat.adapters.storage.postgres.lifecycle import (
    LifecycleCommand,
    LifecycleCommandKind,
)
from relationship_quest_chat.adapters.storage.postgres.run_events import PostgresRunEventStore
from relationship_quest_chat.domain.relationship.models import RelationshipAxis
from tests.support.free_chat_ids import PARK_SERA_CHARACTER_UID, PARK_SERA_VIDEO_CALL_UID
from tests.support.free_chat_storage import free_chat_content, new_run
from tests.support.lifecycle_commands import close_command, finalize_command, lifecycle_store
from tests.support.run_scenarios import (
    commit_turn,
    created_run,
    new_contract_run,
    scenario_completed_pass,
    turn_assessment,
)

pytestmark = pytest.mark.pg


def _complete(lifecycle, repository, run_id):
    created_run(repository, run_id)
    lifecycle.accept(close_command("op-" + run_id, run_id))
    assert lifecycle.run_ready(limit=20).succeeded == 1


def _terminal_payload(engine, run_id):
    with engine.connect() as conn:
        return conn.scalar(
            sa.select(schema.run_events.c.payload)
            .where(schema.run_events.c.run_id == run_id)
            .order_by(schema.run_events.c.state_version.desc())
            .limit(1)
        )


@pytest.mark.parametrize("delivery", ["unclaimed", "claimed", "future_retry"])
def test_completion_copies_exact_terminal_fact_despite_event_delivery_state(pg_clean, delivery):
    lifecycle, repository = lifecycle_store(pg_clean)
    lifecycle._repository._run_events_enabled = True
    _complete(lifecycle, repository, "terminal")
    expected = _terminal_payload(pg_clean, "terminal")
    events = PostgresRunEventStore(pg_clean)
    if delivery != "unclaimed":
        (claimed,) = events.claim()
        if delivery == "future_retry":
            assert events.release(claimed.reference(), retry_after_seconds=60)
    with pg_clean.connect() as conn:
        before = conn.execute(sa.select(schema.run_events)).mappings().all()
        result = conn.execute(sa.select(schema.lifecycle_commands)).mappings().one()

    (completion,) = lifecycle.claim_completions(limit=20)

    assert getattr(completion, "run_state", None) == expected
    assert expected["status"] == "ABANDONED"
    assert completion.result == result["result_payload"]
    assert completion.result_version == result["result_version"] == 1
    assert completion.result_digest == result["result_digest"]
    with pg_clean.connect() as conn:
        assert conn.execute(sa.select(schema.run_events)).mappings().all() == before


def test_completion_selects_terminal_successor_beside_claimed_active_state(pg_clean):
    lifecycle, repository = lifecycle_store(pg_clean)
    lifecycle._repository._run_events_enabled = True
    created_run(repository, "two-slots")
    lifecycle.accept(close_command("op-two-slots", "two-slots"))
    events = PostgresRunEventStore(pg_clean)
    (active,) = events.claim()
    assert active.event.to_wire()["status"] == "ACTIVE"
    assert lifecycle.run_ready(limit=20).succeeded == 1
    expected = _terminal_payload(pg_clean, "two-slots")
    # The normal event lane cannot yet claim the successor.
    assert events.claim() == ()

    (completion,) = lifecycle.claim_completions(limit=20)

    assert getattr(completion, "run_state", None) == expected
    assert expected["eventId"] != active.event.to_wire()["eventId"]
    assert expected["status"] == "ABANDONED"


@pytest.mark.parametrize("events_enabled", [False, True])
def test_completion_omits_state_for_legacy_or_previously_acked_event(pg_clean, events_enabled):
    lifecycle, repository = lifecycle_store(pg_clean)
    lifecycle._repository._run_events_enabled = events_enabled
    _complete(lifecycle, repository, "omitted")
    if events_enabled:
        events = PostgresRunEventStore(pg_clean)
        (claimed,) = events.claim()
        assert events.ack(claimed.reference())

    (completion,) = lifecycle.claim_completions(limit=20)

    assert completion.run_state is None
    assert "runState" not in lifecycle_module._completion_body(completion)
    with pg_clean.connect() as conn:
        assert conn.scalar(sa.select(sa.func.count()).select_from(schema.run_events)) == 0


def test_completion_batch_byte_bound_includes_state_and_leaves_overflow_claimable(
    pg_clean, monkeypatch
):
    lifecycle, repository = lifecycle_store(pg_clean)
    lifecycle._repository._run_events_enabled = True
    for run_id in ("bounded-1", "bounded-2"):
        _complete(lifecycle, repository, run_id)
    # One envelope fits; two with state do not. Both legacy envelopes would fit.
    monkeypatch.setattr(lifecycle_module, "LIFECYCLE_MAX_CLAIM_BYTES", 2000)

    first = lifecycle.claim_completions(limit=20)

    assert len(first) == 1
    assert first[0].run_state == _terminal_payload(pg_clean, first[0].run_id)
    wire = {"completions": [lifecycle_module._completion_body(c) for c in first]}
    assert len(json.dumps(wire, ensure_ascii=False, separators=(",", ":")).encode()) <= 2000
    with pg_clean.connect() as conn:
        assert conn.scalar(sa.select(sa.func.count()).select_from(schema.lifecycle_commands).where(
            schema.lifecycle_commands.c.completion_claim_token.is_(None)
        )) == 1
    second = lifecycle.claim_completions(limit=20)
    assert len(second) == 1
    assert first[0].operation_id != second[0].operation_id


def test_unreturnable_completion_rolls_back_claim_transaction(pg_clean, monkeypatch):
    lifecycle, repository = lifecycle_store(pg_clean)
    lifecycle._repository._run_events_enabled = True
    _complete(lifecycle, repository, "rollback")
    monkeypatch.setattr(lifecycle_module, "LIFECYCLE_MAX_CLAIM_BYTES", 1)

    with pytest.raises(RuntimeError, match="transport bound"):
        lifecycle.claim_completions(limit=20)

    with pg_clean.connect() as conn:
        row = conn.execute(sa.select(schema.lifecycle_commands)).mappings().one()
    assert row["completion_claim_token"] is None
    assert row["completion_claim_until"] is None


@pytest.mark.parametrize("free", [False, True])
def test_closed_state_has_nullable_cutoff_while_result_counts_used_turns(pg_clean, free):
    lifecycle, repository = lifecycle_store(pg_clean)
    lifecycle._repository._run_events_enabled = True
    if free:
        repository = lifecycle._repository
        snapshot = new_run(
            repository, "close-cutoff", free_chat_content(repository), user_id="user_alice"
        )
        runtime = lifecycle._runtime
        version = repository.load_run("close-cutoff").state_version
        command = LifecycleCommand(
            operation_id="op-close-cutoff", run_id="close-cutoff", user_id="user_alice",
            character_uid=PARK_SERA_CHARACTER_UID, chapter_uid=PARK_SERA_VIDEO_CALL_UID,
            command_kind=LifecycleCommandKind.CLOSE_WITHOUT_SETTLEMENT,
            client_action_id="op-close-cutoff",
        )
    else:
        runtime, snapshot, version = created_run(repository, "close-cutoff")
        command = close_command("op-close-cutoff", "close-cutoff")
    commit_turn(
        repository, runtime, "close-cutoff", snapshot, version,
        user_message="hello", character_dialogue="hello", enqueue=False,
    )
    lifecycle.accept(command)
    assert lifecycle.run_ready(limit=20).succeeded == 1

    (completion,) = lifecycle.claim_completions(limit=20)

    assert completion.result["kind"] == "CLOSED"
    assert completion.run_state["status"] == ("COMPLETED" if free else "ABANDONED")
    assert completion.run_state["cutoffTurn"] is None
    assert completion.run_state["usedTurns"] == completion.result["cutoffTurn"] == 1


@pytest.mark.parametrize("claim_original", [False, True])
def test_abandonment_copies_later_persisted_assessment_without_changing_result(
    pg_clean, claim_original
):
    lifecycle, repository = lifecycle_store(pg_clean)
    lifecycle._repository._run_events_enabled = True
    runtime, snapshot, version = created_run(repository, "late-assessment")
    before, _ = commit_turn(
        repository, runtime, "late-assessment", snapshot, version,
        user_message="hello", character_dialogue="hello", enqueue=False,
    )
    # A legacy assessment can be computed before close and commit after it.
    assessed = runtime.submit_assessment(
        before, turn_no=1,
        assessment=turn_assessment(RelationshipAxis.TRUST, "RESPECTFUL_CURIOSITY"),
    )
    lifecycle.accept(close_command("op-late-assessment", "late-assessment"))
    assert lifecycle.run_ready(limit=20).succeeded == 1
    original = _terminal_payload(pg_clean, "late-assessment")
    if claim_original:
        (claimed,) = PostgresRunEventStore(pg_clean).claim()
        assert claimed.event.to_wire() == original
    repository.record_assessment("late-assessment", turn_no=1, before=before, after=assessed)
    latest = _terminal_payload(pg_clean, "late-assessment")

    (completion,) = lifecycle.claim_completions(limit=20)

    assert completion.run_state == latest
    assert completion.run_state["status"] == completion.result["status"] == "ABANDONED"
    assert completion.run_state["cutoffTurn"] is None
    assert completion.run_state["usedTurns"] == completion.result["cutoffTurn"] == 1
    assert completion.result["assessedThroughTurn"] == original["assessedThroughTurn"] == 0
    assert completion.run_state["assessedThroughTurn"] == 1
    assert latest["stateVersion"] > original["stateVersion"]


def test_previously_completed_proposal_keeps_extra_used_turn_in_exact_state(pg_clean):
    lifecycle, repository = lifecycle_store(pg_clean)
    lifecycle._repository._run_events_enabled = True
    repository.create_run(
        new_contract_run("legacy-proposal"),
        initial_snapshot=replace(scenario_completed_pass(), run_id="legacy-proposal"),
    )
    lifecycle.accept(finalize_command("op-legacy-proposal", "legacy-proposal"))
    assert lifecycle.run_ready(limit=20).succeeded == 1

    (completion,) = lifecycle.claim_completions(limit=20)

    assert completion.run_state == _terminal_payload(pg_clean, "legacy-proposal")
    assert completion.result["kind"] == "SETTLED"
    assert completion.run_state["usedTurns"] == completion.result["cutoffTurn"] + 1
