from __future__ import annotations

import json
import logging
import threading
from uuid import UUID

import pytest
import sqlalchemy as sa

import relationship_quest_chat.adapters.storage.postgres.lifecycle as lifecycle_module
from relationship_quest_chat.adapters.storage.postgres.lifecycle import (
    LifecycleAck,
    LifecycleAdmissionDisabled,
    LifecycleBacklogFull,
    LifecycleCommand,
    LifecycleCommandConflict,
    LifecycleCommandKind,
    LifecycleCommandState,
)
from relationship_quest_chat.application.chapter_runtime import ChapterRuntime
from relationship_quest_chat.assessment_worker.projector import project_assessment_results
from relationship_quest_chat.domain.chapter.models import ChapterStatus
from relationship_quest_chat.domain.relationship.models import RelationshipAxis
from relationship_quest_chat.domain.turn_output import GenerationExecutionMode, TextSegment
from relationship_quest_chat.operations import command_stages
from relationship_quest_chat.ports.chapter_run_repository import GenerationInProgress
from tests.support.assessment_results import stored_result_for_turn
from tests.support.free_chat_ids import PARK_SERA_CHARACTER_UID, PARK_SERA_VIDEO_CALL_UID
from tests.support.free_chat_storage import free_chat_content, new_run
from tests.support.lifecycle_commands import (
    close_command,
    finalize_command,
    lifecycle_store,
)
from tests.support.run_scenarios import (
    CHARACTER_UID,
    commit_turn,
    created_run,
    turn_assessment,
)

pytestmark = pytest.mark.pg


def _operational_payloads(caplog: pytest.LogCaptureFixture) -> list[dict[str, object]]:
    payloads = []
    for record in caplog.records:
        try:
            payload = json.loads(record.message)
        except json.JSONDecodeError:
            continue
        if isinstance(payload, dict) and "event" in payload:
            payloads.append(payload)
    return payloads


def test_finalize_command_waits_for_contiguous_assessment_then_claims_and_acks(pg_clean):
    """Catch completing a lifecycle command from raw/unprojected or missing assessment state."""

    lifecycle, repository = lifecycle_store(pg_clean)
    runtime, snapshot, version = created_run(repository, "life-run")
    snapshot, version = commit_turn(
        repository,
        runtime,
        "life-run",
        snapshot,
        version,
        user_message="오늘 만나서 반가워요.",
        character_dialogue="저도요, 천천히 이야기해봐요.",
        client_message_id="life-cm-1",
        enqueue=False,
    )

    accepted = lifecycle.accept(finalize_command("life-op-1"))

    assert accepted.state is LifecycleCommandState.PENDING
    assert lifecycle.run_ready(limit=20).waiting == 1
    persisted = repository.load_run("life-run", user_id="user_alice")
    assert persisted.snapshot.status.value == "RESOLVING"
    assert persisted.snapshot.settlement_cutoff_turn == 1
    assert persisted.snapshot.assessed_through_turn == 0
    assert lifecycle.claim_completions(limit=20) == ()

    blocked_progress = lifecycle.run_ready(limit=20)
    assert blocked_progress.claimed == 0
    assert blocked_progress.succeeded == 0

    before = repository.load_run("life-run", user_id="user_alice").snapshot
    assessed = runtime.submit_assessment(
        before,
        turn_no=1,
        assessment=turn_assessment(RelationshipAxis.TRUST, "RESPECTFUL_CURIOSITY"),
    )
    repository.record_assessment("life-run", turn_no=1, before=before, after=assessed)

    progress = lifecycle.run_ready(limit=20)
    assert progress.succeeded == 1

    completions = lifecycle.claim_completions(limit=20)
    assert len(completions) == 1
    completion = completions[0]
    assert completion.operation_id == "life-op-1"
    assert completion.claim_token
    assert completion.result_version == 1
    assert completion.result["kind"] == "SETTLED"
    assert completion.result["status"] == "COMPLETED"
    assert completion.result["cutoffTurn"] == 1
    assert completion.result["assessedThroughTurn"] == 1
    assert completion.result["settlement"]["outcome"] in {"PASS", "FAIL"}
    # 정산 결과는 `/finalize` 응답과 같은 칸을 싣는다. api-svc 의 strict 모델이 이 넷을 요구한다.
    settled = repository.load_run("life-run", user_id="user_alice").snapshot.settlement
    assert completion.result["settlement"] == {
        "outcome": settled.outcome.value,
        "reasonCodes": list(settled.reason_codes),
        "affinityScore": settled.metrics.affinity_score,
        "affinityTarget": settled.metrics.affinity_target,
    }
    # 축 값은 은퇴했지만 키는 wire에 남는다. api-svc가 이 키를 필수로 읽는다.
    assert completion.result["axes"] is None

    assert (
        lifecycle.ack_completions(
            [
                LifecycleAck(
                    operation_id="life-op-1",
                    claim_token="00000000-0000-4000-8000-000000000000",
                    result_version=1,
                    result_digest=completion.result_digest,
                )
            ]
        )
        == ()
    )
    good_ack = LifecycleAck(
        operation_id="life-op-1",
        claim_token=completion.claim_token,
        result_version=1,
        result_digest=completion.result_digest,
    )
    with pg_clean.connect() as conn:
        assert conn.scalar(
            sa.text("SELECT used FROM runtime.capacity_counters WHERE scope='lifecycle'")) == 1
    assert lifecycle.ack_completions([good_ack]) == ("life-op-1",)
    assert lifecycle.ack_completions([good_ack]) == ("life-op-1",)
    assert lifecycle.claim_completions(limit=20) == ()
    with pg_clean.connect() as conn:
        assert conn.scalar(
            sa.text("SELECT used FROM runtime.capacity_counters WHERE scope='lifecycle'")) == 0


def test_command_defers_cutoff_while_active_generation_blocks_new_admission(pg_clean):
    """Catch freezing a cutoff before an accepted generation attempt reaches terminal state."""

    lifecycle, repository = lifecycle_store(pg_clean)
    runtime, snapshot, version = created_run(repository, "life-active")
    started = repository.start_generation_attempt(
        "life-active",
        "accepted-cm",
        "이미 접수된 발화",
        execution_mode=GenerationExecutionMode.INLINE,
        tts_client_id=None,
        lease_seconds=30,
    )

    accepted = lifecycle.accept(finalize_command("life-op-active", run_id="life-active"))

    assert accepted.state is LifecycleCommandState.PENDING
    persisted = repository.load_run("life-active", user_id="user_alice")
    assert persisted.snapshot.status.value == "ACTIVE"
    assert persisted.snapshot.settlement_cutoff_turn is None
    with pytest.raises(GenerationInProgress):
        repository.start_generation_attempt(
            "life-active",
            "new-cm",
            "새 발화는 닫혀야 해요",
            execution_mode=GenerationExecutionMode.INLINE,
            tts_client_id=None,
            lease_seconds=30,
        )

    before = repository.load_run("life-active", user_id="user_alice").snapshot
    after = runtime.commit_dialogue(
        before,
        user_message="이미 접수된 발화",
        character_dialogue="이 발화는 cutoff에 포함되어야 해요.",
    )
    repository.commit_generation_text(
        started.job.job_id,
        before=before,
        after=after,
        expected_state_version=version,
        claim_attempt=started.job.attempts,
        segments=(TextSegment("s1", "이 발화는 cutoff에 포함되어야 해요."),),
    )

    progress = lifecycle.run_ready(limit=20)
    assert progress.waiting == 1
    persisted = repository.load_run("life-active", user_id="user_alice")
    assert persisted.snapshot.status.value == "RESOLVING"
    assert persisted.snapshot.settlement_cutoff_turn == 1


def test_replay_and_one_canonical_operation_per_run(pg_clean):
    """Catch duplicate lifecycle identities that could publish two terminal completions."""

    lifecycle, repository = lifecycle_store(pg_clean)
    created_run(repository, "life-once")

    first = lifecycle.accept(finalize_command("life-op-once", run_id="life-once"))
    replay = lifecycle.accept(finalize_command("life-op-once", run_id="life-once"))

    assert replay.operation_id == first.operation_id
    assert replay.state is first.state
    with pytest.raises(LifecycleCommandConflict, match="already has a lifecycle command"):
        lifecycle.accept(finalize_command("life-op-second", run_id="life-once"))
    with pytest.raises(LifecycleCommandConflict, match="idempotency key reused"):
        lifecycle.accept(
            LifecycleCommand(
                operation_id="life-op-once",
                run_id="life-once",
                user_id="user_alice",
                character_uid=CHARACTER_UID,
                chapter_uid=UUID("21111111-1111-4111-8111-222222222222"),
                command_kind=LifecycleCommandKind.FINALIZE,
                client_action_id="life-op-once",
            )
        )


def test_claim_work_locks_only_command_row_not_joined_run(pg_clean):
    """Catch a short claim reversing the later aggregate/run/command lock order."""

    lifecycle, repository = lifecycle_store(pg_clean)
    created_run(repository, "life-claim-lock-scope")
    lifecycle.accept(finalize_command("life-op-lock-scope", run_id="life-claim-lock-scope"))
    with pg_clean.begin() as conn:
        conn.execute(
            sa.text(
                "UPDATE runtime.lifecycle_commands "
                "SET state = 'PENDING', available_at = clock_timestamp(), "
                "claim_token = NULL, claim_until = NULL "
                "WHERE operation_id = 'life-op-lock-scope'"
            )
        )

    claim_executed = threading.Event()
    release_claim = threading.Event()
    worker_id: list[int] = []
    failures: list[BaseException] = []

    def hold_claim_transaction(conn, cursor, statement, parameters, context, executemany):
        del conn, cursor, parameters, context, executemany
        if (
            worker_id
            and threading.get_ident() == worker_id[0]
            and "update runtime.lifecycle_commands" in statement.lower()
            and "claim_token" in statement.lower()
        ):
            claim_executed.set()
            if not release_claim.wait(5):
                raise TimeoutError("claim lock test did not release worker")

    def claim():
        worker_id.append(threading.get_ident())
        try:
            lifecycle._claim_work(limit=1)
        except BaseException as exc:
            failures.append(exc)

    sa.event.listen(pg_clean, "after_cursor_execute", hold_claim_transaction)
    thread = threading.Thread(target=claim, daemon=True)
    thread.start()
    try:
        assert claim_executed.wait(5), "claim statement did not execute"
        with pg_clean.begin() as conn:
            conn.execute(
                sa.select(lifecycle_module.schema.chapter_runs.c.id)
                .where(
                    lifecycle_module.schema.chapter_runs.c.id
                    == "life-claim-lock-scope"
                )
                .with_for_update(nowait=True)
            ).scalar_one()
    finally:
        release_claim.set()
        thread.join(timeout=5)
        sa.event.remove(pg_clean, "after_cursor_execute", hold_claim_transaction)

    assert not thread.is_alive()
    assert failures == []


def _settle_one_turn(lifecycle, repository, runtime, run_id: str, operation_id: str):
    accepted = lifecycle.accept(finalize_command(operation_id, run_id=run_id))
    assert accepted.state is LifecycleCommandState.PENDING
    assert lifecycle.run_ready(limit=20).waiting == 1
    before = repository.load_run(run_id, user_id="user_alice").snapshot
    assessed = runtime.submit_assessment(
        before,
        turn_no=1,
        assessment=turn_assessment(RelationshipAxis.TRUST, "RESPECTFUL_CURIOSITY"),
    )
    repository.record_assessment(run_id, turn_no=1, before=before, after=assessed)
    assert lifecycle.run_ready(limit=20).succeeded == 1
    return lifecycle.claim_completions(limit=20)[0]


def test_completion_lease_takeover_excludes_stale_ack(pg_clean):
    """Catch an old ACK retiring a completion after another consumer has claimed it."""

    lifecycle, repository = lifecycle_store(pg_clean)
    runtime, snapshot, version = created_run(repository, "life-lease")
    snapshot, version = commit_turn(
        repository,
        runtime,
        "life-lease",
        snapshot,
        version,
        user_message="오늘 만나서 반가워요.",
        character_dialogue="저도요, 천천히 이야기해봐요.",
        client_message_id="life-lease-cm-1",
        enqueue=False,
    )
    first_claim = _settle_one_turn(lifecycle, repository, runtime, "life-lease", "life-op-lease")
    with pg_clean.begin() as conn:
        conn.execute(
            sa.text(
                "UPDATE runtime.lifecycle_commands "
                "SET completion_claim_until = clock_timestamp() - interval '1 second' "
                "WHERE operation_id = 'life-op-lease'"
            )
        )

    second_claim = lifecycle.claim_completions(limit=20)[0]

    assert second_claim.claim_token != first_claim.claim_token
    assert (
        lifecycle.ack_completions(
            [
                LifecycleAck(
                    operation_id="life-op-lease",
                    claim_token=first_claim.claim_token,
                    result_version=1,
                    result_digest=first_claim.result_digest,
                )
            ]
        )
        == ()
    )
    assert lifecycle.ack_completions(
        [
            LifecycleAck(
                operation_id="life-op-lease",
                claim_token=second_claim.claim_token,
                result_version=1,
                result_digest=second_claim.result_digest,
            )
        ]
    ) == ("life-op-lease",)


def test_completion_release_requeues_without_ack_or_compaction(pg_clean):
    """Catch deferred API work holding the Chat completion lease for 120 seconds."""

    lifecycle, repository = lifecycle_store(pg_clean)
    runtime, snapshot, version = created_run(repository, "life-release")
    snapshot, version = commit_turn(
        repository,
        runtime,
        "life-release",
        snapshot,
        version,
        user_message="오늘 만나서 반가워요.",
        character_dialogue="저도요, 천천히 이야기해봐요.",
        client_message_id="life-release-cm-1",
        enqueue=False,
    )
    first_claim = _settle_one_turn(
        lifecycle, repository, runtime, "life-release", "life-op-release"
    )
    released = lifecycle.release_completions(
        [
            LifecycleAck(
                operation_id="life-op-release",
                claim_token=first_claim.claim_token,
                result_version=1,
                result_digest=first_claim.result_digest,
            )
        ]
    )

    assert released == ("life-op-release",)
    assert lifecycle.claim_completions(limit=20) == ()
    with pg_clean.begin() as conn:
        acked_at, has_payload, claim_token, claim_until = conn.execute(
            sa.text(
                "SELECT acked_at, result_payload IS NOT NULL, completion_claim_token, "
                "completion_claim_until FROM runtime.lifecycle_commands "
                "WHERE operation_id = 'life-op-release'"
            )
        ).one()
        assert acked_at is None
        assert has_payload is True
        assert claim_token is None
        assert claim_until is None
        conn.execute(
            sa.text(
                "UPDATE runtime.lifecycle_commands "
                "SET available_at = clock_timestamp() - interval '1 second' "
                "WHERE operation_id = 'life-op-release'"
            )
        )

    second_claim = lifecycle.claim_completions(limit=20)[0]

    assert second_claim.operation_id == "life-op-release"
    assert second_claim.claim_token != first_claim.claim_token
    assert (
        lifecycle.ack_completions(
            [
                LifecycleAck(
                    operation_id="life-op-release",
                    claim_token=first_claim.claim_token,
                    result_version=1,
                    result_digest=first_claim.result_digest,
                )
            ]
        )
        == ()
    )
    assert lifecycle.ack_completions(
        [
            LifecycleAck(
                operation_id="life-op-release",
                claim_token=second_claim.claim_token,
                result_version=1,
                result_digest=second_claim.result_digest,
            )
        ]
    ) == ("life-op-release",)


def test_completion_release_is_fenced_from_expired_or_reclaimed_tokens(pg_clean):
    """Catch an old release clearing a newer completion claim."""

    lifecycle, repository = lifecycle_store(pg_clean)
    runtime, snapshot, version = created_run(repository, "life-release-fence")
    snapshot, version = commit_turn(
        repository,
        runtime,
        "life-release-fence",
        snapshot,
        version,
        user_message="오늘 만나서 반가워요.",
        character_dialogue="저도요, 천천히 이야기해봐요.",
        client_message_id="life-release-fence-cm-1",
        enqueue=False,
    )
    first_claim = _settle_one_turn(
        lifecycle, repository, runtime, "life-release-fence", "life-op-release-fence"
    )
    with pg_clean.begin() as conn:
        conn.execute(
            sa.text(
                "UPDATE runtime.lifecycle_commands "
                "SET completion_claim_until = clock_timestamp() - interval '1 second' "
                "WHERE operation_id = 'life-op-release-fence'"
            )
        )
    second_claim = lifecycle.claim_completions(limit=20)[0]

    assert second_claim.claim_token != first_claim.claim_token
    assert (
        lifecycle.release_completions(
            [
                LifecycleAck(
                    operation_id="life-op-release-fence",
                    claim_token=first_claim.claim_token,
                    result_version=1,
                    result_digest=first_claim.result_digest,
                )
            ]
        )
        == ()
    )
    assert lifecycle.ack_completions(
        [
            LifecycleAck(
                operation_id="life-op-release-fence",
                claim_token=second_claim.claim_token,
                result_version=1,
                result_digest=second_claim.result_digest,
            )
        ]
    ) == ("life-op-release-fence",)


def test_completion_claim_filters_available_at_and_orders_fairly(pg_clean):
    """Catch released deferred completions jumping ahead of already-ready results."""

    lifecycle, repository = lifecycle_store(pg_clean)
    runtime = ChapterRuntime()
    for run_id, operation_id in (
        ("life-fair-a", "life-op-fair-a"),
        ("life-fair-b", "life-op-fair-b"),
        ("life-fair-future", "life-op-fair-future"),
    ):
        snapshot = created_run(repository, run_id)[1]
        version = repository.load_run(run_id, user_id="user_alice").state_version
        snapshot, version = commit_turn(
            repository,
            runtime,
            run_id,
            snapshot,
            version,
            user_message=f"message {operation_id}",
            character_dialogue=f"reply {operation_id}",
            client_message_id=f"{operation_id}-cm-1",
            enqueue=False,
        )
        _settle_one_turn(lifecycle, repository, runtime, run_id, operation_id)

    with pg_clean.begin() as conn:
        conn.execute(
            sa.text(
                "UPDATE runtime.lifecycle_commands "
                "SET completion_claim_token = NULL, completion_claim_until = NULL, "
                "available_at = now() - interval '5 seconds' "
                "WHERE operation_id IN ('life-op-fair-a', 'life-op-fair-b')"
            )
        )
        conn.execute(
            sa.text(
                "UPDATE runtime.lifecycle_commands "
                "SET completed_at = clock_timestamp() - interval '2 minutes' "
                "WHERE operation_id = 'life-op-fair-b'"
            )
        )
        conn.execute(
            sa.text(
                "UPDATE runtime.lifecycle_commands "
                "SET completed_at = clock_timestamp() - interval '1 minute' "
                "WHERE operation_id = 'life-op-fair-a'"
            )
        )
        conn.execute(
            sa.text(
                "UPDATE runtime.lifecycle_commands "
                "SET completion_claim_token = NULL, completion_claim_until = NULL, "
                "available_at = clock_timestamp() + interval '1 hour', "
                "completed_at = clock_timestamp() - interval '3 minutes' "
                "WHERE operation_id = 'life-op-fair-future'"
            )
        )

    completions = lifecycle.claim_completions(limit=20)

    assert [completion.operation_id for completion in completions] == [
        "life-op-fair-b",
        "life-op-fair-a",
    ]


def test_free_close_completes_unjudged_without_settlement(pg_clean):
    """Catch routing FREE close through finite settlement or dialogue generation."""

    lifecycle, wrapped_repository = lifecycle_store(pg_clean)
    repository = getattr(wrapped_repository, "_inner", wrapped_repository)
    content = free_chat_content(repository)
    new_run(repository, "life-free", content, user_id="free-user")

    accepted = lifecycle.accept(
        LifecycleCommand(
            operation_id="life-free-op",
            run_id="life-free",
            user_id="free-user",
            character_uid=PARK_SERA_CHARACTER_UID,
            chapter_uid=PARK_SERA_VIDEO_CALL_UID,
            command_kind=LifecycleCommandKind.CLOSE_WITHOUT_SETTLEMENT,
            client_action_id="life-free-op",
        )
    )

    assert accepted.state is LifecycleCommandState.PENDING
    assert lifecycle.run_ready(limit=20).succeeded == 1
    completion = lifecycle.claim_completions(limit=20)[0]
    assert completion.result["kind"] == "CLOSED"
    assert completion.result["status"] == "COMPLETED"
    assert completion.result["turnLimit"] is None
    assert completion.result["settlement"] is None
    persisted = repository.load_run("life-free", user_id="free-user")
    assert persisted.snapshot.status.value == "COMPLETED"
    assert persisted.snapshot.settlement is None


def test_transient_error_before_terminal_commit_retries_after_lease_release(
    pg_clean, monkeypatch, caplog
):
    """Catch request/DB timeouts turning an accepted command into terminal FAILED."""

    lifecycle, repository = lifecycle_store(pg_clean)
    runtime, snapshot, version = created_run(repository, "life-transient")
    snapshot, version = commit_turn(
        repository,
        runtime,
        "life-transient",
        snapshot,
        version,
        user_message="오늘 만나서 반가워요.",
        character_dialogue="저도요, 천천히 이야기해봐요.",
        client_message_id="life-transient-cm-1",
        enqueue=False,
    )
    accepted = lifecycle.accept(finalize_command("life-op-transient", run_id="life-transient"))
    assert accepted.state is LifecycleCommandState.PENDING
    assert lifecycle.run_ready(limit=20).waiting == 1
    before = repository.load_run("life-transient", user_id="user_alice").snapshot
    assessed = runtime.submit_assessment(
        before,
        turn_no=1,
        assessment=turn_assessment(RelationshipAxis.TRUST, "RESPECTFUL_CURIOSITY"),
    )
    repository.record_assessment("life-transient", turn_no=1, before=before, after=assessed)

    original = lifecycle._mark_succeeded
    raised = False

    def raise_once(*args, **kwargs):
        nonlocal raised
        if not raised:
            raised = True
            raise RuntimeError("synthetic commit-time failure")
        return original(*args, **kwargs)

    monkeypatch.setattr(lifecycle, "_mark_succeeded", raise_once)
    caplog.set_level(logging.INFO, logger="relationship_quest_chat.lifecycle")

    first = lifecycle.run_ready(limit=20)
    assert first.failed == 0
    assert lifecycle.claim_completions(limit=20) == ()
    with pg_clean.connect() as conn:
        row = conn.execute(
            sa.text(
                "SELECT state, last_error_code, failure_count "
                "FROM runtime.lifecycle_commands WHERE operation_id = 'life-op-transient'"
            )
        ).one()
    assert row.state == "WAITING_ASSESSMENT"
    assert row.last_error_code == "LIFECYCLE_COMMAND_ERROR"
    assert row.failure_count == 1
    assert not [
        payload
        for payload in _operational_payloads(caplog)
        if payload.get("event") == "chapter.finalized"
    ]

    second = lifecycle.run_ready(limit=20)
    assert second.succeeded == 1
    assert lifecycle.claim_completions(limit=20)[0].operation_id == "life-op-transient"
    assert [
        payload
        for payload in _operational_payloads(caplog)
        if payload.get("event") == "chapter.finalized"
    ]


def test_lost_acceptance_response_replays_terminal_identity(pg_clean):
    """Catch lost POST 202 responses creating a second command or losing a completion."""

    lifecycle, repository = lifecycle_store(pg_clean)
    created_run(repository, "life-lost-response")

    first = lifecycle.accept(
        finalize_command("life-op-lost-response", run_id="life-lost-response"))
    replay = lifecycle.accept(
        finalize_command("life-op-lost-response", run_id="life-lost-response"))

    assert first.state is LifecycleCommandState.PENDING
    assert replay.state is LifecycleCommandState.PENDING
    assert replay.operation_id == first.operation_id
    assert lifecycle.run_ready(limit=20).succeeded == 1
    terminal_replay = lifecycle.accept(
        finalize_command("life-op-lost-response", run_id="life-lost-response")
    )
    assert terminal_replay.state is LifecycleCommandState.SUCCEEDED
    completions = lifecycle.claim_completions(limit=20)
    assert [completion.operation_id for completion in completions] == ["life-op-lost-response"]


def test_natural_exhaustion_without_api_command_stays_unsettled(pg_clean):
    """Catch lifecycle worker auto-settling a run that exhausted turns without API authorization."""

    lifecycle, repository = lifecycle_store(pg_clean)
    runtime, snapshot, version = created_run(repository, "life-exhausted")
    for turn in range(1, snapshot.contract.turn_limit + 1):
        snapshot, version = commit_turn(
            repository,
            runtime,
            "life-exhausted",
            snapshot,
            version,
            user_message=f"사용자 발화 {turn}",
            character_dialogue=f"캐릭터 응답 {turn}",
            client_message_id=f"life-exhausted-cm-{turn}",
            enqueue=False,
        )

    persisted = repository.load_run("life-exhausted", user_id="user_alice")
    assert persisted.snapshot.status.value == "RESOLVING"
    assert persisted.snapshot.settlement is None
    assert lifecycle.run_ready(limit=20).claimed == 0
    assert lifecycle.claim_completions(limit=20) == ()


def test_active_generation_cutoff_later_assessment_projection_completes(pg_clean):
    """Catch omitting an accepted generation from cutoff after it terminalizes before assessment."""

    lifecycle, repository = lifecycle_store(pg_clean)
    runtime, snapshot, version = created_run(repository, "life-active-complete")
    started = repository.start_generation_attempt(
        "life-active-complete",
        "accepted-cm",
        "이미 접수된 발화",
        execution_mode=GenerationExecutionMode.INLINE,
        tts_client_id=None,
        lease_seconds=30,
    )
    assert (
        lifecycle.accept(
            finalize_command("life-op-active-complete", run_id="life-active-complete")
        ).state
        is LifecycleCommandState.PENDING
    )

    before = repository.load_run("life-active-complete", user_id="user_alice").snapshot
    after = runtime.commit_dialogue(
        before,
        user_message="이미 접수된 발화",
        character_dialogue="이 발화는 cutoff에 포함되어야 해요.",
    )
    repository.commit_generation_text(
        started.job.job_id,
        before=before,
        after=after,
        expected_state_version=version,
        claim_attempt=started.job.attempts,
        segments=(TextSegment("s1", "이 발화는 cutoff에 포함되어야 해요."),),
    )
    assert lifecycle.run_ready(limit=20).waiting == 1
    before = repository.load_run("life-active-complete", user_id="user_alice").snapshot
    assert before.settlement_cutoff_turn == 1
    assessed = runtime.submit_assessment(
        before,
        turn_no=1,
        assessment=turn_assessment(RelationshipAxis.TRUST, "RESPECTFUL_CURIOSITY"),
    )
    repository.record_assessment("life-active-complete", turn_no=1, before=before, after=assessed)

    assert lifecycle.run_ready(limit=20).succeeded == 1
    completion = lifecycle.claim_completions(limit=20)[0]
    assert completion.result["cutoffTurn"] == 1
    assert completion.result["assessedThroughTurn"] == 1


def test_waiting_assessment_gap_survives_fresh_store_and_completes_once(pg_clean):
    """Catch restart losing a cutoff or treating an out-of-order raw result as ready."""

    lifecycle, repository = lifecycle_store(pg_clean)
    runtime, snapshot, version = created_run(repository, "life-restart-gap")
    for turn_no in (1, 2):
        snapshot, version = commit_turn(
            repository,
            runtime,
            "life-restart-gap",
            snapshot,
            version,
            user_message=f"사용자 발화 {turn_no}",
            character_dialogue=f"캐릭터 응답 {turn_no}",
            client_message_id=f"life-restart-gap-cm-{turn_no}",
        )
    command = finalize_command("life-op-restart-gap", run_id="life-restart-gap")
    accepted = lifecycle.accept(command)
    assert accepted.state is LifecycleCommandState.PENDING
    assert lifecycle.run_ready(limit=20).waiting == 1
    persisted = repository.load_run("life-restart-gap", user_id="user_alice")
    assert persisted.snapshot.settlement_cutoff_turn == 2
    claims = {
        claim.turn_no: claim
        for claim in repository.claim_assessment_jobs(batch=2, lease_seconds=300)
    }

    assert repository.store_claimed_assessment_result(
        "life-restart-gap",
        result=stored_result_for_turn(repository, "life-restart-gap", 2),
        claim_version=claims[2].claim_version,
    )
    gap = repository.project_assessment_results(
        "life-restart-gap",
        projector=project_assessment_results,
        retry_delay_seconds=300,
    )
    assert gap is not None and gap.pending_gap
    assert gap.assessed_through_turn == 0
    assert lifecycle.run_ready(limit=20).claimed == 0
    assert lifecycle.claim_completions(limit=20) == ()

    del lifecycle, repository
    restarted, repository = lifecycle_store(pg_clean)
    persisted = repository.load_run("life-restart-gap", user_id="user_alice")
    assert persisted.snapshot.settlement_cutoff_turn == 2
    assert persisted.snapshot.assessed_through_turn == 0
    assert restarted.run_ready(limit=20).claimed == 0

    assert repository.store_claimed_assessment_result(
        "life-restart-gap",
        result=stored_result_for_turn(repository, "life-restart-gap", 1),
        claim_version=claims[1].claim_version,
    )
    projected = repository.project_assessment_results(
        "life-restart-gap", projector=project_assessment_results
    )
    assert projected is not None and not projected.pending_gap
    assert projected.assessed_through_turn == 2
    assert restarted.run_ready(limit=20).succeeded == 1

    (completion,) = restarted.claim_completions(limit=20)
    assert completion.result["cutoffTurn"] == 2
    assert completion.result["assessedThroughTurn"] == 2
    replay = restarted.accept(command)
    assert replay.state is LifecycleCommandState.SUCCEEDED
    assert replay.operation_id == completion.operation_id
    with pg_clean.connect() as conn:
        before_ack = conn.execute(
            sa.text(
                "SELECT count(*) AS commands, count(result_payload) AS results, "
                "count(acked_at) AS acknowledgements "
                "FROM runtime.lifecycle_commands WHERE run_id = 'life-restart-gap'"
            )
        ).one()
    assert before_ack == (1, 1, 0)

    assert restarted.ack_completions(
        [
            LifecycleAck(
                operation_id=completion.operation_id,
                claim_token=completion.claim_token,
                result_version=completion.result_version,
                result_digest=completion.result_digest,
            )
        ]
    ) == (completion.operation_id,)
    assert restarted.claim_completions(limit=20) == ()
    with pg_clean.connect() as conn:
        after_ack = conn.execute(
            sa.text(
                "SELECT count(*) AS commands, count(result_payload) AS results, "
                "count(acked_at) AS acknowledgements "
                "FROM runtime.lifecycle_commands WHERE run_id = 'life-restart-gap'"
            )
        ).one()
    assert after_ack == (1, 0, 1)


def test_concurrent_command_claimers_produce_one_completion(pg_clean):
    """Catch two lifecycle workers executing the same ready command concurrently."""

    from concurrent.futures import ThreadPoolExecutor

    lifecycle, repository = lifecycle_store(pg_clean)
    runtime, snapshot, version = created_run(repository, "life-concurrent")
    snapshot, version = commit_turn(
        repository,
        runtime,
        "life-concurrent",
        snapshot,
        version,
        user_message="오늘 만나서 반가워요.",
        character_dialogue="저도요, 천천히 이야기해봐요.",
        client_message_id="life-concurrent-cm-1",
        enqueue=False,
    )
    _settle_one_turn(lifecycle, repository, runtime, "life-concurrent", "life-op-concurrent")
    with pg_clean.begin() as conn:
        conn.execute(
            sa.text(
                "UPDATE runtime.lifecycle_commands SET acked_at = NULL, result_payload = NULL, "
                "state = 'WAITING_ASSESSMENT', completed_at = NULL, claim_token = NULL, "
                "claim_until = NULL, completion_claim_token = NULL, "
                "completion_claim_until = NULL WHERE operation_id = 'life-op-concurrent'"
            )
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: lifecycle.run_ready(limit=20), range(2)))

    assert sum(result.succeeded for result in results) == 1
    assert len(lifecycle.claim_completions(limit=20)) == 1


def test_stale_work_claim_cannot_write_after_lease_takeover(pg_clean):
    """Catch an expired lifecycle worker claim committing after another worker reclaimed it."""

    lifecycle, repository = lifecycle_store(pg_clean)
    created_run(repository, "life-stale-claim")
    lifecycle.accept(finalize_command("life-op-stale-claim", run_id="life-stale-claim"))
    with pg_clean.begin() as conn:
        conn.execute(
            sa.text(
                "UPDATE runtime.lifecycle_commands SET "
                "claim_token = NULL, claim_until = NULL WHERE operation_id = 'life-op-stale-claim'"
            )
        )
    first_claim = lifecycle._claim_work(limit=20)[0]
    with pg_clean.begin() as conn:
        conn.execute(
            sa.text(
                "UPDATE runtime.lifecycle_commands "
                "SET claim_until = clock_timestamp() - interval '1 second' "
                "WHERE operation_id = 'life-op-stale-claim'"
            )
        )
    second_claim = lifecycle._claim_work(limit=20)[0]

    assert lifecycle._run_claim(first_claim) is LifecycleCommandState.PENDING
    assert lifecycle._run_claim(second_claim) is LifecycleCommandState.SUCCEEDED
    assert lifecycle.claim_completions(limit=20)[0].operation_id == "life-op-stale-claim"


def test_allow_new_false_replays_existing_operation_without_insert(pg_clean):
    """Catch flag-off recovery rejecting the API replay that identifies accepted work."""

    lifecycle, repository = lifecycle_store(pg_clean)
    created_run(repository, "life-allow-new")
    first = lifecycle.accept(finalize_command("life-op-allow-new", run_id="life-allow-new"))

    replay = lifecycle.accept(
        finalize_command("life-op-allow-new", run_id="life-allow-new"), allow_new=False
    )

    assert replay == first
    with pytest.raises(LifecycleAdmissionDisabled, match="admission is disabled"):
        lifecycle.accept(
            finalize_command("life-op-disabled-new", run_id="life-allow-new"),
            allow_new=False,
        )


def test_waiting_command_not_claimed_until_durable_cursor_reaches_cutoff(pg_clean):
    """Catch lifecycle polling repeatedly loading runs that are still waiting on projection."""

    lifecycle, repository = lifecycle_store(pg_clean)
    runtime, snapshot, version = created_run(repository, "life-wait-claim")
    snapshot, version = commit_turn(
        repository,
        runtime,
        "life-wait-claim",
        snapshot,
        version,
        user_message="오늘 만나서 반가워요.",
        character_dialogue="저도요, 천천히 이야기해봐요.",
        client_message_id="life-wait-claim-cm-1",
        enqueue=False,
    )
    assert (
        lifecycle.accept(finalize_command("life-op-wait-claim", run_id="life-wait-claim")).state
        is LifecycleCommandState.PENDING
    )
    assert lifecycle.run_ready(limit=20).waiting == 1
    with pg_clean.connect() as conn:
        before_attempts = conn.execute(
            sa.text(
                "SELECT attempt_count FROM runtime.lifecycle_commands "
                "WHERE operation_id = 'life-op-wait-claim'"
            )
        ).scalar_one()

    assert lifecycle.run_ready(limit=20).claimed == 0
    assert lifecycle.run_ready(limit=20).claimed == 0

    with pg_clean.connect() as conn:
        after_attempts = conn.execute(
            sa.text(
                "SELECT attempt_count FROM runtime.lifecycle_commands "
                "WHERE operation_id = 'life-op-wait-claim'"
            )
        ).scalar_one()
    assert after_attempts == before_attempts


def test_lifecycle_waiting_does_not_wake_projection_under_run_lock(pg_clean):
    """Catch lifecycle command progress taking projection-job locks in reverse order."""

    lifecycle, repository = lifecycle_store(pg_clean)
    runtime, snapshot, version = created_run(repository, "life-no-wake")
    snapshot, version = commit_turn(
        repository,
        runtime,
        "life-no-wake",
        snapshot,
        version,
        user_message="오늘 만나서 반가워요.",
        character_dialogue="저도요, 천천히 이야기해봐요.",
        client_message_id="life-no-wake-cm-1",
        enqueue=False,
    )
    with pg_clean.begin() as conn:
        conn.execute(
            sa.text(
                "UPDATE runtime.assessment_projection_jobs "
                "SET next_retry_at = clock_timestamp() + interval '1 hour' "
                "WHERE run_id = 'life-no-wake'"
            )
        )

    lifecycle.accept(finalize_command("life-op-no-wake", run_id="life-no-wake"))
    assert lifecycle.run_ready(limit=20).waiting == 1

    with pg_clean.connect() as conn:
        still_future = conn.execute(
            sa.text(
                "SELECT next_retry_at > clock_timestamp() + interval '55 minutes' "
                "FROM runtime.assessment_projection_jobs WHERE run_id = 'life-no-wake'"
            )
        ).scalar_one()
    assert still_future is True


def test_expired_inline_generation_lease_recovers_before_lifecycle_claim(pg_clean):
    """Catch a crashed inline generation keeping an accepted lifecycle command pending forever."""

    lifecycle, repository = lifecycle_store(pg_clean)
    created_run(repository, "life-expired-inline")
    started = repository.start_generation_attempt(
        "life-expired-inline",
        "expired-cm",
        "이 요청은 응답을 잃었어요",
        execution_mode=GenerationExecutionMode.INLINE,
        tts_client_id=None,
        lease_seconds=30,
    )
    assert (
        lifecycle.accept(
            finalize_command("life-op-expired-inline", run_id="life-expired-inline")
        ).state
        is LifecycleCommandState.PENDING
    )
    with pg_clean.begin() as conn:
        conn.execute(
            sa.text(
                "UPDATE runtime.generation_jobs "
                "SET lease_expires_at = clock_timestamp() - interval '1 second' "
                "WHERE job_id = :job_id"
            ),
            {"job_id": started.job.job_id},
        )

    progress = lifecycle.run_ready(limit=20)

    assert progress.succeeded == 1
    with pg_clean.connect() as conn:
        job = conn.execute(
            sa.text(
                "SELECT status, last_error_code FROM runtime.generation_jobs WHERE job_id = :job_id"
            ),
            {"job_id": started.job.job_id},
        ).one()
    assert job.status == "FAILED"
    assert job.last_error_code == "INLINE_LEASE_EXPIRED"
    assert lifecycle.claim_completions(limit=20)[0].operation_id == "life-op-expired-inline"


def test_finite_close_abandons_active_run_after_accepted_generation_drains(pg_clean):
    """Catch CLOSE_WITHOUT_SETTLEMENT rejecting finite runs instead of durable abandon cleanup."""

    lifecycle, repository = lifecycle_store(pg_clean)
    created_run(repository, "life-finite-close")

    accepted = lifecycle.accept(close_command("life-op-finite-close", run_id="life-finite-close"))

    assert accepted.state is LifecycleCommandState.PENDING
    assert lifecycle.run_ready(limit=20).succeeded == 1
    completion = lifecycle.claim_completions(limit=20)[0]
    assert completion.result["kind"] == "CLOSED"
    assert completion.result["status"] == "ABANDONED"
    persisted = repository.load_run("life-finite-close", user_id="user_alice")
    assert persisted.snapshot.status is ChapterStatus.ABANDONED
    assert persisted.snapshot.settlement is None


def test_close_existing_settlement_completes_before_publishing_result(pg_clean):
    """Catch publishing a RESOLVING status for a run that already has a modern settlement."""

    lifecycle, repository = lifecycle_store(pg_clean)
    runtime, snapshot, version = created_run(repository, "life-existing-settlement")
    snapshot, version = commit_turn(
        repository,
        runtime,
        "life-existing-settlement",
        snapshot,
        version,
        user_message="오늘 만나서 반가워요.",
        character_dialogue="저도요, 천천히 이야기해봐요.",
        client_message_id="life-existing-settlement-cm-1",
        enqueue=False,
    )
    resolving = runtime.begin_finalization(snapshot)
    version = repository.begin_final(
        "life-existing-settlement",
        expected_state_version=version,
        before=snapshot,
        after=resolving,
    )
    assessed = runtime.submit_assessment(
        resolving,
        turn_no=1,
        assessment=turn_assessment(RelationshipAxis.TRUST, "RESPECTFUL_CURIOSITY"),
    )
    repository.record_assessment(
        "life-existing-settlement", turn_no=1, before=resolving, after=assessed
    )
    settled = runtime.settle(assessed, terminal_action_present=True)
    version = repository.record_settlement(
        "life-existing-settlement",
        expected_state_version=version,
        before=assessed,
        after=settled,
    )

    accepted = lifecycle.accept(
        close_command("life-op-existing-settlement", run_id="life-existing-settlement")
    )

    assert accepted.state is LifecycleCommandState.PENDING
    assert lifecycle.run_ready(limit=20).succeeded == 1
    completion = lifecycle.claim_completions(limit=20)[0]
    assert completion.result["kind"] == "SETTLED"
    assert completion.result["status"] == "COMPLETED"
    persisted = repository.load_run("life-existing-settlement", user_id="user_alice")
    assert persisted.snapshot.status is ChapterStatus.COMPLETED


def test_failed_generation_retry_blocked_after_lifecycle_command_accepted(pg_clean):
    """Catch retrying a failed same-message job after lifecycle input closure."""

    lifecycle, repository = lifecycle_store(pg_clean)
    created_run(repository, "life-retry-block")
    started = repository.start_generation_attempt(
        "life-retry-block",
        "retry-cm",
        "이미 접수된 발화",
        execution_mode=GenerationExecutionMode.INLINE,
        tts_client_id=None,
        lease_seconds=30,
    )
    assert (
        lifecycle.accept(finalize_command("life-op-retry-block", run_id="life-retry-block")).state
        is LifecycleCommandState.PENDING
    )
    repository.fail_generation(
        started.job.job_id,
        error_code="PROVIDER_TIMEOUT",
        retryable=True,
        message="",
        claim_attempt=started.job.attempts,
    )

    with pytest.raises(GenerationInProgress, match="lifecycle command accepted"):
        repository.start_generation_attempt(
            "life-retry-block",
            "retry-cm",
            "이미 접수된 발화",
            execution_mode=GenerationExecutionMode.INLINE,
            tts_client_id=None,
            lease_seconds=30,
        )


def test_failed_lifecycle_command_keeps_generation_admission_closed(pg_clean):
    """Catch a manually quarantined lifecycle command reopening input."""

    lifecycle, repository = lifecycle_store(pg_clean)
    created_run(repository, "life-failed-closed")
    lifecycle.accept(finalize_command("life-op-failed-closed", run_id="life-failed-closed"))
    with pg_clean.begin() as conn:
        conn.execute(
            sa.text(
                "UPDATE runtime.chapter_runs SET status = 'ACTIVE' WHERE id = 'life-failed-closed'"
            )
        )
        conn.execute(
            sa.text(
                "UPDATE runtime.lifecycle_commands SET state = 'FAILED' "
                "WHERE operation_id = 'life-op-failed-closed'"
            )
        )

    with pytest.raises(GenerationInProgress, match="lifecycle command accepted"):
        repository.start_generation_attempt(
            "life-failed-closed",
            "new-after-failed-lifecycle",
            "닫힌 뒤 입력",
            execution_mode=GenerationExecutionMode.INLINE,
            tts_client_id=None,
            lease_seconds=30,
        )


def test_utf8_canonical_json_digest_preserves_non_ascii_bytes():
    """Catch result digests being computed over ASCII-escaped JSON rather than wire UTF-8."""

    encoded = lifecycle_module._canonical_json({"reasonCodes": ["정서적_거리"]})

    assert "정서적_거리".encode() in encoded
    assert b"\\u" not in encoded


def test_lifecycle_status_uses_thin_header_without_materializing_history(pg_clean, monkeypatch):
    """Catch API status reads loading the full run transcript under lifecycle paths."""

    lifecycle, wrapped_repository = lifecycle_store(pg_clean)
    repository = getattr(wrapped_repository, "_inner", wrapped_repository)
    content = free_chat_content(repository)
    new_run(repository, "life-thin-status", content, user_id="free-status-user")

    def forbid_persisted(*args, **kwargs):
        raise AssertionError("status must not hydrate full run history")

    monkeypatch.setattr(lifecycle._repository, "_persisted", forbid_persisted)

    status = lifecycle.status("life-thin-status", user_id="free-status-user")

    assert status.run_id == "life-thin-status"
    assert status.character_uid == PARK_SERA_CHARACTER_UID
    assert status.chapter_uid == PARK_SERA_VIDEO_CALL_UID
    assert status.status is ChapterStatus.ACTIVE
    assert status.turn_limit is None
    assert status.used_turns == 0
    assert status.remaining_turns is None


def test_free_close_uses_thin_header_path_for_long_history(pg_clean, monkeypatch):
    """Catch FREE close hydrating unbounded dialogue history under aggregate/run locks."""

    lifecycle, wrapped_repository = lifecycle_store(pg_clean)
    repository = getattr(wrapped_repository, "_inner", wrapped_repository)
    content = free_chat_content(repository)
    snapshot = new_run(repository, "life-free-long", content, user_id="free-long-user")
    runtime = lifecycle._runtime
    version = repository.load_run("life-free-long", user_id="free-long-user").state_version
    for turn in range(40):
        snapshot, version = commit_turn(
            repository,
            runtime,
            "life-free-long",
            snapshot,
            version,
            user_message=f"긴 통화 사용자 {turn}",
            character_dialogue=f"긴 통화 응답 {turn}",
            client_message_id=f"life-free-long-cm-{turn}",
            enqueue=False,
        )

    def forbid_persisted(*args, **kwargs):
        raise AssertionError("FREE close must not hydrate full run history")

    monkeypatch.setattr(lifecycle._repository, "_persisted", forbid_persisted)

    accepted = lifecycle.accept(
        LifecycleCommand(
            operation_id="life-free-long-op",
            run_id="life-free-long",
            user_id="free-long-user",
            character_uid=PARK_SERA_CHARACTER_UID,
            chapter_uid=PARK_SERA_VIDEO_CALL_UID,
            command_kind=LifecycleCommandKind.CLOSE_WITHOUT_SETTLEMENT,
            client_action_id="life-free-long-op",
        )
    )

    assert accepted.state is LifecycleCommandState.PENDING
    assert lifecycle.run_ready(limit=20).succeeded == 1
    completion = lifecycle.claim_completions(limit=20)[0]
    assert completion.result["status"] == "COMPLETED"
    assert completion.result["cutoffTurn"] == 40
    with pg_clean.connect() as conn:
        status, current_turn_no = conn.execute(
            sa.text(
                "SELECT status, current_turn_no FROM runtime.chapter_runs "
                "WHERE id = 'life-free-long'"
            )
        ).one()
    assert status == "COMPLETED"
    assert current_turn_no == 40


def test_lifecycle_backlog_cap_serializes_concurrent_new_admission(pg_clean, monkeypatch):
    """Catch concurrent new accepts on different runs overshooting the durable backlog cap."""

    from concurrent.futures import ThreadPoolExecutor

    with pg_clean.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO runtime.capacity_counters(scope,hard_limit) VALUES ('lifecycle',2)"
            )
        )
    lifecycle, repository = lifecycle_store(pg_clean)
    for index in range(4):
        created_run(repository, f"life-cap-{index}", user_id=f"user_cap_{index}")

    def accept(index: int) -> str:
        try:
            status = lifecycle.accept(
                finalize_command(
                    f"life-op-cap-{index}",
                    run_id=f"life-cap-{index}",
                    user_id=f"user_cap_{index}",
                )
            )
        except LifecycleBacklogFull:
            return "full"
        return status.state.value

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(accept, range(4)))

    assert results.count("full") == 2
    with pg_clean.connect() as conn:
        accepted = conn.execute(
            sa.text("SELECT count(*) FROM runtime.lifecycle_commands")
        ).scalar_one()
    assert accepted == 2


def test_opening_generation_new_work_blocked_after_lifecycle_command_accepted(pg_clean):
    """Catch opening generation admission bypassing lifecycle input closure."""

    lifecycle, repository = lifecycle_store(pg_clean)
    created_run(repository, "life-opening-block")
    started = repository.start_generation_attempt(
        "life-opening-block",
        "ordinary-cm",
        "이미 접수된 발화",
        execution_mode=GenerationExecutionMode.INLINE,
        tts_client_id=None,
        lease_seconds=30,
    )
    assert (
        lifecycle.accept(
            finalize_command("life-op-opening-block", run_id="life-opening-block")
        ).state
        is LifecycleCommandState.PENDING
    )
    repository.fail_generation(
        started.job.job_id,
        error_code="PROVIDER_TIMEOUT",
        retryable=True,
        message="",
        claim_attempt=started.job.attempts,
    )

    with pytest.raises(GenerationInProgress, match="lifecycle command accepted"):
        repository.start_opening_attempt(
            "life-opening-block",
            "opening-after-close",
            execution_mode=GenerationExecutionMode.INLINE,
            tts_client_id=None,
            lease_seconds=30,
        )


def test_accept_only_persists_pending_and_another_store_progresses(pg_clean, monkeypatch):
    lifecycle, repository = lifecycle_store(pg_clean)
    created_run(repository, "accept-only")

    def forbidden(*_args, **_kwargs):
        raise AssertionError("admission must not advance under the global capacity lock")

    monkeypatch.setattr(lifecycle, "_advance_locked", forbidden)
    accepted = lifecycle.accept(close_command("accept-only-operation", "accept-only"))
    assert accepted.state is LifecycleCommandState.PENDING
    assert lifecycle.claim_completions(limit=20) == ()
    with pytest.raises(GenerationInProgress):
        repository.start_generation_attempt(
            "accept-only",
            "blocked-after-accept",
            "hello",
            execution_mode=GenerationExecutionMode.INLINE,
            tts_client_id=None,
            lease_seconds=30,
        )
    replacement, _ = lifecycle_store(pg_clean)
    assert replacement.run_ready(limit=20).succeeded == 1
    replayed = replacement.accept(close_command("accept-only-operation", "accept-only"))
    assert replayed.state is LifecycleCommandState.SUCCEEDED
    assert replacement.claim_completions(limit=20)[0].operation_id == accepted.operation_id


def test_full_backlog_still_replays_accepted_operation(pg_clean, monkeypatch):
    lifecycle, repository = lifecycle_store(pg_clean)
    created_run(repository, "life-cap-replay")
    created_run(repository, "life-cap-rejected", user_id="cap-rejected-owner")
    command = close_command("life-cap-replay-op", "life-cap-replay")
    accepted = lifecycle.accept(command)
    with pg_clean.begin() as conn:
        conn.execute(
            sa.text("UPDATE runtime.capacity_counters SET hard_limit=1 WHERE scope='lifecycle'")
        )
    assert lifecycle.accept(command) == accepted
    with pytest.raises(LifecycleBacklogFull):
        lifecycle.accept(
            finalize_command(
                "life-cap-rejected-op", "life-cap-rejected", user_id="cap-rejected-owner"
            )
        )


@pytest.mark.parametrize("first", ["generation", "lifecycle"])
def test_generation_and_lifecycle_admission_serialize_on_run(pg_clean, first):
    """Whichever admission owns the run lock first defines the accepted generation set."""
    from concurrent.futures import ThreadPoolExecutor

    lifecycle, repository = lifecycle_store(pg_clean)
    run_id = f"life-admission-race-{first}"
    created_run(repository, run_id)
    held = threading.Event()
    release = threading.Event()
    first_thread = None
    outcomes = {}

    def hold_first_run_lock(conn, cursor, statement, parameters, context, executemany):
        if (
            threading.get_ident() == first_thread
            and not held.is_set()
            and "chapter_runs" in statement
            and "FOR UPDATE" in statement
        ):
            held.set()
            assert release.wait(5)

    def generation():
        try:
            outcomes["generation"] = repository.start_generation_attempt(
                run_id,
                "racing-message",
                "hello",
                execution_mode=GenerationExecutionMode.INLINE,
                tts_client_id=None,
                lease_seconds=30,
            )
        except GenerationInProgress:
            outcomes["generation"] = "closed"

    def lifecycle_accept():
        outcomes["lifecycle"] = lifecycle.accept(close_command(f"{run_id}-op", run_id))

    operations = {"generation": generation, "lifecycle": lifecycle_accept}

    def run_first():
        nonlocal first_thread
        first_thread = threading.get_ident()
        operations[first]()

    sa.event.listen(pg_clean, "after_cursor_execute", hold_first_run_lock)
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            first_future = pool.submit(run_first)
            try:
                assert held.wait(5)
                other = "lifecycle" if first == "generation" else "generation"
                second_future = pool.submit(operations[other])
            finally:
                release.set()
            first_future.result(timeout=5)
            second_future.result(timeout=5)
    finally:
        release.set()
        sa.event.remove(pg_clean, "after_cursor_execute", hold_first_run_lock)
    assert outcomes["lifecycle"].state is LifecycleCommandState.PENDING
    if first == "generation":
        assert outcomes["generation"] != "closed"
        assert lifecycle.run_ready(limit=20).succeeded == 0
        assert lifecycle.claim_completions(limit=20) == ()
    else:
        assert outcomes["generation"] == "closed"
        assert lifecycle.run_ready(limit=20).succeeded == 1

def _two_independent_ready_commands(pg_clean):
    """Two runs with different owners, each holding one ready command."""

    lifecycle, repository = lifecycle_store(pg_clean)
    for run_id, operation_id, user_id in (
        ("cf1-run-a", "cf1-op-a", "user_alice"),
        ("cf1-run-b", "cf1-op-b", "user_bob"),
    ):
        created_run(repository, run_id, user_id=user_id)
        lifecycle.accept(finalize_command(operation_id, run_id, user_id=user_id))
    return lifecycle


def test_single_claim_execution_telemetry_carries_the_run_id(pg_clean):
    """An execution row used to reach its run only through the command_commit row."""

    lifecycle = _two_independent_ready_commands(pg_clean)
    command_stages.reset()
    try:
        lifecycle.run_one_ready()
        rows = command_stages.drain()
    finally:
        command_stages.reset()

    executions = [row for row in rows if row.get("phase") == "execution_run"]
    assert executions, "no execution_run record was produced"
    assert all(row["run_id"] in {"cf1-run-a", "cf1-run-b"} for row in executions)
    assert all(row["operation_id"] in {"cf1-op-a", "cf1-op-b"} for row in executions)
    assert len({row["run_id"] for row in executions}) == 1


def test_batch_execution_telemetry_also_carries_the_run_id(pg_clean):
    """The same binding on the compatible batch path, where the gap was observed.

    Before this change every execution row left run_id null, so an execution
    sample could only be joined to its run through the command_commit record.
    """

    lifecycle = _two_independent_ready_commands(pg_clean)
    command_stages.reset()
    try:
        progress = lifecycle.run_ready(limit=20)
        rows = command_stages.drain()
    finally:
        command_stages.reset()

    assert progress.claimed == 2
    executions = [row for row in rows if row.get("phase") == "execution_run"]
    assert len(executions) == 4
    assert {row["run_id"] for row in executions} == {"cf1-run-a", "cf1-run-b"}

def test_single_claim_execution_claim_telemetry_learns_the_run_id(pg_clean):
    """The claim phase opens before the row is known, so the run id is learned.

    The open record keeps its null so open and close still pair on the same key;
    the value the span found while it ran belongs in learned. Without this an
    execution_claim sample can only reach its run through the command_commit
    record.
    """

    lifecycle = _two_independent_ready_commands(pg_clean)
    command_stages.reset()
    try:
        lifecycle.run_one_ready()
        rows = command_stages.drain()
    finally:
        command_stages.reset()

    claims = [row for row in rows if row.get("phase") == "execution_claim"]
    opened = [row for row in claims if row["event"] == "command_stage_open"]
    closed = [row for row in claims if row["event"] == "command_stage"]
    assert len(opened) == 1 and len(closed) == 1
    assert opened[0]["run_id"] is None
    assert closed[0]["learned"]["run_id"] in {"cf1-run-a", "cf1-run-b"}


def test_batch_execution_claim_telemetry_learns_no_run_id(pg_clean):
    """A batch claim spans several runs, so it must not name one of them."""

    lifecycle = _two_independent_ready_commands(pg_clean)
    command_stages.reset()
    try:
        lifecycle.run_ready(limit=20)
        rows = command_stages.drain()
    finally:
        command_stages.reset()

    closed = [
        row
        for row in rows
        if row.get("phase") == "execution_claim" and row["event"] == "command_stage"
    ]
    assert len(closed) == 1
    assert "run_id" not in closed[0]["learned"]
