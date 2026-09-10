"""Restore an owned local capacity archive into a fresh PG and audit without services.

Archives, runtime files and detailed audits stay private. The printed and public
report contains counts only. This command never connects to the source database.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import secrets
import subprocess
import time
from pathlib import Path
from uuid import uuid4

from scripts.capacity.audit import (
    _connection,
    _rows,
    audit_expected,
    audit_history_responses,
    audit_run_inventory,
)
from scripts.capacity.runtime import free_port, private_json


def archive_inventory(archive):
    """Read COPY inventories independently of the restored DB; never emit payloads."""
    tables = {
        "public.chat_run_event_receipt": "receipts",
        "runtime.run_event_tombstones": "tombstones",
        "runtime.chapter_runs": "runs",
        "public.video_chatting": "calls",
    }
    result, active, columns = {}, None, []
    with archive.open() as handle:
        for line in handle:
            if active is not None:
                if line.rstrip("\n") == r"\.":
                    active = None
                    continue
                if active in {"runs", "calls"}:
                    result[active] += 1
                    continue
                row = line.rstrip("\n").split("\t")
                if len(row) != len(columns):
                    raise ValueError("unsupported archive COPY row")
                identity = [
                    row[columns.index(key)] for key in ("event_id", "digest", "schema_version")
                ]
                if any("\\" in value for value in identity):
                    raise ValueError("unsupported escaped delivery identity")
                result[active].append((identity[0], identity[1], int(identity[2])))
                continue
            match = re.fullmatch(r"COPY ([\w.]+) \(([^)]+)\) FROM stdin;\n?", line)
            if match and match[1] in tables:
                active = tables[match[1]]
                if active in result:
                    raise ValueError("duplicate archive inventory")
                columns = match[2].split(", ")
                result[active] = 0 if active in {"runs", "calls"} else []
    if active is not None or set(result) != set(tables.values()):
        raise ValueError("incomplete archive inventories")
    return result


def evaluate_delivery(receipts, tombstones, counts, anchor):
    def identities(rows):
        return {(r["event_id"], r["digest"], r["schema_version"]) for r in rows}

    exact = identities(receipts) == identities(tombstones)
    anchored = identities(receipts) == set(anchor["receipts"]) and identities(tombstones) == set(
        anchor["tombstones"]
    )
    unique = len({r["event_id"] for r in receipts}) == len(receipts) and len(
        {r["event_id"] for r in tombstones}
    ) == len(tombstones)
    applied = all(r["state"] == "applied" and not r["ack_pending"] for r in receipts)
    return dict(
        ok=exact
        and anchored
        and unique
        and applied
        and all(value == 0 for value in counts.values()),
        receipts=len(receipts),
        tombstones=len(tombstones),
        exact_id_digest_schema=exact,
        matches_frozen_archive=anchored,
        unique=unique,
        applied_and_acked=applied,
        remaining=counts,
    )


def delivery_audit(runtime, anchor):
    with _connection(runtime, "chat") as conn:
        tombstones = _rows(
            conn, "SELECT event_id,digest,schema_version FROM runtime.run_event_tombstones"
        )
        counts = _rows(
            conn,
            "SELECT (SELECT count(*) FROM runtime.run_events) AS events, "
            "(SELECT count(*) FROM runtime.capacity_reservations "
            "WHERE state <> 'RELEASED') AS reservations, "
            "(SELECT count(*) FROM runtime.run_state_producers) AS producers, "
            "(SELECT count(*) FROM runtime.assessment_admission_credits "
            "WHERE state <> 'RELEASED') AS credits",
        )[0]
    with _connection(runtime, "api") as conn:
        receipts = _rows(
            conn,
            "SELECT event_id,digest,schema_version,state,ack_pending FROM chat_run_event_receipt",
        )
    return evaluate_delivery(receipts, tombstones, counts, anchor)


def full_inventory_audit(runtime, calls, anchor):
    with _connection(runtime, "chat") as conn:
        runs = _rows(conn, "SELECT count(*) AS n FROM runtime.chapter_runs")[0]["n"]
    with _connection(runtime, "api") as conn:
        actual_calls = _rows(conn, "SELECT count(*) AS n FROM video_chatting")[0]["n"]
    return dict(
        ok=runs == anchor["runs"] == actual_calls == anchor["calls"] == len(calls),
        restored_runs=runs,
        restored_calls=actual_calls,
        archived_runs=anchor["runs"],
        archived_calls=anchor["calls"],
        observed_calls=len(calls),
    )


def remove_owned_container(container, nonce):
    """Recover even an ambiguous docker-run result, without deleting a name collision."""
    found = subprocess.run(
        [
            "docker",
            "inspect",
            "--format",
            '{{index .Config.Labels "codex.capacity.restore"}}',
            container,
        ],
        capture_output=True,
        text=True,
        timeout=5,
    )
    if found.returncode:
        # Do not turn a daemon/inspection failure into proof of absence.
        raise RuntimeError("owned container inspection unavailable")
    if found.stdout.strip() != nonce:
        raise RuntimeError("owned container label mismatch")
    subprocess.run(
        ["docker", "rm", "-f", container],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        timeout=15,
    )


def run(source: Path, observations: Path, output: Path):
    import sqlalchemy as sa

    # Inspect only files. In particular, never use the old runtime to open a connection.
    archive = source / "database-archive.sql"
    runtime = source / "runtime.json"
    for path in (archive, runtime):
        if not path.is_file() or path.stat().st_mode & 0o077:
            raise ValueError("source archive/runtime must be private regular files")
    original = json.loads(runtime.read_text())
    anchor = archive_inventory(archive)
    if original.get("PROFILE", {}).get("run_events") is True and not anchor["receipts"]:
        raise ValueError("enabled durable feed archive has no receipts")
    payloads = {
        name: json.loads((observations / f"{name}.json").read_text())
        for name in ("expected", "calls", "histories")
    }
    if not payloads["expected"] or not payloads["calls"] or not payloads["histories"]:
        raise ValueError("complete nonempty source observations required")
    output.mkdir(mode=0o700, parents=True, exist_ok=False)
    port = free_port()
    nonce = uuid4().hex
    container = f"rqc-restore-audit-{nonce[:12]}"
    config = dict(original, PG_PORT=port)
    for key, database_key in (
        ("RQC_DATABASE_URL", "CHAT_DATABASE"),
        ("API_DATABASE_URL", "API_DATABASE"),
    ):
        url = sa.engine.make_url(original[key])
        if url.database != original[database_key]:
            raise ValueError("source database identity mismatch")
        config[key] = url.set(host="127.0.0.1", port=port).render_as_string(hide_password=False)
    private_json(output / "runtime.json", config)
    password_path = output / "postgres-password"
    fd = os.open(password_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as handle:
        handle.write(secrets.token_hex(24))
    with archive.open("rb") as handle:
        archive_digest = hashlib.file_digest(handle, "sha256").hexdigest()
    report = dict(
        scope="independent restored local PostgreSQL; services and consumers never started",
        tool_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        source_archive_sha256=archive_digest,
        postgres_image="postgres:16.15-alpine",
        source_manifest_sha256=hashlib.sha256((source / "manifest.json").read_bytes()).hexdigest(),
        started_at=time.time(),
        passed=False,
        errors=[],
    )
    creation_attempted = False

    def command(args, *, stdin=None, timeout=60):
        subprocess.run(
            args,
            stdin=stdin,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=True,
            timeout=timeout,
        )

    try:
        creation_attempted = True
        command(
            [
                "docker",
                "run",
                "-d",
                "--pull=never",
                "--name",
                container,
                "--label",
                f"codex.capacity.restore={nonce}",
                "-p",
                f"127.0.0.1:{port}:5432",
                "-e",
                "POSTGRES_PASSWORD_FILE=/run/secrets/password",
                "--mount",
                f"type=bind,source={password_path},target=/run/secrets/password,readonly",
                "postgres:16.15-alpine",
            ]
        )
        deadline = time.monotonic() + 30
        while True:
            ready = subprocess.run(
                ["docker", "exec", container, "pg_isready", "-U", "postgres"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=3,
            )
            if ready.returncode == 0:
                break
            if time.monotonic() >= deadline:
                raise TimeoutError("restore database readiness")
            time.sleep(0.2)
        with archive.open("rb") as handle:
            command(
                [
                    "docker",
                    "exec",
                    "-i",
                    container,
                    "psql",
                    "-X",
                    "-v",
                    "ON_ERROR_STOP=1",
                    "-U",
                    "postgres",
                ],
                stdin=handle,
                timeout=120,
            )
        restored = output / "runtime.json"
        audits = dict(
            canonical=audit_expected(payloads["expected"], restored),
            history=audit_history_responses(payloads["histories"], restored),
            inventory=audit_run_inventory(payloads["calls"], restored),
            delivery=delivery_audit(restored, anchor),
            full_inventory=full_inventory_audit(restored, payloads["calls"], anchor),
        )
        private_json(output / "detailed-audits.json", audits)
        report["audits"] = {
            name: {k: value[k] for k in ("ok", "error_count", "unverifiable_count") if k in value}
            for name, value in audits.items()
        }
        report["delivery"] = audits["delivery"]
        report["full_inventory"] = audits["full_inventory"]
        report["passed"] = all(value["ok"] for value in audits.values())
    except Exception as exc:
        report["errors"].append(type(exc).__name__)
    finally:
        report["owned_container_removed"] = False
        if creation_attempted:
            try:
                remove_owned_container(container, nonce)
                report["owned_container_removed"] = True
            except Exception as exc:
                report["errors"].append(f"cleanup_{type(exc).__name__}")
        report["finished_at"] = time.time()
        report["passed"] &= report["owned_container_removed"] and not report["errors"]
        (output / "report.json").write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report))
    return 0 if report["passed"] else 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--observations", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    raise SystemExit(run(args.source.resolve(), args.observations.resolve(), args.output.resolve()))


if __name__ == "__main__":
    main()
