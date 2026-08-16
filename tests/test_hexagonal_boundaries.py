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


# hex 별칭 삭제 사이클 — src 정본 본문은 구 이름·구 모듈을 쓰지 않는다. 별칭을 *정의*하는
# 모듈(같은 이름을 Store 문맥으로 한 번 대입)과 re-export 껍데기 모듈만 예외다.
ALIAS_MODULES = {
    "relationship_quest_chat.application.split_runtime",
    "relationship_quest_chat.application.split_generation",
    "relationship_quest_chat.domain.split_contracts",
    "relationship_quest_chat.ports.split_run_repository",
    "relationship_quest_chat.ports.split_managed_prompt",
    "relationship_quest_chat.adapters.storage.split_serde",
    "relationship_quest_chat.chat_worker",
    "relationship_quest_chat.adapters.internal",
}
ALIAS_NAMES = {
    "PocRunStore",
    "DEFAULT_POC_USER_ID",
    "POC_WRITER_REGISTER",
    "POC_ASSESSOR_VOCABULARY",
    "POC_MODEL_CONFIGS",
    "poc_response_context",
    "_poc_response_context",
    "PocFinalBarrierTimeout",
    "PocGenerationFailure",
    "SplitChapterSnapshot",
    "SplitChapterRuntime",
    "SplitRuntimeViolation",
    "SplitRunRepository",
    "SplitRepositoryError",
    "SplitSerdeError",
    "InMemorySplitRunRepository",
    "PostgresSplitRunRepository",
    "SplitModelPipeline",
}
ALIAS_SHIM_FILES = {
    SRC / "application" / "split_runtime.py",
    SRC / "application" / "split_generation.py",
    SRC / "domain" / "split_contracts.py",
    SRC / "ports" / "split_run_repository.py",
    SRC / "ports" / "split_managed_prompt.py",
    SRC / "adapters" / "storage" / "split_serde.py",
}
ALIAS_SHIM_PACKAGES = (SRC / "chat_worker", SRC / "adapters" / "internal")
# service.py는 run_support의 별칭 이름을 import해서 __all__로 재export한다(B의 "한 주기 더").
# Task 2가 지울 때까지 import 이름 검사에서만 예외.
ALIAS_REEXPORT_FILES = {SRC / "adapters" / "http" / "service.py"}


def _is_alias_shim(path: Path) -> bool:
    return path in ALIAS_SHIM_FILES or any(
        pkg in path.parents for pkg in ALIAS_SHIM_PACKAGES
    )


def test_src_uses_canonical_names_only() -> None:
    offenders: list[str] = []
    for path in sorted(SRC.rglob("*.py")):
        if _is_alias_shim(path):
            continue
        tree = ast.parse(path.read_text(), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module:
                if node.module in ALIAS_MODULES or any(
                    node.module.startswith(m + ".") for m in ALIAS_MODULES
                ):
                    offenders.append(f"{path}: from {node.module}")
                for alias in node.names:
                    if alias.name in ALIAS_NAMES and path not in ALIAS_REEXPORT_FILES:
                        offenders.append(f"{path}: import {alias.name}")
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name in ALIAS_MODULES:
                        offenders.append(f"{path}: import {alias.name}")
            elif isinstance(node, ast.Name) and node.id in ALIAS_NAMES:
                # `PocRunStore = RunStore` 같은 별칭 *정의*는 Store 문맥이라 허용(삭제 전까지).
                if isinstance(node.ctx, ast.Store):
                    continue
                offenders.append(f"{path}:{node.lineno}: {node.id}")
    assert offenders == []
