"""Exercise the actual child-process environment sanitation before sink setup."""

import json
import os
import subprocess
import sys

import pytest

from tests.support.capacity_scenarios import fake_pg_dsn
from tests.support.paths import REPO_ROOT


@pytest.mark.parametrize("with_telemetry", [True, False])
def test_sanitized_child_keeps_only_owned_telemetry_and_fake_provider_credentials(
    tmp_path, with_telemetry
):
    source = REPO_ROOT
    runtime_path = tmp_path / "runtime.json"
    runtime_path.write_text(
        json.dumps(
            {
                "CHAT_URL": "http://127.0.0.1:32001",
                "FAKE_URL": "http://127.0.0.1:32002",
                "RQC_DATABASE_URL": fake_pg_dsn("unit_fixture", driver="postgresql+psycopg"),
                "INTERNAL_TOKEN": "synthetic-unit-internal-token",
                "SOURCE_CHAT": str(source),
                "CHAT_ENV": {"RQC_LIFECYCLE_COMMANDS_ENABLED": "true"},
            }
        )
    )
    runtime_path.chmod(0o600)
    telemetry_path = tmp_path / "chat.telemetry.jsonl"
    environment = dict(os.environ)
    environment.pop("CAPACITY_TELEMETRY_PATH", None)
    environment.update(
        {
            name: "synthetic-ambient-value-must-not-survive"
            for name in (
                "OPENAI_API_KEY",
                "GEMINI_API_KEY",
                "XAI_API_KEY",
                "ANTHROPIC_API_KEY",
                "AZURE_OPENAI_API_KEY",
                "LANGFUSE_SECRET_KEY",
                "AWS_SECRET_ACCESS_KEY",
                "OPENAI_BASE_URL",
            )
        }
    )
    if with_telemetry:
        environment["CAPACITY_TELEMETRY_PATH"] = str(telemetry_path)
        # The launcher's per-process command-stage destination travels with the
        # telemetry path. Both revised R04 runs lost every Chat command-stage
        # record because the sanitizer dropped this one.
        environment["COMMAND_STAGE_LOG"] = str(tmp_path / "chat.command-stages.jsonl")
    else:
        environment.pop("COMMAND_STAGE_LOG", None)
    child = subprocess.run(
        [
            sys.executable,
            "-c",
            """
import json
import os
import sys
from pathlib import Path

from scripts.capacity.fake_provider import configure_runtime
from scripts.capacity.telemetry import (
    close_telemetry, configure_telemetry, emit_telemetry, read_telemetry,
)

expected = sys.argv[2] or None
configure_runtime(sys.argv[1])
assert os.environ["RQC_LIFECYCLE_COMMANDS_ENABLED"] == "true"
assert os.environ.get("CAPACITY_TELEMETRY_PATH") == expected
assert (os.environ.get("COMMAND_STAGE_LOG") is not None) is bool(expected)
if expected:
    from relationship_quest_chat.operations import command_stages
    assert command_stages.destination() == os.environ["COMMAND_STAGE_LOG"]
for name in ("OPENAI_API_KEY", "GEMINI_API_KEY", "XAI_API_KEY"):
    assert os.environ[name] == "capacity-local-fake"
for name in (
    "ANTHROPIC_API_KEY", "AZURE_OPENAI_API_KEY", "LANGFUSE_SECRET_KEY",
    "AWS_SECRET_ACCESS_KEY", "OPENAI_BASE_URL",
):
    assert name not in os.environ
configure_telemetry()
written = emit_telemetry({"event": "unit.environment_sanitized"})
assert written is bool(expected)
close_telemetry()
if expected:
    evidence = read_telemetry(Path(expected))
    assert evidence["ok"]
    assert len(evidence["events"]) == 1
    assert evidence["events"][0]["event"] == "unit.environment_sanitized"
print(json.dumps({"sanitized": True, "telemetry_written": written}))
""",
            str(runtime_path),
            str(telemetry_path) if with_telemetry else "",
        ],
        cwd=source,
        env=environment,
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert child.returncode == 0, child.stderr
    assert json.loads(child.stdout) == {
        "sanitized": True,
        "telemetry_written": with_telemetry,
    }
    assert telemetry_path.exists() is with_telemetry
