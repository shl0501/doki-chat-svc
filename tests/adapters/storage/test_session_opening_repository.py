"""Turn-0 opening singleton persistence contract for both storage adapters."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from threading import Event
from types import SimpleNamespace

import pytest

from relationship_quest_chat.application.chapter_runtime import ChapterRuntime
from relationship_quest_chat.application.errors import OpeningWindowClosed
from relationship_quest_chat.application.turn_intake import TurnIntake
from relationship_quest_chat.domain.chapter.models import ChapterStatus
from relationship_quest_chat.domain.turn_output import (
    GenerationAttemptDisposition,
    GenerationExecutionMode,
    GenerationStatus,
    OpeningSource,
    TextSegment,
)
from relationship_quest_chat.ports.chapter_run_repository import (
    ConcurrentRunUpdate,
    GenerationInProgress,
    IdempotencyKeyReused,
    StaleGenerationClaim,
)
from tests.support.content import start_kwargs
from tests.support.run_scenarios import commit_turn, created_run, new_contract_run

_OPENING = "여기 처음 와봐."
_OPENING_SEGMENTS = (TextSegment("character-0", _OPENING),)


def _start_opening(
    repository,
    run_id: str,
    client_message_id: str = "open-1",
    *,
    tts_client_id: str | None = "tts-open",
    execution_mode: GenerationExecutionMode = GenerationExecutionMode.INLINE,
    lease_seconds: float = 30,
):
    return repository.start_opening_attempt(
        run_id,
        client_message_id,
        execution_mode=execution_mode,
        tts_client_id=tts_client_id,
        lease_seconds=lease_seconds,
    )


def _fail_opening(repository, started, *, retryable: bool = True) -> None:
    repository.fail_generation(
        started.job.job_id,
        error_code="PROVIDER_TIMEOUT" if retryable else "OPENING_INVARIANT_FAILED",
        retryable=retryable,
        message="",
        claim_attempt=started.job.attempts,
    )


def _pin_commit(
    repository,
    runtime: ChapterRuntime,
    snapshot,
    version: int,
    started,
    *,
    source: OpeningSource,
    text: str = _OPENING,
):
    after = runtime.pin_opening(snapshot, text)
    committed = repository.commit_opening_text(
        started.job.job_id,
        before=snapshot,
        after=after,
        expected_state_version=version,
        claim_attempt=started.job.attempts,
        segments=(TextSegment("character-0", text),),
        source=source,
    )
    return after, committed


def _seed_assessment_backlog(repository, run_id: str) -> None:
    inner = getattr(repository, "_inner", repository)
    enqueue = getattr(inner, "_enqueue", None)
    engine = getattr(inner, "_engine", None)
    if engine is None and callable(enqueue):
        enqueue(run_id, 1)
        enqueue(run_id, 2)
        return
    if engine is not None:
        import sqlalchemy as sa

        with engine.begin() as conn:
            conn.execute(
                sa.text(
                    "INSERT INTO runtime.assessment_jobs (run_id, turn_no) "
                    "VALUES (:run_id, 1), (:run_id, 2)"
                ),
                {"run_id": run_id},
            )
        return
    raise AssertionError("cannot seed assessment jobs on this repository")


def test_first_opening_attempt_is_turn_zero_with_empty_user_text(repository) -> None:
    """Catch an opening job that reuses the ordinary current_turn_no+1 reservation."""
    created_run(repository, "run_open_first")

    started = _start_opening(repository, "run_open_first")

    assert started.disposition is GenerationAttemptDisposition.STARTED
    assert started.job.turn_no == 0
    assert started.job.user_text == ""
    assert started.job.attempts == 1
    job = repository.opening_generation_job("run_open_first")
    assert job is not None
    assert job.job_id == started.job.job_id
    assert job.turn_no == 0
    assert job.user_text == ""


def test_enqueue_opening_attempt_uses_worker_mode_and_empty_user_text(repository) -> None:
    created_run(repository, "run_open_enqueue")

    started = repository.enqueue_opening_attempt(
        "run_open_enqueue", "open-enqueue", tts_client_id="tts-enqueue"
    )

    assert started.job.turn_no == 0
    assert started.job.user_text == ""
    assert started.job.attempts == 1
    assert started.job.execution_mode is GenerationExecutionMode.WORKER
    assert started.job.tts_client_id == "tts-enqueue"


def test_concurrent_opening_clients_create_one_job(repository) -> None:
    """Catch two client ids inserting two turn-0 rows for the same run."""
    created_run(repository, "run_open_race")

    def start(client_message_id: str):
        return _start_opening(repository, "run_open_race", client_message_id)

    with ThreadPoolExecutor(max_workers=2) as pool:
        first, second = tuple(pool.map(start, ("open-a", "open-b")))

    assert first.job.job_id == second.job.job_id
    assert first.job.turn_no == second.job.turn_no == 0
    assert repository.opening_generation_job("run_open_race").job_id == first.job.job_id


def test_client_id_already_used_by_a_regular_job_is_reused_even_with_an_opening(
    repository,
) -> None:
    """Catch opening replay winning over a client key that already names a normal turn."""
    runtime, snapshot, version = created_run(repository, "run_open_reuse")
    started = _start_opening(repository, "run_open_reuse", "open-original")
    snapshot, _committed = _pin_commit(
        repository, runtime, snapshot, version, started, source=OpeningSource.GENERATED
    )
    persisted = repository.load_run("run_open_reuse")
    regular = repository.start_generation_attempt(
        "run_open_reuse",
        "shared-client",
        "hello",
        execution_mode=GenerationExecutionMode.INLINE,
        tts_client_id=None,
        lease_seconds=30,
    )
    after = runtime.commit_dialogue(snapshot, user_message="hello", character_dialogue="응.")
    repository.commit_generation_text(
        regular.job.job_id,
        before=snapshot,
        after=after,
        expected_state_version=persisted.state_version,
        claim_attempt=regular.job.attempts,
        segments=(TextSegment("s1", "응."),),
    )

    with pytest.raises(IdempotencyKeyReused):
        _start_opening(repository, "run_open_reuse", "shared-client")


def test_active_opening_blocks_ordinary_generation_start(repository) -> None:
    created_run(repository, "run_open_blocks_regular")
    _start_opening(repository, "run_open_blocks_regular")

    with pytest.raises(GenerationInProgress):
        repository.start_generation_attempt(
            "run_open_blocks_regular",
            "m-1",
            "hello",
            execution_mode=GenerationExecutionMode.INLINE,
            tts_client_id=None,
            lease_seconds=30,
        )


def test_active_regular_generation_blocks_a_new_opening(repository) -> None:
    created_run(repository, "run_regular_blocks_open")
    repository.start_generation_attempt(
        "run_regular_blocks_open",
        "m-1",
        "hello",
        execution_mode=GenerationExecutionMode.INLINE,
        tts_client_id=None,
        lease_seconds=30,
    )

    with pytest.raises(GenerationInProgress):
        _start_opening(repository, "run_regular_blocks_open")


def test_retryable_failed_opening_retries_the_same_turn_zero_job(repository) -> None:
    """Catch a retry that inserts a second job or advances the reserved turn."""
    created_run(repository, "run_open_retry")
    started = _start_opening(repository, "run_open_retry")
    _fail_opening(repository, started)

    retried = _start_opening(repository, "run_open_retry", "open-retry-2")

    assert retried.disposition is GenerationAttemptDisposition.STARTED
    assert retried.job.job_id == started.job.job_id
    assert retried.job.turn_no == 0
    assert retried.job.user_text == ""
    assert retried.job.attempts == 2


def test_active_regular_generation_blocks_failed_opening_retry(repository) -> None:
    """Catch a failed turn-0 retry fighting the active-run unique constraint."""
    created_run(repository, "run_regular_blocks_open_retry")
    started = _start_opening(repository, "run_regular_blocks_open_retry")
    _fail_opening(repository, started)
    before = repository.opening_generation_job("run_regular_blocks_open_retry")
    regular = repository.start_generation_attempt(
        "run_regular_blocks_open_retry",
        "m-1",
        "hello",
        execution_mode=GenerationExecutionMode.INLINE,
        tts_client_id=None,
        lease_seconds=30,
    )
    assert regular.job.status is GenerationStatus.GENERATING_TEXT

    with pytest.raises(GenerationInProgress):
        _start_opening(repository, "run_regular_blocks_open_retry", "open-retry-2")

    after = repository.opening_generation_job("run_regular_blocks_open_retry")
    assert before is not None
    assert after is not None
    assert after.job_id == before.job_id
    assert after.status is GenerationStatus.FAILED
    assert after.attempts == before.attempts
    assert after.last_error_retryable is True


def test_opening_retry_skips_assessment_backlog_and_turn_plus_one(repository) -> None:
    """Catch opening retry inheriting ordinary generation's backlog and turn+1 guards.

    turn_no=0 is never current_turn_no+1 on a fresh run, so the ordinary retry
    check would raise TurnSuperseded. Two pending assessment jobs would raise
    AssessmentBacklog. Opening retry must ignore both.
    """
    created_run(repository, "run_open_retry_guards")
    started = _start_opening(repository, "run_open_retry_guards")
    _fail_opening(repository, started)
    _seed_assessment_backlog(repository, "run_open_retry_guards")
    assert repository.pending_assessment_count("run_open_retry_guards") >= 2

    retried = _start_opening(repository, "run_open_retry_guards")

    assert retried.job.job_id == started.job.job_id
    assert retried.job.turn_no == 0
    assert retried.job.attempts == 2


def test_committed_regular_turn_closes_the_opening_window_without_mutating_failed_job(
    repository,
) -> None:
    runtime, snapshot, version = created_run(repository, "run_open_closed")
    started = _start_opening(repository, "run_open_closed")
    _fail_opening(repository, started)
    commit_turn(
        repository,
        runtime,
        "run_open_closed",
        snapshot,
        version,
        user_message="안녕",
        character_dialogue="응, 안녕.",
        client_message_id="cm-1",
        enqueue=False,
    )
    before = repository.opening_generation_job("run_open_closed")

    with pytest.raises(OpeningWindowClosed):
        _start_opening(repository, "run_open_closed", "open-late")

    after = repository.opening_generation_job("run_open_closed")
    assert after is not None
    assert after.job_id == before.job_id
    assert after.status is GenerationStatus.FAILED
    assert after.attempts == before.attempts
    assert after.last_error_retryable is True


def test_non_active_run_closes_the_opening_window_at_turn_zero(repository) -> None:
    runtime, snapshot, version = created_run(repository, "run_open_resolving")
    resolving = runtime.begin_finalization(snapshot)
    repository.begin_final(
        "run_open_resolving",
        expected_state_version=version,
        before=snapshot,
        after=resolving,
    )
    persisted = repository.load_run("run_open_resolving")
    assert persisted.snapshot.status is ChapterStatus.RESOLVING
    assert persisted.snapshot.dialogue_turns == ()

    with pytest.raises(OpeningWindowClosed):
        _start_opening(repository, "run_open_resolving")
    assert repository.opening_generation_job("run_open_resolving") is None


def test_pinned_opening_replays_ready_after_a_regular_turn(repository) -> None:
    runtime, snapshot, version = created_run(repository, "run_open_replay")
    started = _start_opening(repository, "run_open_replay")
    snapshot, _committed = _pin_commit(
        repository, runtime, snapshot, version, started, source=OpeningSource.GENERATED
    )
    persisted = repository.load_run("run_open_replay")
    commit_turn(
        repository,
        runtime,
        "run_open_replay",
        snapshot,
        persisted.state_version,
        user_message="안녕",
        character_dialogue="응.",
        client_message_id="cm-1",
        enqueue=False,
    )

    replayed = _start_opening(repository, "run_open_replay", "open-later")

    assert replayed.disposition is GenerationAttemptDisposition.READY_REPLAY
    assert replayed.job.job_id == started.job.job_id
    assert replayed.job.status is GenerationStatus.READY
    assert replayed.terminal is not None
    assert replayed.terminal.payload["source"] == "generated"
    assert replayed.terminal.payload["turnNo"] == 0


def test_already_pinned_run_synthesizes_ready_without_provider_work(repository) -> None:
    """Catch a pinned run that starts a GENERATING job."""
    snapshot = ChapterRuntime().start(
        "run_open_pinned",
        opening_dialogue=_OPENING,
        **start_kwargs(),
    )
    repository.create_run(new_contract_run("run_open_pinned"), initial_snapshot=snapshot)

    started = _start_opening(repository, "run_open_pinned", tts_client_id="tts-pinned")

    # 지금 커밋한 첫 마디다 — 재전송(READY_REPLAY)과 구분해 호출자가 발화를 한 번 보낸다.
    assert started.disposition is GenerationAttemptDisposition.READY_SPEAK
    assert started.job.tts_client_id == "tts-pinned"
    assert started.job.turn_no == 0
    assert started.job.user_text == ""
    assert started.job.status is GenerationStatus.READY
    assert started.job.attempts == 1
    # 준비된 턴은 생성 시도가 없다 — 가짜 `accepted` 를 만들지 않고 terminal 하나다.
    assert started.accepted is None
    assert started.terminal is not None
    assert started.terminal.event_type == "output_ready"
    assert started.terminal.payload["source"] == "pinned"
    assert started.terminal.payload["turnNo"] == 0
    assert started.terminal.payload["attempt"] == 1

    assert started.terminal.payload["executionMode"] == "inline"
    assert [item["text"] for item in started.terminal.payload["segments"]] == [_OPENING]
    # 소리는 프레임에 없다 — 첫 마디도 다른 턴처럼 voice-svc 발화 발행으로 나간다.
    assert "openingAssetId" not in started.terminal.payload
    # 같은 회선의 재요청은 재전송이다 — 발화를 다시 보내지 않도록 READY_REPLAY 다.
    same_line = _start_opening(repository, "run_open_pinned", "open-2", tts_client_id="tts-pinned")
    assert same_line.job.job_id == started.job.job_id
    assert same_line.disposition is GenerationAttemptDisposition.READY_REPLAY
    # 새 회선(다음 통화)이 열면 회선을 갈아 끼우고 다시 읽어 준다 — 옛 mp3 시절엔 통화마다
    # 소리가 있었다.
    again = _start_opening(repository, "run_open_pinned", "open-3", tts_client_id="tts-other")
    assert again.job.job_id == started.job.job_id
    assert again.disposition is GenerationAttemptDisposition.READY_SPEAK
    assert again.job.tts_client_id == "tts-other"
    assert again.terminal == started.terminal
    # 회선 없이 다시 열면(자막만) 재전송이다.
    no_line = _start_opening(repository, "run_open_pinned", "open-4", tts_client_id=None)
    assert no_line.disposition is GenerationAttemptDisposition.READY_REPLAY
    # 플랫폼은 재전송에 target_attempt 를 실어 보낸다 — 그 경로도 새 회선이면 다시 읽어 준다.
    targeted = repository.start_opening_attempt(
        "run_open_pinned",
        "open-5",
        execution_mode=GenerationExecutionMode.INLINE,
        tts_client_id="tts-third",
        lease_seconds=30,
        target_attempt=1,
    )
    assert targeted.disposition is GenerationAttemptDisposition.READY_SPEAK
    assert targeted.job.tts_client_id == "tts-third"
    assert targeted.terminal == started.terminal
    same_targeted = repository.start_opening_attempt(
        "run_open_pinned",
        "open-6",
        execution_mode=GenerationExecutionMode.INLINE,
        tts_client_id="tts-third",
        lease_seconds=30,
        target_attempt=1,
    )
    assert same_targeted.disposition is GenerationAttemptDisposition.READY_REPLAY
    assert again.accepted is None
    events = repository.generation_events_after("run_open_pinned", after_event_id=0)
    assert [e.event_type for e in events] == ["output_ready"]
    assert not hasattr(repository, "claim_presentation_jobs")


@pytest.mark.parametrize("closing", ["resolving", "abandoned"])
def test_delayed_first_pinned_opening_cannot_be_admitted_after_close(repository, closing):
    runtime = ChapterRuntime()
    run_id = "run_delayed_pinned_opening"
    snapshot = runtime.start(run_id, opening_dialogue=_OPENING, **start_kwargs())
    repository.create_run(new_contract_run(run_id), initial_snapshot=snapshot)
    checked_active, dispatch = Event(), Event()

    def delayed_request():
        assert repository.load_run(run_id).snapshot.status is ChapterStatus.ACTIVE
        checked_active.set()
        assert dispatch.wait(5)
        return _start_opening(repository, run_id, "opening-before-end")

    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(delayed_request)
        try:
            assert checked_active.wait(5)
            persisted = repository.load_run(run_id)
            if closing == "resolving":
                repository.begin_final(
                    run_id,
                    expected_state_version=persisted.state_version,
                    before=persisted.snapshot,
                    after=runtime.begin_finalization(persisted.snapshot),
                )
            else:
                repository.abandon_run(
                    run_id,
                    expected_state_version=persisted.state_version,
                    before=persisted.snapshot,
                    after=runtime.abandon_without_settlement(persisted.snapshot),
                )
            # This absence is the API's confirmed-closed reconciliation evidence.
            assert repository.opening_generation_job(run_id) is None
        finally:
            dispatch.set()
        with pytest.raises(OpeningWindowClosed):
            future.result(timeout=5)
    assert repository.opening_generation_job(run_id) is None
    assert repository.generation_job_for_message(run_id, "opening-before-end") is None


def test_existing_pinned_opening_replays_same_terminal_after_close(repository):
    runtime = ChapterRuntime()
    run_id = "run_closed_pinned_replay"
    snapshot = runtime.start(run_id, opening_dialogue=_OPENING, **start_kwargs())
    repository.create_run(new_contract_run(run_id), initial_snapshot=snapshot)
    first = _start_opening(repository, run_id)
    persisted = repository.load_run(run_id)
    repository.abandon_run(
        run_id,
        expected_state_version=persisted.state_version,
        before=persisted.snapshot,
        after=runtime.abandon_without_settlement(persisted.snapshot),
    )
    replay = _start_opening(repository, run_id)
    assert replay.disposition is GenerationAttemptDisposition.READY_REPLAY
    assert replay.job.job_id == first.job.job_id
    assert replay.terminal == first.terminal


def test_commit_opening_text_updates_only_opening(repository) -> None:
    runtime, snapshot, version = created_run(repository, "run_open_commit")
    started = _start_opening(repository, "run_open_commit")
    before = repository.load_run("run_open_commit")

    after, committed = _pin_commit(
        repository, runtime, snapshot, version, started, source=OpeningSource.GENERATED
    )

    persisted = repository.load_run("run_open_commit")
    assert persisted.snapshot.opening_dialogue == _OPENING
    assert persisted.snapshot.dialogue_turns == ()
    assert persisted.snapshot.status is ChapterStatus.ACTIVE
    assert persisted.snapshot.assessed_through_turn == before.snapshot.assessed_through_turn
    assert persisted.snapshot.contract.turn_limit == before.snapshot.contract.turn_limit
    assert persisted.state_version == version + 1
    assert repository.pending_assessment_count("run_open_commit") == 0
    assert committed.job.status is GenerationStatus.READY
    assert committed.job.committed_turn_no == 0
    assert committed.job.committed_segments == _OPENING_SEGMENTS
    assert committed.output_ready.payload["source"] == "generated"
    assert committed.output_ready.payload["turnNo"] == 0
    assert [event.event_type for event in committed.sentence_events] == ["sentence"]
    assert after.opening_dialogue == _OPENING
    events = repository.generation_events_after("run_open_commit", after_event_id=0)
    assert [e.event_type for e in events if e.event_type in {"audio", "video"}] == []
    assert not hasattr(repository, "claim_presentation_jobs")


@pytest.mark.parametrize(
    ("source", "text"),
    [
        (OpeningSource.GENERATED, "생성한 인사."),
        (OpeningSource.FALLBACK, "고정 인사."),
        (OpeningSource.PINNED, "이미 있는 인사."),
    ],
)
def test_commit_opening_text_persists_each_source_on_output_ready(
    repository, source: OpeningSource, text: str
) -> None:
    run_id = f"run_open_source_{source.value}"
    runtime, snapshot, version = created_run(repository, run_id)
    started = _start_opening(repository, run_id, f"open-{source.value}")

    _after, committed = _pin_commit(
        repository, runtime, snapshot, version, started, source=source, text=text
    )

    assert committed.output_ready.payload["source"] == source.value
    assert committed.output_ready.payload["turnNo"] == 0
    assert repository.load_run(run_id).snapshot.opening_dialogue == text


def test_commit_opening_text_fences_stale_state_version_and_claim(repository) -> None:
    runtime, snapshot, version = created_run(repository, "run_open_fence")
    started = _start_opening(repository, "run_open_fence")
    after = runtime.pin_opening(snapshot, _OPENING)

    with pytest.raises(StaleGenerationClaim):
        repository.commit_opening_text(
            started.job.job_id,
            before=snapshot,
            after=after,
            expected_state_version=version,
            claim_attempt=started.job.attempts + 1,
            segments=_OPENING_SEGMENTS,
            source=OpeningSource.GENERATED,
        )
    with pytest.raises(ConcurrentRunUpdate):
        repository.commit_opening_text(
            started.job.job_id,
            before=snapshot,
            after=after,
            expected_state_version=version + 4,
            claim_attempt=started.job.attempts,
            segments=_OPENING_SEGMENTS,
            source=OpeningSource.GENERATED,
        )

    persisted = repository.load_run("run_open_fence")
    assert persisted.snapshot.opening_dialogue is None
    assert persisted.state_version == version
    job = repository.opening_generation_job("run_open_fence")
    assert job is not None
    assert job.status is not GenerationStatus.READY


def test_turn_intake_blocks_sync_generation_while_opening_is_active() -> None:
    """Catch legacy send_message calling the provider during an in-flight opening."""
    job = SimpleNamespace(turn_no=0, status=GenerationStatus.GENERATING_TEXT)
    repository = SimpleNamespace(opening_generation_job=lambda _run_id: job)
    rec = SimpleNamespace(
        snapshot=SimpleNamespace(status=ChapterStatus.ACTIVE),
        pending_final=False,
        pipeline=SimpleNamespace(
            generate_dialogue=lambda **_kwargs: (_ for _ in ()).throw(
                AssertionError("provider must not run")
            )
        ),
    )
    handle = SimpleNamespace(
        require=lambda _run_id, user_id=None: rec,
        _repository=repository,
    )
    intake = TurnIntake(
        handle,  # type: ignore[arg-type]
        query=SimpleNamespace(),  # type: ignore[arg-type]
        settlement=SimpleNamespace(),  # type: ignore[arg-type]
        safety_policy=SimpleNamespace(),  # type: ignore[arg-type]
    )

    with pytest.raises(GenerationInProgress):
        intake.send_message("run_open_sync", "안녕하세요")
