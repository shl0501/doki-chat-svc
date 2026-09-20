"""Real transactions: claim identity, process races, stale admission and late SDK results."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace

import pytest
import sqlalchemy as sa

from relationship_quest_chat.adapters.storage.postgres.reply_suggestions import (
    PostgresReplySuggestionRepository,
)
from relationship_quest_chat.adapters.storage.postgres.schema import reply_suggestion_sets as sets
from relationship_quest_chat.ports.reply_suggestion_repository import (
    ReplySuggestionClaim,
    ReplySuggestionNotFound,
    ReplySuggestionPins,
    ReplySuggestionStatus,
)
from tests.support.generation_jobs import begin_close, commit_ready_text, start_inline_attempt
from tests.support.run_scenarios import created_run, postgres_contract_repository

pytestmark = pytest.mark.pg
TEXTS = ("어떤 점이 좋았어요?", "그 이야기를 더 듣고 싶어요.", "말해 줘서 고마워요.")


@pytest.fixture
def prepared(pg_clean):
    runs = postgres_contract_repository(pg_clean)
    created_run(runs, "suggestion-pg", user_id="owner")
    job = start_inline_attempt(runs, "suggestion-pg", "message-1").job
    commit_ready_text(runs, "suggestion-pg", job.job_id, job, text="어떤 이야기가 좋아요?")
    repo = PostgresReplySuggestionRepository(pg_clean)
    context = repo.context(run_id="suggestion-pg", user_id="owner", based_on_turn_no=1)
    pins = ReplySuggestionPins(context.content_ref.generation_profile_version_id, "p", "i", "m")
    return repo, runs, context, pins, pg_clean


def claim(prepared, **overrides):
    repo, _, context, pins, _ = prepared
    return repo.claim(
        context=context, pins=pins, input_digest=overrides.get("digest", "a" * 64), lease_seconds=10
    )


def read(prepared):
    return prepared[0].read(run_id="suggestion-pg", user_id="owner", based_on_turn_no=1)


def test_ready_replay_and_concurrent_single_claim(prepared):
    repo, _, _, _, _ = prepared
    with ThreadPoolExecutor(2) as pool:
        outcomes = list(pool.map(lambda _: claim(prepared), range(2)))
    owned = [r for r in outcomes if isinstance(r, ReplySuggestionClaim)]
    assert len(owned) == 1
    assert repo.finish(claim=owned[0], replies=TEXTS)
    first = read(prepared)
    again = claim(prepared)
    assert first.items == again.items
    assert first.status is ReplySuggestionStatus.READY


def test_owner_and_unknown_are_indistinguishable(prepared):
    repo = prepared[0]
    for run, user in [("suggestion-pg", "other"), ("missing", "owner")]:
        with pytest.raises(ReplySuggestionNotFound):
            repo.context(run_id=run, user_id=user, based_on_turn_no=1)


def test_next_admission_invalidates_and_fences_inflight(prepared):
    repo, runs, _, _, _ = prepared
    owned = claim(prepared)
    start_inline_attempt(runs, "suggestion-pg", "message-2")
    assert not repo.finish(claim=owned, replies=TEXTS)
    assert read(prepared).status is ReplySuggestionStatus.STALE
    assert read(prepared).suggestions == ()


def test_finalization_invalidates_ready(prepared):
    repo, runs, _, _, _ = prepared
    assert repo.finish(claim=claim(prepared), replies=TEXTS)
    begin_close(runs, "suggestion-pg")
    assert read(prepared).status is ReplySuggestionStatus.STALE


def test_expired_claim_recovered_once_and_old_token_rejected(prepared):
    repo, _, _, _, engine = prepared
    old = claim(prepared)
    with engine.begin() as conn:
        conn.execute(
            sa.update(sets).values(lease_expires_at=sa.func.now() - sa.text("interval '1 second'"))
        )
    assert read(prepared).failure_code == "EXECUTION_LOST"
    new = claim(prepared)
    assert new.attempt == 2 and new.set_id == old.set_id
    assert not repo.finish(claim=old, replies=TEXTS)
    assert repo.finish(claim=new, replies=TEXTS)


def test_changed_input_cannot_recover_crashed_claim(prepared):
    _, _, _, _, engine = prepared
    claim(prepared)
    with engine.begin() as conn:
        conn.execute(
            sa.update(sets).values(lease_expires_at=sa.func.now() - sa.text("interval '1 second'"))
        )
    result = claim(prepared, digest="b" * 64)
    assert result.failure_code == "EXECUTION_LOST"
    assert result.status is ReplySuggestionStatus.UNAVAILABLE
    assert claim(prepared).status is ReplySuggestionStatus.UNAVAILABLE


def test_result_cutoff_is_independent_of_lease(prepared):
    repo, _, _, _, engine = prepared
    owned = claim(prepared)
    with engine.begin() as conn:
        conn.execute(
            sa.update(sets).values(result_deadline=sa.func.now() - sa.text("interval '1 second'"))
        )
    assert not repo.finish(claim=owned, replies=TEXTS)
    assert read(prepared).failure_code == "TIMEOUT"
    assert claim(prepared).status is ReplySuggestionStatus.UNAVAILABLE


def test_failed_result_is_terminal_and_wrong_profile_rejected(prepared):
    repo, _, context, pins, _ = prepared
    with pytest.raises(ValueError):
        repo.claim(
            context=context,
            pins=replace(pins, generation_profile_version_id=999999),
            input_digest="a" * 64,
            lease_seconds=10,
        )
    assert read(prepared) is None
    owned = claim(prepared)
    assert repo.fail(claim=owned, failure_code="INVALID_OUTPUT")
    assert read(prepared).failure_code == "INVALID_OUTPUT"
    assert claim(prepared).status is ReplySuggestionStatus.UNAVAILABLE
