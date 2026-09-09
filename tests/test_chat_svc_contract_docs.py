"""Lock the public chat-svc contract docs to POST SSE, legacy GET recovery, and catalog goal."""

import ast
import json
import os
import re
import subprocess
import sys
from html import unescape
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "docs" / "deployment"
REPO = Path(__file__).resolve().parents[1]

# Current product and technical contracts. Historical plans, older design specs,
# archived evaluation reports, and frozen migrations deliberately keep the old
# three-value vocabulary as a record of the contract in effect when written.
CURRENT_CONTRACTS = (
    REPO / "README.md",
    *sorted((REPO / "docs" / "product").glob("*.md")),
    *sorted((REPO / "docs" / "specs").glob("*.md")),
)


# `HOLDOUT` is a Golden dataset split name, not a chapter outcome, so the scan
# looks for the outcome token itself rather than any substring.
_HOLD_OUTCOME = re.compile(r"(?<![A-Za-z0-9_])HOLD(?!OUT)(?![A-Za-z0-9_])")


def test_current_contracts_do_not_describe_hold_outcomes() -> None:
    offenders = [
        str(path.relative_to(REPO))
        for path in CURRENT_CONTRACTS
        if _HOLD_OUTCOME.search(path.read_text(encoding="utf-8"))
        or "HOLD_" in path.read_text(encoding="utf-8")
        or "END_RUN" in path.read_text(encoding="utf-8")
    ]
    assert offenders == []


def _read(name: str) -> str:
    return (ROOT / name).read_text(encoding="utf-8")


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
      case "$*" in
        *pg_indexes*indexdef*ILIKE*pg_get_constraintdef*ILIKE*) ;;
        *) printf >&2 'schema probe does not inspect index/constraint definitions\n'; return 91 ;;
      esac
      case "$*" in
        *constraint_row.contype*)
          printf >&2 'schema probe filters out some chapter_slug constraints\n'
          return 92
          ;;
      esac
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


def _active_quest_metadata() -> dict[str, dict[str, str]]:
    manifest = json.loads(
        (REPO / "data/pointers/content-pointers-v1.json").read_text(encoding="utf-8")
    )
    active_quests: dict[str, dict[str, str]] = {}
    for pointer in manifest["pointers"]:
        if pointer["kind"] != "quest" or pointer["state"] != "ACTIVE":
            continue
        revision = pointer["revision"]
        quest = json.loads(
            (REPO / "data/quests" / f"{revision}.json").read_text(encoding="utf-8")
        )
        assert quest["characterUid"] == pointer["key"]
        active_quests[pointer["key"]] = {
            "name": quest["display"]["name"],
            "revision": revision,
        }
    return active_quests


class _PreTextParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.blocks: list[str] = []
        self._depth = 0
        self._current: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        del attrs
        if tag == "pre":
            self._depth += 1
            if self._depth == 1:
                self._current = []

    def handle_endtag(self, tag: str) -> None:
        if tag == "pre" and self._depth:
            self._depth -= 1
            if self._depth == 0:
                self.blocks.append("".join(self._current))

    def handle_data(self, data: str) -> None:
        if self._depth:
            self._current.append(data)


def _html_pre_text(text: str) -> str:
    parser = _PreTextParser()
    parser.feed(text)
    parser.close()
    return "\n\n".join(parser.blocks)


def _code_blocks(text: str) -> list[str]:
    return re.findall(r"```[^\n]*\n(.*?)```", text, flags=re.DOTALL)


def _heading_section(text: str, heading: str, level: int) -> str:
    assert text.count(heading) == 1
    start = text.index(heading)
    content_start = start + len(heading)
    next_heading = re.search(rf"(?m)^#{{1,{level}}} (?!#)", text[content_start:])
    end = content_start + next_heading.start() if next_heading else len(text)
    return text[start:end]


def _html_endpoint(text: str, route: str) -> str:
    marker = f"<code>{route}</code>"
    assert text.count(marker) == 1
    marker_start = text.index(marker)
    start = text.rfind('<div class="endpoint">', 0, marker_start)
    assert start >= 0
    end = text.index("</div></div>", marker_start) + len("</div></div>")
    return text[start:end]


def _html_subsection(text: str, heading: str) -> str:
    assert text.count(heading) == 1
    start = text.index(heading)
    content_start = start + len(heading)
    next_heading = re.search(r"<h[1-6](?:\s[^>]*)?>", text[content_start:])
    end = content_start + next_heading.start() if next_heading else len(text)
    return text[start:end]


def _sse_frames(text: str) -> list[str]:
    frames: list[str] = []
    blocks = _code_blocks(text) or [text]
    for block in blocks:
        for frame in re.split(r"\n{2,}", block.strip()):
            if re.search(r"(?m)^event: [a-z_]+\n", frame):
                frames.append(frame.strip())
    return frames


def _parsed_sse_frames(text: str) -> list[dict[str, object]]:
    parsed: list[dict[str, object]] = []
    for frame in _sse_frames(text):
        lines = frame.splitlines()
        event_lines = [line for line in lines if line.startswith("event: ")]
        data_lines = [line for line in lines if line.startswith("data: ")]
        id_lines = [line for line in lines if line.startswith("id: ")]
        assert len(event_lines) == 1
        assert len(data_lines) == 1
        assert len(id_lines) <= 1
        parsed.append(
            {
                "event": event_lines[0].removeprefix("event: "),
                "data": json.loads(data_lines[0].removeprefix("data: ")),
                "id": int(id_lines[0].removeprefix("id: ")) if id_lines else None,
            }
        )
    return parsed


def _event_map(text: str) -> dict[str, dict[str, object]]:
    events: dict[str, dict[str, object]] = {}
    for frame in _parsed_sse_frames(text):
        event_name = str(frame["event"])
        assert event_name not in events, f"duplicate {event_name} example"
        events[event_name] = frame
    return events


_MESSAGE_REQUEST = re.compile(
    r'(\{\s*"userMessage"\s*:\s*"[^"]+"\s*,\s*'
    r'"clientMessageId"\s*:\s*"[^"]+"\s*,\s*'
    r'"ttsClientId"\s*:\s*(?:null|"[^"]+")\s*\})',
    flags=re.DOTALL,
)
_STREAM_ROUTE = "/v1/runs/{runId}/messages:stream"


def _message_requests(text: str) -> list[dict[str, object]]:
    payloads: list[dict[str, object]] = []
    for match in _MESSAGE_REQUEST.finditer(unescape(text)):
        payload = json.loads(match.group(1))
        assert isinstance(payload, dict)
        payloads.append(payload)
    return payloads


def _stream_request(section: str) -> dict[str, object]:
    payloads = _message_requests(section)
    assert len(payloads) == 1
    return payloads[0]


def _parse_chunk_vector(chunks: list[str]) -> tuple[list[str], list[str]]:
    buffer = ""
    pending_cr = False
    frames: list[str] = []
    for index, chunk in enumerate(chunks):
        eof = index == len(chunks) - 1
        text = ("\r" if pending_cr else "") + chunk
        pending_cr = not eof and text.endswith("\r")
        complete = text[:-1] if pending_cr else text
        buffer += re.sub(r"\r\n?", "\n", complete)
        boundary = buffer.find("\n\n")
        while boundary >= 0:
            frames.append(buffer[:boundary])
            buffer = buffer[boundary + 2 :]
            boundary = buffer.find("\n\n")
    return frames, [buffer] if buffer.strip() else []


def _documented_vector_chunks(block: str, label: str, next_label: str | None = None) -> list[str]:
    start = block.index(label)
    end = block.index(next_label, start) if next_label else len(block)
    vector = block[start:end]
    match = re.search(r"chunks = (\[.*?\])", vector, flags=re.DOTALL)
    assert match is not None
    chunks = ast.literal_eval(match.group(1))
    assert isinstance(chunks, list)
    assert all(isinstance(chunk, str) for chunk in chunks)
    return chunks


def _compact(text: str) -> str:
    return " ".join(text.split())


def _markdown_stream_section(text: str) -> str:
    return _heading_section(text, f"### {chr(96)}POST {_STREAM_ROUTE}{chr(96)}", 3)


def _markdown_stream_branch(text: str, heading: str) -> str:
    return _heading_section(_markdown_stream_section(text), heading, 4)


def _html_stream_endpoint(text: str) -> str:
    return _html_endpoint(text, _STREAM_ROUTE)


def _html_stream_branch(text: str, heading: str) -> str:
    return _html_subsection(_html_stream_endpoint(text), heading)


def test_draft_streaming_contract_documents_post_sse_and_get_recovery() -> None:
    qa = _read("chat-svc-draft-streaming-client-qa.md")
    platform = _read("platform-api-chat-contract.md")
    internal = _read("chat-svc-internal-api.md")
    html = _read("chat-svc-internal-api.html")

    for text in (qa, platform, internal, html):
        assert "/v1/runs/{runId}/messages:stream" in text
        assert "draft_delta" in text
        assert "draft_reset" in text
        assert "output_ready" in text
        assert "Last-Event-ID" in text
    assert "fetch" in qa
    assert "EventSource" in qa
    assert "SSE id" in qa
    assert "Redis Pub/Sub" in qa
    assert "delta마다 INSERT" in qa


def test_stream_docs_parse_exact_request_and_event_payload_fields() -> None:
    qa = _read("chat-svc-draft-streaming-client-qa.md")
    platform = _read("platform-api-chat-contract.md")
    internal = _read("chat-svc-internal-api.md")
    html = _read("chat-svc-internal-api.html")

    request_sections = (
        _heading_section(qa, "## POST " + _STREAM_ROUTE + " request", 2),
        _heading_section(platform, f"## 신규 POST {_STREAM_ROUTE} SSE", 2),
        _markdown_stream_section(internal),
        _html_stream_endpoint(html),
    )
    for section in request_sections:
        assert set(_stream_request(section)) == {
            "userMessage",
            "clientMessageId",
            "ttsClientId",
        }

    expected_fields = {
        "accepted": {
            "generationJobId",
            "runId",
            "turnNo",
            "status",
        },
        "draft_delta": {
            "generationJobId",
            "runId",
            "turnNo",
            "draftId",
            "seq",
            "text",
        },
        "draft_reset": {
            "generationJobId",
            "runId",
            "turnNo",
            "discardedDraftId",
            "reasonCode",
        },
        "output_ready": {
            "generationJobId",
            "runId",
            "turnNo",
            "attempt",
            "segments",
        },
        "failed": {
            "generationJobId",
            "runId",
            "turnNo",
            "errorCode",
            "retryable",
            "message",
        },
    }
    common_sections = (
        _markdown_stream_branch(internal, "#### Common live prefix"),
        _html_stream_branch(html, "<h4>Common live prefix</h4>"),
    )
    for section in common_sections:
        source = section if chr(96) * 3 in section else _html_pre_text(section)
        events = _event_map(source)
        for event_name in ("accepted", "draft_delta", "draft_reset"):
            assert set(events[event_name]["data"]) == expected_fields[event_name]

    terminal_sections = (
        (
            _markdown_stream_branch(
                internal,
                "#### Success terminal branch: " + chr(96) + "output_ready" + chr(96),
            ),
            "output_ready",
        ),
        (
            _markdown_stream_branch(
                internal,
                "#### Failed terminal branch: " + chr(96) + "failed" + chr(96),
            ),
            "failed",
        ),
        (
            _html_stream_branch(
                html,
                "<h4>Success terminal branch: <code>output_ready</code></h4>",
            ),
            "output_ready",
        ),
        (
            _html_stream_branch(
                html,
                "<h4>Failed terminal branch: <code>failed</code></h4>",
            ),
            "failed",
        ),
    )
    for section, event_name in terminal_sections:
        source = section if chr(96) * 3 in section else _html_pre_text(section)
        events = _event_map(source)
        assert set(events) == {event_name}
        assert set(events[event_name]["data"]) == expected_fields[event_name]

    qa_failed_heading = (
        "## Q10. " + chr(96) + "failed" + chr(96) + "가 오면 이미 표시한 draft를 어떻게 처리하는가?"
    )
    assert (
        set(_event_map(_heading_section(qa, qa_failed_heading, 2))["failed"]["data"])
        == (expected_fields["failed"])
    )


def test_durable_cursor_and_draft_frames_have_distinct_wire_semantics() -> None:
    qa = _read("chat-svc-draft-streaming-client-qa.md")
    internal = _read("chat-svc-internal-api.md")
    html = _read("chat-svc-internal-api.html")

    md_common = _markdown_stream_branch(internal, "#### Common live prefix")
    md_success = _markdown_stream_branch(
        internal,
        "#### Success terminal branch: " + chr(96) + "output_ready" + chr(96),
    )
    md_failed = _markdown_stream_branch(
        internal,
        "#### Failed terminal branch: " + chr(96) + "failed" + chr(96),
    )
    html_common = _html_stream_branch(html, "<h4>Common live prefix</h4>")
    html_success = _html_stream_branch(
        html,
        "<h4>Success terminal branch: <code>output_ready</code></h4>",
    )
    html_failed = _html_stream_branch(
        html,
        "<h4>Failed terminal branch: <code>failed</code></h4>",
    )
    ordered_examples = (
        (md_common, md_success, [41, 42], "output_ready", False),
        (md_common, md_failed, [41, 43], "failed", False),
        (html_common, html_success, [41, 42], "output_ready", True),
        (html_common, html_failed, [41, 43], "failed", True),
    )
    for common, terminal, expected_ids, event_name, is_html in ordered_examples:
        source = _html_pre_text(common + terminal) if is_html else common + terminal
        frames = _parsed_sse_frames(source)
        ids = [frame["id"] for frame in frames if frame["id"] is not None]
        assert ids == expected_ids
        assert ids == sorted(ids)
        terminal_names = [
            str(frame["event"]) for frame in frames if frame["event"] in {"output_ready", "failed"}
        ]
        assert terminal_names == [event_name]
        for frame in frames:
            if frame["event"] in {"draft_delta", "draft_reset"}:
                assert frame["id"] is None
    assert re.search(r"Last-Event-ID:\s*41\b", qa)
    assert "마지막으로 받은 durable event의 숫자형 ID" in qa
    assert "draft frame에는 SSE `id`를 붙이지 않는다" in qa


def test_failed_frame_is_an_exact_durable_wire_payload_in_all_client_docs() -> None:
    expected = {
        "generationJobId": "gen_01",
        "runId": "run_01",
        "turnNo": 1,
        "errorCode": "TEXT_GENERATION_FAILED",
        "retryable": False,
        "message": "Character response generation failed. Please try again.",
    }
    qa = _read("chat-svc-draft-streaming-client-qa.md")
    internal = _read("chat-svc-internal-api.md")
    html = _read("chat-svc-internal-api.html")
    qa_failed_heading = (
        "## Q10. " + chr(96) + "failed" + chr(96) + "가 오면 이미 표시한 draft를 어떻게 처리하는가?"
    )
    sources = (
        _heading_section(qa, qa_failed_heading, 2),
        _markdown_stream_branch(
            internal,
            "#### Failed terminal branch: " + chr(96) + "failed" + chr(96),
        ),
        _html_stream_branch(
            html,
            "<h4>Failed terminal branch: <code>failed</code></h4>",
        ),
    )
    for source in sources:
        parsed_source = source if chr(96) * 3 in source else _html_pre_text(source)
        events = _event_map(parsed_source)
        assert set(events) == {"failed"}
        failed = events["failed"]
        assert failed["id"] == 43
        assert failed["data"] == expected


def test_fetch_wrapper_and_reducer_examples_guard_protocol_and_state_boundaries() -> None:
    qa = _read("chat-svc-draft-streaming-client-qa.md")
    code = _code_blocks(qa)
    wrapper = next(block for block in code if "DRAFT_STREAM_UNAVAILABLE" in block)
    parser = next(block for block in code if "TextDecoder" in block)
    reducer = next(block for block in code if "applyDraftDelta" in block)

    assert "response.status === 200" in wrapper
    assert 'mediaType === "text/event-stream"' in wrapper
    assert wrapper.index("response.status === 200") < wrapper.index("response.body")
    assert "readErrorEnvelope(response)" in wrapper
    assert "response.status === 503" in wrapper
    assert 'error.detail.error.code === "DRAFT_STREAM_UNAVAILABLE"' in wrapper
    assert "postLegacyThenGetEvents" in wrapper
    assert "clientMessageId" in wrapper
    assert wrapper.count("JSON.stringify(request)") == 2
    assert "throw new ChatHttpError" in wrapper
    assert "401" in qa and "422" in qa
    assert "auth/validation/state 오류를 legacy POST로 재전송하지 않는다" in _compact(qa)

    assert 'replace(/\\r\\n?/g, "\\n")' in parser
    assert "onIncompleteFrame(buffer)" in parser
    assert "consumeSseFrame(buffer)" not in parser
    assert "response.body.getReader()" not in parser
    assert "event.seq !== 0" in reducer
    assert "event.seq !== state.nextSeq" in reducer
    assert "state.text + event.text" in reducer
    assert 'segments.map(segment => segment.text).join(" ")' in qa
    assert (
        "draft-aware client는 `draft_delta`로 이미 표시한 text에 durable `sentence` text를 다시 "
        "append하지 않는다."
    ) in _compact(qa)


def test_documented_parser_vectors_pin_crlf_split_and_incomplete_eof() -> None:
    qa = _read("chat-svc-draft-streaming-client-qa.md")
    vector = next(
        (
            block
            for block in _code_blocks(qa)
            if "Vector A (CR/LF split and standalone CR)" in block
        ),
        None,
    )
    assert vector is not None

    split_chunks = _documented_vector_chunks(
        vector,
        "Vector A (CR/LF split and standalone CR)",
        "Vector B (incomplete EOF; discard)",
    )
    eof_chunks = _documented_vector_chunks(vector, "Vector B (incomplete EOF; discard)")

    frames, residual = _parse_chunk_vector(split_chunks)
    assert frames == ["event: draft_delta\ndata: {}"]
    assert residual == []

    frames, residual = _parse_chunk_vector(eof_chunks)
    assert frames == []
    assert residual == ["event: failed\ndata: {}\n"]


def test_notify_capacity_redis_and_rollout_gates_are_pinned() -> None:
    qa = _compact(_read("chat-svc-draft-streaming-client-qa.md"))
    docker = _compact(_read("chat-svc-docker.md"))
    alerts = _compact((REPO / "docs/runbooks/chat-svc-alerts.md").read_text(encoding="utf-8"))
    deploy = _compact(
        _heading_section(
            (REPO / "docs/runbooks/chat-svc-deploy-rollback.md").read_text(encoding="utf-8"),
            "## Legacy generation-worker rollback compatibility: "
            "Draft streaming rollout and rollback",
            2,
        )
    )

    assert "7,000 bytes 이하" in docker
    assert "최대 128개 event" in docker
    assert "LISTEN 전용 PostgreSQL connection을 정확히 하나" in docker
    assert "API replicas × 1" in docker
    assert "Redis Pub/Sub" in qa and "ephemeral draft semantics" in qa
    assert "Redis Streams" in qa and "draft replay가 실제 제품 요구가 될 때만 선택" in qa
    assert "지금 도입하지 않는다" in qa
    assert "draft replay가 실제 제품 요구" in qa

    assert "`draftStreaming.listenerReady=false`가 2분 지속" in alerts
    assert "`draftStreaming.notificationQueueUsage >= 0.25`가 5분 지속" in alerts
    assert "`draftStreaming.notificationQueueUsage >= 0.50`가 2분 지속" in alerts
    assert "`generation.draft.stream_gap`가 5분에 3건 이상" in alerts
    assert (
        "혼합 fleet와 pre-readiness canary 기간에는 POST /messages:stream "
        "외부 traffic은 정확히 0으로 "
        "유지한다"
    ) in deploy
    assert "private operations network" in deploy
    assert "external gateway route/hostname으로 reachable하지 않게" in deploy
    assert "모든 serving API replica가 route를 제공하고 listenerReady=true" in deploy
    assert "기존 POST /messages와 GET /events는 혼합 fleet 동안 계속 유지한다" in deploy
    assert "updated API replica" not in deploy
    assert deploy.index("외부 traffic은 정확히 0으로 유지한다") < deploy.index("traffic을 확대한다")
    assert "혼합 fleet" in deploy


def test_markdown_and_html_event_examples_keep_field_parity() -> None:
    markdown_text = _read("chat-svc-internal-api.md")
    html_text = _read("chat-svc-internal-api.html")
    branches = (
        (
            _markdown_stream_branch(markdown_text, "#### Common live prefix"),
            _html_stream_branch(html_text, "<h4>Common live prefix</h4>"),
        ),
        (
            _markdown_stream_branch(
                markdown_text,
                "#### Success terminal branch: " + chr(96) + "output_ready" + chr(96),
            ),
            _html_stream_branch(
                html_text,
                "<h4>Success terminal branch: <code>output_ready</code></h4>",
            ),
        ),
        (
            _markdown_stream_branch(
                markdown_text,
                "#### Failed terminal branch: " + chr(96) + "failed" + chr(96),
            ),
            _html_stream_branch(
                html_text,
                "<h4>Failed terminal branch: <code>failed</code></h4>",
            ),
        ),
    )
    for markdown, html in branches:
        markdown_events = _event_map(markdown)
        html_events = _event_map(_html_pre_text(html))
        assert set(markdown_events) == set(html_events)
        for event_name in markdown_events:
            assert set(markdown_events[event_name]["data"]) == set(html_events[event_name]["data"])


def test_draft_streaming_docs_keep_notify_out_of_the_client_contract() -> None:
    qa = _read("chat-svc-draft-streaming-client-qa.md")
    assert "클라이언트가 PostgreSQL에 연결" not in qa
    assert "LISTEN/NOTIFY는 서버 내부 구현" in qa


def test_platform_summary_describes_post_stream_and_legacy_get_recovery() -> None:
    text = _read("platform-api-chat-contract.md")
    assert "turn_result" not in text
    assert "지원하지 않으므로" not in text
    assert "GET /v1/runs/{runId}/events" in text
    assert "202" in text
    assert "chapters[].goal" in text
    assert "POST /v1/runs/{runId}/messages:stream → 200 SSE" in text
    assert "POST /v1/runs/{runId}/messages    → 202" in text
    assert "GET  /v1/runs/{runId}/events      + Last-Event-ID" in text
    assert "draft_delta" in text
    assert "draft_reset" in text
    assert "output_ready" in text
    assert "Accept: text/event-stream" in text
    assert "GENERATING | READY | FAILED" in text
    assert ": keepalive" in text


def test_inline_contract_docs_pin_payload_env_defaults_and_failure_matrix() -> None:
    platform = _read("platform-api-chat-contract.md")
    readme = (REPO / "README.md").read_text(encoding="utf-8")
    exact_contract = """accepted      {generationJobId,runId,turnNo,attempt,executionMode,status}
draft_delta   {generationJobId,turnNo,attempt,draftId,seq,text}
draft_reset   {generationJobId,turnNo,attempt,discardedDraftId,reasonCode}
sentence      {generationJobId,runId,turnNo,attempt,segment}
output_ready  {generationJobId,runId,turnNo,attempt,segments}
failed        {generationJobId,runId,turnNo,attempt,errorCode,retryable}
"""
    production_env = """GENERATION_EXECUTION_MODE=inline
RQC_INLINE_GENERATION_MAX_IN_FLIGHT=8
RQC_INLINE_GENERATION_MAX_WAITERS=16
RQC_INLINE_GENERATION_WAIT_TIMEOUT_SECONDS=0.25"""
    exact_failures = """PROVIDER_UNCONFIGURED retryable=false
PROVIDER_REQUEST_REJECTED retryable=false
PROVIDER_TIMEOUT retryable=true
PROVIDER_RATE_LIMITED retryable=true
PROVIDER_UNAVAILABLE retryable=true
CLIENT_DISCONNECTED retryable=true
INLINE_LEASE_EXPIRED retryable=true"""
    assert production_env in readme
    assert production_env in platform
    for text in (platform, readme):
        assert exact_failures in text
    assert exact_contract in platform
    stale_media_row = (
        "audio/video   {generationJobId,runId,turnNo,attempt,presentation payload}"
    )
    assert stale_media_row not in platform
    assert "including leased `RUNNING` jobs" in platform


def test_inline_contract_docs_reject_legacy_terminal_disconnect_and_timeout_claims() -> None:
    platform = _read("platform-api-chat-contract.md")
    readme = (REPO / "README.md").read_text(encoding="utf-8")

    stale_orderings = (
        "accepted → draft_delta* → sentence/audio/video → output_ready|failed",
        "accepted` → `sentence*` → `audio*` → `video` → `output_ready`",
    )
    for text in (platform, readme):
        assert all(ordering not in text for ordering in stale_orderings)
        assert "연결이 끊겨도 generation은 취소되지 않는다" not in text
        assert "presentation 완료까지 포함하는 장기 streaming 정책" not in text

    exact_inline_lifecycle = """inline POST sequence:
accepted → draft_delta* → draft_reset? → sentence* → output_ready | failed
POST closes immediately after output_ready or failed.
voice is dispatched to the gateway right after commit; SSE carries text events only"""
    exact_disconnect = (
        "Before commit, disconnect cancels and closes the provider stream and records "
        "CLIENT_DISCONNECTED with retryable=true; no dialogue, assessment job, or "
        "presentation job is committed.\n"
        "After the atomic READY/output_ready commit, committed success wins the cleanup "
        "race and is replayed; cleanup must not overwrite it with CLIENT_DISCONNECTED."
    )
    exact_timeout = (
        "The POST read/idle timeout covers provider generation through output_ready or "
        "failed and excludes assessment, TTS, video, and other presentation completion."
    )
    for contract in (exact_inline_lifecycle, exact_disconnect, exact_timeout):
        assert contract in platform


def test_inline_contract_docs_keep_worker_compatibility_and_omit_presentation_process() -> None:
    platform = _read("platform-api-chat-contract.md")
    readme = (REPO / "README.md").read_text(encoding="utf-8")
    platform_compact = _compact(platform)

    assert "Production uses `GENERATION_EXECUTION_MODE=inline`" in platform_compact
    assert "inline is off by default" not in platform
    assert "rollback compatibility" in platform
    assert "Worker rollback sequence (legacy GET presentation timing):" not in platform
    assert "sentence* → audio* → video? → output_ready | failed" not in platform
    assert "chat-presentation-worker" not in platform
    assert "| presentation-worker |" not in readme
    assert "RQC_VOICE_LIVE_CHANNEL_TTL_SECONDS" in platform
    assert "RQC_VOICE_LIVE_CHANNEL_TTL_SECONDS" in readme
    assert "RQC_PRESENTATION_LIVE_CHANNEL_TTL_SECONDS" not in platform
    assert "RQC_PRESENTATION_LIVE_CHANNEL_TTL_SECONDS" not in readme


def test_readme_distinguishes_three_production_roles_from_compose_compatibility() -> None:
    readme = (REPO / "README.md").read_text(encoding="utf-8")

    stale_role_claim = re.compile(
        r"(?<![\w])(?:8|9|eight|nine)[\s\u2010-\u2015-]+"
        r"(?:deployment[\s\u2010-\u2015-]+)?roles?(?![\w])"
        r"|(?:여덟|아홉|8|9)\s*역할",
        flags=re.IGNORECASE,
    )
    stale_migration_claim = re.compile(
        r"(?:\b(?:alembic|migration|schema)[\s\u2010-\u2015-]+)?"
        r"(?<![A-Za-z0-9_])head(?![A-Za-z0-9_])"
        r"[\s`*_:\u2010-\u2015-]*(?:is|at|equals?|=|는|은|가)?"
        r"[\s`*_:\u2010-\u2015-]*"
        r"(?:0018_run_voice_set|0020_uid_runtime_identity|0014_previous|0018)`?"
        r"|`?0001`?\s*(?:…|\.{2,3}|[\u2010-\u2015~/-]|to|through)"
        r"\s*`?00(?:0[0-9]|1[0-8])(?:_[a-z0-9_]+)?`?",
        flags=re.IGNORECASE,
    )
    stale_role_examples = (
        "8 roles",
        "8\troles",
        "8-roles",
        "eight roles",
        "EIGHT ROLES",
        "eight-role",
        "eight   deployment roles",
        "Eight-deployment-roles",
        "9 roles",
        "nine roles",
        "NINE ROLES",
        "여덟 역할",
        "아홉 역할",
    )
    stale_migration_examples = (
        "migration head 0018_run_voice_set",
        "Migration-Head: `0018_run_voice_set`",
        "alembic head = 0014_previous",
        "head가 `0018_run_voice_set`",
        "schema head is 0018",
        "`0001`…`0018`",
        "0001-0018",
        "0001 – 0018",
        "0001 through 0018",
        "migration range: 0001..0018",
    )
    current_contract_examples = (
        "three roles",
        "세 역할",
        "17 roles",
        "migration head 0001_initial_schema",
        "head가 `0001_initial_schema`에 닿지 않는다",
    )
    assert all(stale_role_claim.search(example) for example in stale_role_examples)
    assert all(stale_migration_claim.search(example) for example in stale_migration_examples)
    assert all(stale_role_claim.search(example) is None for example in current_contract_examples)
    assert all(
        stale_migration_claim.search(example) is None for example in current_contract_examples
    )
    assert stale_role_claim.search(readme) is None
    assert stale_migration_claim.search(readme) is None

    exact_inventory = (
        "이미지 하나, 운영 역할과 잡 셋. 같은 digest를 쓴다.\n\n"
        "| 역할 | 커맨드 | 하는 일 |\n"
        "|---|---|---|\n"
        "| migrate | `alembic upgrade head` | DDL만. baseline은 "
        f"`0001_initial_schema`, 지금 head는 `{_current_migration_head()}` |\n"
        "| API | `relationship-quest-chat-api` | "
        "카탈로그·세션·202 접수·inline generation·SSE replay·동기 finalize |\n"
        "| assessment-worker | `relationship-quest-assessment-worker` | "
        "`assessment_jobs` outbox |"
    )
    exact_evidence = (
        "| 이미지 한 digest, 세 운영 역할/잡 | `deploy/roles.yaml`에 고정 |\n"
        "| 빈 DB → `alembic upgrade head` | `0001_initial_schema` baseline → "
        f"head `{_current_migration_head()}`. 손 DDL 없음 |"
    )
    assert exact_inventory in readme
    assert exact_evidence in readme
    assert "digest와 세 역할/잡의 digest 일치" in readme
    assert "generation-worker는 rollback compatibility 전용" in readme
    assert "production `deploy/roles.yaml` 역할이 아니다" in readme
    assert (
        f"head가 `{_current_migration_head()}`(baseline `0001_initial_schema`)에 닿지 않는다"
        in readme
    )
    normal_local = readme.split("재기동 가능한 로컬 inline 구성", maxsplit=1)[1].split(
        "### 로컬 DB 리셋", maxsplit=1
    )[0]
    reset = readme.split("### 로컬 DB 리셋", maxsplit=1)[1].split(
        "## 콘텐츠", maxsplit=1
    )[0]
    for section in (normal_local, reset):
        assert "GENERATION_EXECUTION_MODE=inline" in section
        for block in _fenced_blocks(section, "bash"):
            assert "chat-generation-worker" not in block
    assert "rollback compatibility" in readme


def test_internal_api_drops_legacy_turn_result_story() -> None:
    md = _read("chat-svc-internal-api.md")
    html = _read("chat-svc-internal-api.html")
    for text in (md, html):
        assert "enqueue mode may return the dialogue" not in text
        assert "event: error" not in text or "do not emit" in text.lower()
        assert "clientMessageId" in text
        assert "CHAPTER_NOT_ACTIVE" in text
        assert "GENERATION_IN_PROGRESS" in text
        assert "FINAL_BARRIER_TIMEOUT" in text
        assert ": keepalive" in text
        assert "CHANCE_ENCOUNTER" in text
        assert "ARRANGED_INTRODUCTION" in text
        assert "BLIND_DATE" in text
    assert "presentation worker dependency checks" not in html
    assert "chapters[].goal" in md
    assert "chapters[].<code>goal</code>" in html
    assert "never returns dialogue" in md
    assert "/messages` never returns dialogue" in html or "never returns dialogue" in html


def test_platform_and_client_docs_use_inline_disconnect_retry_contract() -> None:
    platform = _read("platform-api-chat-contract.md")
    qa = _read("chat-svc-draft-streaming-client-qa.md")
    platform_compact = _compact(platform)
    disconnect = _heading_section(
        qa,
        "## Q11. 연결이 끊기면 POST를 재시도하는가, GET으로 복구하는가?",
        2,
    )
    architecture = _heading_section(
        qa,
        "## Q14. PostgreSQL NOTIFY와 Redis는 client가 알아야 하는가?",
        2,
    )

    assert "Production uses `GENERATION_EXECUTION_MODE=inline`" in platform_compact
    assert "GENERATION_EXECUTION_MODE=worker\nRQC_INLINE" not in platform
    assert "CLIENT_DISCONNECTED" in disconnect
    assert "retryable" in disconnect
    assert "같은 `clientMessageId`" in disconnect
    assert "generation job은 취소되지 않는다" not in disconnect
    assert "generation worker와 durable final 처리는 계속된다" not in disconnect
    assert "inline chat-api" in architecture
    assert "→ generation worker" not in architecture
    assert "accepted → draft_delta* → sentence/audio/video" not in qa
    assert "disconnect를 generation cancellation으로 해석" not in qa


def test_internal_and_schema_docs_use_inline_current_topology() -> None:
    internal = _read("chat-svc-internal-api.md")
    html = _read("chat-svc-internal-api.html")
    schema = _read("chat-svc-schema.md")
    internal_compact = _compact(internal)
    capacity = _heading_section(internal, "### `POST /v1/runs/{runId}/messages`", 3)

    assert "inline API" in capacity
    assert "RQC_INLINE_GENERATION_MAX_IN_FLIGHT" in capacity
    assert "Generation-worker runs up to" not in capacity
    assert "inline chat-api directly produces" in internal_compact
    assert "client disconnect는 generation cancellation이 아니다" not in internal
    assert (
        "inline API startup validation and assessment-worker dependency check"
        in internal_compact
    )
    assert "inline API startup validation and assessment-worker dependency check" in html
    assert "assessment/generation worker dependency checks" not in html
    assert "production inline chat-api" in html
    assert "accepted → draft_delta* → sentence/audio/video" not in html
    assert "Disconnect는 generation cancellation이 아니다" not in html
    assert "provider와 TTS/VOD presentation 완료를 포함" not in html
    assert "turn-result-delivery worker" not in schema
    assert "→ API / generation worker / assessment worker" not in schema
    assert "rollback compatibility" in schema


def test_release_evidence_handoff_preserves_dated_historical_results() -> None:
    handoff = _read("release-evidence-handoff-20260825.md")

    assert "0006_drop_quest_playthroughs" in handoff
    assert "baseline/head `0002_free_chat`" not in handoff
    assert "일곱 운영 역할/잡" in handoff
    assert "아홉 역할(compose)" not in handoff
    assert "/v1/characters/wang-dagyeong" not in handoff
    assert ".items[]" in handoff
    assert 'select(.characterSlug == "wang-dagyeong")' in handoff
    assert ".characterUid" in handoff


def test_contracts_document_the_content_owned_session_opening() -> None:
    """Keep the turn-zero contract aligned: content decides, ready turns have no accepted."""
    md = _read("chat-svc-internal-api.md")
    html = _read("chat-svc-internal-api.html")
    platform = _read("platform-api-chat-contract.md")
    for text in (md, html, platform):
        # 첫 마디는 챕터 콘텐츠다 — 런타임 flag 는 폐기됐고 문서에도 되살아나면 안 된다.
        assert "RQC_GENERATED_SESSION_OPENING_ENABLED" not in text
        assert "opening" in text and "openingAssetId" in text
        assert "/v1/runs/{runId}/opening:stream" in text
        assert "generated" in text and "fallback" in text and "pinned" in text
        assert "OPENING_WINDOW_CLOSED" in text
        assert "turnNo: 0" in text
        assert "assessment" in text
        assert "안녕하세요, 반가워요." in text  # 생성 오프닝의 결정적 폴백 문구
        assert "source=pinned" in text and "source=fallback" in text
        assert "accepted" in text
    assert '"messages": []' in md
    assert '"messages": []' in platform
    assert '"messages": []' in html


def test_contracts_prefer_single_character_catalog() -> None:
    md = _read("chat-svc-internal-api.md")
    platform = _read("platform-api-chat-contract.md")
    html = _read("chat-svc-internal-api.html")
    for text in (md, html, platform):
        assert (
            "GET  /v1/characters/{characterUid}" in text
            or "GET /v1/characters/{characterUid}" in text
        )
        assert "canonical lowercase-hyphenated UUID" in text
        assert "CHAPTER_NOT_IN_CHARACTER" in text
        assert "BAD_REQUEST" not in text
    assert "All IDs are 1–128 characters" not in md
    assert "챕터 선택" in platform and "/v1/characters/{characterUid}" in platform
    assert (
        "챕터 선택(카드 3장)은 GET /v1/characters/{characterUid}의 "
        "chapters[].goal을 표시한다. GET /v1/characters 전체 목록은 "
        "챕터 선택 계약이 아니다."
    ) in platform
    assert "비권장" in platform
    assert "not the chapter-select" in md.lower()
    assert '"chapterUid"' in md
    assert '"chapterRevision"' in md
    assert (
        f"Alembic `0001_initial_schema` baseline/head `{_current_migration_head()}`" in md
    )
    assert "`release_characters`·`release_chapters` membership" in md
    assert "worker dependency" in md


def test_internal_api_uid_name_examples_match_active_quest_metadata() -> None:
    """Catch an active character UID being labeled with another character's name."""

    active_quests = _active_quest_metadata()
    examples: list[tuple[str, str]] = []
    for raw_block in re.findall(
        r"```json\n(.*?)\n```", _read("chat-svc-internal-api.md"), re.DOTALL
    ):
        payload = json.loads(raw_block)
        items = payload if isinstance(payload, list) else [payload]
        for item in items:
            if not isinstance(item, dict):
                continue
            character_uid = item.get("characterUid")
            name = item.get("name")
            if character_uid in active_quests and isinstance(name, str):
                examples.append((character_uid, name))

    assert examples
    for character_uid, name in examples:
        assert name == active_quests[character_uid]["name"]


def test_internal_api_run_examples_use_uid_successor_identity() -> None:
    """Keep active run/finalize examples on the canonical chapter UID field."""

    internal_api = _read("chat-svc-internal-api.md")
    for heading in ("### Run DTO", "### Turn result DTO"):
        section = _heading_section(internal_api, heading, 3)
        examples: list[dict[str, object]] = []
        for raw_block in _fenced_blocks(section, "json"):
            payload = json.loads(raw_block)
            if isinstance(payload, dict) and {
                "runId",
                "chapter",
                "settlement",
            } <= payload.keys():
                examples.append(payload)

        assert examples, heading
        for payload in examples:
            assert "unlockedChapterUid" in payload
            assert "unlockedChapterId" not in payload


def test_readme_canary_uses_the_active_uid_quest_pack() -> None:
    """Catch rollout smoke instructions that route by a retired slug or stale pack label."""

    readme = (REPO / "README.md").read_text(encoding="utf-8")
    canary = re.search(r"canary 한 줄:(.*?)(?:\n\n|\Z)", readme, re.DOTALL)
    assert canary is not None
    canary_text = canary.group(1)
    active = _active_quest_metadata()["c6fca6ba-406f-4ec2-a3dd-9677f7215dfe"]

    assert active["name"] in canary_text
    assert active["revision"] in canary_text
    assert "/v1/characters/c6fca6ba-406f-4ec2-a3dd-9677f7215dfe" in canary_text
    assert "/v1/characters/wang-dagyeong" not in canary_text


def test_readme_current_rollout_lists_active_uid_quest_packs() -> None:
    """Catch the current product surface retaining retired character-pack metadata."""

    readme = (REPO / "README.md").read_text(encoding="utf-8")
    current_rollout = readme.split("### 파이프라인이 하는 일 (됨)", maxsplit=1)[1].split(
        "### 운영 오픈을 막는 것", maxsplit=1
    )[0]

    for metadata in _active_quest_metadata().values():
        assert metadata["name"] in current_rollout
        assert metadata["revision"] in current_rollout
    assert "canonical character UID" in current_rollout
    assert "slug 누락·중복·변경" in current_rollout
    assert "왕다경 `WANG_*`" not in current_rollout


def test_readme_release_blockers_distinguish_archived_evidence_from_active_packs() -> None:
    """Catch archived three-pack evidence being described as the current chain."""

    readme = (REPO / "README.md").read_text(encoding="utf-8")
    blockers = readme.split("### 운영 오픈을 막는 것", maxsplit=1)[1].split(
        "### 판정", maxsplit=1
    )[0]
    for metadata in _active_quest_metadata().values():
        assert metadata["name"] in blockers
        assert metadata["revision"] in blockers
    assert "2026-08-25" in blockers
    assert "과거 증거" in blockers
    assert "현행 체인" not in blockers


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


def test_uid_cutover_smoke_uses_a_supported_meeting_context() -> None:
    """Catch a syntactically valid but unsupported session enum in the operator smoke."""

    from relationship_quest_chat.domain.chapter.models import MeetingContext

    smoke = _runbook_bash_block("## 7. 실제 X-User-Id 종단 smoke")
    match = re.search(r"-d '(\{\"meetingContext\".*?\})'", smoke)
    assert match is not None
    payload = json.loads(match.group(1))
    assert payload["meetingContext"] in {context.value for context in MeetingContext}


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
    for database_expression in (
        "current_database()",
        "current_user",
        "inet_server_addr()",
        "inet_server_port()",
    ):
        assert database_expression in command_log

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
    assert "uv run alembic upgrade 0002_free_chat" not in commands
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


def test_schema_docs_track_the_migration_head_and_its_narrative_anchors() -> None:
    """Catch the schema doc going stale against the code it explains.

    컬럼 타입·인덱스 구성은 여기서 대조하지 않는다. 그 목록은 정본(migration 과 스키마
    정의)의 사본일 뿐이라 문서에 두면 세 벌이 되고, 세 벌은 드리프트가 난다. 문서가 가진
    값어치는 마이그레이션이 말할 수 없는 것 — 권위와 흐름, release 와 head, 제거된 구조,
    복원 절차 — 이라 그쪽만 고정한다.
    """

    from relationship_quest_chat.adapters.storage.postgres.content_schema import (
        content_release_head,
    )

    head = _current_migration_head()

    markdown = _read("chat-svc-schema.md")
    html = _read("chat-svc-schema.html")
    for text in (markdown, html):
        assert head in text
        assert "0001_initial_schema" in text
        assert content_release_head.fullname in text
        assert "migrate → serve" in text
        assert "Generation Profile" in text
        assert "runtime hot override" in text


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


def test_contracts_describe_the_voice_channel_and_not_a_playable_audio_url() -> None:
    """Catch docs that still promise audioRef is a playable URL or omit ttsClientId."""
    md = _read("chat-svc-internal-api.md")
    html = _read("chat-svc-internal-api.html")
    platform = _read("platform-api-chat-contract.md")
    outbound = _read("chat-svc-outbound-internal-api.md")
    for text in (md, html, platform):
        assert "ttsClientId" in text
    assert "tts:<idempotencyKey>" in md
    assert "tts:&lt;idempotencyKey&gt;" in html or "tts:<idempotencyKey>" in html
    assert "not a URL" in md or "not fetchable" in md
    assert "audioUrl" not in outbound
    assert "pass-through" in platform or "그대로 전달" in platform


def test_outbound_doc_has_no_terminal_delivery_worker_contract() -> None:
    outbound = _read("chat-svc-outbound-internal-api.md")

    assert "relationship-quest-turn-result-delivery-worker" not in outbound
    assert "chat-turn-result-delivery-worker" not in outbound
    assert "RQC_API_SVC_BASE_URL" not in outbound
    assert "| api-svc | apply_terminal |" not in outbound
    assert "RQC_TERMINAL_DELIVERY_MAX_IN_FLIGHT" not in outbound


def test_active_deployment_docs_do_not_start_turn_result_delivery_worker() -> None:
    docker = _read("chat-svc-docker.md")
    runbook = (REPO / "docs/runbooks/chat-svc-deploy-rollback.md").read_text(
        encoding="utf-8"
    )

    assert "relationship-quest-turn-result-delivery-worker" not in docker
    assert "chat-turn-result-delivery-worker" not in docker
    assert "relationship-quest-terminal-delivery-worker" not in docker
    assert "chat-terminal-delivery-worker" not in docker
    assert "GENERATION_EXECUTION_MODE=inline" in docker
    assert "여덟 역할" not in docker
    assert "docker compose up -d chat-api chat-worker" in docker
    assert (
        "docker compose up -d chat-api chat-worker chat-generation-worker "
        "chat-turn-result-delivery-worker"
    ) not in docker
    assert "새 task를 기동하지 않는다" in runbook
    assert "GET /v1/runs/{run_id}/generation?clientMessageId=..." in runbook
    assert "061_chat_history_refs" in runbook
    assert "060_chat_history_refs" not in runbook
    assert "세 프로세스 역할/잡" in runbook
    assert "여덟 프로세스 역할" not in runbook
    assert "generation-worker / turn-result-delivery-worker" not in runbook
    assert "API / assessment / generation /" not in runbook


def test_current_compose_commands_load_the_inline_profile_without_generation_worker() -> None:
    docker = _read("chat-svc-docker.md")
    local = _heading_section(docker, "## 로컬 실행", 2)
    reset = _heading_section(docker, "### 로컬 리셋 (강제, 확인 없음)", 3)

    for section in (local, reset):
        commands = "\n".join(_code_blocks(section))
        assert "--env-file compose.inline.env" in commands
        assert "chat-generation-worker" not in commands
        assert "chat-api chat-worker" in commands
        assert "chat-turn-result-delivery-worker" not in commands


def test_current_internal_sse_contract_is_text_terminal_only() -> None:
    md = _heading_section(_read("chat-svc-internal-api.md"), "## 6. Dialogue and settlement", 2)
    html = _html_subsection(_read("chat-svc-internal-api.html"), '<h2 id="sse">')

    for contract in (md, html):
        assert "output_ready" in contract and "failed" in contract
        assert "TEXT_COMMITTED" not in contract
        assert "audioRefs" not in contract
        assert "videoRef" not in contract
        assert "presetRef" not in contract
        assert "event: audio" not in contract
        assert "event: video" not in contract
        assert "voice" in contract.lower() or "음성" in contract
        assert "do not wait for voice" in contract or "voice를 기다리지" in contract


def test_predeploy_checklist_records_inline_capacity_without_delivery_worker() -> None:
    runbook = (REPO / "docs/runbooks/chat-svc-deploy-rollback.md").read_text(
        encoding="utf-8"
    )
    predeploy = _heading_section(runbook, "## 배포 전", 2)

    for field in (
        "RQC_INLINE_GENERATION_MAX_IN_FLIGHT",
        "RQC_INLINE_GENERATION_MAX_WAITERS",
        "RQC_INLINE_DB_MAX_CONCURRENCY",
    ):
        assert field in predeploy
    assert "RQC_GENERATION_MAX_IN_FLIGHT" not in predeploy
    assert "generation replica=2" not in predeploy
    assert "generation 상자" not in predeploy
    assert "RQC_TERMINAL_DELIVERY_MAX_IN_FLIGHT" not in predeploy
    assert "terminal_delivery_jobs" not in predeploy


def test_docker_production_sections_use_inline_generation_topology() -> None:
    docker = _read("chat-svc-docker.md")
    production = _heading_section(docker, "### production (리셋 금지)", 3)
    capacity = _heading_section(docker, "## 용량 계산", 2)

    assert "chat-generation-worker" not in production
    assert "chat-turn-result-delivery-worker" not in production
    assert "inline generation" in capacity
    assert "+ generation replica" not in capacity
    assert "rollback compatibility" in capacity


def test_current_rollout_uses_inline_api_and_deployed_workers_only() -> None:
    runbook = (REPO / "docs/runbooks/chat-svc-deploy-rollback.md").read_text(
        encoding="utf-8"
    )
    rollout = _heading_section(runbook, "## 순서 (일반 추가 배포)", 2)

    assert "GENERATION_EXECUTION_MODE=inline" in rollout
    assert "assessment-worker" in rollout
    assert "turn-result-delivery-worker" not in rollout
    assert "generation-worker" not in rollout


def test_generation_worker_runbook_mentions_are_labeled_legacy_rollback() -> None:
    runbook = (REPO / "docs/runbooks/chat-svc-deploy-rollback.md").read_text(
        encoding="utf-8"
    )
    current_h2 = ""
    current_h3 = ""
    offenders: list[str] = []

    for line in runbook.splitlines():
        if line.startswith("## "):
            current_h2 = line
            current_h3 = ""
        elif line.startswith("### "):
            current_h3 = line
        if "generation-worker" not in line and "generation worker" not in line:
            continue
        active_heading = f"{current_h2} {current_h3}"
        if "Legacy generation-worker rollback compatibility" not in active_heading:
            offenders.append(line)

    assert offenders == []


def test_active_alerts_match_the_inline_production_topology() -> None:
    alerts = (REPO / "docs/runbooks/chat-svc-alerts.md").read_text(encoding="utf-8")

    assert "production generation은 chat-api가 inline으로 수행" in alerts
    assert "generation worker, DB pool" not in alerts
    assert "role=generation|assessment" not in alerts
    assert "role=assessment" in alerts
    assert "turn-result-delivery-worker" not in alerts


# The operational story and three distinct reset postures span README, schema
# docs, and runbooks. The deployment inventory and current head are pinned in
# README by the focused executable contract above.
CURRENT_MIGRATION_HEAD = _current_migration_head()
CURRENT_HEAD_DOCS = (
    REPO / "README.md",
    REPO / "CLAUDE.md",
    ROOT / "chat-svc-docker.md",
    ROOT / "chat-svc-admin-content-api.md",
    ROOT / "chat-svc-schema.md",
    ROOT / "chat-svc-schema.html",
    ROOT / "chat-svc-internal-api.md",
    ROOT / "chat-svc-internal-api.html",
    REPO / "docs/runbooks/agent-character-onboarding.md",
    REPO / "docs/runbooks/character-chapter-uid-cutover.md",
    REPO / "docs/runbooks/chat-db-backup-restore.md",
    REPO / "docs/runbooks/chat-svc-alerts.md",
    REPO / "docs/runbooks/chat-svc-deploy-rollback.md",
    REPO / "docs/runbooks/local-admin-api.md",
)

CURRENT_OPERATIONAL_DOCS = (
    REPO / "README.md",
    REPO / "CLAUDE.md",
    *sorted(
        path
        for root in (REPO / "docs/deployment", REPO / "docs/runbooks")
        for path in root.rglob("*")
        if path.suffix in {".md", ".html"}
    ),
)


def test_authoring_onboarding_points_to_backoffice_quest_v4_workflow() -> None:
    onboarding = (REPO / "docs/runbooks/agent-character-onboarding.md").read_text(
        encoding="utf-8"
    )
    for phrase in (
        "Quest v4",
        "FREE_CHAT",
        "/admin/v1/authoring/projects",
        '"expectedWorkspaceVersion"',
        '"changeType"',
        '"targetKey"',
        "FULL_JOURNEY",
        "FREE_CHAT_BACKGROUND",
        "/platform-sync",
    ):
        assert phrase in onboarding
    for retired in (
        "relationship-quest-admin-api",
        "relationship-quest-content publish",
    ):
        assert retired not in onboarding


def test_current_authoring_docs_cover_flexible_layout_and_free_chat_runtime_boundary() -> None:
    onboarding = (REPO / "docs/runbooks/agent-character-onboarding.md").read_text(
        encoding="utf-8"
    )
    internal_api = (ROOT / "chat-svc-internal-api.md").read_text(encoding="utf-8")

    for phrase in (
        "3+1 기본 template",
        "고정 개수",
        "실제 progression",
        "모든 실제 FREE_CHAT background",
        "독립 review",
        "FREE_CHAT-only",
    ):
        assert phrase in onboarding
    for phrase in (
        "owner history",
        "prior-call archive",
        "CHAPTER_LOCKED",
        "content readiness",
    ):
        assert phrase in internal_api


def test_rollout_docs_name_platform_and_chat_schema_owner_heads() -> None:
    admin = (ROOT / "chat-svc-admin-content-api.md").read_text(encoding="utf-8")
    deploy = (REPO / "docs/runbooks/chat-svc-deploy-rollback.md").read_text(
        encoding="utf-8"
    )

    for text in (admin, deploy):
        assert "057_drop_stage_opening_columns" in text
        assert CURRENT_MIGRATION_HEAD in text
        assert "live schema" in text
        assert "미배포" in text
    assert "삭제된 값" in deploy


def test_admin_deployment_doc_describes_the_backoffice_boundary() -> None:
    deployment = (REPO / "docs/deployment/chat-svc-admin-content-api.md").read_text(
        encoding="utf-8"
    )
    for phrase in (
        "backoffice",
        CURRENT_MIGRATION_HEAD,
        "CONTENT_ENVIRONMENT",
        "Authorization: Bearer",
        "X-Admin-Actor-Id",
        "rqc_admin",
        "rqc_content",
        "IDEMPOTENCY_IN_PROGRESS",
        "PENDING",
    ):
        assert phrase in deployment
    for retired in ("chat-admin-api", "chat-admin-grant", "relationship-quest-admin-grant"):
        assert retired not in deployment

# The refusal is a single operator-visible sentence, not three words that happen to
# co-occur once every operational doc is concatenated. Both docs that describe running
# a reset must carry it verbatim.
PRODUCTION_REFUSAL = "production에서 리셋은 자동으로 거부된다"

# CLAUDE's dated 2026-08-19 test-count narrative is the only current-doc
# occurrence allowed to name a pre-squash migration number as history.
HISTORICAL_CLAUDE_MIGRATION_0012 = (
    "프롬프트·코드 분리 사이클(2026-08-19) 직전 baseline은 서빙 1008 passed/161 skipped였고,\n"
    "`prompt_frame` 파서·`bump` CLI·served-wire 스냅샷·번들 불변식·migration 0012 테스트가\n"
    "서빙에 +42 passed/+2 skipped를 더했다(1050/163)."
)


def test_operational_docs_identify_current_migration_head() -> None:
    readme = CURRENT_OPERATIONAL_DOCS[0].read_text(encoding="utf-8")
    for path in CURRENT_HEAD_DOCS:
        assert CURRENT_MIGRATION_HEAD in path.read_text(encoding="utf-8"), path
    assert "`0001_initial_schema`" in readme
    assert "migrate → serve" in readme
    assert "기존 DB" in readme and "reset" in readme
    assert "`0020_uid_runtime_identity`" not in readme
    assert "`0001`…`0019`" not in readme
    assert "`0018_run_voice_set`" not in readme
    assert "`0001`…`0018`" not in readme


def test_current_head_docs_allow_only_semantically_historical_migration_references() -> None:
    # `ADR-0017` 같은 결정 문서 번호는 마이그레이션 리비전이 아니다.
    migration_revision = re.compile(
        r"(?<!ADR-)\b(?:000[2-9]|001[0-9]|0020)(?:_[a-z0-9_]+)?\b"
    )
    voice_id_revision = "0008_run_voice_id"
    assessment_projection_revision = "0009_assessment_projection"

    def is_historical_predecessor_reference(
        path: Path, revision: str, context: str
    ) -> bool:
        if revision == "0010_generation_terminal_index":
            return "partial index" in context and "기존 행을 바꾸지 않고" in context
        if revision == "0012_assessment_recovery":
            return (
                ("assessment_recovery_audit" in context or "original input fingerprints" in context)
                and ("adds durable retry epochs" in context or "retry epoch" in context)
                and not re.search(r"head(?:는|가)?\s*(?:`|<code>)?0012", context)
            )
        if revision == "0013_session_aliases":
            return (
                (
                    "runtime.session_run_aliases" in context
                    or (
                        CURRENT_MIGRATION_HEAD in context
                        and "`0013_session_aliases` 다음" in context
                    )
                )
                and not re.search(
                    r"head(?:는|가)?\s*(?:is\s+|[=:]\s*)?"
                    r"(?:`|<code>)?0013_session_aliases\b",
                    context,
                    flags=re.IGNORECASE,
                )
            )
        if revision not in {voice_id_revision, assessment_projection_revision}:
            return False

        claims_predecessor_is_head = re.search(
            rf"head(?:는|가)?\s*(?:is\s+|[=:]\s*)?"
            rf"(?:`|<code>)?{re.escape(revision)}\b",
            context,
            flags=re.IGNORECASE,
        )
        if claims_predecessor_is_head:
            return False

        if revision == assessment_projection_revision:
            return "C2" in context or "migrations/versions/0009_assessment_projection.py" in context

        is_claude_migration_history = (
            path.name == "CLAUDE.md"
            and "migrations/versions/0008_run_voice_id.py" in context
            and "voice_set" in context
            and "voice_id" in context
        )
        is_current_baseline_predecessor = (
            (CURRENT_MIGRATION_HEAD in context or assessment_projection_revision in context)
            and "baseline" in context
        )
        return is_claude_migration_history or is_current_baseline_predecessor

    assert is_historical_predecessor_reference(
        REPO / "README.md",
        voice_id_revision,
        "현재 baseline `0008_run_voice_id`에서 `0009_assessment_projection`을 적용한다.",
    )
    assert not is_historical_predecessor_reference(
        REPO / "README.md",
        voice_id_revision,
        "현재 head는 `0008_run_voice_id`이다.",
    )
    offenders: dict[str, list[str]] = {}

    for path in CURRENT_HEAD_DOCS:
        text = path.read_text(encoding="utf-8")
        for match in migration_revision.finditer(text):
            revision = match.group()
            if revision == CURRENT_MIGRATION_HEAD:
                continue
            context = text[max(0, match.start() - 180) : match.end() + 120]
            is_historical_claude_free_chat_migration = (
                path.name == "CLAUDE.md"
                and revision == "0002_free_chat"
                and "migrations/versions/0002_free_chat.py" in context
                and "통화(FREE_CHAT) 지원 head 마이그레이션" in context
            )
            is_historical_claude_playthrough_expand = (
                path.name == "CLAUDE.md"
                and revision == "0005_release_playthrough_writes"
                and "migrations/versions/0005_release_playthrough_writes.py" in context
                and "expand" in context
            )
            is_historical_claude_playthrough_drop = (
                path.name == "CLAUDE.md"
                and revision == "0006_drop_quest_playthroughs"
                and "migrations/versions/0006_drop_quest_playthroughs.py" in context
                and "contract" in context
            )
            is_historical_schema_playthrough_drop = (
                path.name in {"chat-svc-schema.md", "chat-svc-schema.html"}
                and revision == "0006_drop_quest_playthroughs"
                and "quest_playthroughs" in context
                and "컬럼과 표" in context
            )
            is_historical_claude_prompt_frame_test = (
                path.name == "CLAUDE.md"
                and revision == "0012"
                and "prompt_frame" in context
                and "migration 0012 테스트" in context
            )
            is_historical_predecessor = is_historical_predecessor_reference(
                path, revision, context
            )
            if not (
                is_historical_claude_free_chat_migration
                or is_historical_claude_playthrough_expand
                or is_historical_claude_playthrough_drop
                or is_historical_schema_playthrough_drop
                or is_historical_claude_prompt_frame_test
                or is_historical_predecessor
            ):
                offenders.setdefault(str(path.relative_to(REPO)), []).append(revision)

    assert offenders == {}


def test_lifecycle_docs_pin_wire_bounds_flags_and_rollback() -> None:
    platform = _read("platform-api-chat-contract.md")
    internal = _read("chat-svc-internal-api.md")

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
    assert "0013_session_aliases" in internal
    assert "0014_lifecycle_commands" in internal


def test_current_guides_do_not_describe_retired_generic_runtime_serving() -> None:
    """Keep Git pointers as authoring input, never as the runtime serving model."""

    guides = {
        "README.md": (REPO / "README.md").read_text(encoding="utf-8"),
        "CLAUDE.md": (REPO / "CLAUDE.md").read_text(encoding="utf-8"),
        "uid cutover runbook": (
            REPO / "docs/runbooks/character-chapter-uid-cutover.md"
        ).read_text(encoding="utf-8"),
    }
    forbidden = {
        "README.md": (
            "콘텐츠는 DB pointer",
            "JSON만 추가하고 pointer를 옮긴다",
            "새 quest pointer는 이후 새 세션에 적용된다",
            "definition revision의 exact pin",
        ),
        "CLAUDE.md": (
            "adapters/content/pg_source.py",
            "파일/pg 이중 adapter",
            "평가·테스트는 파일, 서빙은 pg",
            "현행 pointer 정본",
        ),
        "uid cutover runbook": (
            "UID pointer release 발행",
            "UID-key ACTIVE pointer release",
            "pointer 이동은 새 review/promotion으로 수행한다",
        ),
    }
    for name, text in guides.items():
        for stale in forbidden[name]:
            assert stale not in text, f"{name} still contains retired serving guidance: {stale}"
        for current in (
            "Character",
            "Chapter",
            "Generation Profile",
            "release",
            "run_content_snapshots",
        ):
            assert current in text, f"{name} omits current Aggregate flow: {current}"

    # This manifest remains a compiler/alignment input in Git. It is not a DB pointer
    # or a runtime selection/promotion mechanism.
    assert "data/pointers/content-pointers-v1.json" in guides["README.md"]
    assert "--pointer-manifest data/pointers/content-pointers-v1.json" in guides[
        "uid cutover runbook"
    ]

    claude_serving = " ".join(guides["CLAUDE.md"].split())
    for stale in (
        "서빙은 chapter_asset pointer가 아니라 definition이 pin한 asset revision으로 본문을 읽는다",
        "서빙은 `ContentDefinitionSource`만 쓴다",
    ):
        assert stale not in claude_serving, f"CLAUDE.md retains pre-Aggregate serving: {stale}"
    assert "production API와 worker는 `ContentRepository`" in claude_serving
    assert "immutable Chapter Aggregate version" in claude_serving


def test_current_operational_docs_reject_retired_storage_operator_claims() -> None:
    """Scan semantic legacy claims while leaving explicit Git authoring input valid."""

    retired_claims = (
        "목표 head는 `0015_admin_control_plane`",
        "head가 `0015_admin_control_plane`",
        "`0013_binary_chapter_outcome`",
        "`0012_prompt_frame_kind`",
        "ACTIVE quest pointer가 있는지",
        "ACTIVE pointer 상태가 초기화됐는지",
        "새로운 불변 정의를 만들고 pointer 행을 갱신",
        "발행된 definition, release snapshot, pointer projection, 기존 run pin",
        "(run_id, slot, kind, revision)",
        "run_content_pins",
        "run_generation_pins",
        "PostgresContentSource",
        "pg_source.py",
        "content_definitions",
        "content_pointers",
    )
    offenders = {
        str(path.relative_to(REPO)): [claim for claim in retired_claims if claim in text]
        for path in CURRENT_OPERATIONAL_DOCS
        if (text := path.read_text(encoding="utf-8"))
        and any(claim in text for claim in retired_claims)
    }
    assert offenders == {}
    assert HISTORICAL_CLAUDE_MIGRATION_0012 in (REPO / "CLAUDE.md").read_text(
        encoding="utf-8"
    )


def test_operator_docs_describe_the_aggregate_baseline_and_ownership() -> None:
    required_by_doc = {
        "docs/deployment/chat-svc-docker.md": (
            "0001_initial_schema",
            "release_characters",
            "release_chapters",
            "content_release_head",
            "run_content_snapshots",
        ),
        "docs/runbooks/chat-svc-deploy-rollback.md": (
            "0001_initial_schema",
            "release_characters",
            "release_chapters",
            "content_release_head",
            "run_content_snapshots",
        ),
        "docs/runbooks/chat-db-backup-restore.md": (
            "character_versions",
            "chapter_versions",
            "generation_profile_versions",
            "release_characters",
            "release_chapters",
            "content_release_head",
            "run_content_snapshots",
            "open_runs_without_snapshot",
        ),
        "docs/runbooks/agent-character-onboarding.md": (
            "api-svc",
            "authoritative ledger",
            "UID-keyed release projection",
            "Character Aggregate",
            "Chapter Aggregate",
            "Generation Profile Aggregate",
            "content_release_head",
        ),
        "docs/deployment/chat-svc-admin-content-api.md": (
            "character_versions",
            "chapter_versions",
            "generation_profile_versions",
            "release_characters",
            "release_chapters",
            "content_release_head",
            "run_content_snapshots",
        ),
        "docs/runbooks/local-admin-api.md": ("0001_initial_schema",),
    }
    for name, required in required_by_doc.items():
        text = (REPO / name).read_text(encoding="utf-8")
        for phrase in required:
            assert phrase in text, f"{name} omits current invariant: {phrase}"


def test_ready_docs_check_release_membership_not_worker_credentials() -> None:
    for name in (
        "docs/deployment/chat-svc-internal-api.md",
        "docs/deployment/chat-svc-internal-api.html",
    ):
        text = (REPO / name).read_text(encoding="utf-8")
        for phrase in ("0001_initial_schema", "release_characters", "release_chapters"):
            assert phrase in text, f"{name} omits readiness invariant: {phrase}"
        assert "ACTIVE quest pointer" not in text
        ready_section = text.split("/ready", 1)[1].split("/metrics", 1)[0]
        assert "apiKeyEnv" not in ready_section
        assert "worker" in text and "credential" in text.lower()

    alerts = (REPO / "docs/runbooks/chat-svc-alerts.md").read_text(encoding="utf-8")
    ready_row = next(
        line
        for line in alerts.splitlines()
        if line.startswith("| readiness가 2분 동안 실패 |")
    )
    for phrase in (
        "0001_initial_schema",
        "content_release_head",
        "release_characters",
        "release_chapters",
        "worker dependency check",
    ):
        assert phrase in ready_row, f"alerts ready row omits {phrase}"
    assert "provider credential 설정을 확인한다" not in ready_row
    assert "migrate/content job" not in ready_row


def test_operational_docs_separate_local_canary_and_production_reset() -> None:
    combined = "\n".join(path.read_text(encoding="utf-8") for path in CURRENT_OPERATIONAL_DOCS)
    assert "--env-file .env --env-file compose.inline.env" in combined
    assert "-f compose.yaml -f compose.local.yaml down -v" in combined
    assert "scripts/chat_canary_reset.py" in combined
    assert "--confirm-destructive-reset" in combined
    assert "RQC_DEPLOY_ENV=canary" in combined
    assert "production" in combined.lower()
    assert "자동" in combined and "거부" in combined


def test_reset_docs_state_production_refusal_as_one_exact_sentence() -> None:
    """Scope the refusal to the docs that actually describe running a reset."""

    docker = (REPO / "docs/deployment/chat-svc-docker.md").read_text(encoding="utf-8")
    deploy = (REPO / "docs/runbooks/chat-svc-deploy-rollback.md").read_text(encoding="utf-8")
    for text in (docker, deploy):
        assert PRODUCTION_REFUSAL in text
        assert "RQC_DEPLOY_ENV" in text


def test_deploy_docs_require_postgres_gate_and_repository_restore_verify() -> None:
    deploy = (REPO / "docs/runbooks/chat-svc-deploy-rollback.md").read_text(encoding="utf-8")
    assert "scripts/gate_postgres.sh" in deploy
    assert "python -m scripts.db_ops.content_release verify" in (
        REPO / "docs/runbooks/chat-svc-pitr-evidence.md"
    ).read_text(encoding="utf-8")


def test_readme_requires_one_digest_across_all_three_production_roles() -> None:
    readme = (REPO / "README.md").read_text(encoding="utf-8")
    assert "digest와 세 역할/잡의 digest 일치" in readme
    assert "여덟 역할의" not in readme
    assert "아홉 역할의" not in readme
    assert "다섯 역할의" not in readme


def test_operator_docs_pin_presentation_worker_retirement_order() -> None:
    drain_sql = (
        "SELECT count(*) FROM runtime.presentation_jobs"
        " WHERE status IN ('PENDING','RUNNING')"
    )
    runbook = (REPO / "docs/runbooks/chat-svc-deploy-rollback.md").read_text(
        encoding="utf-8"
    )
    docker = (REPO / "docs/deployment/chat-svc-docker.md").read_text(encoding="utf-8")

    for text in (runbook, docker):
        assert drain_sql in text
        assert "chat-presentation-worker" in text
        assert "다음 릴리스" in text and "drop한다" in text
        assert text.index(drain_sql) < text.index("drop한다")

    order_section = runbook.index(
        "## Legacy generation-worker rollback compatibility: "
        "presentation worker 제거 배포 순서"
    )
    transition_window = runbook.index("transition window")
    assert order_section < transition_window
    assert "소진 게이트" in runbook
    assert docker.index("docker compose up -d chat-api") < docker.index(drain_sql)


def test_deploy_docs_refuse_production_beta_without_fresh_successful_pitr_evidence() -> None:
    deploy = (REPO / "docs/runbooks/chat-svc-deploy-rollback.md").read_text(encoding="utf-8")
    assert "production beta" in deploy
    assert "30일 이내" in deploy
    assert "[PITR 증거 템플릿](chat-svc-pitr-evidence.md)" in deploy
    assert "migration 직전" in deploy
    assert "recovery point" in deploy and "backup" in deploy
    assert "누락" in deploy and "오래됐거나" in deploy and "FAIL" in deploy
    assert "승인하지 않는다" in deploy


def test_deploy_docs_keep_both_gates_mandatory_without_a_known_failure_exception() -> None:
    """A red gate is a release blocker even when the failure is old and understood."""

    deploy = (REPO / "docs/runbooks/chat-svc-deploy-rollback.md").read_text(encoding="utf-8")
    assert "scripts/gate_all.sh" in deploy
    assert "알려진" in deploy and "release blocker" in deploy
    assert "예외는 없다" in deploy
    # Every other use of 예외 would be a carve-out, so the only allowed occurrences
    # are the ones inside the exact no-exception sentence.
    assert deploy.count("예외") == deploy.count("예외는 없다")


def test_deploy_docs_require_a_disposable_admin_dsn_for_the_postgres_gate() -> None:
    deploy = (REPO / "docs/runbooks/chat-svc-deploy-rollback.md").read_text(encoding="utf-8")
    assert "RQC_PG_TEST_ADMIN_URL" in deploy
    assert "일회용" in deploy
    assert "운영 DSN을 쓰지 않는다" in deploy


def test_canary_reset_docs_require_all_seven_inputs_and_role_separation() -> None:
    """Reset wiring includes a dedicated Admin application credential and migration owner."""

    for name in ("docs/runbooks/chat-svc-deploy-rollback.md", "docs/deployment/chat-svc-docker.md"):
        deploy = (REPO / name).read_text(encoding="utf-8")
        for variable in (
            "RQC_DEPLOY_ENV",
            "RQC_CANARY_ADMIN_DATABASE_URL",
            "RQC_DATABASE_URL",
            "RQC_MIGRATION_DATABASE_URL",
            "RQC_CONTENT_DATABASE_URL",
            "RQC_ADMIN_DATABASE_URL",
            "RQC_CANARY_DATABASE_OWNER",
        ):
            assert variable in deploy, f"{name} is missing {variable}"
        assert "네 변수" not in deploy, f"{name} still says four variables"
        assert "여섯 변수" not in deploy, f"{name} still says six variables"
        assert "일곱 변수" in deploy
        # The migration role must equal the recreated owner, or post-drop DDL fails.
        assert "RQC_MIGRATION_DATABASE_URL의 username" in deploy
        assert "Admin application username" in deploy
        assert "전용 role" in deploy


def test_no_operational_doc_still_claims_four_canary_inputs() -> None:
    """Residual scan: every operational doc must have moved off the four-variable story."""

    offenders = [
        str(path.relative_to(REPO))
        for path in CURRENT_OPERATIONAL_DOCS
        if "네 변수" in path.read_text(encoding="utf-8")
    ]
    assert offenders == []


def test_canary_reset_docs_describe_the_privilege_bootstrap_stage() -> None:
    """Operators must know grants happen between migrate and publish."""

    for name in ("docs/runbooks/chat-svc-deploy-rollback.md", "docs/deployment/chat-svc-docker.md"):
        text = (REPO / name).read_text(encoding="utf-8")
        assert "권한 부트스트랩" in text, f"{name} does not describe the privilege stage"
        assert "GRANT" in text


def test_admin_docs_describe_the_independent_backoffice_boundary() -> None:
    admin = (REPO / "docs/deployment/chat-svc-admin-content-api.md").read_text(encoding="utf-8")
    docker = (REPO / "docs/deployment/chat-svc-docker.md").read_text(encoding="utf-8")
    deploy = (REPO / "docs/runbooks/chat-svc-deploy-rollback.md").read_text(encoding="utf-8")
    for text in (admin, docker, deploy):
        assert "backoffice" in text
        assert "chat-admin-api" not in text
        assert "chat-admin-grant" not in text
        assert "relationship-quest-admin-grant" not in text
    assert "ADMIN_DATABASE_URL" in admin
    assert "CONTENT_DATABASE_URL" in admin
    assert "writer credential" in docker
    assert "Admin/content credential" in deploy


def test_backoffice_launch_and_deployment_docs_use_the_executable_contract() -> None:
    local = (REPO / "docs/runbooks/local-admin-api.md").read_text(encoding="utf-8")
    admin = (REPO / "docs/deployment/chat-svc-admin-content-api.md").read_text(encoding="utf-8")
    docker = (REPO / "docs/deployment/chat-svc-docker.md").read_text(encoding="utf-8")
    deploy = (REPO / "docs/runbooks/chat-svc-deploy-rollback.md").read_text(encoding="utf-8")
    required = (
        "ADMIN_DATABASE_URL",
        "CONTENT_DATABASE_URL",
        "CONTENT_ENVIRONMENT",
        "API_SVC_BASE_URL",
        "API_SVC_ADMIN_TOKEN",
        "JWT_SECRET",
    )
    for name, text in (("local", local), ("admin", admin), ("docker", docker), ("deploy", deploy)):
        for variable in required:
            assert variable in text, f"{name} is missing backoffice setting {variable}"

    assert "postgresql+asyncpg://rqc_admin:" in local
    assert "postgresql+asyncpg://rqc_content:" in local
    assert "uv run uvicorn app.main:create_app --factory" in local
    assert "postgresql+psycopg://" not in local
    assert "app.main:app" not in local
    assert "RQC_ADMIN_AUTH_TOKEN" not in local
    assert "RQC_ADMIN_DATABASE_URL" not in local
    assert "RQC_CONTENT_DATABASE_URL" not in local
    assert "postgresql+asyncpg://" in admin
    assert "app.main:create_app" in admin
    assert "--factory" in admin


def test_authoring_onboarding_bundle_curl_contains_valid_json() -> None:
    onboarding = (REPO / "docs/runbooks/agent-character-onboarding.md").read_text(
        encoding="utf-8"
    )
    match = re.search(r"--data '([^']*\"documents\"[^']*)'", onboarding)
    assert match is not None
    payload = json.loads(match.group(1))
    assert isinstance(payload["documents"], list)
    assert payload["documents"]
    persona = next(
        document for document in payload["documents"] if document["documentType"] == "PERSONA"
    )
    assert persona["documentKey"] == "character"


def test_chat_mirror_describes_operation_specific_idempotency_and_cas() -> None:
    mirror = (REPO / "docs/deployment/chat-svc-admin-content-api.md").read_text(
        encoding="utf-8"
    )
    assert "모든 `/admin/v1/*` 호출" not in mirror
    for phrase in (
        "project 생성과 revision 생성에는 `Idempotency-Key`가 없다",
        "document PUT/DELETE와 bundle PUT",
        "`expectedWorkspaceVersion` CAS",
        "Draft 생성/validate/evidence 생성·삭제/submit/approve/reject",
        "promotion 생성과 platform-sync",
        "principal role/status mutation",
        "reconcile에는 `Idempotency-Key`가 없다",
    ):
        assert phrase in mirror
    assert "projects` 및 document/bundle: `expectedWorkspaceVersion` CAS" not in mirror


def test_local_backoffice_docs_cover_first_owner_startup_order() -> None:
    local = (REPO / "docs/runbooks/local-admin-api.md").read_text(encoding="utf-8")
    for phrase in (
        "RQC_ADMIN_BOOTSTRAP_OWNER_ID",
        "principal table이 비어 있을 때만",
        "OWNER role을 자동 복구하지 않는다",
        "unset RQC_ADMIN_BOOTSTRAP_OWNER_ID",
    ):
        assert phrase in local


def test_docker_docs_scope_direct_cutover_to_the_aggregate_baseline() -> None:
    """The squashed baseline has no in-place legacy upgrade or schema downgrade story."""

    docker = (REPO / "docs/deployment/chat-svc-docker.md").read_text(encoding="utf-8")
    assert "nullable additive라 구 질의가 그대로 돈다" not in docker
    assert "image rollback은 되지만 schema rollback은 필요 없다" not in docker
    assert "0001_initial_schema" in docker
    assert "0013_binary_chapter_outcome" not in docker
    assert "0012_prompt_frame_kind" not in docker
    assert "application rollback은 schema downgrade가 아니다" in docker
    assert "in-place upgrade는 지원하지 않으며" in docker


def test_canary_reset_docs_pin_the_host_checkout_to_the_deploy_image() -> None:
    """The reset runs alembic/publish from the host tree, so it must match the image."""

    deploy = (REPO / "docs/runbooks/chat-svc-deploy-rollback.md").read_text(encoding="utf-8")
    assert "체크아웃" in deploy
    assert "digest" in deploy
    assert "data/" in deploy


def test_canary_evidence_does_not_claim_an_unmeasured_media_reference_count() -> None:
    deploy = (REPO / "docs/runbooks/chat-svc-deploy-rollback.md").read_text(encoding="utf-8")
    evidence = (REPO / "outputs/track-a-limited-beta-readiness-20260824.md").read_text(
        encoding="utf-8"
    )

    for text in (deploy, evidence):
        assert "TTS/media 0" not in text
    assert "RQC_TTS_BASE_URL" in deploy
    assert "RQC_VOD_BASE_URL" in deploy
    assert "external TTS/VOD" in deploy
    assert "media-reference" in deploy


def test_provider_alert_docs_use_top_level_operation_denominator() -> None:
    paths = (
        REPO / "docs/superpowers/specs/2026-08-24-limited-beta-readiness-track-a-design.md",
        REPO / "docs/runbooks/chat-svc-alerts.md",
        REPO / "docs/runbooks/chat-svc-deploy-rollback.md",
    )

    for path in paths:
        text = " ".join(path.read_text(encoding="utf-8").split())
        assert "provider operation" in text, path
        assert "provider.completed + provider.failed" in text, path
        assert "raw transport" in text, path
        assert "bounded repair" in text, path
        assert "10%" in text, path
        assert "five minutes" in text or "5분" in text, path
        assert "ten operations" in text or "operation 10건" in text, path
