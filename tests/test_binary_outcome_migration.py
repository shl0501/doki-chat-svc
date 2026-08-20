"""Migration 0013's empty-database guard, exercised without PostgreSQL.

The binary-outcome deployment is a destructive clean break: the revision alters
the settlements schema and translates nothing, so running it against a database
that still holds three-value settlements must be a hard failure rather than a
partial migration. That precondition is pure Python, so it is tested here by
loading the revision module directly and faking the bind.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest


def _load_migration():
    path = Path(__file__).parents[1] / "migrations/versions/0013_binary_chapter_outcome.py"
    spec = importlib.util.spec_from_file_location("binary_outcome_migration", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class _Result:
    def __init__(self, count: int) -> None:
        self.count = count

    def scalar_one(self) -> int:
        return self.count


class _Bind:
    def __init__(self, count: int) -> None:
        self.count = count

    def execute(self, statement) -> _Result:
        return _Result(self.count)


@pytest.mark.parametrize("count", [0, 1])
def test_binary_migration_requires_empty_settlements(monkeypatch, count: int) -> None:
    module = _load_migration()
    monkeypatch.setattr(module.op, "get_bind", lambda: _Bind(count))

    if count:
        with pytest.raises(RuntimeError, match="requires an empty"):
            module._require_empty_settlements()
    else:
        module._require_empty_settlements()


def test_binary_migration_follows_the_current_head() -> None:
    module = _load_migration()

    assert module.revision == "0013_binary_chapter_outcome"
    assert module.down_revision == "0012_prompt_frame_kind"
