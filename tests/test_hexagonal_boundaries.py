from __future__ import annotations

import ast
import re
import sys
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


def test_private_admin_http_does_not_import_public_runtime_or_provider_clients() -> None:
    imported = set()
    for filename in ("admin_auth.py", "admin_app.py", "admin_main.py"):
        imported |= _imported_modules(SRC / "adapters" / "http" / filename)
    forbidden_prefixes = (
        "relationship_quest_chat.adapters.http.app",
        "relationship_quest_chat.adapters.http.service",
        "relationship_quest_chat.adapters.http.readiness",
        "relationship_quest_chat.adapters.llm",
        "relationship_quest_chat.adapters.outbound",
        "relationship_quest_chat.assessment_worker",
        "relationship_quest_chat.chat_generation_worker",
    )
    leaked = {
        name for name in imported if any(name.startswith(prefix) for prefix in forbidden_prefixes)
    }
    assert leaked == set()


def test_private_admin_http_has_no_runtime_middleware_or_environment_reads() -> None:
    offenders: list[str] = []
    for filename in ("admin_auth.py", "admin_app.py"):
        path = SRC / "adapters" / "http" / filename
        tree = ast.parse(path.read_text(), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import) and any(alias.name == "os" for alias in node.names):
                offenders.append(f"{filename}: imports os")
            if isinstance(node, ast.ImportFrom) and node.module == "os":
                offenders.append(f"{filename}: imports from os")
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                if node.func.attr in {"add_middleware", "middleware", "mount"}:
                    offenders.append(f"{filename}:{node.lineno}: {node.func.attr}")
    assert offenders == []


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
        if n == "relationship_quest_eval.legacy" or n.startswith("relationship_quest_eval.legacy.")
    }
    assert leaked == set()


def test_application_init_does_not_export_core_replay() -> None:
    text = (SRC / "application" / "__init__.py").read_text()
    assert "replay_core_chapter" not in text
    assert "author_turn" not in text


def test_legacy_package_left_the_serving_tree() -> None:
    """The combined-turn Core runtime (`author_turn`/`replay`/`managed_prompt`/
    `repository`/`in_memory`) now lives only in
    `packages/relationship-quest-eval/src/relationship_quest_eval/legacy` — see
    `test_legacy_package_lives_in_eval` in that package's `test_package_layout.py` for the
    positive existence check. This guard only checks that the serving tree stayed clear."""

    assert not (SRC / "legacy").exists(), (
        f"{SRC / 'legacy'} still exists — stale __pycache__ after the eval split? "
        "remove the directory (only bytecode remains)"
    )
    for stale in (
        SRC / "application" / "author_turn.py",
        SRC / "application" / "replay.py",
        SRC / "ports" / "repository.py",
    ):
        assert not stale.exists(), stale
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


LEGACY_PROMPT_PIPELINE_NAMES = {
    "PromptIR",
    "PromptBuilder",
    "OpenAICompatiblePromptCompiler",
    "BehaviorPolicyCompiler",
    "LocalPromptRegistry",
}


def test_domain_prompting_legacy_pipeline_files_are_gone() -> None:
    """`builder.py`/`compiler.py` (the combined PromptIR pipeline) moved to
    `relationship_quest_eval.legacy.prompt_builder`/`prompt_compiler` — only
    `hashing.py` (hash_messages) stayed behind, since serving needs it."""

    assert not (SRC / "domain" / "prompting" / "builder.py").exists()
    assert not (SRC / "domain" / "prompting" / "compiler.py").exists()


def test_serving_src_has_no_legacy_prompt_pipeline_names() -> None:
    """None of the combined PromptIR pipeline's public names should be importable,
    defined or referenced anywhere under serving `src/` any more."""

    offenders: list[str] = []
    for path in sorted(SRC.rglob("*.py")):
        tree = ast.parse(path.read_text(), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                for alias in node.names:
                    if alias.name in LEGACY_PROMPT_PIPELINE_NAMES:
                        offenders.append(f"{path}: import {alias.name}")
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name in LEGACY_PROMPT_PIPELINE_NAMES:
                        offenders.append(f"{path}: import {alias.name}")
            elif (
                isinstance(node, (ast.ClassDef, ast.FunctionDef))
                and node.name in LEGACY_PROMPT_PIPELINE_NAMES
            ):
                offenders.append(f"{path}:{node.lineno}: def {node.name}")
            elif isinstance(node, ast.Name) and node.id in LEGACY_PROMPT_PIPELINE_NAMES:
                offenders.append(f"{path}:{node.lineno}: {node.id}")
    assert offenders == []


def test_domain_prompting_frames_file_is_gone() -> None:
    """`frames.py` moved to `relationship_quest_eval.legacy.frames` (Task 7 of the
    2026-08-19 legacy-prompting-extraction design) — serving `SplitPromptCompiler` is
    r5-only and reads persona/service-contract prose from the split prompt bundle and
    prompt frame content, not from this legacy renderer module."""

    assert not (SRC / "domain" / "prompting" / "frames.py").exists()


LEGACY_SPLIT_COMPILE_NAMES = {
    "render_service_contract",
    "render_persona",
    "LegacySplitPromptCompiler",
    "SHOW_BEGINS_TURN_BLOCKS",
    "_LEGACY_SERVICE_CONTRACTS",
    "_assessor_contract",
    "assessor_prompt_version",
    "_first_date_assessor_contract",
    "_some_date_assessor_contract",
    "_r5_assessor_contract",
}


def test_serving_src_has_no_legacy_split_compile_names() -> None:
    """None of the legacy (r3/r4, flat `PersonaSpec`) split-compile helper names
    should be importable, defined or referenced anywhere under serving `src/` any
    more — they live only in `relationship_quest_eval.legacy.split_compiler` /
    `.frames` now (Task 7 of the 2026-08-19 legacy-prompting-extraction design)."""

    offenders: list[str] = []
    for path in sorted(SRC.rglob("*.py")):
        tree = ast.parse(path.read_text(), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                for alias in node.names:
                    if alias.name in LEGACY_SPLIT_COMPILE_NAMES:
                        offenders.append(f"{path}: import {alias.name}")
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name in LEGACY_SPLIT_COMPILE_NAMES:
                        offenders.append(f"{path}: import {alias.name}")
            elif (
                isinstance(node, (ast.ClassDef, ast.FunctionDef))
                and node.name in LEGACY_SPLIT_COMPILE_NAMES
            ):
                offenders.append(f"{path}:{node.lineno}: def {node.name}")
            elif isinstance(node, ast.Name) and node.id in LEGACY_SPLIT_COMPILE_NAMES:
                offenders.append(f"{path}:{node.lineno}: {node.id}")
    assert offenders == []


def test_split_module_does_not_import_the_flat_persona_spec() -> None:
    """`domain/prompting/split.py` is r5-only (`SplitPromptCompiler.compile_*` only
    accept `PersonaSpecV5`) — the flat legacy `PersonaSpec` import must not remain."""

    path = SRC / "domain" / "prompting" / "split.py"
    tree = ast.parse(path.read_text(), filename=str(path))
    imported_names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            imported_names.update(alias.name for alias in node.names)
    assert "PersonaSpec" not in imported_names


def test_driven_adapters_do_not_import_evaluation() -> None:
    imported = set()
    for name in ("http", "storage", "llm", "content", "outbound"):
        imported |= _imported_modules(SRC / "adapters" / name)
    leaked = {n for n in imported if n.startswith("relationship_quest_eval")}
    assert leaked == set()


def test_adapters_observability_package_is_gone() -> None:
    """`adapters/observability` was retired in the 2026-08-16 hex alias cycle and
    `evaluation` left the serving tree in the 2026-08-17 package split — see
    `test_observability_package_lives_in_eval` in the eval package's
    `test_package_layout.py` for the positive existence check on the new location."""

    assert not (SRC / "adapters" / "observability").exists()
    assert not (SRC / "evaluation").exists(), (
        f"{SRC / 'evaluation'} still exists — stale __pycache__ after the eval split? "
        "remove the directory (only bytecode remains)"
    )


# hex 별칭 삭제 사이클 완료 — 이 모듈·이름은 src 어디에도 존재하거나 참조돼서는 안 된다.
# 재도입을 막는 잠금 목록이다.
ALIAS_MODULES = {
    "relationship_quest_chat.application.split_runtime",
    "relationship_quest_chat.application.split_generation",
    "relationship_quest_chat.domain.split_contracts",
    "relationship_quest_chat.ports.split_run_repository",
    "relationship_quest_chat.ports.split_managed_prompt",
    "relationship_quest_chat.adapters.storage.split_serde",
    "relationship_quest_chat.chat_worker",
    "relationship_quest_chat.adapters.internal",
    "relationship_quest_chat.evaluation",
    "relationship_quest_chat.legacy",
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


def test_src_uses_canonical_names_only() -> None:
    offenders: list[str] = []
    for path in sorted(SRC.rglob("*.py")):
        tree = ast.parse(path.read_text(), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module:
                if node.module in ALIAS_MODULES or any(
                    node.module.startswith(m + ".") for m in ALIAS_MODULES
                ):
                    offenders.append(f"{path}: from {node.module}")
                for alias in node.names:
                    if alias.name in ALIAS_NAMES:
                        offenders.append(f"{path}: import {alias.name}")
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name in ALIAS_MODULES:
                        offenders.append(f"{path}: import {alias.name}")
            elif isinstance(
                node, (ast.ClassDef, ast.FunctionDef)
            ) and node.name in ALIAS_NAMES:
                offenders.append(f"{path}:{node.lineno}: def {node.name}")
            elif isinstance(node, ast.Name) and node.id in ALIAS_NAMES:
                offenders.append(f"{path}:{node.lineno}: {node.id}")
    assert offenders == []


def test_alias_modules_and_packages_are_gone() -> None:
    import importlib.util

    gone_modules = ALIAS_MODULES | {
        "relationship_quest_chat.adapters.storage.split_in_memory"
    }
    for module_name in sorted(gone_modules):
        assert importlib.util.find_spec(module_name) is None, (
            f"{module_name} still resolves — stale __pycache__ after the eval split? A "
            "directory without __init__.py under a regular package (e.g. "
            "src/relationship_quest_chat/evaluation or .../legacy) still returns a "
            "namespace-package spec if only bytecode remains; remove the directory."
        )
    for path in (
        SRC / "chat_worker",
        SRC / "adapters" / "internal",
        SRC / "application" / "split_runtime.py",
        SRC / "application" / "split_generation.py",
        SRC / "domain" / "split_contracts.py",
        SRC / "ports" / "split_run_repository.py",
        SRC / "ports" / "split_managed_prompt.py",
        SRC / "adapters" / "storage" / "split_serde.py",
        SRC / "adapters" / "storage" / "split_in_memory.py",
        SRC / "evaluation",
        SRC / "legacy",
    ):
        assert not path.exists(), (
            f"{path} still exists — stale __pycache__ after the eval split? "
            "remove the directory (only bytecode remains)"
        )


TESTS = Path(__file__).resolve().parent


def test_serving_tests_do_not_import_evaluation_package() -> None:
    """The deploy gate (`uv run pytest` = tests/) must run without the eval distribution.
    Evaluation-lane tests live in packages/relationship-quest-eval/tests and may import
    serving; the reverse is forbidden."""

    offenders: list[str] = []
    for path in sorted(TESTS.rglob("*.py")):
        if path == Path(__file__).resolve():
            continue
        for name in _imported_modules(path):
            if name == "relationship_quest_eval" or name.startswith("relationship_quest_eval."):
                offenders.append(f"{path.relative_to(TESTS)}: {name}")
    assert offenders == []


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
