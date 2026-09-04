import shlex
import subprocess
from pathlib import Path
from typing import Any

import yaml

WORKFLOW = Path(__file__).parents[1] / ".github/workflows/backend.yml"
GATE_ALL = Path(__file__).parents[1] / "scripts/gate_all.sh"


def _workflow() -> dict[str, Any]:
    return yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))


def _jobs() -> dict[str, Any]:
    return _workflow()["jobs"]


def _run_commands(job: dict[str, Any]) -> list[list[str]]:
    commands: list[list[str]] = []
    for step in job.get("steps", []):
        script = step.get("run")
        if not script:
            continue
        for line in script.splitlines():
            stripped = line.strip()
            if stripped:
                commands.append(shlex.split(stripped))
    return commands


def test_backend_workflow_runs_every_gate_in_one_test_job() -> None:
    text = WORKFLOW.read_text(encoding="utf-8")
    assert "pull_request:" in text
    assert "push:" in text and "main" in text
    assert "test:" in text
    assert "scripts/gate_all.sh" in text
    assert "scripts/gate_postgres.sh" in text
    assert "postgres:17.6-alpine@sha256:" in text
    assert "RQC_PG_TEST_ADMIN_URL" in text


def test_gate_all_only_runs_the_serving_deploy_gate(tmp_path: Path) -> None:
    scripts = tmp_path / "scripts"
    scripts.mkdir()
    (scripts / "gate_all.sh").write_text(
        GATE_ALL.read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    (scripts / "gate_serving.sh").write_text(
        "#!/usr/bin/env bash\ntouch serving-ran\n",
        encoding="utf-8",
    )
    (scripts / "gate_evaluation.sh").write_text(
        "#!/usr/bin/env bash\ntouch evaluation-ran\nexit 97\n",
        encoding="utf-8",
    )
    (scripts / "gate_serving.sh").chmod(0o755)
    (scripts / "gate_evaluation.sh").chmod(0o755)

    result = subprocess.run(
        ["bash", scripts / "gate_all.sh"],
        cwd=tmp_path,
        check=False,
        capture_output=True,
        text=True,
    )

    assert result.returncode == 0, result.stderr
    assert (tmp_path / "serving-ran").exists()
    assert not (tmp_path / "evaluation-ran").exists()


def test_backend_workflow_is_backend_only_and_pins_actions() -> None:
    text = WORKFLOW.read_text(encoding="utf-8")
    assert "GEMINI_API_KEY" not in text
    assert "OPENAI_API_KEY" not in text
    assert "actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1" in text
    assert "astral-sh/setup-uv@c771a70e6277c0a99b617c7a806ffedaca235ff9" in text


def test_backend_workflow_runs_no_frontend_tooling() -> None:
    """Parse each run command so 'npm' cannot slip past a trailing-space substring."""

    forbidden = {"npm", "npx", "yarn", "pnpm", "bun", "node"}
    offenders = [
        command
        for job in _jobs().values()
        for command in _run_commands(job)
        if command and Path(command[0]).name in forbidden
    ]
    assert offenders == []


def test_backend_workflow_cancels_superseded_pull_request_runs() -> None:
    concurrency = _workflow()["concurrency"]
    assert "github.workflow" in concurrency["group"]
    assert "github.ref" in concurrency["group"]
    assert concurrency["cancel-in-progress"]


def test_backend_workflow_bounds_every_job_with_a_timeout() -> None:
    jobs = _jobs()
    for name, job in jobs.items():
        assert job.get("timeout-minutes"), f"job without timeout: {name}"
    assert jobs["test"]["timeout-minutes"] == 25
