from __future__ import annotations

import asyncio
import json
import logging
import threading
from dataclasses import replace
from types import SimpleNamespace

import httpx
import openai
import pytest
from google import genai
from google.genai import types

from relationship_quest_chat.adapters.llm import provider_budget as budgets
from relationship_quest_chat.adapters.llm.gemini_native import GeminiNativeTextAuthorClient
from relationship_quest_chat.adapters.llm.openai_responses import OpenAIResponsesAuthorClient
from relationship_quest_chat.adapters.llm.provider_errors import error_metadata
from relationship_quest_chat.config import SettingsError
from relationship_quest_chat.ports.author import AuthorClientError
from tests.support.llm_fakes import (
    GeminiFakeAsyncClient,
    gemini_answer_chunk,
    openai_responses_config,
    openai_responses_request,
)
from tests.support.llm_fakes import gemini_native_config as _native_config
from tests.support.llm_fakes import gemini_text_request as openai_text_request
from tests.support.settings import settings_from


def test_error_metadata_preserves_legacy_errors_and_retry_after() -> None:
    assert AuthorClientError("legacy").retryable is None
    error = openai.RateLimitError(
        "private content",
        response=httpx.Response(
            429,
            headers={"retry-after": "7"},
            request=httpx.Request("POST", "https://example.invalid"),
        ),
        body=None,
    )
    assert error_metadata(error) == {
        "retryable": True,
        "retry_after_seconds": 7.0,
        "failure_kind": "rate_limit",
    }


@pytest.mark.parametrize(
    "status,retryable,kind",
    [
        (401, False, "authentication"),
        (403, False, "authentication"),
        (400, False, "invalid_request"),
        (408, True, "timeout"),
        (409, True, "server"),
        (429, True, "rate_limit"),
        (503, True, "server"),
    ],
)
def test_status_classification(status, retryable, kind) -> None:
    error = RuntimeError("private content")
    error.status_code = status
    result = error_metadata(error)
    assert (result["retryable"], result["failure_kind"]) == (retryable, kind)


def test_shared_clients_bound_calls_and_keep_cancelled_thread_permit(monkeypatch) -> None:
    budget = budgets.ProviderBudget(
        budgets.ProviderBudgetSettings(max_concurrency=1, max_waiters=1, wait_timeout_seconds=0.03)
    )
    monkeypatch.setattr(budgets, "_PROCESS_BUDGET", budget)
    entered, release = threading.Event(), threading.Event()
    actual_calls = []

    def create(**kwargs):
        actual_calls.append(kwargs)
        entered.set()
        assert release.wait(2)
        return SimpleNamespace(status="completed", output=[], output_text="{}", usage=None)

    first = OpenAIResponsesAuthorClient(
        config=openai_responses_config(),
        client=SimpleNamespace(responses=SimpleNamespace(create=create)),
    )
    second = OpenAIResponsesAuthorClient(
        config=openai_responses_config(),
        client=SimpleNamespace(responses=SimpleNamespace(create=create)),
    )

    async def scenario():
        task = asyncio.create_task(
            asyncio.to_thread(first.complete_structured, openai_responses_request())
        )
        await asyncio.to_thread(entered.wait, 1)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        with pytest.raises(budgets.ProviderBudgetRejected):
            await asyncio.to_thread(second.complete_structured, openai_responses_request())
        assert len(actual_calls) == 1
        release.set()

    asyncio.run(scenario())
    assert budget.snapshot()["inFlight"] == 0


def test_queue_is_unbounded_and_never_rejects_a_waiter() -> None:
    import time

    def scenario():
        # The physical limit is the single execution slot.  Six callers queue on it
        # instead of five of them being rejected by a waiter cap.
        budget = budgets.ProviderBudget(budgets.ProviderBudgetSettings(max_concurrency=1))
        permit = budget.acquire(10)
        waiters = [
            threading.Thread(target=lambda: budget.acquire(10).release()) for _ in range(6)
        ]
        for waiter in waiters:
            waiter.start()
        deadline = time.monotonic() + 2
        while len(budget._waiters) < 6 and time.monotonic() < deadline:
            time.sleep(0.01)
        assert len(budget._waiters) == 6
        permit.release()
        for waiter in waiters:
            waiter.join(timeout=5)
        assert all(not waiter.is_alive() for waiter in waiters)
        assert not budget._waiters
        assert budget.snapshot()["inFlight"] == 0

    scenario()


def test_cancelled_waiter_does_not_leak() -> None:
    async def scenario():
        budget = budgets.ProviderBudget(
            budgets.ProviderBudgetSettings(max_concurrency=1, wait_timeout_seconds=1)
        )
        permit = budget.acquire(10)
        waiter = asyncio.create_task(budget.acquire_async(10))
        await asyncio.sleep(0)
        waiter.cancel()
        with pytest.raises(asyncio.CancelledError):
            await waiter
        assert budget.snapshot()["waiters"] == 0
        permit.release()
        acquired = await budget.acquire_async(10)
        acquired.release()

    asyncio.run(scenario())


def test_rpm_and_tpm_count_repair_retry_and_keep_unknown_usage_reserved() -> None:
    now = [0.0]
    budget = budgets.ProviderBudget(
        budgets.ProviderBudgetSettings(
            max_concurrency=2,
            requests_per_minute=3,
            tokens_per_minute=100,
            wait_timeout_seconds=0.001,
        ),
        monotonic=lambda: now[0],
    )
    one = budget.acquire(60)
    one.start(provider="fake", endpoint="fake")
    one.release({"total_tokens": 20})
    two = budget.acquire(60)
    two.start(provider="fake", endpoint="fake")
    two.release()  # Failed attempt with unknown billed usage retains reservation.
    with pytest.raises(budgets.ProviderBudgetRejected):
        budget.acquire(21)
    three = budget.acquire(20)
    three.start(provider="fake", endpoint="fake")
    three.release({"total_tokens": 1})
    with pytest.raises(budgets.ProviderBudgetRejected):
        budget.acquire(1)
    now[0] = 61
    budget.acquire(100).release()


def test_token_oversize_rejects_without_truncation_and_usage_debt_blocks() -> None:
    budget = budgets.ProviderBudget(
        budgets.ProviderBudgetSettings(tokens_per_minute=100, wait_timeout_seconds=0.001)
    )
    with pytest.raises(budgets.ProviderBudgetRejected) as caught:
        budget.acquire(101)
    assert caught.value.retryable is False
    permit = budget.acquire(30)
    permit.start(provider="fake", endpoint="fake")
    permit.release({"total_tokens": 101})
    with pytest.raises(budgets.ProviderBudgetRejected):
        budget.acquire(1)


def test_injected_real_openai_client_cannot_hide_sdk_retries(monkeypatch) -> None:
    attempts = []

    def transport(request):
        attempts.append(request)
        return httpx.Response(503, json={"error": {"message": "unavailable"}})

    sdk = openai.OpenAI(
        api_key="fake",
        max_retries=2,
        http_client=httpx.Client(transport=httpx.MockTransport(transport)),
    )
    adapter = OpenAIResponsesAuthorClient(
        config=replace(openai_responses_config(), max_retries=2), client=sdk
    )
    with pytest.raises(AuthorClientError) as caught:
        adapter.complete_structured(openai_responses_request())
    assert caught.value.retryable is True
    assert len(attempts) == 1
    sdk.close()


def test_public_async_stream_close_releases_only_after_provider_close(monkeypatch) -> None:
    async def scenario():
        budget = budgets.ProviderBudget(budgets.ProviderBudgetSettings(max_concurrency=1))
        monkeypatch.setattr(budgets, "_PROCESS_BUDGET", budget)
        fake = GeminiFakeAsyncClient([gemini_answer_chunk("hello")])
        adapter = GeminiNativeTextAuthorClient(config=_native_config(), client=fake)
        stream = adapter.stream_text(openai_text_request())
        await anext(stream)
        assert budget.snapshot()["inFlight"] == 1
        await stream.aclose()
        assert fake.async_stream.closed
        assert budget.snapshot()["inFlight"] == 0

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "name,value",
    [
        ("RQC_PROVIDER_RPM", "-1"),
        ("RQC_PROVIDER_TPM", "bad"),
        ("RQC_PROVIDER_WAIT_TIMEOUT_SECONDS", "nan"),
        ("RQC_PROVIDER_WAIT_TIMEOUT_SECONDS", "inf"),
        ("RQC_PROVIDER_MAX_WAITERS", "-1"),
    ],
)
def test_runtime_rejects_invalid_provider_budget_before_first_call(name, value):
    with pytest.raises(SettingsError):
        settings_from({name: value})


def test_native_sdk_request_override_disables_injected_retry_policy():
    attempts = []

    def transport(request):
        attempts.append(request)
        return httpx.Response(
            503, json={"error": {"code": 503, "message": "unavailable", "status": "UNAVAILABLE"}}
        )

    sdk = genai.Client(
        api_key="fake",
        http_options=types.HttpOptions(
            retry_options=types.HttpRetryOptions(attempts=3),
            client_args={"transport": httpx.MockTransport(transport)},
        ),
    )
    adapter = GeminiNativeTextAuthorClient(config=_native_config(), client=sdk)
    try:
        with pytest.raises(AuthorClientError) as caught:
            adapter.complete_text_stream(openai_text_request())
        assert caught.value.retryable is True
        assert len(attempts) == 1
    finally:
        sdk.close()


def test_role_repair_retry_actual_call_events_and_usage_are_redacted(monkeypatch, caplog):
    budget = budgets.ProviderBudget(
        budgets.ProviderBudgetSettings(requests_per_minute=3, wait_timeout_seconds=0.001)
    )
    monkeypatch.setattr(budgets, "_PROCESS_BUDGET", budget)
    calls = []

    def create(**kwargs):
        calls.append(kwargs)
        return SimpleNamespace(
            status="completed", output=[], output_text="{}", usage={"total_tokens": 7}
        )

    adapter = OpenAIResponsesAuthorClient(
        config=openai_responses_config(),
        client=SimpleNamespace(responses=SimpleNamespace(create=create)),
    )
    with caplog.at_level(logging.INFO, logger=budgets.__name__):
        for operation in ("generation", "assessment", "repair"):
            adapter.complete_structured(
                replace(openai_responses_request(), operation_name=operation)
            )
        with pytest.raises(budgets.ProviderBudgetRejected):
            adapter.complete_structured(replace(openai_responses_request(), operation_name="retry"))
    assert len(calls) == 3
    events = [
        json.loads(record.message) for record in caplog.records if record.name == budgets.__name__
    ]
    assert len([e for e in events if e["event"] == "provider.call_started"]) == 3
    assert sum(e.get("totalTokens", 0) for e in events) == 21
    assert {e.get("provider") for e in events if e["event"] == "provider.call_started"} == {
        "openai"
    }
    assert all("messages" not in e and "input" not in e for e in events)


def test_repeated_async_cancellation_keeps_permit_until_actual_close(monkeypatch):
    async def scenario():
        budget = budgets.ProviderBudget(budgets.ProviderBudgetSettings(max_concurrency=1))
        monkeypatch.setattr(budgets, "_PROCESS_BUDGET", budget)
        started, closing, finish_close = asyncio.Event(), asyncio.Event(), asyncio.Event()

        class Stream:
            def __aiter__(self):
                return self

            async def __anext__(self):
                started.set()
                await asyncio.Future()

            async def aclose(self):
                closing.set()
                await finish_close.wait()

        async def create(**kwargs):
            return Stream()

        adapter = GeminiNativeTextAuthorClient(
            config=_native_config(),
            client=SimpleNamespace(
                aio=SimpleNamespace(models=SimpleNamespace(generate_content_stream=create))
            ),
        )

        async def consume():
            async for _ in adapter.stream_text(openai_text_request()):
                pass

        task = asyncio.create_task(consume())
        await started.wait()
        task.cancel()
        await closing.wait()
        task.cancel()
        await asyncio.sleep(0)
        assert budget.snapshot()["inFlight"] == 1
        finish_close.set()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert budget.snapshot()["inFlight"] == 0

    asyncio.run(scenario())


@pytest.mark.parametrize("cancel_phase", ["body", "cleanup", "body_and_cleanup"])
def test_native_close_error_preserves_cancellation_and_holds_permit(monkeypatch, cancel_phase):
    async def scenario():
        budget = budgets.ProviderBudget(
            budgets.ProviderBudgetSettings(max_concurrency=1, wait_timeout_seconds=0.001)
        )
        monkeypatch.setattr(budgets, "_PROCESS_BUDGET", budget)
        started, closing, finish_close = asyncio.Event(), asyncio.Event(), asyncio.Event()

        class Stream:
            chunks = iter([gemini_answer_chunk("hello")])

            def __aiter__(self):
                return self

            async def __anext__(self):
                started.set()
                if cancel_phase != "cleanup":
                    await asyncio.Future()
                try:
                    return next(self.chunks)
                except StopIteration:
                    raise StopAsyncIteration from None

            async def aclose(self):
                closing.set()
                await finish_close.wait()
                raise OSError("fake cleanup failure")

        async def create(**kwargs):
            return Stream()

        adapter = GeminiNativeTextAuthorClient(
            config=_native_config(),
            client=SimpleNamespace(
                aio=SimpleNamespace(models=SimpleNamespace(generate_content_stream=create))
            ),
        )

        async def consume():
            async for _ in adapter.stream_text(openai_text_request()):
                pass

        task = asyncio.create_task(consume())
        try:
            await asyncio.wait_for(started.wait(), 1)
            if cancel_phase != "cleanup":
                task.cancel()
            await asyncio.wait_for(closing.wait(), 1)
            if cancel_phase != "body":
                task.cancel()
            await asyncio.sleep(0)
            assert not task.done()
            assert budget.snapshot()["inFlight"] == 1
            with pytest.raises(budgets.ProviderBudgetRejected):
                await budget.acquire_async(1)
            finish_close.set()
            with pytest.raises(asyncio.CancelledError):
                await task
            assert task.cancelled()
            assert budget.snapshot()["inFlight"] == 1
        finally:
            finish_close.set()
            await asyncio.gather(task, return_exceptions=True)

    asyncio.run(scenario())


def test_rpm_window_starts_at_actual_sdk_start_after_preparation():
    now = [0.0]
    budget = budgets.ProviderBudget(
        budgets.ProviderBudgetSettings(requests_per_minute=1, wait_timeout_seconds=0.001),
        monotonic=lambda: now[0],
    )
    first = budget.acquire(1)
    now[0] = 0.01
    first.start(provider="fake", endpoint="fake")
    first.release()
    now[0] = 60.0
    with pytest.raises(budgets.ProviderBudgetRejected):
        budget.acquire(1)
    now[0] = 60.02
    second = budget.acquire(1)
    second.start(provider="fake", endpoint="fake")
    second.release()


def test_pending_sdk_start_reserves_rpm_until_start_or_release():
    now = [0.0]
    budget = budgets.ProviderBudget(
        budgets.ProviderBudgetSettings(requests_per_minute=1, wait_timeout_seconds=0.001),
        monotonic=lambda: now[0],
    )
    pending = budget.acquire(1)
    now[0] = 120.0
    try:
        with pytest.raises(budgets.ProviderBudgetRejected):
            budget.acquire(1)
    finally:
        pending.release()
    budget.acquire(1).release()


def test_preparation_failure_refunds_unstarted_rpm_and_token_reservations():
    budget = budgets.ProviderBudget(
        budgets.ProviderBudgetSettings(
            requests_per_minute=1, tokens_per_minute=100, wait_timeout_seconds=0.001
        )
    )
    pending = budget.acquire(100)
    pending.release()  # No SDK call started; request preparation failed.
    replacement = budget.acquire(100)
    replacement.start(provider="fake", endpoint="fake")
    replacement.release()
    assert budget.snapshot()["inFlight"] == 0


def test_invalid_responses_json_still_accounts_known_token_debt(monkeypatch):
    budget = budgets.ProviderBudget(
        budgets.ProviderBudgetSettings(tokens_per_minute=100_000, wait_timeout_seconds=0.001)
    )
    monkeypatch.setattr(budgets, "_PROCESS_BUDGET", budget)

    def create(**kwargs):
        return SimpleNamespace(
            status="completed",
            output=[],
            output_text="invalid JSON",
            usage={"total_tokens": 100_001},
        )

    adapter = OpenAIResponsesAuthorClient(
        config=openai_responses_config(),
        client=SimpleNamespace(responses=SimpleNamespace(create=create)),
    )
    with pytest.raises(AuthorClientError, match="not valid JSON"):
        adapter.complete_structured(openai_responses_request())
    with pytest.raises(budgets.ProviderBudgetRejected):
        budget.acquire(1)


@pytest.mark.parametrize("asynchronous", [False, True])
def test_native_abnormal_finish_still_accounts_known_token_debt(monkeypatch, asynchronous):
    from tests.support.llm_fakes import GeminiFakeClient as FakeClient
    from tests.support.llm_fakes import gemini_usage

    budget = budgets.ProviderBudget(
        budgets.ProviderBudgetSettings(tokens_per_minute=100_000, wait_timeout_seconds=0.001)
    )
    monkeypatch.setattr(budgets, "_PROCESS_BUDGET", budget)
    chunk = gemini_answer_chunk("truncated", finish_reason="MAX_TOKENS")
    chunk.usage_metadata = gemini_usage(1, 100_000, 100_001)
    fake = GeminiFakeAsyncClient([chunk]) if asynchronous else FakeClient([chunk])
    adapter = GeminiNativeTextAuthorClient(config=_native_config(), client=fake)

    async def consume():
        async for _ in adapter.stream_text(openai_text_request()):
            pass

    with pytest.raises(AuthorClientError):
        if asynchronous:
            asyncio.run(consume())
        else:
            adapter.complete_text_stream(openai_text_request())
    with pytest.raises(budgets.ProviderBudgetRejected):
        budget.acquire(1)


@pytest.mark.parametrize("provider", ["openai", "gemini"])
def test_compatible_callback_error_still_accounts_known_token_debt(monkeypatch, provider):
    from relationship_quest_chat.adapters.llm.gemini_openai_compatible import (
        GeminiOpenAICompatibleAuthorClient,
    )
    from relationship_quest_chat.adapters.llm.openai_compatible_chat import (
        OpenAICompatibleChatAuthorClient,
    )
    from tests.support.llm_fakes import (
        ChatCompletionsFakeClient as FakeClient,
    )
    from tests.support.llm_fakes import (
        chat_chunk,
        openai_chat_config,
    )
    from tests.support.llm_fakes import gemini_openai_config as gemini_config
    from tests.support.llm_fakes import openai_text_request as text_request

    budget = budgets.ProviderBudget(
        budgets.ProviderBudgetSettings(tokens_per_minute=100_000, wait_timeout_seconds=0.001)
    )
    monkeypatch.setattr(budgets, "_PROCESS_BUDGET", budget)
    chunk = chat_chunk("hello")
    chunk.usage = {"total_tokens": 100_001}
    config = openai_chat_config() if provider == "openai" else gemini_config()
    adapter_type = (
        OpenAICompatibleChatAuthorClient
        if provider == "openai"
        else GeminiOpenAICompatibleAuthorClient
    )
    adapter = adapter_type(config=config, client=FakeClient([chunk]))

    def disconnected(_):
        raise RuntimeError("consumer disconnected")

    with pytest.raises(RuntimeError, match="disconnected"):
        adapter.complete_text_stream(text_request(config.config_version), disconnected)
    with pytest.raises(budgets.ProviderBudgetRejected):
        budget.acquire(1)


def test_sync_callback_failure_closes_actual_stream_before_permit_release(monkeypatch):
    from relationship_quest_chat.adapters.llm.openai_compatible_chat import (
        OpenAICompatibleChatAuthorClient,
    )
    from tests.support.llm_fakes import (
        ChatCompletionsFakeClient as FakeClient,
    )
    from tests.support.llm_fakes import (
        chat_chunk,
        openai_chat_config,
        openai_text_request,
    )

    budget = budgets.ProviderBudget(budgets.ProviderBudgetSettings(max_concurrency=1))
    monkeypatch.setattr(budgets, "_PROCESS_BUDGET", budget)

    class Stream:
        closed = False

        def __iter__(self):
            yield chat_chunk("hello")

        def close(self):
            assert budget.snapshot()["inFlight"] == 1
            self.closed = True

    stream = Stream()
    adapter = OpenAICompatibleChatAuthorClient(
        config=openai_chat_config(), client=FakeClient(stream)
    )

    def disconnected(_):
        raise RuntimeError("consumer disconnected")

    with pytest.raises(RuntimeError, match="disconnected"):
        adapter.complete_text_stream(
            openai_text_request(openai_chat_config().config_version), disconnected
        )
    assert stream.closed
    assert budget.snapshot()["inFlight"] == 0
