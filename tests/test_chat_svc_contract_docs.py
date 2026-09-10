"""Execute deployment runbook safeguards and the repository restore smoke."""


import os
import re
import subprocess
import sys
from pathlib import Path

from tests.support.paths import REPO_ROOT

REPO = REPO_ROOT


def _current_migration_head() -> str:
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    head = ScriptDirectory.from_config(Config(str(REPO / "alembic.ini"))).get_current_head()
    assert head is not None
    return head


def _fenced_blocks(text: str, language: str) -> list[str]:
    return re.findall(
        rf"^```{re.escape(language)}\n(.*?)^```$",
        text,
        flags=re.DOTALL | re.MULTILINE,
    )


def _runbook_bash_block(heading: str) -> str:
    runbook = (REPO / "docs/runbooks/character-chapter-uid-cutover.md").read_text(
        encoding="utf-8"
    )
    section = _heading_section(runbook, heading, 2)
    blocks = _fenced_blocks(section, "bash")
    assert len(blocks) == 1
    return blocks[0]


_FAKE_RUNBOOK_COMMANDS = r"""
psql() {
  printf 'psql %s\n' "$*" >> "$FAKE_RUNBOOK_LOG"
  case "$*" in
    *information_schema.columns*)
      printf '%s\n' "$FAKE_SCHEMA_RESULT"
      ;;
    *) printf '%s\n' "$FAKE_PSQL_TARGET" ;;
  esac
}
uv() {
  printf 'uv %s\n' "$*" >> "$FAKE_RUNBOOK_LOG"
  case "$*" in
    "run python -") printf '%s\n' "$FAKE_SQLALCHEMY_TARGET" ;;
    "run alembic heads") printf '%s\n' '040_character_uid_runtime (head)' ;;
    "run alembic current")
      if test "${FAKE_UPGRADED:-false}" = "true"; then
        printf '%s\n' '040_character_uid_runtime (head)'
      else
        printf '%s\n' '039_voice_set'
      fi
      ;;
    "run alembic upgrade 040_character_uid_runtime")
      export FAKE_UPGRADED=true
      ;;
    *) printf >&2 'unexpected fake uv call: %s\n' "$*"; return 90 ;;
  esac
}
pg_dump() { :; }
sha256sum() { printf 'fake-checksum  %s\n' "$@"; }
"""


_MATCHING_API_TARGET = "dokilabs\tpostgres\t127.0.0.1\t5432"


_EXPECTED_API_SCHEMA = (
    "0\tcharacter.character_uid:uuid:NO,"
    "character_chapter.chapter_slug:text:YES,"
    "character_chapter.chapter_uid:uuid:NO\t0\t0"
)


def _execute_runbook_bash(
    tmp_path: Path,
    heading: str,
    *,
    psql_target: str = _MATCHING_API_TARGET,
    sqlalchemy_target: str = _MATCHING_API_TARGET,
    schema_result: str = _EXPECTED_API_SCHEMA,
) -> tuple[subprocess.CompletedProcess[str], Path, str]:
    backend = tmp_path / "backend"
    backup = tmp_path / "backup"
    backend.mkdir(exist_ok=True)
    bash_env = tmp_path / "fake-runbook-commands.sh"
    bash_env.write_text(_FAKE_RUNBOOK_COMMANDS, encoding="utf-8")
    runbook_log = tmp_path / "fake-runbook.log"
    runbook_log.unlink(missing_ok=True)
    sentinel = tmp_path / "reached-end"
    sentinel.unlink(missing_ok=True)
    api_password = "api-secret-never-print"
    env = os.environ.copy()
    env.update(
        {
            "BASH_ENV": str(bash_env),
            "FAKE_RUNBOOK_LOG": str(runbook_log),
            "RUNBOOK_SENTINEL": str(sentinel),
            "BACKEND_UID_WORKTREE": str(backend),
            "APPROVED_BACKUP_DIR": str(backup),
            "RQC_DATABASE_URL": "postgresql://chat:chat-secret@chat-db/chat",
            "POSTGRES_HOST": "api-db.internal",
            "POSTGRES_PORT": "5432",
            "POSTGRES_USER": "postgres",
            "POSTGRES_PASSWORD": api_password,
            "POSTGRES_DB": "dokilabs",
            "FAKE_PSQL_TARGET": psql_target,
            "FAKE_SQLALCHEMY_TARGET": sqlalchemy_target,
            "FAKE_SCHEMA_RESULT": schema_result,
        }
    )
    block = _runbook_bash_block(heading)
    script = f'{block}\nprintf reached > "$RUNBOOK_SENTINEL"\n'
    result = subprocess.run(
        ["bash", "-c", script],
        cwd=REPO,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    return result, sentinel, api_password


def _init_git_repo(path: Path, branch: str) -> str:
    path.mkdir()
    subprocess.run(["git", "init", "-q", "-b", branch], cwd=path, check=True)
    (path / "tracked.txt").write_text("approved\n", encoding="utf-8")
    subprocess.run(["git", "add", "tracked.txt"], cwd=path, check=True)
    subprocess.run(
        [
            "git",
            "-c",
            "user.name=Runbook Test",
            "-c",
            "user.email=runbook@example.invalid",
            "commit",
            "-q",
            "-m",
            "approved",
        ],
        cwd=path,
        check=True,
    )
    return subprocess.run(
        ["git", "rev-parse", "HEAD"],
        cwd=path,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


def _execute_release_gate(
    tmp_path: Path,
    *,
    approved_rqc_sha: str | None = None,
    approved_backend_sha: str | None = None,
    dirty_rqc: bool = False,
    dirty_backend: bool = False,
) -> tuple[subprocess.CompletedProcess[str], Path, Path, Path]:
    release = tmp_path / "release"
    backend = tmp_path / "backend"
    release_sha = _init_git_repo(release, "final/coordinator-chat")
    backend_sha = _init_git_repo(backend, "final/coordinator-api")
    if dirty_rqc:
        (release / "unapproved.txt").write_text("dirty\n", encoding="utf-8")
    if dirty_backend:
        (backend / "unapproved.txt").write_text("dirty\n", encoding="utf-8")
    bash_env = tmp_path / "fake-release-gate-commands.sh"
    bash_env.write_text(
        "uv() {\n"
        "  printf 'aligned characters: 5\\naligned chapters: 15\\n'\n"
        "}\n",
        encoding="utf-8",
    )
    sentinel = tmp_path / "release-gate-end"
    env = os.environ.copy()
    env.update(
        {
            "BASH_ENV": str(bash_env),
            "RQC_RELEASE_WORKTREE": str(release),
            "BACKEND_UID_WORKTREE": str(backend),
            "APPROVED_RQC_SHA": approved_rqc_sha or release_sha,
            "APPROVED_BACKEND_SHA": approved_backend_sha or backend_sha,
            "RUNBOOK_SENTINEL": str(sentinel),
        }
    )
    script = (
        _runbook_bash_block("## 0. release 작업공간 사전 gate")
        + '\nprintf reached > "$RUNBOOK_SENTINEL"\n'
    )
    result = subprocess.run(
        ["bash", "-c", script],
        cwd=REPO,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    return result, sentinel, release, backend


def _execute_chat_migration_with_inherited_xtrace(
    tmp_path: Path,
    database_url: str,
) -> tuple[subprocess.CompletedProcess[str], Path, Path]:
    release = tmp_path / "release"
    release.mkdir()
    current_head = _current_migration_head()
    command_log = tmp_path / "fake-chat-migration.log"
    bash_env = tmp_path / "fake-chat-migration-commands.sh"
    bash_env.write_text(
        "uv() {\n"
        "  printf 'uv %s\\n' \"$*\" >> \"$FAKE_CHAT_MIGRATION_LOG\"\n"
        "  case \"$*\" in\n"
        f"    'run alembic heads') printf '%s\\n' '{current_head} (head)' ;;\n"
        f"    'run alembic current') printf '%s\\n' '{current_head} (head)' ;;\n"
        "    'run alembic upgrade head') : ;;\n"
        "    *) return 90 ;;\n"
        "  esac\n"
        "}\n"
        "psql() {\n"
        "  printf 'psql mocked\\n' >> \"$FAKE_CHAT_MIGRATION_LOG\"\n"
        "  return 73\n"
        "}\n",
        encoding="utf-8",
    )
    sentinel = tmp_path / "chat-migration-end"
    env = os.environ.copy()
    env.update(
        {
            "BASH_ENV": str(bash_env),
            "FAKE_CHAT_MIGRATION_LOG": str(command_log),
            "RQC_RELEASE_WORKTREE": str(release),
            "RQC_DATABASE_URL": database_url,
            "RUNBOOK_SENTINEL": str(sentinel),
        }
    )
    script = (
        _runbook_bash_block("## 3. chat-svc Aggregate baseline 적용과 UID 코드 배포")
        + '\nprintf reached > "$RUNBOOK_SENTINEL"\n'
    )
    result = subprocess.run(
        ["bash", "-x", "-c", script],
        cwd=REPO,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    return result, sentinel, command_log


def _heading_section(text: str, heading: str, level: int) -> str:
    assert text.count(heading) == 1
    start = text.index(heading)
    content_start = start + len(heading)
    next_heading = re.search(rf"(?m)^#{{1,{level}}} (?!#)", text[content_start:])
    end = content_start + next_heading.start() if next_heading else len(text)
    return text[start:end]


def test_uid_cutover_mandatory_bash_blocks_are_syntactically_valid() -> None:
    """Catch executable runbook blocks containing shell-invalid placeholders."""

    runbook = (REPO / "docs/runbooks/character-chapter-uid-cutover.md").read_text(
        encoding="utf-8"
    )
    blocks = _fenced_blocks(runbook, "bash")
    assert blocks
    failures = []
    for index, block in enumerate(blocks, start=1):
        result = subprocess.run(
            ["bash", "-n"],
            input=block,
            capture_output=True,
            text=True,
            check=False,
        )
        if result.returncode != 0:
            failures.append((index, result.stderr))
    assert failures == []


def test_uid_cutover_release_gate_accepts_any_branch_at_exact_approved_clean_commits(
    tmp_path: Path,
) -> None:
    """Catch branch-name coupling replacing immutable approved commit checks."""

    matching, sentinel, _, _ = _execute_release_gate(tmp_path)
    assert matching.returncode == 0, matching.stderr
    assert sentinel.exists()
    assert "aligned characters: 5" in matching.stdout
    assert "aligned chapters: 15" in matching.stdout


def test_uid_cutover_release_gate_fails_closed_on_sha_or_cleanliness_mismatch(
    tmp_path: Path,
) -> None:
    """Catch either worktree advancing or carrying changes after approval."""

    cases = (
        {"approved_rqc_sha": "0" * 40},
        {"approved_backend_sha": "0" * 40},
        {"dirty_rqc": True},
        {"dirty_backend": True},
    )
    for index, case in enumerate(cases):
        case_path = tmp_path / str(index)
        case_path.mkdir()
        result, sentinel, _, _ = _execute_release_gate(case_path, **case)
        assert result.returncode != 0, case
        assert not sentinel.exists(), case


def test_api_database_preflight_compares_two_actual_connections_and_approved_identity(
    tmp_path: Path,
) -> None:
    """Catch either connection path reaching a different server, database, or role."""

    heading = "## 2. 두 데이터베이스 백업 지점 기록"
    matching, sentinel, password = _execute_runbook_bash(tmp_path, heading)
    assert matching.returncode == 0, matching.stderr
    assert sentinel.exists()
    assert password not in matching.stdout + matching.stderr
    command_log = (tmp_path / "fake-runbook.log").read_text(encoding="utf-8")
    assert "uv run python -" in command_log
    assert "psql " in command_log
    sqlalchemy_mismatch, sentinel, _ = _execute_runbook_bash(
        tmp_path,
        heading,
        sqlalchemy_target="dokilabs\tpostgres\t127.0.0.2\t5432",
    )
    assert sqlalchemy_mismatch.returncode != 0
    assert not sentinel.exists()

    unapproved_identity, sentinel, _ = _execute_runbook_bash(
        tmp_path,
        heading,
        psql_target="other_db\tother_user\t127.0.0.1\t5432",
        sqlalchemy_target="other_db\tother_user\t127.0.0.1\t5432",
    )
    assert unapproved_identity.returncode != 0
    assert not sentinel.exists()


def test_chat_migration_disables_inherited_xtrace_before_secret_use_and_fails_closed(
    tmp_path: Path,
) -> None:
    """Catch either database credential leaking from inherited tracing."""

    marker_password = "CHAT_MIGRATION_XTRACE_MARKER_PASSWORD"
    marker_url = f"postgresql://chat:{marker_password}@chat-db/chat"
    result, sentinel, command_log = _execute_chat_migration_with_inherited_xtrace(
        tmp_path,
        marker_url,
    )
    combined_output = result.stdout + result.stderr
    assert result.returncode != 0
    assert not sentinel.exists()
    commands = command_log.read_text(encoding="utf-8")
    assert "uv run alembic heads" in commands
    assert "uv run alembic upgrade" not in commands
    assert "uv run alembic current" not in commands
    assert "psql mocked" in commands
    assert "RQC_DATABASE_URL" not in combined_output
    assert "postgresql://" not in combined_output
    assert marker_url not in combined_output
    assert marker_password not in combined_output


def test_api_database_preflight_python_uses_settings_url_and_executes_target(
    tmp_path: Path,
) -> None:
    """Exercise the documented SQLAlchemy probe from a backend-worktree-shaped cwd."""

    block = _runbook_bash_block("## 2. 두 데이터베이스 백업 지점 기록")
    matches = re.findall(r"<<'PY'\n(.*?)\nPY", block, flags=re.DOTALL)
    assert len(matches) == 1
    probe = matches[0]

    backend = tmp_path / "backend"
    app = backend / "app"
    app.mkdir(parents=True)
    (app / "__init__.py").write_text("", encoding="utf-8")
    (app / "config.py").write_text(
        "class Settings:\n"
        "    database_url_sync = 'postgresql+fake://from-settings'\n",
        encoding="utf-8",
    )
    (backend / "sqlalchemy.py").write_text(
        """import os


class Result:
    def scalar_one(self):
        return os.environ["FAKE_SQLALCHEMY_TARGET"]


class Connection:
    def __enter__(self):
        return self

    def __exit__(self, *args):
        return None

    def execute(self, statement):
        assert statement == os.environ["API_TARGET_SQL"]
        return Result()


class Engine:
    def connect(self):
        return Connection()

    def dispose(self):
        return None


def create_engine(url):
    assert url == "postgresql+fake://from-settings"
    return Engine()


def text(value):
    return value
""",
        encoding="utf-8",
    )
    env = os.environ.copy()
    env.update(
        {
            "API_TARGET_SQL": "SELECT stable-target-tuple",
            "FAKE_SQLALCHEMY_TARGET": _MATCHING_API_TARGET,
            "PYTHONPATH": str(backend),
        }
    )
    result = subprocess.run(
        [sys.executable, "-"],
        input=probe,
        cwd=backend,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == _MATCHING_API_TARGET


def test_api_post_upgrade_schema_verification_fails_closed_on_each_mismatch(
    tmp_path: Path,
) -> None:
    """Catch post-upgrade inspection that prints a mismatch but still reaches deploy."""

    heading = "## 5. api-svc 040 migration과 UID 코드 배포"
    matching, sentinel, _ = _execute_runbook_bash(tmp_path, heading)
    assert matching.returncode == 0, matching.stderr
    assert sentinel.exists()

    mismatches = {
        "legacy column": (
            "1\tcharacter.character_uid:uuid:NO,character_chapter.chapter_slug:text:YES,"
            "character_chapter.chapter_uid:uuid:NO\t0\t0"
        ),
        "wrong UID type": (
            "0\tcharacter.character_uid:text:NO,character_chapter.chapter_slug:text:YES,"
            "character_chapter.chapter_uid:uuid:NO\t0\t0"
        ),
        "missing chapter_slug": (
            "0\tcharacter.character_uid:uuid:NO,"
            "character_chapter.chapter_uid:uuid:NO\t0\t0"
        ),
        "wrong chapter_slug type": (
            "0\tcharacter.character_uid:uuid:NO,"
            "character_chapter.chapter_slug:varchar:YES,"
            "character_chapter.chapter_uid:uuid:NO\t0\t0"
        ),
        "wrong chapter_slug nullability": (
            "0\tcharacter.character_uid:uuid:NO,character_chapter.chapter_slug:text:NO,"
            "character_chapter.chapter_uid:uuid:NO\t0\t0"
        ),
        # The query counts pg_indexes.indexdef matches, so this covers both a direct
        # chapter_slug index and an expression such as lower(chapter_slug).
        "direct or expression chapter_slug index": (
            "0\tcharacter.character_uid:uuid:NO,"
            "character_chapter.chapter_slug:text:YES,"
            "character_chapter.chapter_uid:uuid:NO\t1\t0"
        ),
        # pg_get_constraintdef is intentionally unfiltered by contype.
        "any chapter_slug constraint": (
            "0\tcharacter.character_uid:uuid:NO,"
            "character_chapter.chapter_slug:text:YES,"
            "character_chapter.chapter_uid:uuid:NO\t0\t1"
        ),
    }
    for mismatch, schema_result in mismatches.items():
        result, sentinel, _ = _execute_runbook_bash(
            tmp_path,
            heading,
            schema_result=schema_result,
        )
        assert result.returncode != 0, mismatch
        assert not sentinel.exists(), mismatch


def test_restore_smoke_exercises_aggregate_catalog_and_snapshots(tmp_path: Path) -> None:
    """Run the restore script against controlled process-boundary fakes."""

    current_head = _current_migration_head()
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    docker = fake_bin / "docker"
    docker.write_text(
        "#!/usr/bin/env python3\n"
        "import sys\n"
        "args = sys.argv[1:]\n"
        "if args and args[0] == 'build': raise SystemExit(0)\n"
        "if 'exec' not in args: raise SystemExit(0)\n"
        "command = args[args.index('exec') + 1:]\n"
        "while command and command[0].startswith('-'): command.pop(0)\n"
        "if command and command[0] in {'postgres', 'chat-api'}: command.pop(0)\n"
        "if command[:1] == ['pg_dump']:\n"
        "    sys.stdout.buffer.write(b'aggregate-backup')\n"
        "elif command[:1] == ['psql']:\n"
        "    sql = sys.stdin.read()\n"
        "    if 'run_content_pins' in sql or 'content_release_definitions' in sql:\n"
        "        raise SystemExit(81)\n"
        "    if \"SELECT 'alembic='\" in sql:\n"
        f"        output = ('alembic={current_head}\\nrelease=release-fixture\\n'"
        "                  'playthroughs=1\\nruns=1\\nsession_aliases=1\\n'"
        "                  'open_run_snapshots=1\\n')\n"
        "        if 'open_runs_without_snapshot=' in sql:\n"
        "            output += 'open_runs_without_snapshot=0\\n'\n"
        "        print(output + 'turns=0\\njobs=0\\nsettlements=0')\n"
        "    elif 'LEFT JOIN content.release_characters' in sql:\n"
        "        print('0')\n"
        "    elif 'json_build_array' in sql:\n"
        "        print('[\"run-fixture\",\"release-fixture\",1,2,3]')\n"
        "elif command[-2:] == ['alembic', 'heads']:\n"
        f"    print('{current_head} (head)')\n"
        "raise SystemExit(0)\n",
        encoding="utf-8",
    )
    curl = fake_bin / "curl"
    curl.write_text(
        "#!/usr/bin/env python3\n"
        "import sys\n"
        "url = next((arg for arg in reversed(sys.argv[1:]) if arg.startswith('http')), '')\n"
        "if url.endswith('/v1/characters'):\n"
        " print('{\"items\":[{\"characterUid\":'"
        "       '\"11111111-1111-4111-8111-111111111111\"}],\"nextCursor\":null}')\n"
        "elif '/v1/characters/' in url:\n"
        " print('{\"chapters\":[{\"chapterUid\":\"22222222-2222-4222-8222-222222222222\"}]}')\n"
        "elif url.endswith('/session'):\n"
        " print('{\"runId\":\"run-fixture\"}')\n"
        "else: print('{}')\n",
        encoding="utf-8",
    )
    uv = fake_bin / "uv"
    uv.write_text("#!/usr/bin/env python3\nraise SystemExit(0)\n", encoding="utf-8")
    docker.chmod(0o755)
    curl.chmod(0o755)
    uv.chmod(0o755)
    env = os.environ.copy()
    env["PATH"] = f"{fake_bin}:{env['PATH']}"
    result = subprocess.run(
        ["bash", str(REPO / "scripts/chat_restore_smoke.sh")],
        cwd=REPO,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert f"alembic={current_head}" in result.stdout
    assert "open_run_snapshots=1" in result.stdout
    assert "source_snapshot_fingerprint=" in result.stdout


def test_lifecycle_docs_pin_wire_bounds_flags_and_rollback() -> None:
    platform = (REPO / "docs/deployment/platform-api-chat-contract.md").read_text()
    internal = (REPO / "docs/deployment/chat-svc-internal-api.md").read_text()

    for text in (platform, internal):
        for contract in (
            "/v1/runs/{runId}/lifecycle-status",
            "/v1/runs/{runId}/lifecycle",
            "/internal/lifecycle-completions:claim",
            "/internal/lifecycle-completions:ack",
            "RQC_LIFECYCLE_COMMANDS_ENABLED",
            "CHAT_LIFECYCLE_COMMANDS_ENABLED",
            "64 KiB",
            "16 KiB",
            "384 KiB",
            "ACK",
            "rollback",
        ):
            assert contract in text
