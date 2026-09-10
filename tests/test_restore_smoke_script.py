"""Gates for the disposable chat database restore proof."""

import os
import subprocess
from pathlib import Path

import pytest

SCRIPT = (Path(__file__).resolve().parents[1] / "scripts" / "chat_restore_smoke.sh").read_text(
    encoding="utf-8"
)


def test_restore_smoke_checks_the_database_is_at_alembic_head() -> None:
    assert "alembic heads" in SCRIPT
    assert "alembic_version" in SCRIPT
    assert 'RQC_RESTORE_EXPECTED_ALEMBIC_HEAD" != "0021_generation_recovery_index"' in SCRIPT


def test_restore_smoke_checks_the_content_release_head() -> None:
    assert "content.content_release_head" in SCRIPT
    assert "release_id" in SCRIPT


def test_restore_smoke_runs_content_verify_against_the_restored_database() -> None:
    assert "python -m scripts.db_ops.content_release verify" in SCRIPT
    assert "RQC_CONTENT_DATABASE_URL" in SCRIPT
    assert "@127.0.0.1:${RQC_LOCAL_DB_PORT}/chat_svc_restore" in SCRIPT


def test_restore_smoke_seeds_content_before_waiting_for_readiness() -> None:
    publish = "python -m scripts.db_ops.content_release publish"
    verify = "python -m scripts.db_ops.content_release verify"
    readiness = '"$RQC_RESTORE_BASE_URL/ready"'
    assert publish in SCRIPT
    assert SCRIPT.index(publish) < SCRIPT.index(verify) < SCRIPT.index(readiness)


def test_restore_smoke_neutralizes_operator_database_urls_and_fixed_ports() -> None:
    for variable in (
        "RQC_DATABASE_URL",
        "RQC_MIGRATION_DATABASE_URL",
        "RQC_CONTENT_DATABASE_URL",
        "RQC_ADMIN_DATABASE_URL",
    ):
        assert f"${{{variable}:-" not in SCRIPT
    assert "free_local_port" in SCRIPT
    assert 'RQC_CHAT_IMAGE="relationship-quest-chat:restore-smoke-${$}"' in SCRIPT


def test_restore_smoke_counts_snapshots_for_open_runs() -> None:
    assert "open_run_snapshots=" in SCRIPT
    assert "status IN ('ACTIVE','RESOLVING')" in SCRIPT


def test_restore_smoke_rejects_unresolved_release_snapshots() -> None:
    assert "content.release_characters" in SCRIPT
    assert "content.release_chapters" in SCRIPT
    assert "unresolved" in SCRIPT


def test_restore_smoke_compares_an_ordered_sha256_snapshot_fingerprint() -> None:
    assert "hashlib.sha256" in SCRIPT
    assert "ORDER BY s.run_id" in SCRIPT
    assert "snapshot_fingerprint=" in SCRIPT


@pytest.mark.parametrize(
    ("scenario", "expected_error"),
    [
        ("missing_snapshot", "open run without a content snapshot"),
        ("missing_alias", "no durable session alias"),
        ("alias_drift", "session-alias fingerprint does not match source"),
        ("resume_drift", "second session key did not resume the smoke test's run"),
        ("healthy", None),
    ],
)
def test_restore_smoke_checks_restored_runtime_evidence(
    tmp_path: Path, scenario: str, expected_error: str | None
) -> None:
    """Equal row counts cannot hide a missing snapshot or a changed session binding."""

    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    docker_log = tmp_path / "docker.log"
    docker = fake_bin / "docker"
    docker.write_text(
        "#!/usr/bin/env python3\n"
        "import sys\n"
        "import os\n"
        "args = sys.argv[1:]\n"
        "with open(os.environ['RQC_FAKE_DOCKER_LOG'], 'a', encoding='utf-8') as log:\n"
        "    mode = os.environ.get('GENERATION_EXECUTION_MODE', '')\n"
        "    log.write(f\"mode={mode} {' '.join(args)}\\n\")\n"
        "if args and args[0] == 'build': raise SystemExit(0)\n"
        "if 'exec' not in args: raise SystemExit(0)\n"
        "command = args[args.index('exec') + 1:]\n"
        "while command and command[0].startswith('-'): command.pop(0)\n"
        "if command and command[0] in {'postgres', 'chat-api'}: command.pop(0)\n"
        "if command[:1] == ['pg_dump']:\n"
        "    sys.stdout.buffer.write(b'aggregate-backup')\n"
        "elif command[:1] == ['psql']:\n"
        "    sql = sys.stdin.read()\n"
        "    scenario = os.environ['RQC_FAKE_RESTORE_SCENARIO']\n"
        "    database = command[command.index('-d') + 1]\n"
        "    if 'quest_playthroughs' in sql: raise SystemExit(82)\n"
        "    if \"SELECT 'alembic='\" in sql:\n"
        "        output = ('alembic=0021_generation_recovery_index\\nrelease=release-fixture\\n'\n"
        "                  'runs=2\\nopen_run_snapshots=1\\n')\n"
        "        if 'open_runs_without_snapshot=' in sql:\n"
        "            missing = int(scenario == 'missing_snapshot')\n"
        "            output += f'open_runs_without_snapshot={missing}\\n'\n"
        "        if 'session_aliases=' in sql:\n"
        "            aliases = int(scenario != 'missing_alias')\n"
        "            output += f'session_aliases={aliases}\\n'\n"
        "        print(output + 'turns=0\\njobs=0\\nsettlements=0')\n"
        "    elif 'LEFT JOIN content.release_characters' in sql:\n"
        "        print('0')\n"
        "    elif 'FROM runtime.session_run_aliases' in sql:\n"
        "        drifted = scenario == 'alias_drift' and database == 'chat_svc_restore'\n"
        "        run = 'other-run' if drifted else 'run-fixture'\n"
        '        print(\'["alias-fixture","\' + run + \'","2026-09-09T00:00:00+00:00"]\')\n'
        "    elif 'json_build_array' in sql:\n"
        '        print(\'["run-fixture","release-fixture",1,2,3]\')\n'
        "elif command[-2:] == ['alembic', 'heads']:\n"
        "    print(os.environ.get('RQC_FAKE_ALEMBIC_HEAD', "
        "'0021_generation_recovery_index') + ' (head)')\n"
        "raise SystemExit(0)\n",
        encoding="utf-8",
    )
    curl = fake_bin / "curl"
    curl.write_text(
        "#!/usr/bin/env python3\n"
        "import os, sys\n"
        "url = next((arg for arg in reversed(sys.argv[1:]) if arg.startswith('http')), '')\n"
        "if url.endswith('/v1/characters'):\n"
        ' print(\'{"items":[{"characterUid":\'\n'
        '       \'"11111111-1111-4111-8111-111111111111"}],"nextCursor":null}\')\n'
        "elif '/v1/characters/' in url:\n"
        ' print(\'{"chapters":[{"chapterUid":"22222222-2222-4222-8222-222222222222"}]}\')\n'
        "elif url.endswith('/session'):\n"
        " run = 'other-run' if os.environ['RQC_FAKE_RESTORE_SCENARIO'] == 'resume_drift' and "
        "'Idempotency-Key: restore-smoke-session-2' in sys.argv else 'run-fixture'\n"
        " print('{\"runId\":\"' + run + '\"}')\n"
        "else: print('{}')\n",
        encoding="utf-8",
    )
    docker.chmod(0o755)
    curl.chmod(0o755)
    uv = fake_bin / "uv"
    uv.write_text("#!/usr/bin/env python3\nraise SystemExit(0)\n", encoding="utf-8")
    uv.chmod(0o755)
    env = os.environ.copy()
    env["PATH"] = f"{fake_bin}:{env['PATH']}"
    env["RQC_FAKE_DOCKER_LOG"] = str(docker_log)
    env["RQC_FAKE_RESTORE_SCENARIO"] = scenario

    result = subprocess.run(
        ["bash", str(Path(__file__).resolve().parents[1] / "scripts/chat_restore_smoke.sh")],
        cwd=Path(__file__).resolve().parents[1],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )

    if expected_error is None:
        assert result.returncode == 0, result.stderr
        assert "chat DB restore smoke passed" in result.stdout
        assert "session_aliases=1" in result.stdout
        assert "source_alias_fingerprint=" in result.stdout
        assert "restore_alias_fingerprint=" in result.stdout
    else:
        assert result.returncode != 0
        assert expected_error in result.stderr
    launch = next(
        line for line in docker_log.read_text(encoding="utf-8").splitlines() if " up -d " in line
    )
    assert launch.startswith("mode=inline ")
    assert "--env-file compose.inline.env" in launch
    assert "chat-generation-worker" not in launch

    if scenario != "healthy":
        return
    wrong_head_env = env | {"RQC_FAKE_ALEMBIC_HEAD": "0012_assessment_recovery"}
    wrong_head = subprocess.run(
        ["bash", str(Path(__file__).resolve().parents[1] / "scripts/chat_restore_smoke.sh")],
        cwd=Path(__file__).resolve().parents[1],
        env=wrong_head_env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert wrong_head.returncode != 0
    assert "restored DB is not at the image Alembic head" in wrong_head.stderr
