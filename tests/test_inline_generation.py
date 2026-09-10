from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from relationship_quest_chat.adapters.content.file_source import FileContentSource
from relationship_quest_chat.adapters.llm.gemini_native import GeminiNativePermanentAuthorError
from relationship_quest_chat.adapters.storage.in_memory import InMemoryChapterRunRepository
from relationship_quest_chat.application.errors import AssessmentBacklog
from relationship_quest_chat.application.generation_failure import (
    GenerationFailureAction,
    GenerationStage,
    classify_generation_failure,
)
from relationship_quest_chat.application.inline_generation import (
    InlineGenerationService,
    InlineGenerationSession,
    _provider_failure,
)
from relationship_quest_chat.application.run_support import CHAPTER_OPENING_LINE
from relationship_quest_chat.application.safety import (
    DEFAULT_SAFETY_POLICY,
    SafetyAction,
    SafetyDecision,
)
from relationship_quest_chat.chat_generation_worker.dialogue import GeneratedTurnText
from relationship_quest_chat.domain.chapter_output_contracts import (
    SplitOutputValidationError,
    SplitOutputValidationIssue,
)
from relationship_quest_chat.domain.turn_output import (
    GenerationExecutionMode,
    GenerationJob,
    GenerationStatus,
    TurnOutputEvent,
    character_text_segments,
)
from relationship_quest_chat.ports.author import ProviderUnconfigured
from relationship_quest_chat.ports.chapter_run_repository import (
    MAX_PENDING_ASSESSMENTS,
    IdempotencyKeyReused,
    TurnSuperseded,
)
from tests.test_split_run_repository_contract import _created

_DATA = Path(__file__).resolve().parents[1] / "data"


class _Calls:
    async def run(self, operation, *args, **kwargs):
        kwargs.pop("role", None)
        return operation(*args, **kwargs)


class _Lease:
    released = False

    async def release(self):
        self.released = True


class _Capacity:
    def __init__(self) -> None:
        self.leases: list[_Lease] = []

    async def acquire(self) -> _Lease:
        lease = _Lease()
        self.leases.append(lease)
        return lease


class _OpeningText:
    def __init__(
        self,
        repository: InMemoryChapterRunRepository,
        outcome: str | BaseException,
        *,
        draft: str | None = None,
    ) -> None:
        self.repository = repository
        self.outcome = outcome
        self.draft = draft
        self.calls = 0

    async def stream_opening(self, job: GenerationJob):
        self.calls += 1
        if self.draft is not None:
            yield self.draft
        if isinstance(self.outcome, BaseException):
            raise self.outcome
        persisted = self.repository.load_run(job.run_id)
        yield GeneratedTurnText(
            segments=character_text_segments(self.outcome),
            dialogue=self.outcome,
            snapshot=persisted.snapshot,
            persist_before=persisted.snapshot,
            state_version=persisted.state_version,
        )


def _opening_repository() -> InMemoryChapterRunRepository:
    repository = InMemoryChapterRunRepository(content_source=FileContentSource(_DATA))
    _created(repository, "run-opening-inline")
    return repository


def _opening_service(
    repository: InMemoryChapterRunRepository,
    text: object,
    *,
    safety_policy: object = DEFAULT_SAFETY_POLICY,
) -> InlineGenerationService:
    return InlineGenerationService(
        repository,
        text=text,
        capacity=_Capacity(),
        calls=_Calls(),
        lease_seconds=10,
        provider_timeout_seconds=5,
        safety_policy=safety_policy,
    )


class _BlockingText:
    def __init__(self):
        self.calls = 0
        self.concurrent = 0
        self.maximum = 0
        self.closed = False
        self.block = asyncio.Event()

    def stream(self, _job):
        owner = self

        class Iterator:
            def __aiter__(self):
                return self

            async def __anext__(self):
                owner.calls += 1
                owner.concurrent += 1
                owner.maximum = max(owner.maximum, owner.concurrent)
                try:
                    await owner.block.wait()
                    raise StopAsyncIteration
                finally:
                    owner.concurrent -= 1

            async def aclose(self):
                owner.closed = True

        return Iterator()


class _Repo:
    def __init__(self):
        self.renewals = 0

    def renew_generation_lease(self, *_args, **_kwargs):
        self.renewals += 1

    def generation_terminal_event(self, *_args, **_kwargs):
        return None

    def fail_generation(self, job_id, *, error_code, retryable, claim_attempt, **_kwargs):
        return TurnOutputEvent(
            1,
            job_id,
            "run",
            1,
            "failed",
            {
                "attempt": claim_attempt,
                "errorCode": error_code,
                "retryable": retryable,
            },
        )


def _job(status=GenerationStatus.GENERATING_TEXT):
    return GenerationJob(
        "job",
        "run",
        1,
        "message",
        "hello",
        status,
        1,
        execution_mode=GenerationExecutionMode.INLINE,
    )


def test_heartbeat_keeps_one_anext_and_cancel_closes_provider() -> None:
    async def scenario():
        repo = _Repo()
        text = _BlockingText()
        lease = _Lease()
        service = object.__new__(InlineGenerationService)
        service._repository = repo
        service._text = text
        service._calls = _Calls()
        service._provider_timeout = 1
        service._heartbeat = 0.01
        service._lease_seconds = 1
        session = InlineGenerationSession(service, _job(), lease, None, None)
        events = session.events()
        try:
            assert (await anext(events)).comment == "keepalive"
            assert (await anext(events)).comment == "keepalive"
            assert text.calls == 1 and text.maximum == 1 and repo.renewals == 2
        finally:
            await asyncio.wait_for(events.aclose(), timeout=1)
        assert text.closed and lease.released

    asyncio.run(asyncio.wait_for(scenario(), timeout=5))


def test_provider_failure_matrix_is_stable() -> None:
    class PermanentError(Exception):
        status_code = 400

    class RateLimit(Exception):
        status_code = 429

    class Unavailable(Exception):
        status_code = 503

    assert _provider_failure(TimeoutError()) == ("PROVIDER_TIMEOUT", True)
    assert _provider_failure(RateLimit()) == ("PROVIDER_RATE_LIMITED", True)
    assert _provider_failure(Unavailable()) == ("PROVIDER_UNAVAILABLE", True)
    assert _provider_failure(PermanentError()) == ("PROVIDER_REQUEST_REJECTED", False)
    assert _provider_failure(ValueError()) == ("DIALOGUE_RESPONSE_INVALID", False)
    assert _provider_failure(ProviderUnconfigured("missing key")) == (
        "PROVIDER_UNCONFIGURED",
        False,
    )
    assert _provider_failure(GeminiNativePermanentAuthorError("refused")) == (
        "PROVIDER_REQUEST_REJECTED",
        False,
    )


def test_opening_failure_classifier_separates_retry_fallback_and_fatal() -> None:
    class RateLimit(Exception):
        status_code = 429

    class Unavailable(Exception):
        status_code = 503

    retry = classify_generation_failure(TimeoutError())
    assert retry.action is GenerationFailureAction.RETRY
    assert retry.code == "PROVIDER_TIMEOUT"
    assert retry.retryable is True
    assert classify_generation_failure(RateLimit()).action is GenerationFailureAction.RETRY
    assert classify_generation_failure(Unavailable()).action is GenerationFailureAction.RETRY

    unconfigured = classify_generation_failure(ProviderUnconfigured("missing key"))
    assert unconfigured.action is GenerationFailureAction.FALLBACK
    assert unconfigured.code == "PROVIDER_UNCONFIGURED"
    permanent = classify_generation_failure(GeminiNativePermanentAuthorError("refused"))
    assert permanent.action is GenerationFailureAction.FALLBACK
    assert permanent.retryable is False

    assert classify_generation_failure(ValueError("programming invariant")).action is (
        GenerationFailureAction.FATAL
    )
    assert classify_generation_failure(RuntimeError("repository invariant")).action is (
        GenerationFailureAction.FATAL
    )


def test_dialogue_stage_failures_never_use_opening_codes() -> None:
    """Regression: the shared classifier must not leak opening codes into dialogue.

    `SplitOutputValidationError` subclasses `ValueError`, so a stage-blind
    classifier mapped ordinary dialogue failures onto `OPENING_OUTPUT_INVALID`.
    `DIALOGUE_RESPONSE_INVALID` is the code published in the platform contract.
    """

    issue = SplitOutputValidationIssue(code="EMPTY_DIALOGUE", path="dialogue", message="empty")
    invalid_output = SplitOutputValidationError(issue)

    for error in (invalid_output, ValueError("bad output"), RuntimeError("invariant")):
        dialogue = classify_generation_failure(error, stage=GenerationStage.DIALOGUE)
        assert dialogue.code == "DIALOGUE_RESPONSE_INVALID", error
        assert not dialogue.code.startswith("OPENING_"), error

    assert classify_generation_failure(ValueError("x")).code == "DIALOGUE_RESPONSE_INVALID"
    assert _provider_failure(invalid_output) == ("DIALOGUE_RESPONSE_INVALID", False)

    opening_invalid = classify_generation_failure(invalid_output, stage=GenerationStage.OPENING)
    assert opening_invalid.code == "OPENING_OUTPUT_INVALID"
    assert opening_invalid.action is GenerationFailureAction.FALLBACK
    assert (
        classify_generation_failure(RuntimeError("invariant"), stage=GenerationStage.OPENING).code
        == "OPENING_INVARIANT_FAILED"
    )


@pytest.mark.parametrize(
    "status",
    [GenerationStatus.READY, GenerationStatus.FAILED, GenerationStatus.GENERATING_TEXT],
)
def test_different_text_reuse_precedes_terminal_replay_and_active_error(status) -> None:
    job = _job(status)
    if status is GenerationStatus.FAILED:
        job = GenerationJob(
            job.job_id,
            job.run_id,
            job.turn_no,
            job.client_message_id,
            job.user_text,
            job.status,
            job.attempts,
            execution_mode=job.execution_mode,
            last_error_retryable=False,
        )

    class ExistingRepo:
        def generation_job_for_message(self, *_args):
            return job

    class ForbiddenCapacity:
        async def acquire(self):
            raise AssertionError("idempotency rejection acquired capacity")

    async def scenario():
        service = InlineGenerationService(
            ExistingRepo(),
            text=object(),
            capacity=ForbiddenCapacity(),
            calls=_Calls(),
            lease_seconds=10,
            provider_timeout_seconds=5,
        )
        with pytest.raises(IdempotencyKeyReused):
            await service.open("run", "message", "different text")

    asyncio.run(asyncio.wait_for(scenario(), timeout=5))


def test_ready_replay_bypasses_capacity() -> None:
    class ReplayRepo:
        def generation_job_for_message(self, *_args):
            return _job(GenerationStatus.READY)

        def generation_terminal_event(self, *_args, **_kwargs):
            return TurnOutputEvent(
                2, "job", "run", 1, "output_ready", {"attempt": 1, "segments": []}
            )

        def generation_events_after(self, *_args, **_kwargs):
            return (TurnOutputEvent(1, "job", "run", 1, "accepted", {"attempt": 1}),)

    class ForbiddenCapacity:
        async def acquire(self):
            raise AssertionError("terminal replay acquired capacity")

    async def scenario():
        service = InlineGenerationService(
            ReplayRepo(),
            text=object(),
            capacity=ForbiddenCapacity(),
            calls=_Calls(),
            lease_seconds=10,
            provider_timeout_seconds=5,
        )
        session = await service.open("run", "message", "hello")
        assert [item.event async for item in session.events()] == ["accepted", "output_ready"]

    asyncio.run(asyncio.wait_for(scenario(), timeout=5))


def test_retryable_failed_attempt_checks_backlog_before_capacity() -> None:
    failed = _job(GenerationStatus.FAILED)
    failed = GenerationJob(
        failed.job_id,
        failed.run_id,
        failed.turn_no,
        failed.client_message_id,
        failed.user_text,
        failed.status,
        failed.attempts,
        execution_mode=failed.execution_mode,
        last_error_retryable=True,
    )

    class BacklogRepo:
        def generation_job_for_message(self, *_args):
            return failed

        def require_generation_eligible(self, run_id):
            assert run_id == "run"

        def pending_assessment_count(self, *_args):
            return MAX_PENDING_ASSESSMENTS

        def assessment_admission_replaces_legacy(self, _run_id):
            return False

    class ForbiddenCapacity:
        async def acquire(self):
            raise AssertionError("backlog acquired capacity")

    async def scenario():
        service = InlineGenerationService(
            BacklogRepo(),
            text=object(),
            capacity=ForbiddenCapacity(),
            calls=_Calls(),
            lease_seconds=10,
            provider_timeout_seconds=5,
        )
        with pytest.raises(AssessmentBacklog):
            await service.open("run", "message", "hello")

    asyncio.run(asyncio.wait_for(scenario(), timeout=5))


def test_inline_close_observed_after_job_read_overrides_in_progress(monkeypatch) -> None:
    repository = InMemoryChapterRunRepository()
    runtime, _, _ = _created(repository, "run-closing-inline")
    repository.start_generation_attempt(
        "run-closing-inline", "m_1", "hello", execution_mode=GenerationExecutionMode.INLINE,
        tts_client_id=None, lease_seconds=0,
    )
    read_job = repository.generation_job_for_message

    def close_after_read(*args):
        previous = read_job(*args)
        repository.recover_expired_inline_generation_leases("run-closing-inline")
        before = repository.load_run("run-closing-inline")
        repository.begin_final(
            "run-closing-inline", before=before.snapshot,
            after=runtime.begin_finalization(before.snapshot),
            expected_state_version=before.state_version,
        )
        return previous

    monkeypatch.setattr(repository, "generation_job_for_message", close_after_read)

    async def scenario():
        provider = _BlockingText()
        capacity = _Capacity()
        service = InlineGenerationService(
            repository, text=provider, capacity=capacity, calls=_Calls(),
            lease_seconds=30, provider_timeout_seconds=1,
        )
        with pytest.raises(TurnSuperseded):
            await service.open("run-closing-inline", "m_1", "hello")
        assert provider.calls == 0
        assert capacity.leases == []

    asyncio.run(asyncio.wait_for(scenario(), timeout=2))


def test_inline_opening_commits_generated_turn_zero_and_replays_without_provider() -> None:
    async def scenario() -> None:
        repository = _opening_repository()
        text = _OpeningText(repository, "오늘 여기서 만나서 반가워.", draft="오늘 ")
        service = _opening_service(repository, text)

        first = await service.open_opening("run-opening-inline", "opening-request")
        first_events = [event async for event in first.events()]

        assert [event.event for event in first_events] == [
            "accepted",
            "draft_delta",
            "draft_reset",
            "sentence",
            "output_ready",
        ]
        assert first_events[-1].durable.payload["source"] == "generated"
        assert repository.load_run("run-opening-inline").snapshot.opening_dialogue == (
            "오늘 여기서 만나서 반가워."
        )
        assert repository.pending_assessment_count("run-opening-inline") == 0

        replay = await service.open_opening("run-opening-inline", "opening-request")
        replay_events = [event async for event in replay.events()]
        assert replay_events[-1].durable.payload["source"] == "generated"
        assert text.calls == 1

    asyncio.run(asyncio.wait_for(scenario(), timeout=5))


def test_inline_opening_permanent_provider_failure_commits_fixed_fallback() -> None:
    async def scenario() -> None:
        repository = _opening_repository()
        text = _OpeningText(
            repository,
            ProviderUnconfigured("private provider configuration"),
            draft="폐기할 초안",
        )
        service = _opening_service(repository, text)

        session = await service.open_opening("run-opening-inline", "opening-request")
        events = [event async for event in session.events()]

        assert [event.event for event in events][-3:] == [
            "draft_reset",
            "sentence",
            "output_ready",
        ]
        assert events[-1].durable.payload["source"] == "fallback"
        assert repository.load_run("run-opening-inline").snapshot.opening_dialogue == (
            CHAPTER_OPENING_LINE
        )
        assert text.calls == 1

    asyncio.run(asyncio.wait_for(scenario(), timeout=5))


def test_inline_opening_retryable_provider_failure_remains_unpinned() -> None:
    async def scenario() -> None:
        repository = _opening_repository()
        text = _OpeningText(repository, TimeoutError(), draft="폐기할 초안")
        service = _opening_service(repository, text)

        session = await service.open_opening("run-opening-inline", "opening-request")
        events = [event async for event in session.events()]

        failed = events[-1].durable
        assert events[-1].event == "failed"
        assert failed.payload["errorCode"] == "PROVIDER_TIMEOUT"
        assert failed.payload["retryable"] is True
        assert repository.load_run("run-opening-inline").snapshot.opening_dialogue is None

    asyncio.run(asyncio.wait_for(scenario(), timeout=5))


def test_inline_authored_opening_is_a_ready_turn_without_provider_or_accepted() -> None:
    """저작 첫 마디는 생성 시도가 없다 — provider 도 safety 도 `accepted` 도 없이
    `output_ready` 한 프레임이고, 그 프레임이 실행 모드와 음성 키를 든다."""

    class ForbiddenText:
        def stream_opening(self, _job):
            raise AssertionError("authored opening called the provider")

    async def scenario() -> None:
        repository = InMemoryChapterRunRepository(content_source=FileContentSource(_DATA))
        # run 생성이 콘텐츠의 첫 마디를 pin 한다(journey 와 같은 경로).
        from tests.content_contracts import ACTIVE_CH1_UID, ACTIVE_CHARACTER_UID
        from tests.support.uid_run_store import UidRunStore
        from tests.test_poc_live_generation import ScriptedPipeline, ScriptedPipelineFactory

        store = UidRunStore(
            pipeline_factory=ScriptedPipelineFactory(ScriptedPipeline()),
            repository=repository,
        )
        store.create(
            character_uid=ACTIVE_CHARACTER_UID,
            chapter_uid=ACTIVE_CH1_UID,
            run_id="run-opening-authored",
            user_id="user_1",
        )
        authored = store._ctx.content_repository.run_content(
            character_uid=ACTIVE_CHARACTER_UID, chapter_uid=ACTIVE_CH1_UID
        ).chapter.definition.opening
        assert authored is not None and authored.opening_asset_id is not None
        service = _opening_service(repository, ForbiddenText())

        session = await service.open_opening("run-opening-authored", "opening-request")
        events = [event async for event in session.events()]

        assert [event.event for event in events] == ["output_ready"]
        payload = events[0].durable.payload
        assert payload["source"] == "pinned"
        assert payload["turnNo"] == 0
        assert payload["attempt"] == 1
        assert payload["executionMode"] == "inline"
        assert payload["openingAssetId"] == authored.opening_asset_id
        assert [segment["text"] for segment in payload["segments"]] == [
            segment.text for segment in character_text_segments(authored.text)
        ]
        assert repository.load_run("run-opening-authored").snapshot.opening_dialogue == (
            authored.text
        )
        # durable 로그에도 가짜 accepted 는 없다.
        stored = repository.generation_events_after("run-opening-authored", after_event_id=0)
        assert [event.event_type for event in stored] == ["output_ready"]

        # 두 번째 요청은 같은 준비된 턴을 그대로 다시 낸다.
        again = await service.open_opening("run-opening-authored", "opening-request-2")
        assert [event.event for event in [e async for e in again.events()]] == ["output_ready"]

    asyncio.run(asyncio.wait_for(scenario(), timeout=5))


@pytest.mark.parametrize("safety_failure", ["block", "exception"])
def test_inline_opening_safety_failure_commits_fixed_fallback(
    safety_failure: str,
) -> None:
    class Safety:
        def evaluate_output(self, _text: str) -> SafetyDecision:
            if safety_failure == "exception":
                raise RuntimeError("private safety failure")
            return SafetyDecision(SafetyAction.BLOCK, "TEST_BLOCK", "test-policy")

    async def scenario() -> None:
        repository = _opening_repository()
        text = _OpeningText(repository, "생성됐지만 폐기할 대사.", draft="생성됐지만 ")
        service = _opening_service(repository, text, safety_policy=Safety())

        session = await service.open_opening("run-opening-inline", "opening-request")
        events = [event async for event in session.events()]

        assert events[-1].durable.payload["source"] == "fallback"
        assert repository.load_run("run-opening-inline").snapshot.opening_dialogue == (
            CHAPTER_OPENING_LINE
        )
        assert any(event.event == "draft_reset" for event in events)

    asyncio.run(asyncio.wait_for(scenario(), timeout=5))
