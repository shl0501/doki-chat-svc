"""Bounded reads: owner/eligibility context and the dialogue window behind source.

These tests exercise the read half of the reply-suggestion port only. Claim,
finish and fail live in ReplySuggestionWrites and are covered by the sibling
test_repository_postgres.py; nothing here touches a set row.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
import sqlalchemy as sa

from relationship_quest_chat.adapters.llm.reply_suggestions import (
    render_reply_suggestion_request,
)
from relationship_quest_chat.adapters.storage.postgres.reply_suggestions import (
    PostgresReplySuggestionRepository,
)
from relationship_quest_chat.adapters.storage.postgres.schema import (
    chapter_run_aggregate,
    chapter_runs,
    generation_jobs,
    relationship_events,
)
from relationship_quest_chat.application.chapter_runtime import ChapterRuntime
from relationship_quest_chat.ports.chapter_run_repository import NewRun
from relationship_quest_chat.ports.reply_suggestion_repository import (
    FAILURE_RUN_CLOSED,
    FAILURE_SUPERSEDED,
    ReplySuggestionClaim,
    ReplySuggestionNotFound,
    ReplySuggestionPins,
    ReplySuggestionStale,
    ReplySuggestionStatus,
    reply_suggestion_response_digest,
)
from tests.support.content import ACTIVE_CH1_UID, ACTIVE_CHARACTER_UID
from tests.support.generation_jobs import begin_close, commit_ready_text, start_inline_attempt
from tests.support.run_scenarios import (
    READY_STEPS,
    commit_turn,
    created_run,
    play_ready_turns,
    postgres_contract_repository,
)

pytestmark = pytest.mark.pg

OPENING = "안녕하세요, 오늘 시간 내주셔서 고마워요."
COMMITTED = "그렇게 말해주니 마음이 놓이네요."
OWNER = "owner-a"
ALICE = "user_alice"
ACTIVE_RUN = "reader-active-content"
ACTIVE_REPLIES = (
    "말씀하신 전시 같이 보러 가도 될까요?",
    "오늘 이야기 오래 기억에 남을 것 같아요.",
    "다음에 또 시간 내주시면 좋겠어요.",
)
READY_REASONS = (
    frozenset({"SHARED_INTEREST"}),
    frozenset({"RESPECTFUL_CURIOSITY"}),
    frozenset({"THOUGHTFUL_SELF_DISCLOSURE"}),
    frozenset({"EMPATHETIC_RESPONSE"}),
)


@pytest.fixture(scope="module")
def published(pg_engine):
    """Publish fixture content once; pg_clean only truncates the runtime schema."""

    return postgres_contract_repository(pg_engine)


@pytest.fixture
def runs(pg_clean, published):
    return published


@pytest.fixture
def repo(pg_clean, runs):
    return PostgresReplySuggestionRepository(pg_clean)


def set_run(engine, run_id: str, **values) -> None:
    """Pin runtime columns that created_run does not expose (opening, locale, donor)."""

    with engine.begin() as conn:
        conn.execute(sa.update(chapter_runs).where(chapter_runs.c.id == run_id).values(**values))


def test_owner_id_reads_owner_and_hides_unknown_run(repo, runs):
    created_run(runs, "reader-owner", user_id=OWNER)

    assert repo.owner_id("reader-owner") == OWNER
    with pytest.raises(ReplySuggestionNotFound):
        repo.owner_id("reader-missing")


def test_context_hides_foreign_and_unknown_runs(repo, runs):
    created_run(runs, "reader-owned", user_id=OWNER)

    with pytest.raises(ReplySuggestionNotFound):
        repo.context(run_id="reader-owned", user_id="other", based_on_turn_no=0)
    with pytest.raises(ReplySuggestionNotFound):
        repo.context(run_id="reader-missing", user_id=OWNER, based_on_turn_no=0)


def test_context_hashes_pinned_opening_before_any_admission(repo, runs, pg_clean):
    created_run(runs, "reader-opening", user_id=OWNER)
    set_run(pg_clean, "reader-opening", opening_dialogue=OPENING)

    context = repo.context(run_id="reader-opening", user_id=OWNER, based_on_turn_no=0)

    assert context.current_turn_no == 0
    assert context.response_digest == reply_suggestion_response_digest(OPENING)
    assert context.admission_closed is False
    assert context.generation_pending is False
    assert context.eligible is True
    assert context.stale_failure_code is None


def test_context_without_confirmed_text_is_not_eligible(repo, runs, pg_clean):
    created_run(runs, "reader-unconfirmed", user_id=OWNER)
    set_run(pg_clean, "reader-unconfirmed", opening_dialogue=None)

    opening = repo.context(run_id="reader-unconfirmed", user_id=OWNER, based_on_turn_no=0)
    assert opening.response_digest is None
    assert opening.eligible is False
    assert opening.stale_failure_code == FAILURE_SUPERSEDED

    future = repo.context(run_id="reader-unconfirmed", user_id=OWNER, based_on_turn_no=3)
    assert future.response_digest is None
    assert future.eligible is False
    assert future.stale_failure_code == FAILURE_SUPERSEDED


def test_committed_turn_digest_and_next_admission_blocks_reuse(repo, runs, pg_clean):
    created_run(runs, "reader-committed", user_id=OWNER)
    set_run(pg_clean, "reader-committed", opening_dialogue=OPENING)
    job = start_inline_attempt(runs, "reader-committed", "message-1").job
    commit_ready_text(runs, "reader-committed", job.job_id, job, text=COMMITTED)

    current = repo.context(run_id="reader-committed", user_id=OWNER, based_on_turn_no=1)
    assert current.current_turn_no == 1
    assert current.response_digest == reply_suggestion_response_digest(COMMITTED)
    assert current.generation_pending is False
    assert current.eligible is True

    start_inline_attempt(runs, "reader-committed", "message-2")

    pending = repo.context(run_id="reader-committed", user_id=OWNER, based_on_turn_no=1)
    assert pending.generation_pending is True
    assert pending.eligible is False


def test_failed_admission_still_counts_as_pending(repo, runs, pg_clean):
    created_run(runs, "reader-failed", user_id=OWNER)
    set_run(pg_clean, "reader-failed", opening_dialogue=OPENING)
    job = start_inline_attempt(runs, "reader-failed", "message-1").job
    commit_ready_text(runs, "reader-failed", job.job_id, job, text=COMMITTED)
    later = start_inline_attempt(runs, "reader-failed", "message-2").job
    with pg_clean.begin() as conn:
        conn.execute(
            sa.update(generation_jobs)
            .where(generation_jobs.c.job_id == later.job_id)
            .values(status="FAILED")
        )

    context = repo.context(run_id="reader-failed", user_id=OWNER, based_on_turn_no=1)

    assert context.generation_pending is True
    assert context.eligible is False


def test_finalization_closes_admission(repo, runs, pg_clean):
    created_run(runs, "reader-closed", user_id=OWNER)
    set_run(pg_clean, "reader-closed", opening_dialogue=OPENING)
    job = start_inline_attempt(runs, "reader-closed", "message-1").job
    commit_ready_text(runs, "reader-closed", job.job_id, job, text=COMMITTED)
    begin_close(runs, "reader-closed")

    context = repo.context(run_id="reader-closed", user_id=OWNER, based_on_turn_no=1)

    assert context.admission_closed is True
    assert context.eligible is False
    assert context.stale_failure_code == FAILURE_RUN_CLOSED


def test_turn_limit_closes_admission(repo, runs):
    runtime, snapshot, version = play_ready_turns(runs, "reader-limit")
    for turn_no in range(5, 11):
        snapshot, version = commit_turn(
            runs,
            runtime,
            "reader-limit",
            snapshot,
            version,
            user_message=f"사용자 발화 {turn_no}",
            character_dialogue=f"캐릭터 대사 {turn_no}",
            client_message_id=f"reader-limit-cm-{turn_no}",
            enqueue=False,
        )

    context = repo.context(run_id="reader-limit", user_id=ALICE, based_on_turn_no=10)

    assert context.current_turn_no == 10
    assert context.admission_closed is True
    assert context.eligible is False
    assert context.stale_failure_code == FAILURE_RUN_CLOSED


def test_context_on_reuses_caller_transaction_when_holding_a_lock(repo, runs, pg_clean):
    created_run(runs, "reader-inline", user_id=OWNER)
    set_run(pg_clean, "reader-inline", opening_dialogue=OPENING)

    with pg_clean.begin() as conn:
        conn.execute(
            sa.select(chapter_runs.c.id)
            .where(chapter_runs.c.id == "reader-inline")
            .with_for_update()
        )
        timeout_before = conn.scalar(sa.text("SHOW lock_timeout"))
        context = repo.context_on(conn, run_id="reader-inline", user_id=OWNER, based_on_turn_no=0)
        assert conn.in_transaction()
        assert conn.scalar(sa.text("SHOW lock_timeout")) == timeout_before

    assert context.eligible is True
    assert context.response_digest == reply_suggestion_response_digest(OPENING)


def test_source_reads_basis_pair_recent_window_and_assessed_reasons(repo, runs):
    play_ready_turns(runs, "reader-source")

    context = repo.context(run_id="reader-source", user_id=ALICE, based_on_turn_no=4)
    source = repo.source(run_id="reader-source", user_id=ALICE, based_on_turn_no=4)

    assert (source.user_message, source.character_reply) == (READY_STEPS[3][0], READY_STEPS[3][1])
    assert source.recent_pairs == (
        (READY_STEPS[1][0], READY_STEPS[1][1]),
        (READY_STEPS[2][0], READY_STEPS[2][1]),
    )
    assert source.carryover_pairs == ()
    assert source.assessed_through_turn == 4
    assert source.reason_codes_by_turn == READY_REASONS
    assert source.locale == "ko"
    assert source.background is None
    assert source.content.ref == context.content_ref
    assert source.content.chapter.prompt_bundle.reply_suggestions is None


def test_source_reason_window_stops_at_assessment_watermark(repo, runs):
    """A committed but unassessed turn must not leak its reasons into the context."""

    runtime, snapshot, version = play_ready_turns(runs, "reader-watermark")
    snapshot, version = commit_turn(
        runs,
        runtime,
        "reader-watermark",
        snapshot,
        version,
        user_message="오늘 정말 즐거웠어요.",
        character_dialogue="저도 그랬어요.",
        client_message_id="reader-watermark-cm-5",
        enqueue=False,
    )

    source = repo.source(run_id="reader-watermark", user_id=ALICE, based_on_turn_no=5)

    assert (source.user_message, source.character_reply) == (
        "오늘 정말 즐거웠어요.",
        "저도 그랬어요.",
    )
    assert source.assessed_through_turn == 4
    assert source.reason_codes_by_turn == READY_REASONS
    assert source.recent_pairs == (
        (READY_STEPS[2][0], READY_STEPS[2][1]),
        (READY_STEPS[3][0], READY_STEPS[3][1]),
    )


def test_source_reason_window_is_capped_at_ten_turns(repo, runs, pg_clean):
    """Twelve assessed turns still yield only the first ten, in turn order."""

    created_run(runs, "reader-cap", user_id=OWNER)
    set_run(pg_clean, "reader-cap", opening_dialogue=OPENING, assessed_through_turn=12)
    with pg_clean.begin() as conn:
        conn.execute(
            sa.update(chapter_run_aggregate)
            .where(chapter_run_aggregate.c.run_id == "reader-cap")
            .values(assessed_through_turn=12)
        )
        conn.execute(
            sa.insert(relationship_events),
            [
                {
                    "run_id": "reader-cap",
                    "turn_no": turn_no,
                    "seq": 0,
                    "kind": "TURN",
                    "payload": {"reasonCodes": [f"CODE_{turn_no}"]},
                }
                for turn_no in range(1, 13)
            ],
        )

    source = repo.source(run_id="reader-cap", user_id=OWNER, based_on_turn_no=0)

    assert source.assessed_through_turn == 12
    assert source.reason_codes_by_turn == tuple(
        frozenset({f"CODE_{turn_no}"}) for turn_no in range(1, 11)
    )


def test_source_opening_basis_has_no_history(repo, runs, pg_clean):
    created_run(runs, "reader-opening-source", user_id=OWNER)
    set_run(pg_clean, "reader-opening-source", opening_dialogue=OPENING)

    source = repo.source(run_id="reader-opening-source", user_id=OWNER, based_on_turn_no=0)

    assert source.user_message is None
    assert source.character_reply == OPENING
    assert source.recent_pairs == ()
    assert source.reason_codes_by_turn == ()
    assert source.assessed_through_turn == 0


def test_source_rejects_unconfirmed_and_out_of_range_basis(repo, runs, pg_clean):
    created_run(runs, "reader-stale", user_id=OWNER)

    with pytest.raises(ReplySuggestionStale):
        repo.source(run_id="reader-stale", user_id=OWNER, based_on_turn_no=0)

    set_run(pg_clean, "reader-stale", opening_dialogue=OPENING)
    with pytest.raises(ReplySuggestionStale):
        repo.source(run_id="reader-stale", user_id=OWNER, based_on_turn_no=99)


def test_carryover_pairs_require_the_same_owner(repo, runs, pg_clean):
    play_ready_turns(runs, "reader-donor", user_id=OWNER)
    # Close the donor so the owner×character open-run index admits a second run for
    # the same user; carryover reads the donor's turns regardless of its status.
    set_run(pg_clean, "reader-donor", status="COMPLETED")
    created_run(runs, "reader-carried", user_id=OWNER)
    set_run(
        pg_clean,
        "reader-carried",
        opening_dialogue=OPENING,
        carryover_from_run_id="reader-donor",
    )

    source = repo.source(run_id="reader-carried", user_id=OWNER, based_on_turn_no=0)

    assert source.carryover_pairs == (
        (READY_STEPS[2][0], READY_STEPS[2][1]),
        (READY_STEPS[3][0], READY_STEPS[3][1]),
    )


def test_carryover_pairs_are_hidden_from_a_foreign_donor(repo, runs, pg_clean):
    created_run(runs, "reader-foreign-donor", user_id="donor-owner")
    created_run(runs, "reader-foreign", user_id=OWNER)
    set_run(
        pg_clean,
        "reader-foreign",
        opening_dialogue=OPENING,
        carryover_from_run_id="reader-foreign-donor",
        background="night-bus",
    )

    source = repo.source(run_id="reader-foreign", user_id=OWNER, based_on_turn_no=0)

    assert source.carryover_pairs == ()
    assert source.background == "night-bus"


def test_shipped_fixture_content_is_unsupported(repo, runs, pg_clean):
    """The contract fixture bundle carries no replySuggestions role at all."""

    created_run(runs, "reader-unsupported", user_id=OWNER)
    set_run(pg_clean, "reader-unsupported", opening_dialogue=OPENING, locale="ko")

    context = repo.context(run_id="reader-unsupported", user_id=OWNER, based_on_turn_no=0)

    assert context.supported is False


def _fake_bundle(*, gate_table=True, bundle_reply=None, frame_reply=None, role=False, ref=None):
    """Duck-typed stand-in for the four attributes the reader inspects."""

    return SimpleNamespace(
        ref=ref,
        chapter=SimpleNamespace(
            prompt_bundle=SimpleNamespace(reply_suggestions=bundle_reply),
            contract=SimpleNamespace(gate_table=gate_table),
        ),
        generation=SimpleNamespace(
            prompt_frame=SimpleNamespace(reply_suggestions=frame_reply),
            model_configs={} if not role else {"reply_suggester": object()},
        ),
    )


def test_supported_requires_locale_bundle_frame_and_role(repo, runs, pg_clean, monkeypatch):
    created_run(runs, "reader-supported", user_id=OWNER)
    set_run(pg_clean, "reader-supported", opening_dialogue=OPENING, locale="ko")

    def stub(**kwargs):
        monkeypatch.setattr(
            repo._content, "load_pinned_ref", lambda conn, ref: _fake_bundle(**kwargs)
        )

    stub(bundle_reply=object(), frame_reply=object(), role=True)
    assert (
        repo.context(run_id="reader-supported", user_id=OWNER, based_on_turn_no=0).supported is True
    )

    set_run(pg_clean, "reader-supported", locale="en")
    assert (
        repo.context(run_id="reader-supported", user_id=OWNER, based_on_turn_no=0).supported
        is False
    )

    set_run(pg_clean, "reader-supported", locale="ko")
    stub(bundle_reply=None, frame_reply=object(), role=True)
    assert (
        repo.context(run_id="reader-supported", user_id=OWNER, based_on_turn_no=0).supported
        is False
    )

    stub(bundle_reply=object(), frame_reply=None, role=True)
    assert (
        repo.context(run_id="reader-supported", user_id=OWNER, based_on_turn_no=0).supported
        is False
    )

    stub(bundle_reply=object(), frame_reply=object(), role=False)
    assert (
        repo.context(run_id="reader-supported", user_id=OWNER, based_on_turn_no=0).supported
        is False
    )


def test_free_chat_contributes_no_reason_context(repo, runs, monkeypatch):
    play_ready_turns(runs, "reader-free-chat")
    monkeypatch.setattr(
        repo._content, "load_pinned_ref", lambda conn, ref: _fake_bundle(gate_table=None)
    )

    source = repo.source(run_id="reader-free-chat", user_id=ALICE, based_on_turn_no=4)

    assert source.reason_codes_by_turn == ()
    assert source.assessed_through_turn == 4
    assert source.character_reply == READY_STEPS[3][1]


def _active_pinned_content(published):
    """지금 발행된 활성 ch1의 실제 bundle — duck-type이 아니라 발행 행에서 읽는다."""

    # 계약 fixture publish 뒤에 활성 data를 publish하므로 head가 곧 활성 release다.
    release_id = published.content_repository.current_head()
    assert release_id is not None
    content = published.content_repository.run_content(
        character_uid=ACTIVE_CHARACTER_UID,
        chapter_uid=ACTIVE_CH1_UID,
        release_id=release_id,
        locale="ko",
    )
    return release_id, content


def _active_new_run(run_id: str, content) -> NewRun:
    return NewRun(
        run_id=run_id,
        user_id=OWNER,
        character_uid=ACTIVE_CHARACTER_UID,
        chapter_uid=ACTIVE_CH1_UID,
        meeting_context=None,
        carryover_from_run_id=None,
        content=content,
    )


def test_served_active_content_is_supported_eligible_and_pinnable(repo, published, pg_clean):
    """현재 발행된 frame·bundle·model role로 run을 만들어 읽기 경로 전체를 지나간다.

    `test_supported_requires_locale_bundle_frame_and_role`는 네 조건의 **조합**만 stub으로
    고정한다. 이 테스트는 그 네 조건이 지금 발행된 콘텐츠에서 실제로 성립하는지를 본다 —
    reader가 돌려준 bundle이 prompt_frames·split_prompt_bundles·model_configs의 진짜 행이고,
    그 pin이 `render_reply_suggestion_request`가 만든 pin과 같으며, 같은 pin으로 claim/finish가
    provider 호출 없이 실제 세트를 남기는 것까지 한 번에 확인한다.
    """

    release_id, content = _active_pinned_content(published)
    role = content.chapter.prompt_bundle.reply_suggestions
    frame = content.generation.prompt_frame.reply_suggestions
    config = content.generation.model_configs["reply_suggester"]
    # 발행 콘텐츠 자체가 네 조건을 갖췄다는 전제 — 여기서 깨지면 테스트가 아니라 콘텐츠다.
    assert role is not None and frame is not None

    runtime = ChapterRuntime()
    snapshot = runtime.start(
        ACTIVE_RUN,
        contract=content.chapter.contract,
        initial_state=content.chapter.definition.initial_state,
        assets=content.chapter.assets,
    )
    published.create_run(_active_new_run(ACTIVE_RUN, content), initial_snapshot=snapshot)
    set_run(pg_clean, ACTIVE_RUN, opening_dialogue=OPENING)

    context = repo.context(run_id=ACTIVE_RUN, user_id=OWNER, based_on_turn_no=0)

    assert context.content_ref.release_id == release_id
    assert context.content_ref == content.ref
    assert context.supported is True
    assert context.eligible is True

    source = repo.source(run_id=ACTIVE_RUN, user_id=OWNER, based_on_turn_no=0)

    assert (source.user_message, source.character_reply) == (None, OPENING)
    # reader가 stub이 아니라 발행 bundle을 그대로 넘겼다는 증거 — 세 재료가 모두 실물이다.
    assert source.content.chapter.prompt_bundle.reply_suggestions == role
    assert source.content.generation.prompt_frame.reply_suggestions == frame
    assert source.content.generation.model_configs["reply_suggester"] == config

    prepared = render_reply_suggestion_request(source, 0)

    assert prepared.failure_code is None
    assert prepared.pins == ReplySuggestionPins(
        source.content.ref.generation_profile_version_id,
        role.prompt_version,
        frame.input_policy_version,
        config.config_version,
    )
    assert prepared.pins.model_config_revision == role.model_config_revision
    assert (
        prepared.pins.generation_profile_version_id
        == context.content_ref.generation_profile_version_id
    )

    claim = repo.claim(context=context, pins=prepared.pins, input_digest="a" * 64, lease_seconds=30)

    assert isinstance(claim, ReplySuggestionClaim)
    assert repo.finish(claim=claim, replies=ACTIVE_REPLIES) is True

    record = repo.read(run_id=ACTIVE_RUN, user_id=OWNER, based_on_turn_no=0)

    assert record is not None
    assert record.status is ReplySuggestionStatus.READY
    assert record.suggestions == ACTIVE_REPLIES
    assert record.pins == prepared.pins
