"""Own a disposable loopback PG and a bounded API/Chat/worker fleet for one run."""

from __future__ import annotations

import json
import os
import secrets
import signal
import socket
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

from scripts.capacity.profiles import validate_profile


def private_json(path, value):
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "w") as handle:
        json.dump(value, handle, indent=2)


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def source_identity(source):
    def git(*args):
        return subprocess.check_output(["git", *args], cwd=source, text=True).strip()

    return {"commit": git("rev-parse", "HEAD"), "status": git("status", "--porcelain")}


def clean_environment(chat, output):
    env = {k: v for k, v in os.environ.items() if k in {"PATH", "HOME", "TMPDIR", "LANG", "LC_ALL"}}
    env.update(
        CAPACITY_RUN_DIR=str(output),
        CAPACITY_RUNTIME_JSON=str(output / "runtime.json"),
        PYTHONPATH=os.pathsep.join((str(chat), str(chat / "src"))),
        PYTHONUNBUFFERED="1",
    )
    return env


def capacity_environment(profile, *, worker=False):
    pool = profile["worker_pool" if worker else "chat_pool"]
    overflow = profile["worker_overflow" if worker else "chat_overflow"]
    slots = profile["worker_slots" if worker else "generation_slots"]
    provider_role = "worker" if worker else "chat"
    return {
        "RQC_PROVIDER_MAX_CONCURRENCY": slots,
        "RQC_PROVIDER_RPM": profile[f"{provider_role}_provider_rpm"],
        "RQC_PROVIDER_TPM": profile[f"{provider_role}_provider_tpm"],
        "RQC_DB_POOL_SIZE": pool,
        "RQC_DB_MAX_OVERFLOW": overflow,
        "RQC_DB_POOL_TIMEOUT_SECONDS": 2,
        "RQC_ASSESSMENT_MAX_IN_FLIGHT": profile["worker_slots"],
        "RQC_ASSESSMENT_BATCH_SIZE": profile["worker_slots"],
        "RQC_INLINE_GENERATION_MAX_IN_FLIGHT": profile["generation_slots"],
        "RQC_INLINE_DB_MAX_CONCURRENCY": max(1, pool + overflow - 2),
        "RQC_LIFECYCLE_MAX_CONCURRENCY": profile.get("chat_lifecycle_slots", 2),
        "RQC_WORKER_POLL_SECONDS": profile["worker_poll_seconds"],
        "RQC_LIFECYCLE_COMMANDS_ENABLED": "true",
        "RQC_RUN_EVENTS_ENABLED": "true" if profile.get("run_events") is True else "false",
        "RQC_EXECUTION_STATE_ENABLED": (
            "true" if profile.get("execution_state") is True else "false"
        ),
        "RQC_SESSION_HEADS_ENABLED": "true" if profile.get("session_heads") is True else "false",
        "RQC_PROCESS_OWNED_GENERATION_ENABLED": (
            "true" if profile.get("process_owned_generation") is True and not worker else "false"
        ),
    }


def remaining_seconds(deadline, maximum):
    if deadline is None:
        return maximum
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError("owned process operation deadline exceeded")
    return min(maximum, remaining)


def run_command(command, cwd, env, log, *, timeout_seconds=120):
    with log.open("w") as handle:
        result = subprocess.run(
            command,
            cwd=cwd,
            env=env,
            stdout=handle,
            stderr=subprocess.STDOUT,
            timeout=timeout_seconds,
        )
    print(json.dumps({"stage": log.name, "exit_code": result.returncode}), flush=True)
    if result.returncode:
        raise RuntimeError(f"stage failed: {log.name}; inspect local log")


def wait_ready(url, processes, *, token=None, deadline=None):
    import httpx

    deadline = (
        min(time.monotonic() + 45, deadline) if deadline is not None else time.monotonic() + 45
    )
    with httpx.Client(timeout=1, trust_env=False) as client:
        while time.monotonic() < deadline:
            if any(proc.poll() is not None for proc in processes.values()):
                raise RuntimeError("owned process exited during readiness; inspect logs")
            try:
                response = client.get(url, headers={"X-RQC-Internal-Token": token} if token else {})
                if response.status_code == 200:
                    return
            except httpx.HTTPError:
                pass
            time.sleep(0.1)
    raise RuntimeError("loopback readiness deadline exceeded")


def cleanup_owned(processes, container, created_container, output):
    """Attempt every owned cleanup step with finite waits and credential-free proof."""
    errors = []

    def failed(role, stage, exc):
        errors.append({"role": role, "stage": stage, "type": type(exc).__name__})

    for role, proc in reversed(list(processes.items())):
        try:
            if proc.poll() is None:
                proc.send_signal(signal.SIGTERM)
        except Exception as exc:
            failed(role, "terminate", exc)
    deadline = time.monotonic() + 30
    for role, proc in processes.items():
        try:
            proc.wait(timeout=max(0.1, deadline - time.monotonic()))
            continue
        except subprocess.TimeoutExpired:
            pass  # Forced stop is expected after the finite graceful allowance.
        except Exception as exc:
            failed(role, "wait", exc)
        try:
            proc.kill()
        except Exception as exc:
            failed(role, "kill", exc)
        try:
            proc.wait(timeout=5)
        except Exception as exc:
            failed(role, "kill_wait", exc)

    exited = True
    for role, proc in processes.items():
        try:
            exited &= proc.poll() is not None
        except Exception as exc:
            exited = False
            failed(role, "poll", exc)
    archive_status, removed = None, None
    if created_container:
        try:
            descriptor = os.open(
                output / "database-archive.sql", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600
            )
            with os.fdopen(descriptor, "wb") as archive:
                archive_status = subprocess.run(
                    ["docker", "exec", container, "pg_dumpall", "-U", "capacity_test"],
                    stdout=archive,
                    stderr=subprocess.DEVNULL,
                    timeout=60,
                ).returncode
        except Exception as exc:
            failed("container", "archive", exc)
        finally:
            # Dump/file/driver failure must never skip removal of our own name.
            try:
                removed = (
                    subprocess.run(
                        ["docker", "rm", "-f", container],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        timeout=15,
                    ).returncode
                    == 0
                )
            except Exception as exc:
                removed = False
                failed("container", "remove", exc)
    proof = {
        "owned_container_removed": removed,
        "archive_exit_code": archive_status,
        "processes_exited": exited,
        "errors": errors,
    }
    try:
        (output / "cleanup.json").write_text(json.dumps(proof))
    except Exception:
        return False
    return not errors and exited and (not created_container or (removed and archive_status == 0))


def api_capacity_environment(profile=None):
    """Budgets installed by the API child, also checked at its allowlist boundary."""
    profile = profile or {}
    return {
        "CHAT_STREAM_MAX_UNFINISHED_PER_PAIR": "64",
        "CHAT_STREAM_BOUNDED_RELAY_ENABLED": (
            "true" if profile.get("process_owned_generation") is True else "false"
        ),
        "CHAT_RUN_EVENTS_ENABLED": "true" if profile.get("run_events") is True else "false",
        "CHAT_BOUND_RUN_ADMISSION_ENABLED": (
            "true" if profile.get("bound_run_admission") is True else "false"
        ),
        "CHAT_EVENT_DRIVEN_RECOVERY_ENABLED": (
            "true" if profile.get("event_driven_recovery") is True else "false"
        ),
        "CHAT_HISTORY_BATCH_ENABLED": "true",
        "CHAT_LIFECYCLE_COMMANDS_ENABLED": "true",
        "API_PROVIDER_CAPACITY_MODE": "enforce",
        "API_PROVIDER_MAX_CONCURRENT": str(profile.get("api_provider_slots", 4)),
        "CALL_FINALIZATION_CONCURRENCY": str(profile.get("api_finalization_slots", 2)),
        # The API engine reads its pool from the profile like Chat does, so a
        # measured run states the pool it ran under instead of inheriting the
        # application default silently.
        "DB_POOL_SIZE": str(profile.get("api_pool", 5)),
        "DB_MAX_OVERFLOW": str(profile.get("api_overflow", 10)),
        "CHAT_FINALIZATION_HTTP_CONCURRENCY": str(profile.get("api_finalization_http_slots", 4)),
        # The three REST lanes must fit the REST pool. The API default pool is
        # 20, which fits the default lanes (8 + 8 + 4); a wider finalization
        # lane needs the pool to grow with it, or the API refuses to start.
        "CHAT_REST_HTTP_MAX_CONNECTIONS": str(
            max(20, 16 + int(profile.get("api_finalization_http_slots", 4)))
        ),
        "API_PROVIDER_MAX_WAITERS": "8",
        "API_PROVIDER_WAIT_SECONDS": "0.25",
        "API_PROVIDER_RPM": str(profile.get("api_provider_rpm", 10000)),
        "API_PROVIDER_TPM": str(profile.get("api_provider_tpm", 10000000)),
        "API_PROVIDER_OUTPUT_TOKEN_RESERVE": "1024",
    }


def driver_timeout_seconds(profile):
    """Bound init/end/audit overhead explicitly; never shorten the offered-load phase."""
    overhead = profile.get("lifecycle_overhead_seconds", 300)
    if type(overhead) is not int or overhead <= 0:
        raise ValueError("lifecycle_overhead_seconds must be a positive integer")
    return profile["duration"] + overhead


@dataclass(frozen=True)
class ProcessDescriptor:
    label: str
    module: str
    source: Path
    runtime_path: Path
    port: int | None
    generation: int

    def __post_init__(self):
        allowed = {
            "fake": "fake_provider",
            "chat": "chat_server",
            "api": "api_server",
            "api-control": "api_server",
            **{f"api-http-{n}": "api_server" for n in range(4)},
            **{f"chat-{n}": "chat_server" for n in range(4)},
        }
        if (
            self.label.startswith("worker")
            and self.label[6:].isascii()
            and self.label[6:].isdigit()
        ):
            allowed[self.label] = "chat_worker"
        if allowed.get(self.label) != self.module:
            raise ValueError("unknown process label/module combination")
        if type(self.generation) is not int or self.generation < 1:
            raise ValueError("positive process generation required")
        if self.port is not None and (type(self.port) is not int or not 1 <= self.port <= 65535):
            raise ValueError("invalid owned listener port")


def process_launch(role, *, chat, api):
    """Resolve only known owned process labels; unknown roles never become workers."""
    fixed = {"fake": "fake_provider", "chat": "chat_server", "api": "api_server"}
    if role in fixed:
        return fixed[role], api if role == "api" else chat
    if role.startswith("worker") and role[6:].isascii() and role[6:].isdigit():
        return "chat_worker", chat
    raise ValueError(f"unknown process role: {role}")


def api_probe_config(profile, role):
    probe_id = profile.get("api_sender_probe_id")
    if probe_id is None:
        return {}
    if (
        profile.get("api_http_replicas") not in (1, 2, 4)
        or not isinstance(probe_id, str)
        or not probe_id.isascii()
        or not probe_id.isalnum()
        or not 1 <= len(probe_id) <= 64
    ):
        raise ValueError("sender probe requires explicit HTTP topology and bounded ASCII identity")
    return {"API_SENDER_PROBE_ID": probe_id} if role == "api-http-0" else {}



def run_measured_driver(
    command, *, chat, env, timeout, result_directory, require_progress_verdict=True
):
    """subprocess.run reaps its child before timeout/error reaches this reducer."""
    from scripts.capacity.progress_ledger import write_partial

    termination = "error"
    try:
        result = subprocess.run(command, cwd=chat, env=env, timeout=timeout)
        termination = "complete" if result.returncode == 0 else "error"
        return result
    except subprocess.TimeoutExpired:
        termination = "timeout"
        raise
    finally:
        if require_progress_verdict or (result_directory / "progress.jsonl").exists():
            try:
                result_directory.mkdir(mode=0o700, parents=True, exist_ok=True)
                summary = write_partial(result_directory, termination=termination)
                if (require_progress_verdict and termination == "complete"
                    and summary["overall_verdict"] != "PASS"):
                    raise RuntimeError("mixed workload progress verdict did not pass")
            except Exception as exc:
                print(json.dumps({"progress_summary_error": type(exc).__name__}), flush=True)
                if termination == "complete" and require_progress_verdict:
                    raise
                # Preserve the original driver error/timeout if evidence writing fails.


def execute(profile, *, api_source, output, case_runner=None):
    api_probe_config(profile, "api-http-0")
    # A generated opening may be sized offline, but the published live fixture
    # only has pinned openings. Reject before creating files/processes/container.
    if profile.get("opening_source", "pinned") != "pinned":
        raise ValueError("unsupported fixture: opening_source must be pinned for execution")
    import psycopg
    from psycopg import sql

    summary = validate_profile(profile)
    chat = Path(__file__).resolve().parents[2]
    api = api_source.resolve()
    output = output.resolve()
    if not (api / "app/main.py").is_file() or not (api / ".venv/bin/python").exists():
        raise ValueError("api source and its installed .venv are required")
    output.mkdir(mode=0o700, parents=True, exist_ok=False)
    env = clean_environment(chat, output)
    suffix = secrets.token_hex(6)
    container = f"rqc-capacity-{suffix}"
    password, token = secrets.token_hex(24), secrets.token_hex(32)
    secret = output / "postgres-password"
    fd = os.open(secret, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as handle:
        handle.write(password)
    pg_port = free_port()
    chat_port, api_port, fake_port = free_port(), free_port(), free_port()
    if len({pg_port, chat_port, api_port, fake_port}) != 4:
        raise RuntimeError("port allocation collision; retry with a new output directory")
    admin = f"postgresql://capacity_test:{password}@127.0.0.1:{pg_port}/postgres"
    names = {"chat": f"rqc_test_{suffix}", "api": f"api_test_{suffix}"}
    config = {
        "RQC_DATABASE_URL": admin.replace("/postgres", f"/{names['chat']}").replace(
            "postgresql://", "postgresql+psycopg://"
        ),
        "API_DATABASE_URL": admin.replace("/postgres", f"/{names['api']}").replace(
            "postgresql://", "postgresql+asyncpg://"
        ),
        "ADMIN_DATABASE_URL": admin,
        "PG_PORT": pg_port,
        "CHAT_DATABASE": names["chat"],
        "API_DATABASE": names["api"],
        "CHAT_URL": f"http://127.0.0.1:{chat_port}",
        "API_URL": f"http://127.0.0.1:{api_port}",
        "FAKE_URL": f"http://127.0.0.1:{fake_port}",
        "INTERNAL_TOKEN": token,
        "SOURCE_CHAT": str(chat),
        "SOURCE_API": str(api),
        "CONTAINER": container,
        "CHAT_ENV": capacity_environment(profile),
        "API_ENV": api_capacity_environment(profile),
        "PROFILE": profile,
    }
    api_configs = None
    if profile.get("api_http_replicas") is not None:
        from scripts.capacity.replica_fixture import api_allocations

        api_configs, fleet = api_allocations(profile["api_http_replicas"])
        if profile.get("chat_replicas") is not None:
            from scripts.capacity.fleet_load import api_load_allocations
            api_configs, fleet = api_load_allocations(profile, profile["api_http_replicas"])
        config["API_URLS"] = [config["API_URL"]] + [
            f"http://127.0.0.1:{free_port()}" for _ in range(len(api_configs) - 2)
        ]
        config["CONTROL_URL"] = f"http://127.0.0.1:{free_port()}"
        config["API_FLEET_MANIFEST"] = fleet
        (output / "fleet-manifest.json").write_text(json.dumps(fleet, indent=2))
    chat_configs = None
    if profile.get("chat_replicas") is not None:
        from scripts.capacity.fleet_load import chat_allocations
        chat_configs = chat_allocations(profile, profile["chat_replicas"])
        config["CHAT_URLS"] = [config["CHAT_URL"]] + [
            f"http://127.0.0.1:{free_port()}" for _ in chat_configs[1:]
        ]
        config["CHAT_ALLOCATIONS"] = chat_configs
        config["API_CHAT_MAPPING"] = {
            role: config["CHAT_URLS"][index % len(chat_configs)]
            for index, role in enumerate(
                [f"api-http-{n}" for n in range(len(api_configs) - 1)] + ["api-control"]
            )
        }
    private_json(output / "runtime.json", config)
    manifest = {
        "profile": profile,
        "validation": summary,
        "source_chat": source_identity(chat),
        "source_api": source_identity(api),
        "processes": ["fake", "chat", "api"] + [f"worker{i}" for i in range(profile["workers"])],
        "scope": "synthetic loopback HTTP/PG; no vendor, audio, iOS, or remote qualification",
    }
    if api_configs is not None:
        manifest["processes"] = (
            ["fake", "chat"]
            + [f"api-http-{n}" for n in range(len(api_configs) - 1)]
            + ["api-control"]
            + [f"worker{i}" for i in range(profile["workers"])]
        )
        manifest["api_topology"] = config["API_FLEET_MANIFEST"]
        manifest["validation"]["legacy_single_api_pool_estimate"] = True
    if chat_configs is not None:
        manifest["processes"] = [
            role for role in manifest["processes"] if role != "chat"
        ]
        manifest["processes"][1:1] = [f"chat-{n}" for n in range(len(chat_configs))]
        manifest["chat_allocations"] = chat_configs
        manifest["api_chat_mapping"] = config["API_CHAT_MAPPING"]
        manifest["cpu_scope"] = "Host CPU is not constrained; no fixed-CPU or linear-capacity claim"
    (output / "manifest.json").write_text(json.dumps(manifest, indent=2))
    processes, inventory = {}, {}
    created_container = False
    outcome = 1
    try:
        # This random name belongs only to this execution. Docker may create it
        # before its CLI response times out; cleanup must cover that uncertainty.
        created_container = True
        subprocess.run(
            [
                "docker",
                "run",
                "-d",
                "--name",
                container,
                "--label",
                f"codex.capacity={suffix}",
                "-p",
                f"127.0.0.1:{pg_port}:5432",
                "-e",
                "POSTGRES_USER=capacity_test",
                "-e",
                "POSTGRES_PASSWORD_FILE=/run/secrets/pg-password",
                "--mount",
                f"type=bind,source={secret},target=/run/secrets/pg-password,readonly",
                "postgres:16.15-alpine",
            ],
            check=True,
            stdout=subprocess.DEVNULL,
            timeout=60,
        )
        deadline = time.monotonic() + 30
        while True:
            try:
                connection = psycopg.connect(admin, autocommit=True, connect_timeout=1)
                break
            except psycopg.OperationalError:
                if time.monotonic() > deadline:
                    raise RuntimeError("owned PG did not become ready") from None
                time.sleep(0.2)
        with connection:
            for name in names.values():
                connection.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
        chat_env = dict(env)
        chat_env.update(
            {
                key: config["RQC_DATABASE_URL"]
                for key in [
                    "RQC_DATABASE_URL",
                    "RQC_MIGRATION_DATABASE_URL",
                    "RQC_CONTENT_DATABASE_URL",
                    "RQC_ADMIN_DATABASE_URL",
                ]
            }
        )
        run_command(
            [str(chat / ".venv/bin/alembic"), "upgrade", "head"],
            chat,
            chat_env,
            output / "chat-migration.log",
        )
        for action in ("publish", "verify"):
            run_command(
                [str(chat / ".venv/bin/python"), "-m", "scripts.db_ops.content_release", action],
                chat,
                chat_env,
                output / f"chat-{action}.log",
            )
        api_env = dict(
            env,
            POSTGRES_HOST="127.0.0.1",
            POSTGRES_PORT=str(pg_port),
            POSTGRES_USER="capacity_test",
            POSTGRES_PASSWORD=password,
            POSTGRES_DB=names["api"],
            JWT_SECRET=token,
            EVENT_LOG_ENABLED="false",
        )
        api_env["PYTHONPATH"] += os.pathsep + str(api)
        run_command(
            [str(api / ".venv/bin/alembic"), "upgrade", "head"],
            api,
            api_env,
            output / "api-migration.log",
        )
        run_command(
            [
                str(api / ".venv/bin/python"),
                "-m",
                "scripts.capacity.api_seed",
                "--format",
                "load",
                "--members",
                str(profile["users"]),
                "--output",
                str(output / "seed.json"),
            ],
            chat,
            env,
            output / "api-seed.log",
        )
        seed = json.loads((output / "seed.json").read_text())
        policy = {
            "mode": "enforce",
            "global_limit": profile["global_limit"],
            "member_limit": profile["member_limit"],
            "enforce_members": [
                str(row.get("member_id", row.get("id"))) for row in seed["members"]
            ],
        }
        (output / "admission-policy.json").write_text(json.dumps(policy))
        run_command(
            [
                str(chat / ".venv/bin/python"),
                "-m",
                "relationship_quest_chat.operations.admission",
                "--policy-file",
                str(output / "admission-policy.json"),
                "--actor",
                "capacity-local",
                "--reason",
                "disposable synthetic load fixture",
                "--expected-version",
                "0",
            ],
            chat,
            chat_env,
            output / "admission-policy.log",
        )
        from scripts.capacity.db_timing import install as install_row_clocks

        install_row_clocks(config)
        descriptors = {}
        for role in manifest["processes"]:
            runtime_path = output / "runtime.json"
            child_config = config
            if role.startswith("api-http-") or role == "api-control":
                index = (
                    int(role.rsplit("-", 1)[1]) if role != "api-control" else len(api_configs) - 1
                )
                url = config["API_URLS"][index] if role != "api-control" else config["CONTROL_URL"]
                child_config = {
                    **config,
                    "API_URL": url,
                    "CHAT_URL": config.get("API_CHAT_MAPPING", {}).get(role, config["CHAT_URL"]),
                    "API_ENV": {**config["API_ENV"], **api_configs[index]},
                    **api_probe_config(profile, role),
                }
                runtime_path = output / f"{role}-runtime.json"
                private_json(runtime_path, child_config)
                module, source = "api_server", api
            elif role.startswith("chat-"):
                index = int(role.rsplit("-", 1)[1])
                child_config = {**config, "CHAT_URL": config["CHAT_URLS"][index],
                                "CHAT_ENV": chat_configs[index]}
                runtime_path = output / f"{role}-runtime.json"
                private_json(runtime_path, child_config)
                module, source = "chat_server", chat
            else:
                module, source = process_launch(role, chat=chat, api=api)
            if role.startswith("worker"):
                runtime_path = output / f"{role}-runtime.json"
                private_json(
                    runtime_path, {**config, "CHAT_ENV": capacity_environment(profile, worker=True)}
                )
            from urllib.parse import urlparse

            port = (
                None
                if role.startswith("worker")
                else urlparse(
                    child_config[
                        "FAKE_URL"
                        if role == "fake"
                        else "CHAT_URL"
                        if module == "chat_server"
                        else "API_URL"
                    ]
                ).port
            )
            descriptors[role] = ProcessDescriptor(role, module, source, runtime_path, port, 1)

        def launch(descriptor, *, deadline=None):
            role = descriptor.label
            artifact = (role if api_configs is None or chat_configs is not None
                        else f"{role}-{descriptor.generation}")
            command = [
                str(descriptor.source / ".venv/bin/python"),
                "-m",
                f"scripts.capacity.{descriptor.module}",
            ]
            child_env = {
                **env,
                "CAPACITY_RUNTIME_JSON": str(descriptor.runtime_path),
                "CAPACITY_PROCESS_LABEL": role,
                "CAPACITY_PROCESS_GENERATION": str(descriptor.generation),
                "CAPACITY_TELEMETRY_PATH": str(output / f"{artifact}.telemetry.jsonl"),
                # Each process writes its own command-stage evidence, so appends
                # never interleave and a process that ended without a final
                # marker can be named. clean_environment drops the inherited
                # value on purpose; the destination is chosen here, per process,
                # or there is none. A source tree with no sink ignores this.
                "COMMAND_STAGE_LOG": str(output / f"{artifact}.command-stages.jsonl"),
            }
            if descriptor.module != "api_server":
                command += ["--runtime", str(descriptor.runtime_path)]
            if descriptor.module in {"chat_worker", "chat_server"} or (
                descriptor.module == "api_server" and api_configs is not None
            ):
                run_command(
                    command + ["--check"],
                    chat,
                    child_env,
                    output / f"{artifact}-preflight.log",
                    timeout_seconds=remaining_seconds(deadline, 120),
                )
            with (output / f"{artifact}.log").open("w") as handle:
                process = subprocess.Popen(
                    command,
                    cwd=chat,
                    env=child_env,
                    stdout=handle,
                    stderr=subprocess.STDOUT,
                    start_new_session=True,
                )
            processes[role] = process
            inventory[role] = dict(
                pid=process.pid,
                command_stage_file=f"{artifact}.command-stages.jsonl",
                script=f"scripts.capacity.{descriptor.module}",
                started=time.time(),
                generation=descriptor.generation,
                port=descriptor.port,
            )
            (output / "processes.json").write_text(json.dumps(inventory, indent=2))
            if descriptor.port is not None:
                endpoint = ("/live" if role == "fake" else
                            "/ready" if descriptor.module == "chat_server" else "/health")
                wait_ready(
                    f"http://127.0.0.1:{descriptor.port}" + endpoint,
                    processes,
                    token=token if descriptor.module == "chat_server" else None,
                    deadline=deadline,
                )
            return process

        for descriptor in descriptors.values():
            launch(descriptor)
        if case_runner is not None:
            outcome = case_runner(
                config=config,
                output=output,
                processes=processes,
                inventory=inventory,
                descriptors=descriptors,
                launch=launch,
            )
        else:
            command = [
                str(chat / ".venv/bin/python"),
                "-m",
                "scripts.capacity.driver",
                "--name",
                profile["name"],
                "--users",
                str(profile["users"]),
                "--active-users",
                str(profile["active_users"]),
                "--duration",
                str(profile["duration"]),
                "--rate",
                str(profile["rate"]),
                "--turns-per-call",
                str(profile["turns_per_call"]),
                "--workload",
                str(profile.get("workload", "mixed_lifecycle")),
            ]
            if profile.get("init_concurrency") is not None:
                command += ["--init-concurrency", str(profile["init_concurrency"])]
            if profile.get("scenario") == "free-chat":
                command = [
                    str(chat / ".venv/bin/python"),
                    "-m",
                    "scripts.capacity.free_chat",
                    "--execute-exclusive",
                    "--runtime",
                    str(output / "runtime.json"),
                    "--seed",
                    str(output / "seed.json"),
                    "--name",
                    profile["name"],
                    "--turns",
                    str(profile["turns"]),
                ]
                if "user_input_bytes" in profile:
                    command += ["--user-input-bytes", str(profile["user_input_bytes"])]
            elif profile.get("scenario") in {"faults", "reconciliation-backlog"}:
                command = [
                    str(chat / ".venv/bin/python"),
                    "-m",
                    (
                        "scripts.capacity.reconciliation_fault"
                        if profile["scenario"] == "reconciliation-backlog"
                        else "scripts.capacity.faults"
                    ),
                    "--runtime",
                    str(output / "runtime.json"),
                    "--seed",
                    str(output / "seed.json"),
                    "--name",
                    profile["name"],
                ]
            result = run_measured_driver(
                command, chat=chat, env=env, timeout=driver_timeout_seconds(profile),
                result_directory=output / "results" / profile["name"],
                require_progress_verdict=command[2] == "scripts.capacity.driver",
            )
            outcome = result.returncode
    except Exception as exc:
        # Driver/database exceptions may include credentials; only log types.
        (output / "launcher-failure.json").write_text(json.dumps({"type": type(exc).__name__}))
        print(
            json.dumps({"launcher_failure": type(exc).__name__, "output": str(output)}), flush=True
        )
    finally:
        if not cleanup_owned(processes, container, created_container, output):
            outcome = outcome or 1
    return outcome
