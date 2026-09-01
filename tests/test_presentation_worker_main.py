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
