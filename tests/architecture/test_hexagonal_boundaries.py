from __future__ import annotations

import ast
import re
import sys
from pathlib import Path

from tests.support.paths import PACKAGE_DIR, TESTS_DIR

SRC = PACKAGE_DIR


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
    imported = _imported_modules(SRC / "assessment_worker") | _imported_modules(
        SRC / "chat_generation_worker"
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
        or name.startswith("relationship_quest_eval")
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
        or name.startswith("relationship_quest_eval")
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


DRIVEN_ADAPTERS = ("storage", "llm", "content", "outbound")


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


def test_ports_do_not_import_application() -> None:
    # spec §3: ports → domain only (never application | adapters | evaluation)
    imported = _imported_modules(SRC / "ports")
    leaked = {
        name
        for name in imported
        if name.startswith("relationship_quest_chat.application")
        or name.startswith("relationship_quest_chat.adapters")
        or name.startswith("relationship_quest_eval")
    }
    assert leaked == set()


def test_ports_import_only_domain_or_standard_library() -> None:
    imported = _imported_modules(SRC / "ports")
    leaked = {
        name
        for name in imported
        if name.split(".", 1)[0] not in sys.stdlib_module_names
        and not name.startswith("relationship_quest_chat.domain")
    }
    assert leaked == set()


def test_public_app_does_not_import_admin_control_plane() -> None:
    imported = _imported_modules(SRC / "adapters" / "http" / "app.py")
    forbidden_prefixes = (
        "relationship_quest_chat.application.admin",
        "relationship_quest_chat.ports.admin_control_plane",
        "relationship_quest_chat.ports.content_artifact",
        "relationship_quest_chat.ports.content_publication",
        "relationship_quest_chat.adapters.http.admin",
    )
    leaked = {
        name for name in imported if any(name.startswith(prefix) for prefix in forbidden_prefixes)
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
        and name != "relationship_quest_chat.application.errors"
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
                        raise AssertionError(f"{path} keeps a chapter-asset directory constant")


SERVING = ("application", "adapters/http", "assessment_worker", "chat_generation_worker")


def test_serving_does_not_import_legacy() -> None:
    imported = set()
    for name in SERVING:
        imported |= _imported_modules(SRC / name)
    leaked = {
        n
        for n in imported
        if n == "relationship_quest_eval.legacy" or n.startswith("relationship_quest_eval.legacy.")
    }
    assert leaked == set()


    # adapters/storage/in_memory.py is the chapter runtime's in-memory adapter;
    # legacy/in_memory.py is the combined-turn Core one.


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
    for name in ("http", "storage", "llm", "content", "outbound"):
        imported |= _imported_modules(SRC / "adapters" / name)
    leaked = {n for n in imported if n.startswith("relationship_quest_eval")}
    assert leaked == set()


TESTS = TESTS_DIR


def test_serving_tests_do_not_import_evaluation_package() -> None:
    """The deploy gate (`uv run pytest` = tests/) must run without the eval distribution."""

    offenders: list[str] = []
    for path in sorted(TESTS.rglob("*.py")):
        if path == Path(__file__).resolve():
            continue
        for name in _imported_modules(path):
            if name == "relationship_quest_eval" or name.startswith("relationship_quest_eval."):
                offenders.append(f"{path.relative_to(TESTS)}: {name}")
    assert offenders == []


def test_chat_environment_does_not_install_evaluation_distribution() -> None:
    """Chat's resolved environment must not own the evaluation distribution."""

    import importlib.metadata

    try:
        distribution = importlib.metadata.distribution("relationship-quest-eval")
    except importlib.metadata.PackageNotFoundError:
        return
    raise AssertionError(
        "relationship-quest-eval is installed from "
        f"{distribution.locate_file('')}; evaluation ownership belongs to Backoffice"
    )


def test_application_holds_no_prompt_prose() -> None:
    """LLM 프롬프트 문장은 콘텐츠(prompt_frame·번들)에, 라벨·순서만 코드에 — application에는
    프롬프트 섹션 라벨 `[UPPER_SNAKE]`가 한 줄도 없어야 한다."""
    pattern = re.compile(r"\"\[[A-Z_]{4,}[^\]]*\]")
    offenders = []
    for path in (SRC / "application").rglob("*.py"):
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if pattern.search(line):
                offenders.append(f"{path.relative_to(SRC)}:{number}")
    assert offenders == []


def _imported_names(path: Path) -> set[str]:
    """The names bound by `import x` / `from m import x [as y]` in one file — as
    opposed to `_imported_modules`, which only records the module a `from` import
    came from and would miss a `SplitPromptCompiler` leak into an unrelated module.
    """

    found: set[str] = set()
    tree = ast.parse(path.read_text(), filename=str(path))
    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            found.update(alias.asname or alias.name for alias in node.names)
    return found


def test_application_depends_on_the_prompt_compiler_port() -> None:
    """spec §2 결정 4·5, §5: `ChapterModelPipeline`은 구체 `SplitPromptCompiler`가 아니라
    `SplitPromptCompilerPort`(Protocol)만 본다 — eval의 legacy 컴파일러도 같은 포트로
    파이프라인에 들어가려면 application이 구체 타입을 요구하면 안 된다.
    `application/pipeline.py`만 예외다: 그 파일이 `SplitPromptCompiler`를 실제로
    생성해서 포트를 만족하는 구체 인스턴스를 파이프라인에 건네준다."""

    offenders = []
    for path in sorted((SRC / "application").rglob("*.py")):
        if path.name == "pipeline.py":
            continue
        if "SplitPromptCompiler" in _imported_names(path):
            offenders.append(str(path.relative_to(SRC)))
    assert offenders == []
