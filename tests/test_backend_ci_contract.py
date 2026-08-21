import shlex
from pathlib import Path
from typing import Any

import yaml

WORKFLOW = Path(__file__).parents[1] / ".github/workflows/backend.yml"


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


def test_backend_workflow_has_fast_and_postgres_jobs() -> None:
    text = WORKFLOW.read_text(encoding="utf-8")
    assert "pull_request:" in text
    assert "push:" in text and "main" in text
    assert "backend-fast:" in text
    assert "backend-postgres:" in text
    assert "scripts/gate_all.sh" in text
    assert "scripts/gate_postgres.sh" in text
    assert "postgres:17.6-alpine@sha256:" in text
    assert "RQC_PG_TEST_ADMIN_URL" in text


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
    assert jobs["backend-fast"]["timeout-minutes"] == 10
    assert jobs["backend-postgres"]["timeout-minutes"] == 20
