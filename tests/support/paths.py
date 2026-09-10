"""Repository paths for tests at any depth under `tests/`.

Tests must not compute `Path(__file__).parents[N]` themselves: the depth changes when a
test moves between directories, and the repository root is the only stable anchor.
"""

from __future__ import annotations

from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
SRC_DIR = REPO_ROOT / "src"
PACKAGE_DIR = SRC_DIR / "relationship_quest_chat"
DATA_DIR = REPO_ROOT / "data"
SCRIPTS_DIR = REPO_ROOT / "scripts"
DOCS_DIR = REPO_ROOT / "docs"
TESTS_DIR = REPO_ROOT / "tests"
FIXTURES_DIR = TESTS_DIR / "fixtures"

__all__ = [
    "DATA_DIR",
    "DOCS_DIR",
    "FIXTURES_DIR",
    "PACKAGE_DIR",
    "REPO_ROOT",
    "SCRIPTS_DIR",
    "SRC_DIR",
    "TESTS_DIR",
]
