"""Which production layers each test directory may import.

`tests/` mirrors the hexagonal `src/` tree so this can be enforced: a directory's tests
may only reach the layers listed here. `integration/` and `operations/` are the outer ring
and assemble anything; everything else is fenced. Register a new directory here when you
create one — an unregistered directory fails the guard rather than silently going unfenced.
"""

from __future__ import annotations

from pathlib import Path

from tests.support.imports import imported_modules
from tests.support.paths import TESTS_DIR

R = "relationship_quest_chat."
LOADERS = (
    # authoring-time content loaders: domain parser tests read git `data/` through them
    R + "adapters.content.file_source",
    R + "adapters.content.local_registries",
    R + "adapters.content.chapter_files",
    R + "content_cli.loader",
)
ALLOWED: dict[str, tuple[str, ...] | None] = {
    "architecture": (R + "domain", R + "ports", R + "application"),
    "domain": (R + "domain", R + "ports", *LOADERS),
    "application": (
        R + "domain", R + "ports", R + "application",
        R + "adapters.storage.in_memory", R + "adapters.storage.chapter_serde",
        R + "adapters.content", R + "content_cli", R + "adapters.llm.stub",
        R + "chat_generation_worker.dialogue",  # production application imports it too
    ),
    "adapters/http": (
        R + "domain", R + "ports", R + "application", R + "adapters.http",
        R + "adapters.storage.in_memory", R + "adapters.content", R + "content_cli",
        R + "operations", R + "config",
        # HTTP routes expose these storage-owned services/records directly
        R + "adapters.storage.postgres.lifecycle",
        R + "adapters.storage.postgres.generation_recovery",
    ),
    "adapters/storage": (
        R + "domain", R + "ports", R + "application", R + "adapters.storage",
        R + "adapters.content", R + "content_cli", R + "config",
    ),
    "adapters/llm": (
        R + "domain", R + "ports", R + "adapters.llm", R + "adapters.content",
        R + "content_cli", R + "config",
    ),
    "adapters/content": (
        R + "domain", R + "ports", R + "adapters.content", R + "content_cli",
        R + "application.errors",
        R + "adapters.storage.postgres.content_schema",  # the PG content repository's tables
    ),
    "adapters/outbound": (R + "domain", R + "ports", R + "adapters.outbound", R + "config"),
    "adapters/draft_stream": (
        R + "domain", R + "adapters.draft_stream", R + "adapters.http.draft_stream",
    ),
    "content_cli": (
        R + "domain", R + "ports", R + "content_cli", R + "adapters.content",
        R + "adapters.storage.postgres",
    ),
    "workers": (
        R + "domain", R + "ports", R + "application", R + "adapters.storage.in_memory",
        R + "assessment_worker", R + "chat_generation_worker", R + "config",
        R + "adapters.llm.stub",
    ),
    "operations": None,
    "integration": None,
    "capacity": (R + "operations",),
    "support": None,
}
FORBIDDEN_EVERYWHERE = ("tests.conftest", "relationship_quest_eval")


def _directory_key(path: Path) -> str | None:
    parts = path.relative_to(TESTS_DIR).parts[:-1]
    if not parts:
        return None
    if parts[0] == "adapters" and len(parts) > 1:
        return f"adapters/{parts[1]}"
    return parts[0]


def _test_files() -> list[Path]:
    return sorted(
        p for p in TESTS_DIR.rglob("*.py")
        if "__pycache__" not in p.parts and p.name != "__init__.py"
    )


def _allowed(name: str, prefixes: tuple[str, ...]) -> bool:
    return any(name == prefix or name.startswith(prefix + ".") for prefix in prefixes)


def test_tests_live_in_a_registered_layer_directory() -> None:
    stray = sorted(p.name for p in TESTS_DIR.glob("test_*.py"))
    assert stray == [], f"test modules must live in a layer directory: {stray}"
    unregistered = sorted(
        {key for key in (_directory_key(p) for p in _test_files()) if key and key not in ALLOWED}
    )
    assert unregistered == [], f"register these directories in ALLOWED: {unregistered}"


def test_each_directory_imports_only_its_allowed_layers() -> None:
    offenders: list[str] = []
    for path in _test_files():
        key = _directory_key(path)
        prefixes = ALLOWED.get(key) if key else None
        if prefixes is None:
            continue
        for name in sorted(imported_modules(path)):
            if name.startswith(R) and not _allowed(name, prefixes):
                offenders.append(f"{path.relative_to(TESTS_DIR).as_posix()}: {name}")
    assert offenders == []


def test_helpers_come_only_from_support() -> None:
    """Tests never import another test module or conftest; shared code lives in `support/`."""

    offenders: list[str] = []
    for path in _test_files():
        key = _directory_key(path)
        for name in sorted(imported_modules(path)):
            if name.startswith("tests.") and not name.startswith("tests.support"):
                # the capacity harness lane shares fixtures among its own modules
                if key == "capacity" and name.startswith("tests.capacity."):
                    continue
                offenders.append(f"{path.relative_to(TESTS_DIR).as_posix()}: {name}")
            if any(name == f or name.startswith(f + ".") for f in FORBIDDEN_EVERYWHERE):
                offenders.append(f"{path.relative_to(TESTS_DIR).as_posix()}: {name}")
    assert offenders == []
