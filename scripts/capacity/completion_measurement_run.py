"""Reproduce saved Task 5 profiles. Default is offline check; --execute runs load.

Only the controller should use --execute, after Tasks 1–4 and their fixes finish.

Prerequisites: Python 3.12, uv, Docker running; install both worktree environments
with `uv sync --locked --python 3.12` in each repository. Do not reuse baseline
runtime credentials, fixture databases, or virtualenv symlinks to another checkout.

From the Chat worktree, safe offline validation:
    .venv/bin/python -m scripts.capacity.completion_measurement_run --scenario end100 --check
    .venv/bin/python -m scripts.capacity.completion_measurement_run --scenario normal1000 --check

Every run declares which frozen side it is with --side baseline|revised, or lets
it be inferred when the two worktree paths name exactly one registered side. The
side guard checks path, branch and the business tree of the frozen commit, so a
harness overlay is allowed on a baseline and a source edit is not. Pass --peer
<the other side's output directory> to refuse to start unless that run was
offered the same workload, limits, policy and harness, and unless the live
processes installed the same ceilings.

Controller-only commands AFTER all implementation/review/migrations are ready:
    .venv/bin/python -m scripts.capacity.completion_measurement_run --scenario end100 \
        --execute --output /private/tmp/rqc-completion-progress-end100-final-20260912
    .venv/bin/python -m scripts.capacity.completion_measurement_run --scenario normal1000 \
        --execute --output /private/tmp/rqc-completion-progress-normal1000-final-20260912

The default API is /private/tmp/rqc-completion-progress-api-20260912. Output paths
must not exist. Run sequentially without concurrent source edits or other load.
Both commands write measurement-{environment,comparison}.json, completion-phases.json
(or an explicit error artifact), manifest.json, processes.json, runtime.json,
telemetry, database-archive.sql and cleanup.json. End raw requests are in
preparation/requests.jsonl; normal raw requests/report/schedule are in
results/normal-1000-probe/. Nonzero exit codes and partial artifacts are evidence.

The end profile is a concurrent burst after sequential preparation, NOT 1.5 ends/s.
The normal profile preserves 1000 users/300 active/15 arrivals/s/300s/7 workers.
Both have one API and one Chat on the host; PostgreSQL alone is in Docker.
Percentiles are nearest rank, converted from raw seconds to milliseconds. Baseline
reports remain untouched. Database stage timestamps precede commit visibility and
can be signed; missing evidence is never treated as zero. Runtime/seed/dump/logs
are private artifacts and must not be committed or shared without review.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import platform
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

CHAT = Path(__file__).resolve().parents[2]
EXPECTED_CHAT = Path("/Users/johnhuh619/.codex/worktrees/160d/relationship-quest-chat")
API = Path("/private/tmp/rqc-completion-progress-api-20260912")
# The frozen baseline restores the sources the earlier FAIL measurement actually
# ran. EXPECTED_CHAT and API above are not replaced: they remain the revised
# entry of the registry below, so the original single-sided guard still applies
# unchanged to a revised run and now also names what a baseline run must be.
BASELINE_CHAT = Path("/private/tmp/rqc-r04-baseline-chat-290c2c82")
BASELINE_API = Path("/private/tmp/rqc-r04-baseline-api-7a116ab")
BASELINES = {
    "end100": Path("/private/tmp/rqc-end-probe-20260912123534"),
    "normal1000": Path("/private/tmp/rqc-normal1000-probe-20260912x2"),
}
FLAGS = (
    "execution_state",
    "process_owned_generation",
    "run_events",
    "session_heads",
    "bound_run_admission",
    "event_driven_recovery",
)


def source_registry():
    from scripts.capacity.completion_measurement_sides import sides

    return sides(
        revised_chat=EXPECTED_CHAT,
        revised_api=API,
        baseline_chat=BASELINE_CHAT,
        baseline_api=BASELINE_API,
    )


def saved_profile(root, scenario):
    """Replay the entire saved profile; never merge new harness defaults into it."""
    # The launcher itself must also defeat a different checkout's editable install.
    sys.path[:0] = [str(CHAT), str(CHAT / "src")]
    import relationship_quest_chat

    if (
        Path(relationship_quest_chat.__file__).resolve()
        != (CHAT / "src/relationship_quest_chat/__init__.py").resolve()
    ):
        raise ValueError("launcher loaded Chat from a different checkout")
    from scripts.capacity.profiles import load_profile, validate_profile

    manifest = json.loads((root / "manifest.json").read_text())
    profile = manifest["profile"]
    runtime_profile = json.loads((root / "runtime.json").read_text())["PROFILE"]
    if profile != runtime_profile:
        raise ValueError("baseline manifest/runtime profiles disagree")
    allowed = set(load_profile("end-throughput-100")) | set(FLAGS) | {"init_concurrency"}
    if set(profile) - allowed:
        raise ValueError("unrecognized saved profile fields")
    expected = {
        "end100": dict(
            name="lifecycle-end-probe",
            users=100,
            active_users=100,
            rate=1.5,
            duration=40,
            workers=1,
            generation_slots=8,
            lifecycle_overhead_seconds=180,
            workload="end_throughput",
        ),
        "normal1000": dict(
            name="normal-1000-probe",
            users=1000,
            active_users=300,
            rate=15,
            duration=300,
            workers=7,
            generation_slots=16,
            lifecycle_overhead_seconds=900,
        ),
    }[scenario]
    expected.update(api_finalization_slots=4, api_finalization_http_slots=4)
    if any(profile.get(key) != value for key, value in expected.items()):
        raise ValueError("saved profile differs from the required baseline workload")
    if any(profile.get(key) is not True for key in FLAGS):
        raise ValueError("saved baseline feature flags must all remain enabled")
    if scenario == "normal1000" and profile.get("workload", "mixed_lifecycle") != "mixed_lifecycle":
        raise ValueError("normal1000 requires the original mixed lifecycle workload")
    for key, value in profile.items():
        if key in {"name", "workload", "opening_source"}:
            continue
        if value is not None and type(value) not in (bool, int, float):
            raise ValueError("unexpected saved profile value type")
    roles = ["fake", "chat", "api"] + [f"worker{i}" for i in range(profile["workers"])]
    if manifest["processes"] != roles:
        raise ValueError("saved topology is not one host API and Chat plus fixed workers")
    validate_profile(profile)
    return profile


def driver_command(profile):
    command = [str(CHAT / ".venv/bin/python"), "-m", "scripts.capacity.driver"]
    for option, value in (
        ("name", profile["name"]),
        ("users", profile["users"]),
        ("active-users", profile["active_users"]),
        ("duration", profile["duration"]),
        ("rate", profile["rate"]),
        ("turns-per-call", profile["turns_per_call"]),
        ("workload", profile.get("workload", "mixed_lifecycle")),
        ("init-concurrency", profile.get("init_concurrency", 4)),
    ):
        command += [f"--{option}", str(value)]
    return command


def source_evidence(root):
    def git(*args):
        return subprocess.check_output(["git", *args], cwd=root, stderr=subprocess.DEVNULL)

    # Hash changes without serializing patches, which could contain local secrets.
    untracked = (
        git(
            "ls-files",
            "--others",
            "--exclude-standard",
            "--",
            "src",
            "app",
            "scripts",
            "alembic",
            "migrations",
        )
        .decode()
        .splitlines()
    )
    from scripts.capacity.completion_measurement_report import file_hash

    return {
        "path": str(root),
        "commit": git("rev-parse", "HEAD").decode().strip(),
        "branch": git("branch", "--show-current").decode().strip(),
        "dirty": bool(git("status", "--porcelain")),
        "tracked_diff_sha256": hashlib.sha256(git("diff", "HEAD", "--binary")).hexdigest(),
        "untracked_source_sha256": {name: file_hash(root / name) for name in untracked},
        "lock_sha256": file_hash(root / "uv.lock"),
    }


def dependency_evidence(root):
    code = (
        "import importlib.metadata as m,json,platform,sys;"
        "print(json.dumps({'python':sys.version,'platform':platform.platform(),"
        "'packages':{d.metadata['Name']:d.version for d in m.distributions()}}))"
    )
    result = json.loads(
        subprocess.check_output(
            [str(root / ".venv/bin/python"), "-c", code],
            cwd=root,
            timeout=20,
            stderr=subprocess.DEVNULL,
        )
    )
    result["interpreter"] = str(root / ".venv/bin/python")
    return result


def shared_dependency_observation(current):
    """Read shared environments without changing them; not a baseline-time snapshot."""
    observations = {}
    for role, root in (
        ("chat", Path("/Users/johnhuh619/projects/relationship-quest-chat")),
        ("api", Path("/Users/johnhuh619/projects/api-svc")),
    ):
        try:
            old = dependency_evidence(root)
            old_packages, new_packages = old["packages"], current[role]["packages"]
            observations[role] = {
                "shared": old,
                "differences_from_local": {
                    name: {"shared": old_packages.get(name), "local": new_packages.get(name)}
                    for name in sorted(old_packages.keys() | new_packages.keys())
                    if old_packages.get(name) != new_packages.get(name)
                },
            }
        except Exception as exc:
            observations[role] = {"unavailable": type(exc).__name__}
    return {
        "observed_at": datetime.now(UTC).isoformat(),
        "roles": observations,
        "limitation": (
            "Baseline used shared main-repository virtualenvs per controller. These are their "
            "versions observed now, without modification, not a preserved baseline-time freeze. "
            "Baseline dependencies may differ from the source lock. Local worktrees use uv "
            "sync --locked --python 3.12. Any differences confound performance comparison."
        ),
    }


def run_case(scenario, **kwargs):
    from scripts.capacity.completion_measurement_identity import verify_running_sources
    from scripts.capacity.completion_measurement_report import (
        collect_database_phases,
        command_stage_expectation,
    )
    from scripts.capacity.completion_measurement_sides import (
        read_runtime_limits,
        require_limit_agreement,
    )
    from scripts.capacity.runtime import (
        clean_environment,
        driver_timeout_seconds,
        private_json,
        run_measured_driver,
    )

    output, profile = kwargs["output"], kwargs["config"]["PROFILE"]
    agreement = kwargs.pop("agreement")
    # Publish this run's declared identity and offered configuration first, so the
    # peer run has something to refuse against even if this run later fails.
    private_json(output / "measurement-side.json", agreement["identity"])
    private_json(output / "measurement-manifest.json", agreement["manifest"])
    # Declare which roles these two trees can produce command-stage evidence
    # from, before any workload runs. The reducer needs this to tell a side that
    # failed to report from a side that has no such instrumentation at all.
    private_json(
        output / "command-stage-expectation.json",
        command_stage_expectation(
            chat=CHAT,
            api=Path(kwargs["config"]["SOURCE_API"]),
            processes=kwargs["inventory"],
            destinations={"per_process": str(output / "<process>.command-stages.jsonl")},
        ),
    )
    # execute() has launched the existing fixed topology, but no workload yet.
    # Refuse to issue even the first opening until every live PID proves origin.
    proofs = verify_running_sources(
        output=output,
        config=kwargs["config"],
        inventory=kwargs["inventory"],
        processes=kwargs["processes"],
        chat=CHAT,
        api=Path(kwargs["config"]["SOURCE_API"]),
        profile=profile,
    )
    private_json(output / "measurement-runtime-sources.json", proofs)
    # The configuration gate already ran before anything started. This one reads
    # what the live processes actually installed, because a matching profile does
    # not prove two builds derived the same ceilings from it. Still no workload.
    limits = read_runtime_limits(
        kwargs["config"], chat=CHAT, inventory=kwargs["inventory"], output=output
    )
    private_json(output / "measurement-runtime-limits.json", limits)
    if agreement["peer"] is not None:
        private_json(
            output / "measurement-limit-agreement.json",
            require_limit_agreement(limits, agreement["peer"]),
        )
    try:
        if scenario == "end100":
            from scripts.capacity.lifecycle_end_probe import case

            return asyncio.run(case(**kwargs))
        result = run_measured_driver(
            driver_command(profile),
            chat=CHAT,
            env=clean_environment(CHAT, output),
            timeout=driver_timeout_seconds(profile),
            result_directory=output / "results" / profile["name"],
        )
        return result.returncode
    finally:
        # Collect before execute() removes its owned PG. Failures stay explicit;
        # collection does not poll, resend requests, or extend the load window.
        try:
            collect_database_phases(output / "runtime.json", output / "completion-phases.json")
        except Exception as exc:
            private_json(output / "completion-phases-error.json", {"type": type(exc).__name__})


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    return _main(parser, argv)


OVERRIDABLE_CEILINGS = frozenset(
    {
        "chat_lifecycle_slots",
        "chat_pool",
        "chat_overflow",
        "api_pool",
        "api_overflow",
        "api_finalization_slots",
        "api_finalization_http_slots",
    }
)


def override_profile(profile, overrides):
    """Apply KEY=INT overrides to the saved profile and re-validate it.

    Only ceilings that the R05 change moved are accepted. The workload itself
    (users, rate, duration, turns) is never overridable: that is what makes two
    runs comparable. The result carries the overrides under
    `profile_overrides` so a report can say which run measured what.
    """
    from scripts.capacity.profiles import validate_profile

    if not overrides:
        return profile
    applied = {}
    for item in overrides:
        key, separator, raw = item.partition("=")
        if not separator or key not in OVERRIDABLE_CEILINGS:
            raise ValueError("profile override must name an overridable ceiling")
        try:
            value = int(raw)
        except ValueError:
            raise ValueError("profile override must be an integer") from None
        if value < 1:
            raise ValueError("profile override must be positive")
        applied[key] = value
    result = {**profile, **applied, "profile_overrides": dict(sorted(applied.items()))}
    validate_profile(result)
    return result


def _main(parser, argv):
    parser.add_argument("--scenario", choices=tuple(BASELINES), required=True)
    parser.add_argument("--baseline", type=Path)
    parser.add_argument("--api-source", type=Path, default=API)
    parser.add_argument("--output", type=Path)
    parser.add_argument(
        "--side",
        choices=("baseline", "revised"),
        help="which frozen side these two worktrees are; inferred when unambiguous",
    )
    parser.add_argument(
        "--peer",
        type=Path,
        help="the other side's completed output directory; its configuration and live "
        "limits must match before this run starts",
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--execute", action="store_true", help="RUN LOAD after controller readiness")
    mode.add_argument("--check", action="store_true", help="offline profile check (the default)")
    parser.add_argument(
        "--profile-override",
        action="append",
        default=[],
        metavar="KEY=INT",
        help="replace one integer ceiling of the saved profile, for example "
        "chat_lifecycle_slots=6. The override is part of the comparable manifest, "
        "so the peer gate refuses a run whose other side did not use the same value",
    )
    args = parser.parse_args(argv)
    baseline = (args.baseline or BASELINES[args.scenario]).resolve()
    try:
        profile = saved_profile(baseline, args.scenario)
        profile = override_profile(profile, args.profile_override)
    except Exception as exc:
        # Artifact parse errors may include a secret. Never echo their messages.
        print(json.dumps({"profile_error": type(exc).__name__}))
        return 1
    from scripts.capacity.completion_measurement_sides import (
        comparable_manifest,
        infer_side,
        require_manifest_agreement,
        validate_side,
    )

    registry = source_registry()
    declared = args.side is not None
    side = args.side or infer_side(registry, chat=CHAT, api=args.api_source)
    missing = [
        str(root / f".venv/bin/{name}")
        for root in (CHAT, args.api_source)
        for name in ("python", "alembic")
        if not (root / f".venv/bin/{name}").exists()
    ]
    if not args.execute:
        try:
            identity = validate_side(side, registry, chat=CHAT, api=args.api_source)
            manifest = comparable_manifest(
                profile, scenario=args.scenario, side=side, chat=CHAT
            )
            source_state = {"side_valid": True, "side": identity, "manifest": manifest}
        except Exception as exc:
            source_state = {"side_valid": False, "side_error": type(exc).__name__, "side": side}
        print(
            json.dumps(
                {
                    "execution_requested": False,
                    "profile_valid": True,
                    "profile": profile,
                    "baseline": str(baseline),
                    "api_source": str(args.api_source),
                    "chat_source": str(CHAT),
                    "missing_environment_paths": missing,
                    **source_state,
                    "topology": {
                        "host_api": 1,
                        "host_chat": 1,
                        "host_assessment_workers": profile["workers"],
                        "docker_postgres": 1,
                    },
                    "external_requests": 0,
                },
                indent=2,
            )
        )
        # A check that was told which side it is fails loudly when the trees do
        # not match it. A check given arbitrary paths still exits zero, because
        # its older contract is only that it launches nothing.
        return 0 if source_state["side_valid"] or not declared else 1
    if missing or args.output is None or args.output.exists():
        parser.error("execution needs both installed .venvs and a new --output directory")
    output = args.output.resolve()
    from scripts.capacity import runtime
    from scripts.capacity.completion_measurement_identity import guarded_environment
    from scripts.capacity.completion_measurement_report import comparison
    from scripts.capacity.runtime import execute, private_json

    original_env = {
        key: os.environ.get(key) for key in ("CAPACITY_RUN_DIR", "CAPACITY_RUNTIME_JSON")
    }
    original_clean_environment = runtime.clean_environment
    try:
        # The original guard pinned exactly one pair of worktrees. It is kept as
        # the revised entry of the registry and extended, not replaced: the
        # declared side must match these paths, this branch, and the business tree
        # of its frozen commit. A baseline whose src or app moved cannot run.
        identity = validate_side(side, registry, chat=CHAT, api=args.api_source)
        manifest = comparable_manifest(profile, scenario=args.scenario, side=side, chat=CHAT)
        # Fail here, before a container, a process or a request exists. A
        # configuration mismatch found after the load has already spent the run.
        peer_agreement = (
            require_manifest_agreement(manifest, args.peer.resolve())
            if args.peer is not None
            else None
        )
        before = {
            role: source_evidence(root) for role, root in (("chat", CHAT), ("api", args.api_source))
        }
        dependencies = {
            role: dependency_evidence(root)
            for role, root in (("chat", CHAT), ("api", args.api_source))
        }
        shared_dependencies = shared_dependency_observation(dependencies)
        os.environ.update(
            CAPACITY_RUN_DIR=str(output), CAPACITY_RUNTIME_JSON=str(output / "runtime.json")
        )
        runtime.clean_environment = guarded_environment(
            original_clean_environment,
            api=args.api_source.resolve(),
            profile=profile,
        )
        outcome = execute(
            profile,
            api_source=args.api_source,
            output=output,
            case_runner=lambda **kwargs: run_case(
                args.scenario,
                agreement={
                    "identity": identity,
                    "manifest": manifest,
                    "peer": str(args.peer.resolve()) if args.peer is not None else None,
                    "manifest_agreement": peer_agreement,
                },
                **kwargs,
            ),
        )
        after = {
            role: source_evidence(root) for role, root in (("chat", CHAT), ("api", args.api_source))
        }
        private_json(
            output / "measurement-environment.json",
            {
                "command": [
                    sys.executable,
                    "-m",
                    "scripts.capacity.completion_measurement_run",
                    *(argv if argv is not None else sys.argv[1:]),
                ],
                "baseline": str(baseline),
                "side": identity,
                "comparable_manifest": manifest,
                "peer_manifest_agreement": peer_agreement,
                "source_before": before,
                "source_after": after,
                "sources_unchanged_during_run": before == after,
                "dependencies": dependencies,
                "baseline_shared_dependency_observation": shared_dependencies,
                "host": {"platform": platform.platform(), "logical_cpu_count": os.cpu_count()},
                "topology": {
                    "host_api": 1,
                    "host_chat": 1,
                    "host_fake_provider": 1,
                    "host_assessment_workers": profile["workers"],
                    "docker_postgres": "postgres:16.15-alpine",
                    "cpu_or_memory_limit": "no application container limit",
                },
                "workload_exit_code": outcome,
            },
        )
        private_json(
            output / "measurement-comparison.json", comparison(baseline, output, args.scenario)
        )
        return outcome or int(before != after or (output / "completion-phases-error.json").exists())
    except Exception as exc:
        print(json.dumps({"measurement_error": type(exc).__name__}))
        return 1
    finally:
        runtime.clean_environment = original_clean_environment
        for key, value in original_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


if __name__ == "__main__":
    raise SystemExit(main())
