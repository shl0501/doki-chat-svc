import json

import pytest

from scripts.capacity.accepted_eof_archive import CASES, decode, inspect_archive, rows, sanitized


def test_copy_escapes_and_null():
    assert decode(r"\N") is None
    assert decode(r"a\tb\n\\") == "a\tb\n\\"
    with pytest.raises(ValueError):
        decode(r"\q")


def test_exact_original_turn_and_terminal_receipt_archive(tmp_path):
    path = tmp_path / "archive.sql"
    sections = []
    def table(name, columns, values):
        sections.append(f"COPY {name} ({', '.join(columns)}) FROM stdin;\n" +
                        "".join("\t".join(row) + "\n" for row in values) + "\\.\n")
    table("public.chat_stream_turn",
          ["id", "chat_svc_run_id", "generation_job_id", "generation_attempt"],
          [[turn, run, f"job{i}", "1"] for i, (turn, run) in enumerate(CASES)])
    table("runtime.generation_events", ["event_id", "run_id", "job_id", "event_type", "payload"],
          [["7", CASES[0][1], "job0", "failed",
            json.dumps({"attempt": 1, "errorCode": "STORAGE"})]])
    table("public.chat_run_event_receipt",
          ["event_id", "run_id", "job_id", "attempt", "terminal_event_id"],
          [["receipt7", CASES[0][1], "job0", "1", "7"]])
    table("runtime.run_event_tombstones", ["event_id", "claim_token", "acked_at"],
          [["receipt7", "secret", "2026-09-10"], ["unrelated", "secret", "2026-09-10"]])
    path.write_text("".join(sections))
    result = inspect_archive(path)
    first = result["cases"][0]
    assert first["job_id"] == "job0" and first["attempt"] == "1"
    assert first["tables"]["runtime.generation_events"][0]["payload"]["errorCode"] == "STORAGE"
    tombstones = first["tables"]["runtime.run_event_tombstones"]
    assert len(tombstones) == 1 and "claim_token" not in tombstones[0]
    path.write_text(path.read_text().replace(CASES[0][0], "missing"))
    with pytest.raises(ValueError, match="original API turn"):
        inspect_archive(path)


def test_truncated_copy_rejected(tmp_path):
    path = tmp_path / "archive.sql"
    path.write_text("COPY runtime.generation_jobs (job_id) FROM stdin;\nx\n")
    with pytest.raises(ValueError, match="truncated"):
        list(rows(path))


def test_receipt_json_null_payload():
    assert sanitized({"payload": "null"})["payload"] == {}
