"""Import-graph scanning shared by the architecture guards."""

from __future__ import annotations

import ast
from pathlib import Path


def imported_modules(root: Path) -> set[str]:
    """Every module name imported anywhere under `root` (a file or a directory)."""

    found: set[str] = set()
    paths = [root] if root.is_file() else root.rglob("*.py")
    for path in paths:
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                found.update(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                found.add(node.module)
    return found
