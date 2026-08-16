from __future__ import annotations

import ast
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src" / "relationship_quest_chat"


def _imported_modules(root: Path) -> set[str]:
    found: set[str] = set()
    paths = [root] if root.is_file() else root.rglob("*.py")
    for path in paths:
        tree = ast.parse(path.read_text(), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                found.update(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                found.add(node.module)
    return found


def test_workers_do_not_import_http_adapter() -> None:
    imported = (
        _imported_modules(SRC / "assessment_worker")
        | _imported_modules(SRC / "chat_worker")  # one-cycle alias package (hex B)
        | _imported_modules(SRC / "chat_generation_worker")
    )
    leaked = {
        name
        for name in imported
        if name == "relationship_quest_chat.adapters.http"
        or name.startswith("relationship_quest_chat.adapters.http.")
    }
    assert leaked == set()


def test_application_does_not_import_adapters() -> None:
    # spec §3: application → domain, ports only (never adapters | evaluation | legacy)
    imported = _imported_modules(SRC / "application")
    leaked = {
        name
        for name in imported
        if name.startswith("relationship_quest_chat.adapters")
        or name.startswith("relationship_quest_chat.poc_api")
        or name.startswith("relationship_quest_chat.evaluation")
        or name.startswith("relationship_quest_chat.legacy")
    }
    assert leaked == set()


def test_domain_does_not_import_outer_layers() -> None:
    # spec §3: domain → domain only (never application | adapters | evaluation | legacy)
    imported = _imported_modules(SRC / "domain")
    leaked = {
        name
        for name in imported
        if name.startswith("relationship_quest_chat.application")
        or name.startswith("relationship_quest_chat.poc_api")
        or name.startswith("relationship_quest_chat.adapters")
        or name.startswith("relationship_quest_chat.evaluation")
        or name.startswith("relationship_quest_chat.legacy")
    }
    assert leaked == set()


def test_domain_imports_ports_only_from_content_resolvers() -> None:
    """spec §3: `domain/content/resolvers.py` is the one allowed domain → ports edge —
    pure resolution over `ContentDefinitionSource`. Every other domain module stays off
    the ports package."""

    allowed = SRC / "domain" / "content" / "resolvers.py"
    for path in (SRC / "domain").rglob("*.py"):
        if path == allowed:
            continue
        leaked = {
            name
            for name in _imported_modules(path)
            if name.startswith("relationship_quest_chat.ports")
        }
        assert leaked == set(), path


# `internal` is the one-cycle alias package of `outbound` (hex B); both stay driven.
DRIVEN_ADAPTERS = ("storage", "llm", "content", "outbound", "internal")


def test_driven_adapters_do_not_import_http_adapter() -> None:
    imported = set()
    for name in DRIVEN_ADAPTERS:
        imported |= _imported_modules(SRC / "adapters" / name)
    leaked = {
        name
        for name in imported
        if name == "relationship_quest_chat.adapters.http"
        or name.startswith("relationship_quest_chat.adapters.http.")
    }
    assert leaked == set()


def test_application_service_tests_do_not_import_http_adapter() -> None:
    imported = _imported_modules(
        Path(__file__).resolve().parent / "test_application_services.py"
    )
    leaked = {
        name
        for name in imported
        if name == "relationship_quest_chat.adapters.http"
        or name.startswith("relationship_quest_chat.adapters.http.")
        or name.startswith("relationship_quest_chat.poc_api")
    }
    assert leaked == set()


def test_poc_api_package_is_gone() -> None:
    assert not (SRC / "poc_api").exists()


def test_ports_do_not_import_application() -> None:
    # spec §3: ports → domain only (never application | adapters | evaluation)
    imported = _imported_modules(SRC / "ports")
    leaked = {
        name
        for name in imported
        if name.startswith("relationship_quest_chat.application")
        or name.startswith("relationship_quest_chat.adapters")
        or name.startswith("relationship_quest_chat.evaluation")
    }
    assert leaked == set()


def test_driven_adapters_do_not_import_application() -> None:
    imported = set()
    for name in DRIVEN_ADAPTERS:
        imported |= _imported_modules(SRC / "adapters" / name)
    leaked = {
        name
        for name in imported
        if name.startswith("relationship_quest_chat.application")
    }
    assert leaked == set()


def test_domain_does_not_define_load_chapter_assets() -> None:
    for path in (SRC / "domain").rglob("*.py"):
        tree = ast.parse(path.read_text(), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.FunctionDef) and node.name == "load_chapter_assets":
                raise AssertionError(f"{path} defines load_chapter_assets")
            if isinstance(node, ast.Assign):
                for target in node.targets:
                    if getattr(target, "id", None) == "_DEFAULT_CHAPTER_ASSET_DIRECTORY":
                        raise AssertionError(
                            f"{path} keeps a chapter-asset directory constant"
                        )


SERVING = ("application", "adapters/http", "assessment_worker", "chat_generation_worker")


def test_serving_does_not_import_legacy() -> None:
    imported = set()
    for name in SERVING:
        imported |= _imported_modules(SRC / name)
    leaked = {
        n
        for n in imported
        if n == "relationship_quest_chat.legacy" or n.startswith("relationship_quest_chat.legacy.")
    }
    assert leaked == set()


def test_application_init_does_not_export_core_replay() -> None:
    text = (SRC / "application" / "__init__.py").read_text()
    assert "replay_core_chapter" not in text
    assert "author_turn" not in text


def test_legacy_package_holds_the_combined_runtime() -> None:
    for name in ("author_turn", "replay", "managed_prompt", "repository", "in_memory"):
        assert (SRC / "legacy" / f"{name}.py").exists(), name
    for stale in (
        SRC / "application" / "author_turn.py",
        SRC / "application" / "replay.py",
        SRC / "ports" / "repository.py",
        SRC / "adapters" / "storage" / "in_memory.py",
    ):
        assert not stale.exists(), stale


def test_domain_has_no_file_backed_local_registries() -> None:
    """hex D: `Local*Registry` file loaders live in adapters/content; domain keeps parsers."""

    for path in (SRC / "domain").rglob("*.py"):
        tree = ast.parse(path.read_text(), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.ClassDef) and node.name.startswith("Local"):
                raise AssertionError(f"{path} defines {node.name}")
    imported = _imported_modules(SRC / "domain" / "prompting") | _imported_modules(
        SRC / "domain" / "model_config.py"
    )
    assert "pathlib" not in imported


def test_driven_adapters_do_not_import_evaluation() -> None:
    imported = set()
    for name in ("http", "storage", "llm", "content", "outbound", "internal"):
        imported |= _imported_modules(SRC / "adapters" / name)
    leaked = {n for n in imported if n.startswith("relationship_quest_chat.evaluation")}
    assert leaked == set()


def test_adapters_observability_package_is_gone() -> None:
    assert not (SRC / "adapters" / "observability").exists()
    assert (SRC / "evaluation" / "observability" / "__init__.py").exists()
