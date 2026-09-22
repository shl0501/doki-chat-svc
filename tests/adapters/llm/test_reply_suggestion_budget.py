"""Reply suggestions never queue on the shared process provider budget."""

from __future__ import annotations

import asyncio
import threading

import pytest

from relationship_quest_chat.adapters.content.local_registries import (
    LocalModelConfigRegistry,
)
from relationship_quest_chat.adapters.llm import provider_budget as budgets
from relationship_quest_chat.adapters.llm.gemini_native import (
    GeminiNativeTextAuthorClient,
)
from relationship_quest_chat.domain.prompting.models import ChatMessage, ChatRole
from relationship_quest_chat.domain.reply_suggestions import (
    REPLY_SUGGESTIONS_JSON_SCHEMA,
    REPLY_SUGGESTIONS_SCHEMA_VERSION,
)
from relationship_quest_chat.ports.author import StructuredAuthorRequest
from tests.support.llm_fakes import (
    GeminiBlockingAsyncClient,
    GeminiFakeAsyncClient,
    GeminiFakeClient,
    gemini_answer_chunk,
    gemini_chunk,
    gemini_part,
    gemini_usage,
)
from tests.support.paths import DATA_DIR

SUGGESTION_MODEL_CONFIG_VERSION = "reply-suggester-gemini-3-5-flash-lite-native-minimal-v1"
VALID_PAYLOAD = '{"replies":["반가워요.","여기 자주 오세요?","편하게 이야기해요."]}'


def suggestion_config():
    return LocalModelConfigRegistry(DATA_DIR / "models").resolve(
        SUGGESTION_MODEL_CONFIG_VERSION
    )


def suggestion_request(*, model_config_version=None, operation_name=None):
    return StructuredAuthorRequest(
        messages=(
            ChatMessage(ChatRole.SYSTEM, "직전 캐릭터 발화에 답할 한국어 발화 세 개를 써줘."),
            ChatMessage(ChatRole.USER, "캐릭터: 오늘 바람 많이 불었지?"),
        ),
        response_schema_version=REPLY_SUGGESTIONS_SCHEMA_VERSION,
        response_schema=REPLY_SUGGESTIONS_JSON_SCHEMA,
        model_config_version=model_config_version or suggestion_config().config_version,
        operation_name=operation_name or "generate-reply-suggestions",
    )


def dialogue_request():
    return StructuredAuthorRequest(
        messages=(ChatMessage(ChatRole.USER, "캐릭터의 다음 대사를 써줘."),),
        response_schema_version="core-turn-proposal-v1",
        response_schema={"type": "object"},
        model_config_version=suggestion_config().config_version,
        operation_name="generate-character-dialogue",
    )


def completing_chunk():
    return gemini_chunk(
        gemini_part(VALID_PAYLOAD),
        usage=gemini_usage(120, 40, 160),
        finish_reason="STOP",
    )


def completing_adapter():
    return GeminiNativeTextAuthorClient(
        config=suggestion_config(),
        client=GeminiFakeAsyncClient([completing_chunk()]),
    )


def blocking_pair():
    client = GeminiBlockingAsyncClient()
    return GeminiNativeTextAuthorClient(config=suggestion_config(), client=client), client


async def hold_call(adapter, client, request):
    task = asyncio.create_task(adapter.complete_structured_async(request))
    await asyncio.wait_for(client.async_stream.started.wait(), timeout=2)
    return task


def wait_for_waiters(budget, count, timeout=2.0):
    with budget._condition:
        return budget._condition.wait_for(lambda: len(budget._waiters) >= count, timeout)


def test_reply_suggestions_fill_three_slots_and_keep_last_for_dialogue(monkeypatch):
    budget = budgets.ProviderBudget(budgets.ProviderBudgetSettings())
    monkeypatch.setattr(budgets, "_PROCESS_BUDGET", budget)

    async def scenario():
        held = []
        for _ in range(3):
            adapter, client = blocking_pair()
            held.append(await hold_call(adapter, client, suggestion_request()))
        assert budget.snapshot() == {"inFlight": 3, "waiters": 0}

        with pytest.raises(budgets.ProviderBudgetRejected) as caught:
            await asyncio.wait_for(
                completing_adapter().complete_structured_async(suggestion_request()),
                timeout=0.2,
            )
        assert caught.value.retryable is True
        assert budget.snapshot() == {"inFlight": 3, "waiters": 0}

        dialogue, dialogue_client = blocking_pair()
        dialogue_task = await hold_call(dialogue, dialogue_client, dialogue_request())
        assert budget.snapshot() == {"inFlight": 4, "waiters": 0}

        for task in [*held, dialogue_task]:
            task.cancel()
        await asyncio.gather(*held, dialogue_task, return_exceptions=True)
        assert budget.snapshot() == {"inFlight": 0, "waiters": 0}

    asyncio.run(scenario())


def test_reply_suggestion_rejects_immediately_behind_dialogue_waiter(monkeypatch):
    budget = budgets.ProviderBudget(budgets.ProviderBudgetSettings(max_concurrency=2))
    monkeypatch.setattr(budgets, "_PROCESS_BUDGET", budget)
    first = budget.acquire(10)
    second = budget.acquire(10)
    assert budget.snapshot() == {"inFlight": 2, "waiters": 0}

    waiter_permit = {}

    def waiter():
        waiter_permit["permit"] = budget.acquire(10)

    thread = threading.Thread(target=waiter)
    thread.start()
    assert wait_for_waiters(budget, 1)

    async def attempt():
        await asyncio.wait_for(
            completing_adapter().complete_structured_async(suggestion_request()),
            timeout=0.2,
        )

    with pytest.raises(budgets.ProviderBudgetRejected):
        asyncio.run(attempt())
    assert budget.snapshot() == {"inFlight": 2, "waiters": 1}

    first.release()
    thread.join(timeout=2)
    assert not thread.is_alive()
    waiter_permit["permit"].release()
    second.release()
    assert budget.snapshot() == {"inFlight": 0, "waiters": 0}


def test_reply_suggestion_rejects_immediately_when_rate_quota_is_exhausted(monkeypatch):
    now = [0.0]
    budget = budgets.ProviderBudget(
        budgets.ProviderBudgetSettings(
            requests_per_minute=1,
            tokens_per_minute=100_000,
        ),
        monotonic=lambda: now[0],
    )
    monkeypatch.setattr(budgets, "_PROCESS_BUDGET", budget)
    quota_holder = budget.acquire(10)
    # 실제 SDK 호출을 시작한 permit이 이번 분의 요청 한도 하나를 이미 쓴 상태다.
    # 미시작 permit은 시계와 무관하게 분 한도를 붙들고 있으므로(기존 계약)
    # 여기서는 start를 지나야 60초 창 만료를 시계로 검증할 수 있다.
    quota_holder.start(provider="fake", endpoint="fake")

    async def attempt():
        await asyncio.wait_for(
            completing_adapter().complete_structured_async(suggestion_request()),
            timeout=0.2,
        )

    with pytest.raises(budgets.ProviderBudgetRejected):
        asyncio.run(attempt())
    assert budget.snapshot() == {"inFlight": 1, "waiters": 0}

    now[0] = 61.0
    asyncio.run(completing_adapter().complete_structured_async(suggestion_request()))
    quota_holder.release()
    assert budget.snapshot() == {"inFlight": 0, "waiters": 0}


def test_released_reply_suggestion_permit_resumes_admission(monkeypatch):
    budget = budgets.ProviderBudget(budgets.ProviderBudgetSettings(max_concurrency=2))
    monkeypatch.setattr(budgets, "_PROCESS_BUDGET", budget)

    async def scenario():
        adapter, client = blocking_pair()
        held = await hold_call(adapter, client, suggestion_request())
        assert budget.snapshot() == {"inFlight": 1, "waiters": 0}

        with pytest.raises(budgets.ProviderBudgetRejected):
            await asyncio.wait_for(
                completing_adapter().complete_structured_async(suggestion_request()),
                timeout=0.2,
            )

        held.cancel()
        with pytest.raises(asyncio.CancelledError):
            await held
        completion = await completing_adapter().complete_structured_async(
            suggestion_request()
        )
        assert completion.payload == {
            "replies": ["반가워요.", "여기 자주 오세요?", "편하게 이야기해요."],
        }
        assert budget.snapshot() == {"inFlight": 0, "waiters": 0}

    asyncio.run(scenario())


def test_reply_suggestions_never_join_the_waiter_queue(monkeypatch):
    budget = budgets.ProviderBudget(budgets.ProviderBudgetSettings(max_concurrency=1))
    monkeypatch.setattr(budgets, "_PROCESS_BUDGET", budget)
    holder = budget.acquire(10)

    async def attempt():
        await asyncio.wait_for(
            completing_adapter().complete_structured_async(suggestion_request()),
            timeout=0.2,
        )

    with pytest.raises(budgets.ProviderBudgetRejected):
        asyncio.run(attempt())
    assert budget.snapshot() == {"inFlight": 1, "waiters": 0}
    holder.release()
    assert budget.snapshot() == {"inFlight": 0, "waiters": 0}


def test_reply_suggestion_sync_call_rejects_without_queueing(monkeypatch):
    budget = budgets.ProviderBudget(budgets.ProviderBudgetSettings(max_concurrency=2))
    monkeypatch.setattr(budgets, "_PROCESS_BUDGET", budget)
    first = budget.acquire(10)
    second = budget.acquire(10)

    waiter_permit = {}

    def waiter():
        waiter_permit["permit"] = budget.acquire(10)

    thread = threading.Thread(target=waiter)
    thread.start()
    assert wait_for_waiters(budget, 1)

    sync_adapter = GeminiNativeTextAuthorClient(
        config=suggestion_config(),
        client=GeminiFakeClient([gemini_answer_chunk(VALID_PAYLOAD, finish_reason="STOP")]),
    )
    with pytest.raises(budgets.ProviderBudgetRejected):
        sync_adapter.complete_structured(suggestion_request())
    assert budget.snapshot() == {"inFlight": 2, "waiters": 1}

    first.release()
    thread.join(timeout=2)
    assert not thread.is_alive()
    waiter_permit["permit"].release()
    second.release()
    assert budget.snapshot() == {"inFlight": 0, "waiters": 0}


def test_reply_suggestion_request_revision_mismatch_still_rejected(monkeypatch):
    budget = budgets.ProviderBudget(budgets.ProviderBudgetSettings())
    monkeypatch.setattr(budgets, "_PROCESS_BUDGET", budget)
    adapter = completing_adapter()

    with pytest.raises(ValueError):
        asyncio.run(
            adapter.complete_structured_async(
                suggestion_request(model_config_version="writer-model-dev-v1")
            )
        )
    assert budget.snapshot() == {"inFlight": 0, "waiters": 0}
