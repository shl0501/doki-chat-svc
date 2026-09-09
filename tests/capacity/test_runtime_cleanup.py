"""Cleanup must remain finite and attempt every owned resource after failures."""

import json
import subprocess
from types import SimpleNamespace

import pytest

from scripts.capacity import runtime


class Process:
    def __init__(self, *, terminate_error=False, wait_error=False, kill_error=False):
        self.terminate_error = terminate_error
        self.wait_error = wait_error
        self.kill_error = kill_error
        self.terminated = self.killed = False
        self.finished = False
        self.waits = []

    def poll(self):
        return 0 if self.finished else None

    def send_signal(self, _signal):
        self.terminated = True
        if self.terminate_error:
            raise OSError("private exception text must not be recorded")

    def wait(self, *, timeout):
        self.waits.append(timeout)
        if self.wait_error:
            raise OSError("private wait exception")
        if not self.killed:
            raise subprocess.TimeoutExpired("process", timeout)
        self.finished = True
        return 0

    def kill(self):
        self.killed = True
        if self.kill_error:
            raise OSError("private kill exception")


def commands(monkeypatch, *, archive=None, remove=None):
    observed = []

    def run(command, **kwargs):
        observed.append((command, kwargs))
        result = archive if "exec" in command else remove
        if isinstance(result, BaseException):
            raise result
        return SimpleNamespace(returncode=result or 0)

    monkeypatch.setattr(runtime.subprocess, "run", run)
    return observed


@pytest.mark.parametrize(
    "archive_error",
    [
        subprocess.TimeoutExpired("dump", 60),
        OSError("private archive credential"),
        2,
    ],
)
def test_archive_failure_still_removes_only_owned_container(monkeypatch, tmp_path, archive_error):
    observed = commands(monkeypatch, archive=archive_error)
    assert runtime.cleanup_owned({}, "owned-random-container", True, tmp_path) is False
    assert [row[0] for row in observed] == [
        ["docker", "exec", "owned-random-container", "pg_dumpall", "-U", "capacity_test"],
        ["docker", "rm", "-f", "owned-random-container"],
    ]
    assert all(0 < row[1]["timeout"] <= 60 for row in observed)
    proof = (tmp_path / "cleanup.json").read_text()
    assert json.loads(proof)["owned_container_removed"] is True
    assert "private" not in proof


def test_one_process_error_does_not_skip_remaining_processes_or_container(monkeypatch, tmp_path):
    observed = commands(monkeypatch)
    broken = Process(terminate_error=True, wait_error=True, kill_error=True)
    healthy = Process()
    assert (
        runtime.cleanup_owned({"broken": broken, "healthy": healthy}, "owned", True, tmp_path)
        is False
    )
    assert broken.terminated and broken.killed
    assert healthy.terminated and healthy.killed and healthy.finished
    assert all(0 < wait <= 30 for wait in broken.waits + healthy.waits)
    assert observed[-1][0] == ["docker", "rm", "-f", "owned"]
    proof = json.loads((tmp_path / "cleanup.json").read_text())
    assert proof["processes_exited"] is False
    assert proof["errors"]


@pytest.mark.parametrize(
    "remove_error", [subprocess.TimeoutExpired("rm", 15), OSError("private"), 1]
)
def test_remove_failure_fails_cleanup(monkeypatch, tmp_path, remove_error):
    commands(monkeypatch, remove=remove_error)
    assert runtime.cleanup_owned({}, "owned", True, tmp_path) is False
    assert json.loads((tmp_path / "cleanup.json").read_text())["owned_container_removed"] is False


def test_success_has_complete_proof_and_private_archive(monkeypatch, tmp_path):
    commands(monkeypatch)
    assert runtime.cleanup_owned({"service": Process()}, "owned", True, tmp_path) is True
    proof = json.loads((tmp_path / "cleanup.json").read_text())
    assert proof["owned_container_removed"] and proof["processes_exited"]
    assert proof["archive_exit_code"] == 0 and not proof["errors"]
    assert (tmp_path / "database-archive.sql").stat().st_mode & 0o077 == 0


def test_uncreated_container_is_never_touched(monkeypatch, tmp_path):
    observed = commands(monkeypatch)
    assert runtime.cleanup_owned({}, "uncreated", False, tmp_path) is True
    assert observed == []


def test_archive_file_error_still_attempts_container_removal(monkeypatch, tmp_path):
    (tmp_path / "database-archive.sql").mkdir()
    observed = commands(monkeypatch)
    assert runtime.cleanup_owned({}, "owned", True, tmp_path) is False
    assert [row[0] for row in observed] == [["docker", "rm", "-f", "owned"]]


@pytest.mark.parametrize("docker_timeout", [False, True])
def test_driver_or_uncertain_start_still_fails_on_cleanup_error(
    monkeypatch, tmp_path, docker_timeout
):
    import psycopg

    from scripts.capacity import db_timing
    from scripts.capacity.profiles import load_profile

    api = tmp_path / "api"
    (api / "app").mkdir(parents=True)
    (api / "app/main.py").touch()
    (api / ".venv/bin").mkdir(parents=True)
    (api / ".venv/bin/python").touch()
    monkeypatch.setattr(runtime, "validate_profile", lambda _: {})
    monkeypatch.setattr(runtime, "source_identity", lambda _: {})
    ports = iter([30001, 30002, 30003, 30004])
    monkeypatch.setattr(runtime, "free_port", lambda: next(ports))
    monkeypatch.setattr(runtime, "wait_ready", lambda *args, **kwargs: None)
    monkeypatch.setattr(db_timing, "install", lambda _: None)

    def setup(command, cwd, env, log, **kwargs):
        if log.name == "api-seed.log":
            (log.parent / "seed.json").write_text(json.dumps({"members": [{"member_id": 1}]}))

    monkeypatch.setattr(runtime, "run_command", setup)

    def run(command, **kwargs):
        if command[:2] == ["docker", "run"] and docker_timeout:
            raise subprocess.TimeoutExpired("docker run", 60)
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(runtime.subprocess, "run", run)
    monkeypatch.setattr(
        runtime.subprocess, "Popen", lambda *args, **kwargs: SimpleNamespace(pid=12345)
    )

    class Connection:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def execute(self, *args):
            pass

    monkeypatch.setattr(psycopg, "connect", lambda *args, **kwargs: Connection())
    cleaned = []

    def cleanup(*args):
        cleaned.append(args)
        return False

    monkeypatch.setattr(runtime, "cleanup_owned", cleanup)
    assert runtime.execute(load_profile("normal-10"), api_source=api, output=tmp_path / "run") == 1
    assert len(cleaned) == 1
    assert set(cleaned[0][0]) == (set() if docker_timeout else {"fake", "chat", "api", "worker0"})
    assert cleaned[0][2] is True
