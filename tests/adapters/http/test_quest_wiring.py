"""HTTP-store assembly uses aggregate repositories and one runtime engine."""

from __future__ import annotations

import builtins
import os
import subprocess
import sys
from pathlib import Path

from relationship_quest_chat.adapters.content.compiled_repository import (
    CompiledContentRepository,
)
from relationship_quest_chat.adapters.http import app as app_module
from relationship_quest_chat.adapters.http.service import default_content_repository
from tests.support.content import ACTIVE_CHARACTER_UIDS
from tests.support.paths import REPO_ROOT


def test_database_less_local_repository_compiles_the_git_data_tree() -> None:
    repository = default_content_repository()

    assert isinstance(repository, CompiledContentRepository)
    keys = {
        item.character_uid
        for item in repository.list_characters(limit=100).items
    }
    assert set(ACTIVE_CHARACTER_UIDS) <= keys


def test_production_store_uses_one_engine_and_cannot_touch_authoring_files(
    monkeypatch,
) -> None:
    """Production assembly cannot fall through to file, compiler, or resolver paths."""

    monkeypatch.setenv("RQC_ENV", "production")
    monkeypatch.setenv("RQC_DATABASE_URL", "postgresql+psycopg://rqc:secret@db/chat")
    monkeypatch.setenv("RQC_AUTH_MODE", "trusted-header")
    monkeypatch.setenv("RQC_INTERNAL_AUTH_TOKEN", "internal-token")
    monkeypatch.setenv("RQC_TEXT_ONLY_BETA", "true")
    monkeypatch.setenv("GEMINI_API_KEY", "not-a-real-key")
    monkeypatch.delenv("RQC_CORS_ORIGINS", raising=False)

    def forbidden(*args, **kwargs):
        raise AssertionError("production store construction must not read or compile files")

    real_import = builtins.__import__

    def guarded_import(name, globals=None, locals=None, fromlist=(), level=0):
        forbidden_modules = (
            "relationship_quest_chat.content_cli.compiler",
            "relationship_quest_chat.content_cli.loader",
            "relationship_quest_chat.adapters.content.file_source",
            "relationship_quest_chat.domain.content.resolvers",
        )
        if name.startswith(forbidden_modules):
            forbidden()
        return real_import(name, globals, locals, fromlist, level)

    monkeypatch.setattr(builtins, "__import__", guarded_import)
    monkeypatch.setattr(Path, "read_text", forbidden)
    monkeypatch.setattr(Path, "read_bytes", forbidden)
    monkeypatch.setattr(app_module, "default_content_repository", forbidden)

    engine = object()
    captured: dict[str, object] = {}

    class FakeContentRepository:
        def __init__(self, supplied_engine: object) -> None:
            captured["content_engine"] = supplied_engine

    class FakeRunRepository:
        def __init__(self, supplied_engine: object, *, run_events_enabled=False,
                     session_heads_enabled=False, execution_state_enabled=False) -> None:
            captured["run_engine"] = supplied_engine

    def fake_store(**kwargs):
        captured.update(kwargs)
        return "production-store"

    monkeypatch.setattr(app_module, "build_postgres_engine", lambda settings, role: engine)
    monkeypatch.setattr(app_module, "PostgresContentRepository", FakeContentRepository)
    monkeypatch.setattr(app_module, "PostgresChapterRunRepository", FakeRunRepository)
    monkeypatch.setattr(app_module, "RunStore", fake_store)

    assert app_module._build_default_store() == "production-store"
    assert captured["content_engine"] is engine
    assert captured["run_engine"] is engine
    assert isinstance(captured["content_repository"], FakeContentRepository)
    assert isinstance(captured["repository"], FakeRunRepository)


def test_fresh_production_app_imports_no_authoring_or_legacy_serving_modules() -> None:
    env = {
        **os.environ,
        "RQC_ENV": "production",
        "RQC_DATABASE_URL": "postgresql+psycopg://rqc:secret@db/chat",
        "RQC_AUTH_MODE": "trusted-header",
        "RQC_INTERNAL_AUTH_TOKEN": "internal-token",
        "RQC_TEXT_ONLY_BETA": "true",
        "GEMINI_API_KEY": "not-a-real-key",
        "RQC_CONTENT_CONTROL_TOKEN": "separate-content-token",
        "RQC_CONTENT_DATABASE_URL": "postgresql+psycopg://rqc:secret@db/content",
        "RQC_CONTENT_ARTIFACT_ROOT": ".",
    }
    env.pop("RQC_CORS_ORIGINS", None)
    program = """
import sys
from relationship_quest_chat.adapters.http import app

forbidden = {
    'relationship_quest_chat.adapters.content.file_source',
    'relationship_quest_chat.adapters.content.pg_source',
    'relationship_quest_chat.content_cli.compiler',
    'relationship_quest_chat.content_cli.loader',
    'relationship_quest_chat.domain.content.resolvers',
}
assert forbidden.isdisjoint(sys.modules), forbidden.intersection(sys.modules)
assert type(app._store._content_repository).__name__ == 'PostgresContentRepository'
assert app._store._content_repository._engine is app._store._repository._engine
"""

    completed = subprocess.run(
        [sys.executable, "-c", program],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )

    assert completed.returncode == 0, completed.stderr
