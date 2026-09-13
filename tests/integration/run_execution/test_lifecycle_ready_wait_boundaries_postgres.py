"""R00 instrumentation contract: what a durable ready wait leaves behind.

These are deterministic structural reproductions against real PostgreSQL, not
performance measurements. Nothing here waits on a duration.

The final whole-branch review found that a wait nobody re-claimed produced no
evidence at all, and that a wait which was re-claimed overlapped the execution
spans on both sides of it. This file fixes those two claims in place.
"""

from __future__ import annotations

import json

import pytest

from relationship_quest_chat.operations import command_stages
from tests.support.lifecycle_commands import finalize_command, lifecycle_store
from tests.support.run_scenarios import commit_turn, created_run

pytestmark = pytest.mark.pg


def _one_ready_run(pg_clean):
    """One run with one ready command, so a re-claim is never ambiguous."""
    lifecycle, repository = lifecycle_store(pg_clean)
    created_run(repository, "wait-bound-run", user_id="user_alice")
    lifecycle.accept(
        finalize_command("wait-bound-op", "wait-bound-run", user_id="user_alice")
    )
    return lifecycle


def _closed(rows, phase):
    return [r for r in rows if r["event"] == "command_stage" and r.get("phase") == phase]


def test_a_pending_assessment_wait_leaves_an_identifiable_open_record(pg_clean):
    """A wait nobody has re-claimed yet must still be visible as a wait.

    It used to be remembered in memory only and published retrospectively, when
    and if the same process claimed the command again. A shutdown, restart or
    tracker eviction before that produced neither a sample nor a missing entry:
    this exact scenario recorded zero rows for a real pending wait.
    """
    lifecycle, repository = lifecycle_store(pg_clean)
    runtime, snapshot, version = created_run(repository, "wait-open-run")
    commit_turn(
        repository, runtime, "wait-open-run", snapshot, version,
        user_message="오늘 만나서 반가워요.",
        character_dialogue="저도요, 천천히 이야기해봐요.",
        client_message_id="wait-open-cm-1", enqueue=False,
    )
    lifecycle.accept(finalize_command("wait-open-op", "wait-open-run"))

    command_stages.reset()
    try:
        progress = lifecycle.run_one_ready()
        rows = [json.loads(json.dumps(row)) for row in command_stages.drain()]
        pending = command_stages.pending_ready_waits()
    finally:
        command_stages.reset()

    assert progress.claimed == 1 and progress.waiting == 1
    assert pending == 1
    ready = [row for row in rows if row.get("phase") == "ready_wait"]
    assert [row["event"] for row in ready] == ["command_stage_open"]
    assert ready[0]["reason"] == "assessment"
    assert ready[0]["operation_id"] == "wait-open-op"
    # The wait belongs to no attempt; whichever claim ends it adopts it.
    assert ready[0]["attempt"] is None
    # It begins only once the execution that put it back into waiting has closed.
    run = _closed(rows, "execution_run")[0]
    assert ready[0]["started_ns"] >= run["ended_ns"]
    # There is no terminal record at all, which is what makes the reducer report
    # a missing end rather than a sample. tests/capacity covers that reduction.
    assert not [row for row in rows if row["event"] == "command_stage"
                and row.get("phase") == "ready_wait"]


def test_a_wait_closes_where_the_claim_took_it_not_where_the_sink_was_called(pg_clean):
    """The wait must not extend past the claim span or into the next execution."""
    lifecycle = _one_ready_run(pg_clean)
    original = lifecycle._run_claim

    def failing(claim, **kwargs):
        raise RuntimeError("execution failed, so this command goes back to waiting")

    command_stages.reset()
    try:
        lifecycle._run_claim = failing
        first = lifecycle.run_one_ready()
        lifecycle._run_claim = original
        second = lifecycle.run_one_ready()
        rows = [json.loads(json.dumps(row)) for row in command_stages.drain()]
    finally:
        lifecycle._run_claim = original
        command_stages.reset()

    assert first.claimed == 1 and second.claimed == 1
    opens = [
        row for row in rows
        if row["event"] == "command_stage_open" and row.get("phase") == "ready_wait"
    ]
    closes = _closed(rows, "ready_wait")
    runs, claims = _closed(rows, "execution_run"), _closed(rows, "execution_claim")
    assert len(opens) == 1 and len(closes) == 1
    assert opens[0]["reason"] == "retry_due" and opens[0]["operation_id"] == "wait-bound-op"
    assert opens[0]["attempt"] is None and closes[0]["attempt"] == runs[1]["attempt"]
    assert closes[0]["started_ns"] == opens[0]["started_ns"]
    # The wait ends where the row was actually claimed: inside the claim that
    # took it, and before the execution that followed.
    assert closes[0]["ended_ns"] <= claims[1]["ended_ns"]
    assert closes[0]["ended_ns"] <= runs[1]["started_ns"]


def test_a_pass_publishes_the_command_its_queue_wait_produced(pg_clean):
    """Queue and claim records carry the pass id, and the pass names its command."""
    lifecycle = _one_ready_run(pg_clean)
    command_stages.reset()
    try:
        progress = lifecycle.run_one_ready(pass_id="pass-claiming")
        empty = lifecycle.run_one_ready(pass_id="pass-empty")
        rows = [json.loads(json.dumps(row)) for row in command_stages.drain()]
    finally:
        command_stages.reset()

    assert progress.claimed == 1 and empty.claimed == 0
    claims = _closed(rows, "execution_claim")
    assert [claim["pass_id"] for claim in claims] == ["pass-claiming", "pass-empty"]
    # The claim span opens before any row is known, so its identity is null there.
    opened = [
        r for r in rows
        if r["event"] == "command_stage_open" and r.get("phase") == "execution_claim"
    ]
    assert all(row["operation_id"] is None for row in opened)
    passes = [r for r in rows if r["event"] == "command_stage_pass"]
    assert [(p["pass_id"], p["claimed"], p["operation_id"]) for p in passes] == [
        ("pass-claiming", 1, "wait-bound-op"),
        # An empty scan still spent a slot and stays visible as one.
        ("pass-empty", 0, None),
    ]
    assert _closed(rows, "execution_run")[0]["pass_id"] == "pass-claiming"
