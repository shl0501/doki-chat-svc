"""Admission errors must reconcile the exact transaction receipt before releasing its slot."""

from __future__ import annotations

import asyncio

import pytest

from relationship_quest_chat.adapters.storage.in_memory import InMemoryChapterRunRepository
from relationship_quest_chat.domain.turn_output import GenerationStatus
from tests.support.inline_fakes import BlockingText, inline_service_for
from tests.support.run_scenarios import created_run, postgres_contract_repository


@pytest.fixture(params=["memory", pytest.param("postgres", marks=pytest.mark.pg)])
def repository(request):
    repo = (
        postgres_contract_repository(request.getfixturevalue("pg_clean"))
        if request.param == "postgres"
        else InMemoryChapterRunRepository()
    )
    created_run(repo, "disconnect-run")
    return repo


@pytest.mark.parametrize("opening", [False, True])
def test_admission_commit_then_error_cleans_exact_attempt(repository, opening):
    original = repository.start_opening_attempt if opening else repository.start_generation_attempt

    class LostResponse:
        def __getattr__(self, name):
            return getattr(repository, name)

        def start_generation_attempt(self, *args, **kwargs):
            original(*args, **kwargs)
            raise OSError("commit result lost")

        start_opening_attempt = start_generation_attempt

    async def scenario():
        text = BlockingText()
        service, calls, capacity = inline_service_for(LostResponse(), text)
        try:
            with pytest.raises(OSError, match="commit result lost"):
                if opening:
                    await service.open_opening("disconnect-run", "m")
                else:
                    await service.open("disconnect-run", "m", "hello")
            assert capacity.active == 0
            job = repository.generation_job_for_message("disconnect-run", "m")
            assert job.status is GenerationStatus.FAILED
            assert job.last_error_code == "CLIENT_DISCONNECTED"
            assert text.calls == 0
        finally:
            await service.aclose()
            await calls.close()

    asyncio.run(scenario())


@pytest.mark.parametrize("opening", [False, True])
def test_uncertain_admission_read_keeps_slot_until_receipt_is_reconciled(repository, opening):
    original = repository.start_opening_attempt if opening else repository.start_generation_attempt
    read_failed = asyncio.Event()
    reads_available = False

    class LostResponse:
        def __getattr__(self, name):
            return getattr(repository, name)

        def start_generation_attempt(self, *args, **kwargs):
            original(*args, **kwargs)
            raise OSError("commit result lost")

        start_opening_attempt = start_generation_attempt

        def confirm_generation_admission(self, *args, **kwargs):
            if not reads_available:
                read_failed.set()
                raise OSError("database read unavailable")
            return repository.confirm_generation_admission(*args, **kwargs)

    async def scenario():
        nonlocal reads_available
        text = BlockingText()
        service, calls, capacity = inline_service_for(LostResponse(), text)
        task = asyncio.create_task(
            service.open_opening("disconnect-run", "m")
            if opening
            else service.open("disconnect-run", "m", "hello")
        )
        try:
            while not read_failed.is_set():
                await asyncio.sleep(0.01)
            assert capacity.active == 1
            assert "disconnect-run" in service._live_runs
            assert (
                repository.generation_job_for_message("disconnect-run", "m").status
                is GenerationStatus.GENERATING_TEXT
            )
            reads_available = True
            with pytest.raises(OSError, match="commit result lost"):
                await asyncio.wait_for(task, 2)
            assert capacity.active == 0
            assert (
                repository.generation_job_for_message("disconnect-run", "m").status
                is GenerationStatus.FAILED
            )
        finally:
            reads_available = True
            await service.aclose()
            await calls.close()

    asyncio.run(scenario())


@pytest.mark.pg
@pytest.mark.parametrize("opening", [False, True])
@pytest.mark.parametrize("retry", [False, True])
def test_rolled_back_receipt_does_not_close_other_process_winner(pg_clean, opening, retry):
    from relationship_quest_chat.domain.turn_output import GenerationExecutionMode
    from tests.support.run_scenarios import created_run, postgres_contract_repository

    repository = postgres_contract_repository(pg_clean)
    created_run(repository, "disconnect-run")
    original = repository.start_opening_attempt if opening else repository.start_generation_attempt
    args = ("disconnect-run", "m") if opening else ("disconnect-run", "m", "hello")
    kwargs = dict(
        execution_mode=GenerationExecutionMode.INLINE, tts_client_id=None, lease_seconds=120
    )
    if retry:
        prior = original(*args, **kwargs)
        repository.fail_generation(
            prior.job.job_id,
            claim_attempt=prior.job.attempts,
            error_code="PROVIDER_TIMEOUT",
            retryable=True,
            message="",
        )
    winner = None

    class RollbackThenAnotherWinner:
        def __getattr__(self, name):
            return getattr(repository, name)

        def start_generation_attempt(self, *args, receipt, **kwargs):
            nonlocal winner

            class RollbackReceipt:
                def capture(self, started):
                    receipt.capture(started)
                    raise OSError("transaction failed before commit")

            try:
                original(*args, receipt=RollbackReceipt(), **kwargs)
            except OSError:
                winner = original(*args, **kwargs)
                raise

        start_opening_attempt = start_generation_attempt

    async def scenario():
        text = BlockingText()
        service, calls, capacity = inline_service_for(RollbackThenAnotherWinner(), text)
        try:
            with pytest.raises(OSError, match="before commit"):
                if opening:
                    await service.open_opening("disconnect-run", "m")
                else:
                    await service.open("disconnect-run", "m", "hello")
            assert capacity.active == 0
            actual = repository.generation_job_for_message("disconnect-run", "m")
            assert actual.job_id == winner.job.job_id
            assert actual.attempts == (2 if retry else 1)
            assert actual.status is GenerationStatus.GENERATING_TEXT
            assert (
                repository.generation_terminal_event(actual.job_id, claim_attempt=actual.attempts)
                is None
            )
            assert text.calls == 0
        finally:
            await service.aclose()
            await calls.close()

    asyncio.run(scenario())


@pytest.mark.pg
def test_receipt_confirmation_waits_for_inflight_admission_transaction(pg_clean):
    import threading
    from concurrent.futures import ThreadPoolExecutor

    import sqlalchemy as sa

    from relationship_quest_chat.domain.turn_output import GenerationExecutionMode
    from relationship_quest_chat.ports.chapter_run_repository import GenerationAdmissionReceipt
    from tests.support.run_scenarios import created_run, postgres_contract_repository

    repository = postgres_contract_repository(pg_clean)
    created_run(repository, "disconnect-run")
    receipt = GenerationAdmissionReceipt()
    committing, release = threading.Event(), threading.Event()
    armed = True

    def hold_commit(conn):
        nonlocal armed
        if armed:
            armed = False
            committing.set()
            assert release.wait(5)

    sa.event.listen(pg_clean, "commit", hold_commit)
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            admission = pool.submit(
                repository.start_generation_attempt,
                "disconnect-run",
                "m",
                "hello",
                execution_mode=GenerationExecutionMode.INLINE,
                tts_client_id=None,
                lease_seconds=120,
                receipt=receipt,
            )
            assert committing.wait(3)
            assert receipt.started is not None
            confirmed = pool.submit(repository.confirm_generation_admission, receipt)
            import time

            time.sleep(0.05)
            assert not confirmed.done(), "absence before commit is not a rollback proof"
            release.set()
            admission.result(timeout=3)
            assert confirmed.result(timeout=3) is True
    finally:
        release.set()
        sa.event.remove(pg_clean, "commit", hold_commit)
