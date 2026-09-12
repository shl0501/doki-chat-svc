"""Source identity guard for disposable measurement Python children, not application code."""

from __future__ import annotations

import hashlib
import importlib
import importlib.machinery
import json
import os
import sys
import types
from pathlib import Path


def validate_origins(origins, *, chat, api):
    expected = {
        "relationship_quest_chat": chat / "src/relationship_quest_chat/__init__.py",
        "app": api / "app/__init__.py",
        "scripts.capacity": chat / "scripts/capacity/__init__.py",
    }
    for package, path in expected.items():
        if Path(origins.get(package) or "/missing").resolve() != path.resolve():
            raise ValueError("loaded package source origin does not match the intended worktree")


def validate_runtime(config, *, chat, api, profile):
    if (
        Path(config["SOURCE_CHAT"]).resolve() != chat.resolve()
        or Path(config["SOURCE_API"]).resolve() != api.resolve()
        or config["PROFILE"] != profile
    ):
        raise ValueError("runtime source paths or saved profile do not match")
    if any(key in config for key in ("API_URLS", "CHAT_URLS", "CONTROL_URL", "API_FLEET_MANIFEST")):
        raise ValueError("measurement must not add application replicas")


def install():
    """Called at interpreter startup by a private, generated sitecustomize.py.

    Pin the actual root packages before editable-package finders can supply a
    different checkout. Only their inert __init__ modules are imported here;
    application configuration and startup still happen in the existing harness.
    Any exception is made fatal by the bootstrap, before service startup.
    """
    chat = Path(os.environ["CAPACITY_EXPECTED_CHAT"])
    api = Path(os.environ["CAPACITY_EXPECTED_API"])
    runtime_path = Path(os.environ["CAPACITY_RUNTIME_JSON"])
    raw = runtime_path.read_bytes()
    config = json.loads(raw)
    expected_profile = json.loads(os.environ["CAPACITY_EXPECTED_PROFILE"])
    validate_runtime(config, chat=chat, api=api, profile=expected_profile)
    # Force precedence even if an inherited .pth added a checkout earlier.
    sys.path[:0] = [str(chat), str(chat / "src"), str(api)]
    # API's regular scripts package otherwise wins over Chat's namespace package.
    # Keep API migration helpers reachable after the owned capacity harness path.
    namespace = sys.modules.get("scripts") or types.ModuleType("scripts")
    namespace.__path__ = [str(chat / "scripts"), str(api / "scripts")]
    namespace.__spec__ = importlib.machinery.ModuleSpec("scripts", loader=None, is_package=True)
    namespace.__spec__.submodule_search_locations = namespace.__path__
    sys.modules["scripts"] = namespace
    origins = {
        name: importlib.import_module(name).__file__
        for name in (
            "relationship_quest_chat",
            "app",
            "scripts.capacity",
        )
    }
    validate_origins(origins, chat=chat, api=api)
    evidence = {
        "pid": os.getpid(),
        "role": os.environ.get("CAPACITY_PROCESS_LABEL", "setup-or-driver"),
        "python": sys.executable,
        "origins": origins,
        "runtime_path": str(runtime_path),
        "runtime_sha256": hashlib.sha256(raw).hexdigest(),
        "source_chat": str(chat),
        "source_api": str(api),
        "profile": expected_profile,
        # These fields are created by the harness and contain only switches/budgets.
        "chat_environment": config.get("CHAT_ENV", {}),
        "api_environment": config.get("API_ENV", {}),
    }
    output = Path(os.environ["CAPACITY_RUN_DIR"]) / "source-identities"
    output.mkdir(mode=0o700, exist_ok=True)
    fd = os.open(output / f"{os.getpid()}.json", os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    with os.fdopen(fd, "w") as handle:
        json.dump(evidence, handle, indent=2)


def verify_running_sources(*, output, config, inventory, chat, api, profile):
    """Gate the first workload request on source proof for every owned live PID."""
    validate_runtime(config, chat=chat, api=api, profile=profile)
    expected_roles = {"fake", "chat", "api"} | {f"worker{i}" for i in range(profile["workers"])}
    if set(inventory) != expected_roles:
        raise ValueError("running process topology differs from the saved profile")
    proofs = {}
    for role, entry in inventory.items():
        proof = json.loads((output / "source-identities" / f"{entry['pid']}.json").read_text())
        if proof["pid"] != entry["pid"] or proof["role"] != role:
            raise ValueError("source proof belongs to a different process")
        validate_origins(proof["origins"], chat=chat, api=api)
        runtime_path = output / (
            f"{role}-runtime.json" if role.startswith("worker") else "runtime.json"
        )
        if (
            Path(proof["runtime_path"]).resolve() != runtime_path.resolve()
            or proof["runtime_sha256"] != hashlib.sha256(runtime_path.read_bytes()).hexdigest()
            or proof["profile"] != profile
        ):
            raise ValueError("live process runtime differs from recorded runtime")
        proofs[role] = proof
    return proofs


def guarded_environment(original, *, api, profile):
    """Wrap only this run's environment builder; no persistent harness/source edits."""

    def build(chat, output):
        env = original(chat, output)
        bootstrap = output / "measurement-bootstrap"
        bootstrap.mkdir(mode=0o700, exist_ok=True)
        hook = bootstrap / "sitecustomize.py"
        if not hook.exists():
            code = (
                "import os, sys, importlib.util\n"
                "try:\n"
                "    path = os.path.join(os.environ['CAPACITY_EXPECTED_CHAT'], "
                "'scripts/capacity/completion_measurement_identity.py')\n"
                "    spec = importlib.util.spec_from_file_location('capacity_source_guard', path)\n"
                "    module = importlib.util.module_from_spec(spec)\n"
                "    spec.loader.exec_module(module)\n"
                "    module.install()\n"
                "except BaseException as exc:\n"
                "    sys.stderr.write('measurement source guard failed: ' "
                "+ type(exc).__name__ + '\\n')\n"
                "    os._exit(78)\n"
            )
            fd = os.open(hook, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            with os.fdopen(fd, "w") as handle:
                handle.write(code)
        env.update(
            PYTHONPATH=os.pathsep.join((str(bootstrap), str(chat), str(chat / "src"), str(api))),
            PYTHONNOUSERSITE="1",
            CAPACITY_EXPECTED_CHAT=str(chat),
            CAPACITY_EXPECTED_API=str(api),
            CAPACITY_EXPECTED_PROFILE=json.dumps(profile),
        )
        return env

    return build
