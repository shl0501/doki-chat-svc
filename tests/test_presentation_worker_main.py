import asyncio
from types import SimpleNamespace

from relationship_quest_chat.adapters.storage.postgres import repository as repository_module
from relationship_quest_chat.presentation_worker import __main__ as entrypoint


def test_check_uses_database_dependency_readiness(monkeypatch) -> None:
    calls = []
    engine = object()
    monkeypatch.setattr(entrypoint, "build_postgres_engine", lambda *_a, **_k: engine)
    monkeypatch.setattr(
        entrypoint,
        "check_worker_dependencies",
        lambda value: calls.append(value),
    )

    class Disposable:
        def dispose(self):
            calls.append("disposed")

    disposable = Disposable()
    monkeypatch.setattr(entrypoint, "build_postgres_engine", lambda *_a, **_k: disposable)

    assert entrypoint._check(object()) == 0
    assert calls == [disposable, "disposed"]


def test_run_constructs_no_content_repository(monkeypatch) -> None:
    engine = SimpleNamespace(dispose=lambda: None)
    captured: dict[str, object] = {}

    monkeypatch.setattr(entrypoint, "build_postgres_engine", lambda *_a, **_k: engine)
    monkeypatch.setattr(
        repository_module,
        "PostgresContentRepository",
        lambda _engine: (_ for _ in ()).throw(
            AssertionError("presentation must not construct PostgresContentRepository")
        ),
    )
    monkeypatch.setattr(entrypoint, "tts_client_for", lambda **_kwargs: object())
    monkeypatch.setattr(entrypoint, "vod_client_for", lambda **_kwargs: object())

    class Worker:
        def __init__(self, repository, **_kwargs) -> None:
            captured["repository"] = repository

        async def run_once(self) -> int:
            return 0

    monkeypatch.setattr(entrypoint, "PresentationWorker", Worker)
    settings = SimpleNamespace(
        tts_base_url=None,
        tts_internal_token=None,
        internal_auth_token=None,
        tts_timeout_seconds=1,
        vod_base_url=None,
        vod_internal_token=None,
        vod_timeout_seconds=1,
        worker_lease_seconds=120,
        generation_max_in_flight=1,
        text_only_beta=True,
        worker_max_attempts=3,
        worker_backoff_base_seconds=0,
        presentation_live_channel_ttl_seconds=30,
        tts_dispatch_mode="sentence",
    )

    assert asyncio.run(entrypoint._run(SimpleNamespace(once=True), settings)) == 0
    assert not hasattr(captured["repository"], "_content_repository")
