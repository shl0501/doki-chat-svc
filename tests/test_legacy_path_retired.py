"""Production import-graph guards for the aggregate-content cutover."""

from __future__ import annotations

import ast
import importlib.util
from collections import deque
from pathlib import Path

PACKAGE = "relationship_quest_chat"
SRC = Path(__file__).resolve().parents[1] / "src" / PACKAGE
PRODUCTION_ROOTS = (
    "adapters.http.app",
    "assessment_worker.__main__",
    "assessment_worker.loop",
    "chat_generation_worker.__main__",
    "chat_generation_worker.dialogue",
    "presentation_worker.__main__",
)
RETIRED_MODULES = (
    "adapters.content.pg_source",
    "adapters.storage.chapter_assets",
    "domain.content.run_pins",
)
RETIRED_SYMBOLS = frozenset(
    {
        "PostgresContentSource",
        "content_definitions",
        "content_pin_version",
        "content_pointers",
        "generation_pins",
        "run_content_pins",
        "run_generation_pins",
    }
)
AUTHORING_ONLY_MODULES = frozenset(
    {
        f"{PACKAGE}.adapters.content.file_source",
        f"{PACKAGE}.domain.content.resolvers",
    }
)


def _module_path(module: str) -> Path | None:
    relative = Path(*module.split("."))
    module_file = SRC / relative.with_suffix(".py")
    if module_file.is_file():
        return module_file
    package_file = SRC / relative / "__init__.py"
    return package_file if package_file.is_file() else None


def _imported_product_modules(module: str, tree: ast.AST) -> set[str]:
    imports: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imports.update(
                alias.name.removeprefix(f"{PACKAGE}.")
                for alias in node.names
                if alias.name.startswith(f"{PACKAGE}.")
            )
        elif isinstance(node, ast.ImportFrom) and node.module:
            if node.module.startswith(f"{PACKAGE}."):
                imports.add(node.module.removeprefix(f"{PACKAGE}."))
            elif node.level:
                parent = module.split(".")[:-node.level]
                imports.add(".".join([*parent, node.module]))
    return {name for name in imports if _module_path(name) is not None}


def _production_graph() -> dict[str, ast.AST]:
    pending = deque(PRODUCTION_ROOTS)
    graph: dict[str, ast.AST] = {}
    while pending:
        module = pending.popleft()
        if module in graph:
            continue
        path = _module_path(module)
        assert path is not None, module
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        graph[module] = tree
        pending.extend(_imported_product_modules(module, tree) - graph.keys())
    return graph


def test_retired_runtime_modules_are_absent() -> None:
    for module in RETIRED_MODULES:
        assert importlib.util.find_spec(f"{PACKAGE}.{module}") is None, module


def test_production_graph_has_no_generic_runtime_storage_symbols() -> None:
    hits: list[str] = []
    for module, tree in _production_graph().items():
        for node in ast.walk(tree):
            if isinstance(node, ast.Name) and node.id in RETIRED_SYMBOLS:
                hits.append(f"{module}:{node.lineno}:{node.id}")
            elif isinstance(node, ast.Attribute) and node.attr in RETIRED_SYMBOLS:
                hits.append(f"{module}:{node.lineno}:{node.attr}")
    assert hits == []


def test_api_and_workers_do_not_import_authoring_file_resolution() -> None:
    hits: list[str] = []
    graph = _production_graph()
    for module in PRODUCTION_ROOTS:
        tree = graph[module]
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module in AUTHORING_ONLY_MODULES:
                hits.append(f"{module}:{node.lineno}:{node.module}")
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name in AUTHORING_ONLY_MODULES:
                        hits.append(f"{module}:{node.lineno}:{alias.name}")
    assert hits == []
