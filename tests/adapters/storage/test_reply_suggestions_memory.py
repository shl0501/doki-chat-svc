"""In-memory reply-suggestion repository behavior (G08).

The PostgreSQL adapter keeps the authoritative claim/fence semantics; this double must
mirror them against the real in-memory chapter repository, so every scenario here drives
actual run transitions (opening commit, dialogue commit, generation enqueue, final) the
same way the application layer does. No fake chapter-repository path exists.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

from relationship_quest_chat.adapters.storage.in_memory import InMemoryChapterRunRepository
from relationship_quest_chat.adapters.storage.reply_suggestions_memory import (
    InMemoryReplySuggestionRepository,
)
from relationship_quest_chat.domain.turn_output import (
    GenerationExecutionMode,
    OpeningSource,
    TextSegment,
)
from relationship_quest_chat.ports.reply_suggestion_repository import (
    FAILURE_EXECUTION_LOST,
    ReplySuggestionClaim,
    ReplySuggestionNotFound,
    ReplySuggestionPins,
    ReplySuggestionStale,
    ReplySuggestionStatus,
    reply_suggestion_item_id,
    reply_suggestion_response_digest,
)
from tests.support.run_scenarios import commit_turn, created_run

OPENING_TEXT = "여기 처음 와봐."
OPENING_SEGMENTS = (TextSegment("character-0", OPENING_TEXT),)


class FakeClock:
    """Timezone-aware UTC datetime callable the repository accepts as clock."""

    def __init__(self) -> None:
        self._now = datetime(2026, 9, 20, 12, 0, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self._now

    def advance(self, seconds: float) -> None:
        self._now += timedelta(seconds=seconds)


def pins(context) -> ReplySuggestionPins:
    return ReplySuggestionPins(
        generation_profile_version_id=context.content_ref.generation_profile_version_id,
        prompt_version="reply-suggester-v1",
        input_policy_version="input-policy-v1",
        model_config_revision="model-config-v1",
    )


DIGEST = reply_suggestion_response_digest(OPENING_TEXT)
INPUT_DIGEST = "b" * 64


def make_repo(run_id: str = "run_sugg01"):
    """ACTIVE run with a committed generated opening and the suggestion repo on top."""

    clock = FakeClock()
    runs = InMemoryChapterRunRepository()
    runtime, snapshot, version = created_run(runs, run_id)
    started = runs.start_opening_attempt(
        run_id,
        "open-1",
        execution_mode=GenerationExecutionMode.INLINE,
        tts_client_id=None,
        lease_seconds=30,
    )
    after = runtime.pin_opening(snapshot, OPENING_TEXT)
    runs.commit_opening_text(
        started.job.job_id,
        before=snapshot,
        after=after,
        expected_state_version=version,
        claim_attempt=started.job.attempts,
        segments=OPENING_SEGMENTS,
        source=OpeningSource.GENERATED,
    )
    repo = InMemoryReplySuggestionRepository(runs, clock=clock)
    return repo, runs, runtime, clock


def claim_of(repo, run_id: str = "run_sugg01", *, basis: int = 0, digest: str = DIGEST):
    context = repo.context(run_id=run_id, user_id="user_alice", based_on_turn_no=basis)
    return repo.claim(
        context=context,
        pins=pins(context),
        input_digest=INPUT_DIGEST if digest == DIGEST else digest,
        lease_seconds=10,
    )


def replies() -> tuple[str, str, str]:
    return ("첫 번째 제안", "두 번째 제안", "세 번째 제안")


def test_owner_id_reads_the_run_owner_without_rehydration():
    repo, runs, _, _ = make_repo()
    assert repo.owner_id("run_sugg01") == "user_alice"


def test_unknown_run_and_foreign_owner_are_the_same_not_found():
    repo, _, _, _ = make_repo()
    for caller in (
        lambda: repo.context(run_id="run_missing", user_id="user_alice", based_on_turn_no=0),
        lambda: repo.context(run_id="run_sugg01", user_id="someone_else", based_on_turn_no=0),
        lambda: repo.read(run_id="run_missing", user_id="user_alice", based_on_turn_no=0),
        lambda: repo.owner_id("run_missing"),
    ):
        with pytest.raises(ReplySuggestionNotFound):
            caller()


def test_context_supports_turn0_opening_and_turn_n_reply():
    repo, runs, runtime, _ = make_repo()
    opening = repo.context(run_id="run_sugg01", user_id="user_alice", based_on_turn_no=0)
    assert opening.eligible
    assert opening.current_turn_no == 0
    assert opening.response_digest == reply_suggestion_response_digest(OPENING_TEXT)
    assert opening.supported is False  # fixture content predates the reply_suggester role

    commit_turn(
        runs,
        runtime,
        "run_sugg01",
        runs.load_run("run_sugg01").snapshot,
        runs.load_run("run_sugg01").state_version,
        user_message="뮤지컬 좋아하세요?",
        character_dialogue="아주 좋아해요.",
        client_message_id="cm-1",
    )
    first = repo.context(run_id="run_sugg01", user_id="user_alice", based_on_turn_no=1)
    assert first.eligible
    assert first.current_turn_no == 1
    assert first.response_digest == reply_suggestion_response_digest("아주 좋아해요.")
    assert not repo.context(run_id="run_sugg01", user_id="user_alice", based_on_turn_no=0).eligible


def test_context_flags_future_turn_without_marking_it_stale_for_get():
    repo, _, _, _ = make_repo()
    future = repo.context(run_id="run_sugg01", user_id="user_alice", based_on_turn_no=5)
    assert future.response_digest is None
    assert not future.eligible


def test_supported_reflects_pinned_content_role_and_locale():
    repo, runs, _, _ = make_repo()
    context = repo.context(run_id="run_sugg01", user_id="user_alice", based_on_turn_no=0)
    assert context.supported is False  # fixture content predates the reply_suggester role

    stored = runs._runs["run_sugg01"]
    content = stored.content
    frame = content.generation.prompt_frame
    if "reply_suggestions" in getattr(type(frame), "__dataclass_fields__", {}):
        frame = replace(frame, reply_suggestions=object())
    generation = replace(
        content.generation,
        prompt_frame=frame,
        model_configs=dict(content.generation.model_configs)
        | {"reply_suggester": content.generation.model_configs["dialogue"]},
    )
    stored.content = replace(content, generation=generation)
    assert not repo.context(run_id="run_sugg01", user_id="user_alice", based_on_turn_no=0).supported
    bundle = replace(content.chapter.prompt_bundle, reply_suggestions=object())
    stored.content = replace(
        content, generation=generation, chapter=replace(content.chapter, prompt_bundle=bundle)
    )
    enabled = repo.context(run_id="run_sugg01", user_id="user_alice", based_on_turn_no=0)
    assert enabled.supported is True
    assert enabled.eligible


def test_claim_finish_and_ready_replay_on_the_opening_turn():
    repo, _, _, _ = make_repo()
    started = claim_of(repo)
    assert isinstance(started, ReplySuggestionClaim)
    assert started.attempt == 1
    assert started.based_on_turn_no == 0
    assert started.response_digest == DIGEST

    assert repo.finish(claim=started, replies=replies()) is True
    ready = repo.read(run_id="run_sugg01", user_id="user_alice", based_on_turn_no=0)
    assert ready is not None
    assert ready.status is ReplySuggestionStatus.READY
    assert ready.suggestions == replies()
    assert [item.id for item in ready.items] == [
        reply_suggestion_item_id(ready.set_id, index) for index in range(3)
    ]

    replay = claim_of(repo)
    assert isinstance(replay, type(ready))
    assert replay.status is ReplySuggestionStatus.READY
    assert replay.set_id == ready.set_id
    assert replay.suggestions == replies()


def test_read_is_none_before_any_claim():
    repo, _, _, _ = make_repo()
    assert repo.read(run_id="run_sugg01", user_id="user_alice", based_on_turn_no=0) is None


def test_next_user_intake_supersedes_the_previous_set():
    repo, runs, runtime, _ = make_repo()
    started = claim_of(repo)
    repo.finish(claim=started, replies=replies())

    snapshot = runs.load_run("run_sugg01").snapshot
    version = runs.load_run("run_sugg01").state_version
    commit_turn(
        runs,
        runtime,
        "run_sugg01",
        snapshot,
        version,
        user_message="다음 질문",
        character_dialogue="다음 대답",
        client_message_id="cm-1",
    )
    stale = repo.read(run_id="run_sugg01", user_id="user_alice", based_on_turn_no=0)
    assert stale is not None
    assert stale.status is ReplySuggestionStatus.STALE
    assert stale.suggestions == ()
    with pytest.raises(ReplySuggestionStale):
        claim_of(repo)


def test_accepted_generation_before_commit_already_supersedes():
    repo, runs, _, _ = make_repo()
    runs.enqueue_generation("run_sugg01", "cm-1", "아직 커밋 전 입력")
    context = repo.context(run_id="run_sugg01", user_id="user_alice", based_on_turn_no=0)
    assert not context.eligible
    assert context.generation_pending is True
    with pytest.raises(ReplySuggestionStale):
        repo.claim(context=context, pins=pins(context), input_digest=INPUT_DIGEST, lease_seconds=10)


def test_resolving_run_is_run_closed():
    repo, runs, runtime, _ = make_repo()
    snapshot = runs.load_run("run_sugg01").snapshot
    version = runs.load_run("run_sugg01").state_version
    after = runtime.begin_final_proposal(
        snapshot, user_message="뮤지컬 같이 가실래요?", evidence="뮤지컬"
    )
    runs.begin_final("run_sugg01", expected_state_version=version, before=snapshot, after=after)
    with pytest.raises(ReplySuggestionStale) as excinfo:
        claim_of(repo)
    assert excinfo.value.failure_code == "RUN_CLOSED"


def test_normal_failure_is_replayed_without_provider_retry():
    repo, _, _, _ = make_repo()
    started = claim_of(repo)
    assert repo.fail(claim=started, failure_code="PROVIDER_TIMEOUT") is True
    replay = claim_of(repo)
    assert replay.status is ReplySuggestionStatus.UNAVAILABLE
    assert replay.failure_code == "PROVIDER_TIMEOUT"


def test_live_lease_is_observed_not_stolen():
    repo, _, _, _ = make_repo()
    started = claim_of(repo)
    observed = claim_of(repo)
    assert isinstance(observed, ReplySuggestionClaim) is False
    assert observed.status is ReplySuggestionStatus.GENERATING
    assert observed.attempt == started.attempt
    # a live lease also fences the old owner's own second finish path implicitly
    assert repo.finish(claim=started, replies=replies()) is True


def test_expired_lease_reclaims_once_with_attempt_two_and_fences_the_old_finish():
    repo, _, _, clock = make_repo()
    first = claim_of(repo)
    clock.advance(11)
    second = claim_of(repo)
    assert isinstance(second, ReplySuggestionClaim)
    assert second.attempt == 2
    assert second.claim_token != first.claim_token
    assert repo.finish(claim=first, replies=replies()) is False
    assert repo.fail(claim=first, failure_code="PROVIDER_TIMEOUT") is False
    assert repo.finish(claim=second, replies=replies()) is True
    ready = repo.read(run_id="run_sugg01", user_id="user_alice", based_on_turn_no=0)
    assert ready is not None and ready.attempt == 2
    # the second attempt's own cutoff window restarted at its re-claim time
    assert ready.completed_at is not None


def test_expired_lease_with_changed_input_is_execution_lost():
    repo, _, _, clock = make_repo()
    claim_of(repo)
    clock.advance(11)
    lost = claim_of(repo, digest="c" * 64)
    assert lost.status is ReplySuggestionStatus.UNAVAILABLE
    assert lost.failure_code == FAILURE_EXECUTION_LOST
    # even the matching digest cannot resurrect a lost slot
    again = claim_of(repo)
    assert again.status is ReplySuggestionStatus.UNAVAILABLE
    assert again.failure_code == FAILURE_EXECUTION_LOST


def test_second_expired_lease_is_execution_lost():
    repo, _, _, clock = make_repo()
    claim_of(repo)
    clock.advance(11)
    second = claim_of(repo)
    assert isinstance(second, ReplySuggestionClaim)
    clock.advance(11)
    lost = claim_of(repo)
    assert lost.status is ReplySuggestionStatus.UNAVAILABLE
    assert lost.failure_code == FAILURE_EXECUTION_LOST


def test_read_projects_expired_lease_as_unavailable_without_writing():
    repo, _, _, clock = make_repo()
    started = claim_of(repo)
    clock.advance(11)
    projected = repo.read(run_id="run_sugg01", user_id="user_alice", based_on_turn_no=0)
    assert projected is not None
    assert projected.status is ReplySuggestionStatus.UNAVAILABLE
    assert projected.failure_code == FAILURE_EXECUTION_LOST
    assert projected.attempt == started.attempt
    # read must not consume the recovery slot: a matching re-claim still wins
    recovered = claim_of(repo)
    assert isinstance(recovered, ReplySuggestionClaim)
    assert recovered.attempt == 2


def test_finish_after_next_commit_closes_the_set_stale():
    repo, runs, runtime, _ = make_repo()
    started = claim_of(repo)
    commit_turn(
        runs,
        runtime,
        "run_sugg01",
        runs.load_run("run_sugg01").snapshot,
        runs.load_run("run_sugg01").state_version,
        user_message="늦게 도착한 입력",
        character_dialogue="늦은 대답",
        client_message_id="cm-1",
    )
    assert repo.finish(claim=started, replies=replies()) is False
    stale = repo.read(run_id="run_sugg01", user_id="user_alice", based_on_turn_no=0)
    assert stale is not None
    assert stale.status is ReplySuggestionStatus.STALE


def test_finish_after_result_cutoff_is_rejected_as_timeout():
    repo, _, _, clock = make_repo()
    started = claim_of(repo)
    clock.advance(3.1)
    assert repo.finish(claim=started, replies=replies()) is False
    timed_out = repo.read(run_id="run_sugg01", user_id="user_alice", based_on_turn_no=0)
    assert timed_out is not None
    assert timed_out.status is ReplySuggestionStatus.UNAVAILABLE
    assert timed_out.failure_code == "TIMEOUT"
    # the set is terminally completed: later claims replay the timeout, not recover
    replay = claim_of(repo)
    assert replay.status is ReplySuggestionStatus.UNAVAILABLE
    assert replay.failure_code == "TIMEOUT"


def test_claim_rejects_context_whose_digest_no_longer_matches():
    repo, runs, runtime, _ = make_repo()
    context = repo.context(run_id="run_sugg01", user_id="user_alice", based_on_turn_no=0)
    commit_turn(
        runs,
        runtime,
        "run_sugg01",
        runs.load_run("run_sugg01").snapshot,
        runs.load_run("run_sugg01").state_version,
        user_message="커밋 이후",
        character_dialogue="이후 대답",
        client_message_id="cm-1",
    )
    with pytest.raises(ReplySuggestionStale):
        repo.claim(context=context, pins=pins(context), input_digest=INPUT_DIGEST, lease_seconds=10)


def test_opening_job_does_not_count_as_pending_generation():
    repo, _, _, _ = make_repo()
    context = repo.context(run_id="run_sugg01", user_id="user_alice", based_on_turn_no=0)
    assert context.generation_pending is False


def test_source_reads_bounded_dialogue_and_assessed_reasons():
    repo, runs, runtime, _ = make_repo()
    # two committed turns, gated run: reason codes exist only up to assessed_through_turn
    for index in (1, 2):
        commit_turn(
            runs,
            runtime,
            "run_sugg01",
            runs.load_run("run_sugg01").snapshot,
            runs.load_run("run_sugg01").state_version,
            user_message=f"질문 {index}",
            character_dialogue=f"대답 {index}",
            client_message_id=f"cm-{index}",
        )
    source = repo.source(run_id="run_sugg01", user_id="user_alice", based_on_turn_no=2)
    assert source.character_reply == "대답 2"
    assert source.user_message == "질문 2"
    assert source.recent_pairs == (("질문 1", "대답 1"),)
    assert source.assessed_through_turn == 0
    assert source.reason_codes_by_turn == ()
    assert source.locale == "ko"
    assert source.background is None

    with pytest.raises(ReplySuggestionStale):
        repo.source(run_id="run_sugg01", user_id="user_alice", based_on_turn_no=3)


def test_source_skips_assessment_only_jobs_for_pending():
    repo, runs, runtime, _ = make_repo()
    commit_turn(
        runs,
        runtime,
        "run_sugg01",
        runs.load_run("run_sugg01").snapshot,
        runs.load_run("run_sugg01").state_version,
        user_message="평가만 접수",
        character_dialogue="대답",
        client_message_id="cm-1",
        enqueue=True,
    )
    context = repo.context(run_id="run_sugg01", user_id="user_alice", based_on_turn_no=1)
    assert context.eligible
    assert context.generation_pending is False


def test_default_clock_supports_real_claim_and_finish():
    _, runs, _, _ = make_repo()
    repo = InMemoryReplySuggestionRepository(runs)
    claim = claim_of(repo)
    assert repo.finish(claim=claim, replies=replies())


def test_invalid_digest_does_not_leave_a_partial_row():
    repo, _, _, _ = make_repo()
    context = repo.context(run_id="run_sugg01", user_id="user_alice", based_on_turn_no=0)
    with pytest.raises(ValueError):
        repo.claim(context=context, pins=pins(context), input_digest="invalid", lease_seconds=10)
    assert repo.read(run_id="run_sugg01", user_id="user_alice", based_on_turn_no=0) is None
