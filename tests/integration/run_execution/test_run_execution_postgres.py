"""Execution state and full transcript pages have separate, bounded read shapes."""

from __future__ import annotations

import pytest
import sqlalchemy as sa

from relationship_quest_chat.adapters.storage.postgres import schema
from relationship_quest_chat.adapters.storage.postgres.repository import (
    PostgresChapterRunRepository,
)
from relationship_quest_chat.application.chapter_runtime import ChapterRuntime
from relationship_quest_chat.content_cli.publish import publish
from relationship_quest_chat.domain.turn_output import GenerationExecutionMode, TextSegment
from relationship_quest_chat.ports.chapter_run_repository import UnknownRun
from tests.support.free_chat_storage import DATA, free_chat_content, new_run

pytestmark = pytest.mark.pg


@pytest.fixture
def free_run(pg_clean, pg_content_clean):
    publish(data_dir=DATA, engine=pg_clean)
    repository = PostgresChapterRunRepository(pg_clean)
    snapshot = new_run(
        repository, "execution", free_chat_content(repository), user_id="execution-owner"
    )
    return repository, snapshot


def test_execution_read_has_one_snapshot_without_historical_payloads(pg_clean, free_run):
    repository, _ = free_run
    with pg_clean.begin() as conn:
        conn.execute(
            schema.dialogue_turns.insert(),
            [
                dict(
                    run_id="execution",
                    turn_no=index,
                    route="NORMAL",
                    user_message=f"user {index}",
                    character_dialogue=f"reply {index}",
                )
                for index in range(1, 1001)
            ],
        )
        conn.execute(
            sa.update(schema.chapter_runs)
            .where(schema.chapter_runs.c.id == "execution")
            .values(current_turn_no=1000)
        )
    statements = []

    def inspect(conn, cursor, statement, parameters, context, many):
        statements.append(statement)
        for forbidden in (
            "dialogue_turns",
            "turn_assessments",
            "relationship_events",
            "topic_events",
            "objective_events",
            ".payload",
        ):
            assert forbidden not in statement.lower()

    sa.event.listen(pg_clean, "before_cursor_execute", inspect)
    try:
        state = repository.load_execution("execution", "execution-owner")
    finally:
        sa.event.remove(pg_clean, "before_cursor_execute", inspect)
    assert len(statements) == 1
    assert state.used_turns == 1000
    assert state.turn_limit is None
    assert state.aggregate.assessed_through_turn == state.assessed_through_turn == 0
    assert state.state_version == 0  # CAS version differs from the delivery control version.
    assert state.control_version > state.state_version
    with pytest.raises(UnknownRun):
        repository.load_execution("execution", "other-owner")


def test_dialogue_pages_keep_full_order_and_release_connection_between_pages(pg_clean, free_run):
    repository, _ = free_run
    with pg_clean.begin() as conn:
        conn.execute(
            schema.dialogue_turns.insert(),
            [
                dict(
                    run_id="execution",
                    turn_no=index,
                    route="NORMAL",
                    user_message=f"user {index}",
                    character_dialogue=f"reply {index}",
                )
                for index in range(1, 1001)
            ],
        )
        conn.execute(
            sa.update(schema.chapter_runs)
            .where(schema.chapter_runs.c.id == "execution")
            .values(current_turn_no=1000)
        )
    pages = repository.read_dialogue_pages(
        "execution", user_id="execution-owner", through_turn=1000, page_size=73
    )
    first = next(pages)
    assert len(first) == 73
    assert pg_clean.pool.checkedout() == 0
    # A concurrently appended future turn must not move the accepted prompt boundary.
    with pg_clean.begin() as conn:
        conn.execute(
            schema.dialogue_turns.insert().values(
                run_id="execution",
                turn_no=1001,
                route="NORMAL",
                user_message="future",
                character_dialogue="future",
            )
        )
    rows = [*first, *(row for page in pages for row in page)]
    assert [row.turn_no for row in rows] == list(range(1, 1001))
    assert [row.character_dialogue for row in rows] == [
        f"reply {index}" for index in range(1, 1001)
    ]
    assert pg_clean.pool.checkedout() == 0
    with pytest.raises(UnknownRun):
        list(repository.read_dialogue_pages("execution", user_id="other-owner", through_turn=1000))


def test_generation_commit_serializes_only_new_dialogue(pg_clean, free_run, monkeypatch):
    import relationship_quest_chat.adapters.storage.postgres.repository as module

    repository, before = free_run
    started = repository.start_generation_attempt(
        "execution",
        "incremental",
        "new user",
        execution_mode=GenerationExecutionMode.INLINE,
        tts_client_id=None,
        lease_seconds=30,
    )
    after = ChapterRuntime().commit_dialogue(
        before, user_message="new user", character_dialogue="new reply"
    )

    def forbid(*args, **kwargs):
        raise AssertionError("generation commit serialized a full snapshot")

    monkeypatch.setattr(module, "snapshot_to_rows", forbid)
    result = repository.commit_generation_text(
        started.job.job_id,
        before=before,
        after=after,
        expected_state_version=0,
        claim_attempt=started.job.attempts,
        segments=(TextSegment("s1", "new reply"),),
    )
    assert result.job.status.value == "READY"
    assert repository.load_run("execution").snapshot.dialogue_turns == after.dialogue_turns


def test_inline_text_preparation_uses_full_paged_history_without_snapshot_hydration(
    pg_clean, free_run, monkeypatch
):
    import asyncio
    from types import SimpleNamespace

    from relationship_quest_chat.application.chapter_generation import DialogueCompleted
    from relationship_quest_chat.application.dialogue import PipelineTextGenerator
    from relationship_quest_chat.application.run_support import history_with_opening

    repository, _ = free_run
    with pg_clean.begin() as conn:
        conn.execute(
            schema.dialogue_turns.insert(),
            [
                dict(
                    run_id="execution",
                    turn_no=index,
                    route="NORMAL",
                    user_message=f"user {index}",
                    character_dialogue=f"reply {index}",
                )
                for index in range(1, 1001)
            ],
        )
        conn.execute(
            sa.update(schema.chapter_runs)
            .where(schema.chapter_runs.c.id == "execution")
            .values(current_turn_no=1000, opening_dialogue="pinned opening")
        )
    expected = history_with_opening(repository.load_run("execution").snapshot)
    started = repository.start_generation_attempt(
        "execution",
        "thin-preparation",
        "next user",
        execution_mode=GenerationExecutionMode.INLINE,
        tts_client_id=None,
        lease_seconds=120,
    )
    inputs = []

    class Pipeline:
        async def stream_dialogue(self, *, persona, prompt_input):
            inputs.append(prompt_input)
            yield DialogueCompleted(SimpleNamespace(dialogue="next reply", completion=None))

    class Factory:
        user_display_name = "display"

        def make(self, **kwargs):
            return Pipeline()

    repository._execution_state_enabled = True

    def forbid(*args, **kwargs):
        raise AssertionError("prompt preparation hydrated full snapshot")

    monkeypatch.setattr(repository, "_persisted", forbid)

    async def run():
        return [
            item async for item in PipelineTextGenerator(repository, Factory()).stream(started.job)
        ]

    generated = asyncio.run(run())[-1]
    assert inputs[0].history == expected
    assert inputs[0].current_user_message == "next user"
    assert generated.execution_state.used_turns == 1000
    assert generated.snapshot is None


def test_inline_execution_commits_from_thin_state_without_fabricated_snapshot(pg_clean, free_run):
    import asyncio
    from types import SimpleNamespace

    from relationship_quest_chat.application.chapter_generation import DialogueCompleted
    from relationship_quest_chat.application.dialogue import PipelineTextGenerator
    from tests.support.inline_fakes import inline_service_for

    repository, _ = free_run
    repository._execution_state_enabled = True

    class Pipeline:
        async def stream_dialogue(self, **kwargs):
            yield DialogueCompleted(SimpleNamespace(dialogue="plain reply", completion=None))

    class Factory:
        user_display_name = "display"

        def make(self, **kwargs):
            return Pipeline()

    async def run():
        service, calls, _ = inline_service_for(
            repository, PipelineTextGenerator(repository, Factory()))
        try:
            session = await service.open("execution", "thin-inline", "plain user")
            events = [event async for event in session.events()]
            assert events[-1].event == "output_ready"
        finally:
            await service.aclose()
            await calls.close()

    asyncio.run(run())
    saved = repository.load_run("execution")
    assert saved.snapshot.dialogue_turns[-1].user_message == "plain user"
    assert saved.snapshot.dialogue_turns[-1].character_dialogue == "plain reply"


def test_inline_execution_prompt_gets_observation_but_storage_does_not(pg_clean, free_run):
    import asyncio
    from types import SimpleNamespace

    from relationship_quest_chat.application.chapter_generation import DialogueCompleted
    from relationship_quest_chat.application.dialogue import PipelineTextGenerator
    from relationship_quest_chat.domain.prompting.observation import ObservationItem
    from tests.support.inline_fakes import inline_service_for

    repository, _ = free_run
    repository._execution_state_enabled = True
    observation = (ObservationItem("face.smile", 0.0, for_s=3.0),)
    inputs = []

    class Pipeline:
        async def stream_dialogue(self, *, persona, prompt_input):
            inputs.append(prompt_input)
            yield DialogueCompleted(SimpleNamespace(dialogue="observed reply", completion=None))

    class Factory:
        user_display_name = "display"

        def make(self, **kwargs):
            return Pipeline()

    async def run():
        service, calls, _ = inline_service_for(
            repository, PipelineTextGenerator(repository, Factory()))
        try:
            session = await service.open(
                "execution", "observed-inline", "observed user", observation=observation
            )
            events = [event async for event in session.events()]
            assert events[-1].event == "output_ready"
        finally:
            await service.aclose()
            await calls.close()

    asyncio.run(run())
    assert repository.load_execution("execution", "execution-owner").locale == "ko"
    assert inputs[0].observation == observation
    assert inputs[0].observation_locale == "ko"
    saved = repository.load_run("execution")
    assert saved.snapshot.dialogue_turns[-1].user_message == "observed user"
    with pg_clean.connect() as conn:
        for table in (
            schema.dialogue_turns,
            schema.generation_jobs,
            schema.generation_events,
            schema.run_events,
        ):
            dumped = repr(conn.execute(sa.select(table)).all())
            assert "face.smile" not in dumped
            assert "웃는 표정" not in dumped


def test_delta_commit_fences_versions_attempts_and_ready_replays(pg_clean, free_run):
    from relationship_quest_chat.domain.run_execution import append_dialogue_delta
    from relationship_quest_chat.ports.chapter_run_repository import (
        ConcurrentRunUpdate,
        StaleGenerationClaim,
    )

    repository, _ = free_run
    started = repository.start_generation_attempt(
        "execution",
        "fenced",
        "user",
        execution_mode=GenerationExecutionMode.INLINE,
        tts_client_id=None,
        lease_seconds=30,
    )
    state = repository.load_execution("execution", "execution-owner")
    delta = append_dialogue_delta(state, user_message="user", character_dialogue="reply")

    def commit(attempt, version):
        return repository.commit_generation_delta(
            started.job.job_id,
            attempt=attempt,
            expected_version=version,
            dialogue_delta=delta,
            segments=(TextSegment("s1", "reply"),),
        )

    with pytest.raises(ConcurrentRunUpdate):
        commit(started.job.attempts, 99)
    with pytest.raises(StaleGenerationClaim):
        commit(started.job.attempts + 1, 0)
    first = commit(started.job.attempts, 0)
    assert commit(started.job.attempts, 0).output_ready == first.output_ready
    with pytest.raises(StaleGenerationClaim):
        commit(started.job.attempts + 1, 0)
    with pg_clean.connect() as conn:
        assert (
            conn.execute(sa.select(sa.func.count()).select_from(schema.dialogue_turns)).scalar_one()
            == 1
        )


def test_paged_lineage_matches_existing_archive_contract_without_ledgers(
    pg_clean, pg_content_clean, monkeypatch
):
    from relationship_quest_chat.application.assessment_input import lineage_archives_for
    from relationship_quest_chat.application.dialogue import PipelineTextGenerator
    from tests.support.free_chat_journey import completed_park_sera_playthrough
    from tests.support.free_chat_sessions import USER, resume_session_call, session_store

    publish(data_dir=DATA, engine=pg_clean)
    repository = PostgresChapterRunRepository(pg_clean)
    store = session_store(repository)
    completed_park_sera_playthrough(store, USER)
    old = resume_session_call(store, "old-call")["runId"]
    initial = repository.load_run(old)
    started = repository.start_generation_attempt(
        old,
        "old-line",
        "past user",
        execution_mode=GenerationExecutionMode.INLINE,
        tts_client_id=None,
        lease_seconds=30,
    )
    after = ChapterRuntime().commit_dialogue(
        initial.snapshot, user_message="past user", character_dialogue="past reply"
    )
    repository.commit_generation_text(
        started.job.job_id,
        before=initial.snapshot,
        after=after,
        expected_state_version=initial.state_version,
        claim_attempt=started.job.attempts,
        segments=(TextSegment("s1", "past reply"),),
    )
    current = resume_session_call(store, "current-call")["runId"]
    expected = lineage_archives_for(repository, repository.load_run(current))
    started = repository.start_generation_attempt(
        current,
        "current-line",
        "current user",
        execution_mode=GenerationExecutionMode.INLINE,
        tts_client_id=None,
        lease_seconds=30,
    )

    class Factory:
        user_display_name = "display"

        def make(self, **kwargs):
            return object()

    def forbid(*args, **kwargs):
        raise AssertionError("lineage preparation hydrated historical ledger state")

    monkeypatch.setattr(repository, "_persisted", forbid)
    state, _, _, prompt = PipelineTextGenerator(repository, Factory())._prepare_execution(
        started.job
    )
    assert prompt.prior_chapter_transcripts == expected
    assert len(expected) == 4
    assert state.run_id == current


def test_thin_transition_preserves_gated_budget_boundary(pg_clean, pg_content_clean):
    from relationship_quest_chat.domain.run_execution import append_dialogue_delta
    from tests.support.free_chat_storage import gated_content

    publish(data_dir=DATA, engine=pg_clean)
    repository = PostgresChapterRunRepository(pg_clean)
    initial = new_run(
        repository, "gated-execution", gated_content(repository), user_id="execution-owner"
    )
    limit = initial.contract.turn_limit
    assert limit is not None
    with pg_clean.begin() as conn:
        conn.execute(
            schema.dialogue_turns.insert(),
            [
                dict(
                    run_id="gated-execution",
                    turn_no=index,
                    route="NORMAL",
                    user_message=f"user {index}",
                    character_dialogue=f"reply {index}",
                )
                for index in range(1, limit)
            ],
        )
        conn.execute(
            sa.update(schema.chapter_runs)
            .where(schema.chapter_runs.c.id == "gated-execution")
            .values(current_turn_no=limit - 1)
        )
    before = repository.load_run("gated-execution")
    expected = ChapterRuntime().commit_dialogue(
        before.snapshot, user_message="last user", character_dialogue="last reply"
    )
    state = repository.load_execution("gated-execution", "execution-owner")
    delta = append_dialogue_delta(state, user_message="last user", character_dialogue="last reply")
    assert delta.status == expected.status
    started = repository.start_generation_attempt(
        "gated-execution",
        "last",
        "last user",
        execution_mode=GenerationExecutionMode.INLINE,
        tts_client_id=None,
        lease_seconds=30,
    )
    repository.commit_generation_delta(
        started.job.job_id,
        attempt=started.job.attempts,
        expected_version=state.state_version,
        dialogue_delta=delta,
        segments=(TextSegment("s1", "last reply"),),
    )
    assert repository.load_run("gated-execution").snapshot == expected


@pytest.mark.parametrize("history", [0, 10, 100, 1000])
def test_thin_projector_preserves_full_canonical_ledgers(pg_clean, free_run, monkeypatch, history):
    from dataclasses import replace

    from relationship_quest_chat.adapters.storage.chapter_serde import snapshot_to_rows
    from relationship_quest_chat.assessment_worker.projector import project_assessment_results
    from relationship_quest_chat.domain.assessment.models import TurnAssessment
    from relationship_quest_chat.domain.chapter.snapshot import DialogueTurn
    from relationship_quest_chat.domain.relationship.models import RelationshipAxis
    from relationship_quest_chat.domain.relationship.rules import RelationshipRuleSet
    from relationship_quest_chat.ports.chapter_run_repository import StoredAssessmentResult
    from tests.support.free_chat_storage import gated_content
    from tests.support.proposals import impact
    from tests.support.run_scenarios import MUSICAL_LINE, musical_disclosure

    repository, _ = free_run
    initial = new_run(repository, "project-long", gated_content(repository))
    content = repository.load_run(initial.run_id).content
    pin = content.chapter.prompt_bundle.assessment
    rules = RelationshipRuleSet.for_version(pin.relationship_rule_set_version)
    assessment = TurnAssessment(
        impacts=(impact(RelationshipAxis.FAMILIARITY, "SHARED_INTEREST"),),
        topic_event_candidates=(musical_disclosure(),),
        meaningful=True,
    )
    runtime = ChapterRuntime()
    snapshot = initial
    for turn_no in range(1, history + 1):
        # Synthetic persisted history stresses serialization independently of chapter budget.
        snapshot = replace(
            snapshot,
            dialogue_turns=(
                *snapshot.dialogue_turns,
                DialogueTurn(turn_no, "hello", MUSICAL_LINE),
            ),
        )
        snapshot = runtime.submit_assessment(
            snapshot, turn_no=turn_no, assessment=assessment, relationship_rules=rules
        )
    rows = snapshot_to_rows(snapshot)
    with pg_clean.begin() as conn:
        repository._append(
            conn,
            initial.run_id,
            {
                name: list(getattr(rows, name))
                for name in (
                    "dialogue_turns",
                    "turn_assessments",
                    "relationship_events",
                    "topic_events",
                    "objective_events",
                )
            },
            assessor_version=pin.prompt_version,
        )
        conn.execute(
            sa.update(schema.chapter_run_aggregate)
            .where(schema.chapter_run_aggregate.c.run_id == initial.run_id)
            .values(**rows.aggregate)
        )
        conn.execute(
            sa.update(schema.chapter_runs)
            .where(schema.chapter_runs.c.id == initial.run_id)
            .values(**rows.run_fields)
        )
    pending = replace(
        snapshot,
        dialogue_turns=(
            *snapshot.dialogue_turns,
            DialogueTurn(history + 1, "hello", MUSICAL_LINE),
        ),
    )
    repository.commit_turn(
        initial.run_id,
        expected_state_version=0,
        before=snapshot,
        after=pending,
        client_message_id="last",
        enqueue_assessment=True,
    )
    (claim,) = repository.claim_assessment_jobs(batch=1, lease_seconds=300)
    repository.store_claimed_assessment_result(
        initial.run_id,
        claim_version=claim.claim_version,
        result=StoredAssessmentResult(
            turn_no=history + 1,
            assessment=assessment,
            assessor_version=pin.prompt_version,
            relationship_rule_set_version=pin.relationship_rule_set_version,
            input_fingerprint="f" * 64,
            content_ref=content.ref,
        ),
    )
    expected = runtime.submit_assessment(
        pending, turn_no=history + 1, assessment=assessment, relationship_rules=rules
    )
    repository._execution_state_enabled = True
    reads = []

    def record_reads(conn, cursor, statement, parameters, context, many):
        if statement.lstrip().upper().startswith("SELECT") and any(
            f"runtime.{table}" in statement
            for table in (
                "dialogue_turns",
                "turn_assessments",
                "relationship_events",
                "topic_events",
                "objective_events",
                "assessment_results",
            )
        ):
            reads.append((statement, cursor.rowcount))

    sa.event.listen(pg_clean, "after_cursor_execute", record_reads)
    try:
        with monkeypatch.context() as patch:

            def forbidden(*args, **kwargs):
                raise AssertionError("thin projection hydrated full historical snapshot")

            patch.setattr(repository, "_persisted", forbidden)
            result = repository.project_assessment_results(
                initial.run_id, projector=project_assessment_results
            )
    finally:
        sa.event.remove(pg_clean, "after_cursor_execute", record_reads)
    assert sum(count for _, count in reads) <= 4
    assert result.assessed_through_turn == history + 1
    actual = repository.load_run(initial.run_id).snapshot
    assert actual == expected
    assert actual.evidence_ledger.digest == expected.evidence_ledger.digest
    assert actual.topic_ledger.digest == expected.topic_ledger.digest
    assert actual.objective_ledger.digest == expected.objective_ledger.digest
