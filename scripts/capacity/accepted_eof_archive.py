"""Offline COPY archive extraction for the two accepted-only EOF observations.

Never opens a database or starts a process. Output is private, exclusive, and
contains final-state evidence; it cannot reconstruct historical readiness gates.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
from pathlib import Path

CASES = (
    ("9aabd3c8-abd8-4c1e-ba1f-46aeadb0e6de", "run_66e56fa5a4cbeef7a4cf4762"),
    ("2f076763-0082-4e36-8493-2433acf5d9b8", "run_d53b60bdd713aa3d82c204a2"),
)
TABLES = {
    "public.chat_stream_turn", "public.chat_run_event_receipt",
    "public.chat_run_control_projection", "public.chat_run_finalization",
    "runtime.chapter_runs", "runtime.generation_jobs", "runtime.generation_events",
    "runtime.dialogue_turns", "runtime.assessment_jobs", "runtime.assessment_results",
    "runtime.lifecycle_commands", "runtime.run_events", "runtime.run_event_tombstones",
}


def decode(value):
    if value == r"\N":
        return None
    # PostgreSQL COPY text escapes; fail closed for unfamiliar escape sequences.
    escapes = {"b": "\b", "f": "\f", "n": "\n", "r": "\r", "t": "\t", "v": "\v", "\\": "\\"}
    def replace(match):
        token = match[1]
        if token in escapes:
            return escapes[token]
        if re.fullmatch(r"[0-7]{1,3}", token):
            return chr(int(token, 8))
        raise ValueError(f"unsupported COPY escape: {token!r}")
    return re.sub(r"\\([0-7]{1,3}|.)", replace, value)


def rows(path):
    table, columns = None, None
    with path.open() as handle:
        for line in handle:
            if table is not None:
                if line.rstrip("\n") == r"\.":
                    table, columns = None, None
                elif table in TABLES:
                    values = line.rstrip("\n").split("\t")
                    if len(values) != len(columns):
                        raise ValueError("invalid COPY column count")
                    yield table, dict(zip(columns, map(decode, values), strict=True))
                continue
            match = re.fullmatch(r"COPY ([\w.]+) \(([^)]+)\) FROM stdin;\n?", line)
            if match:
                table, columns = match[1], match[2].split(", ")
        if table is not None:
            raise ValueError("truncated COPY data")


def sanitized(row):
    result = {}
    for key, value in row.items():
        if "token" in key or key in {
            "user_message", "user_text", "character_dialogue", "committed_segments",
        }:
            result[key + "_sha256"] = hashlib.sha256(value.encode()
                                                     ).hexdigest() if value is not None else None
        elif key == "payload" and value is not None:
            payload = json.loads(value)
            result[key] = {k: v for k, v in (payload.items() if isinstance(payload, dict) else ())
                           if k in {
                               "attempt", "jobId", "runId", "turnNo", "errorCode", "retryable",
                               "status", "stateVersion", "assessedThroughTurn", "usedTurns",
                               "terminalEventId",
                           }}
            result["payload_sha256"] = hashlib.sha256(value.encode()).hexdigest()
        else:
            result[key] = value
    return result


def inspect_archive(path):
    turns = {turn: [] for turn, _ in CASES}
    for table, row in rows(path):
        if table == "public.chat_stream_turn" and row.get("id") in turns:
            turns[row["id"]].append(row)
    for turn, run in CASES:
        if len(turns[turn]) != 1 or turns[turn][0].get("chat_svc_run_id") != run:
            raise ValueError("missing, duplicate, or wrong-run original API turn")
        if (not turns[turn][0].get("generation_job_id")
                or not turns[turn][0].get("generation_attempt")):
            raise ValueError("original API turn lacks accepted identity")
    results = []
    for turn, run in CASES:
        original = turns[turn][0]
        job = original["generation_job_id"]
        selected, receipt_ids = {}, set()
        for table, row in rows(path):
            relevant = row.get("run_id") == run or row.get("chat_svc_run_id") == run
            relevant |= table == "runtime.chapter_runs" and row.get("id") == run
            if relevant:
                selected.setdefault(table, []).append(sanitized(row))
                if table == "public.chat_run_event_receipt":
                    receipt_ids.add(row["event_id"])
        for table, row in rows(path):
            if table == "runtime.run_event_tombstones" and row.get("event_id") in receipt_ids:
                selected.setdefault(table, []).append(sanitized(row))
        results.append(dict(api_turn_id=turn, run_id=run, job_id=job,
                            attempt=original["generation_attempt"], tables=selected))
    with path.open("rb") as handle:
        digest = hashlib.file_digest(handle, "sha256").hexdigest()
    return dict(archive_sha256=digest, cases=results,
                scope="Final archived state only; no historical readiness or live-request "
                      "causal attribution.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    result = inspect_archive(args.archive)
    fd = os.open(args.output, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as handle:
        json.dump(result, handle, indent=2)
        handle.write("\n")


if __name__ == "__main__":
    main()
