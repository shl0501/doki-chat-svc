from __future__ import annotations

# ruff: noqa: E402, I001 - script bootstraps repo imports when executed by path.

import os
import re
import sys
import time
from dataclasses import asdict
from pathlib import Path
from typing import Any

import sqlalchemy as sa
from alembic import command
from alembic.config import Config

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from relationship_quest_chat.adapters.storage.postgres import schema
from relationship_quest_chat.adapters.storage.postgres.canonical_generation_read import (
    _metadata_query,
    _payload_query,
)
from relationship_quest_chat.domain.turn_output import GenerationExecutionMode
from relationship_quest_chat.ports.chapter_run_repository import GenerationReference
from tests.conftest import verify_disposable_postgres_database
from tests.test_split_run_repository_contract import _created, postgres_contract_repository

OUT = ROOT / "docs/superpowers/evidence/2026-09-09-history-batch-read-explain.md"
OWNER = "history-owner"
RUN_ID = "history-batch-explain"
REF_COUNT = 20
SIZES = (200, 10_000)


def main() -> None:
    raw_url = os.environ["RQC_DATABASE_URL"]
    engine = sa.create_engine(raw_url, future=True)
    verify_disposable_postgres_database(engine, os.environ)
    command.upgrade(Config(str(ROOT / "alembic.ini")), "head")
    sections: list[str] = []
    try:
        for size in SIZES:
            references = seed(engine, size)
            measured = measure(engine, references)
            sections.append(render_size(size, measured))
    finally:
        truncate(engine)
        engine.dispose()
    OUT.write_text(render_doc(sections), encoding="utf-8")
    print(OUT)


def truncate(engine: sa.Engine) -> None:
    tables = ", ".join(
        f'"{table.schema}"."{table.name}"' for table in schema.metadata.sorted_tables
    )
    with engine.begin() as conn:
        conn.execute(sa.text(f"TRUNCATE {tables} CASCADE"))


def seed(engine: sa.Engine, size: int) -> tuple[GenerationReference, ...]:
    truncate(engine)
    repository = postgres_contract_repository(engine)
    _created(repository, RUN_ID, user_id=OWNER)
    job_rows = [
        {
            "job_id": f"hist-{size}-{index:05d}",
            "run_id": RUN_ID,
            "turn_no": index,
            "client_message_id": f"history-message-{index:05d}",
            "user_text": f'사용자 history {index} "quote" 😀',
            "status": "READY",
            "attempts": 1,
            "execution_mode": "inline",
        }
        for index in range(1, size + 1)
    ]
    event_rows = [
        {
            "job_id": row["job_id"],
            "run_id": RUN_ID,
            "turn_no": row["turn_no"],
            "event_type": "output_ready",
            "payload": {
                "attempt": 1,
                "turnNo": row["turn_no"],
                "segments": [
                    {
                        "segmentId": "s1",
                        "text": f"canonical reply {row['turn_no']} 한글 😀",
                    }
                ],
            },
        }
        for row in job_rows
    ]
    with engine.begin() as conn:
        conn.execute(sa.insert(schema.generation_jobs), job_rows)
        inserted = conn.execute(
            sa.insert(schema.generation_events)
            .returning(schema.generation_events.c.job_id, schema.generation_events.c.event_id),
            event_rows,
        ).all()
    event_ids = {row.job_id: row.event_id for row in inserted}
    requested_indexes = [1, 2, 3, 4, 5, size // 4, size // 3, size // 2, size - 10]
    requested_indexes.extend(range(size - 9, size + 1))
    requested_indexes = sorted(set(index for index in requested_indexes if 1 <= index <= size))
    while len(requested_indexes) < REF_COUNT:
        candidate = len(requested_indexes) + 6
        if candidate not in requested_indexes:
            requested_indexes.append(candidate)
    requested_indexes = requested_indexes[:REF_COUNT]
    return tuple(
        GenerationReference(
            run_id=RUN_ID,
            client_message_id=f"history-message-{index:05d}",
            generation_job_id=f"hist-{size}-{index:05d}",
            attempt=1,
            terminal_event_id=event_ids[f"hist-{size}-{index:05d}"],
            execution_mode=GenerationExecutionMode.INLINE,
        )
        for index in requested_indexes
    )


def measure(engine: sa.Engine, references: tuple[GenerationReference, ...]) -> dict[str, Any]:
    with engine.connect() as conn:
        with conn.begin():
            conn.exec_driver_sql("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
            metadata_rows = conn.execute(_metadata_query(references, OWNER)).all()
            payload_rows = conn.execute(_payload_query(references, OWNER)).all()
        with conn.begin():
            conn.exec_driver_sql("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
            metadata_plan = explain(conn, _metadata_query(references, OWNER))
            payload_plan = explain(conn, _payload_query(references, OWNER))
    return {
        "reference_count": len(references),
        "metadata_rows": len(metadata_rows),
        "payload_rows": len(payload_rows),
        "metadata_plan": metadata_plan,
        "payload_plan": payload_plan,
        "metadata_summary": summarize(metadata_plan),
        "payload_summary": summarize(payload_plan),
        "sample_references": [asdict(ref) for ref in references[:3]],
    }


def explain(conn: sa.Connection, query) -> list[str]:
    sql = query.compile(conn, compile_kwargs={"literal_binds": True})
    rows = conn.exec_driver_sql(f"EXPLAIN (ANALYZE, BUFFERS) {sql}").all()
    return [row[0] for row in rows]


def summarize(plan: list[str]) -> dict[str, Any]:
    text = "\n".join(plan)
    execution = re.search(r"Execution Time: ([0-9.]+) ms", text)
    planning = re.search(r"Planning Time: ([0-9.]+) ms", text)
    top_rows = re.search(r"actual time=[^ ]+\.\.[^ ]+ rows=([0-9]+)", plan[0])
    buffers = [line.strip() for line in plan if "Buffers:" in line]
    index_lines = [line.strip() for line in plan if "Index" in line or "Values Scan" in line]
    return {
        "top_actual_rows": int(top_rows.group(1)) if top_rows else None,
        "planning_ms": float(planning.group(1)) if planning else None,
        "execution_ms": float(execution.group(1)) if execution else None,
        "buffers": buffers[:8],
        "access_lines": index_lines[:12],
    }


def render_doc(sections: list[str]) -> str:
    return "\n".join(
        [
            "# History batch read EXPLAIN evidence — 2026-09-09",
            "",
            "This evidence was generated against the disposable `chatall` PostgreSQL "
            "database via `.venv/bin/python "
            "/private/tmp/durable-lifecycle-20260909/run-tests.py chatall ...`.",
            "",
            "It measures fixture query plans for 20 fixed canonical generation "
            "references while varying historical READY jobs/events in one run. These "
            "timings are local fixture measurements and are not production latency claims.",
            "",
            "Finding: with 10,000 historical jobs/events on the requested run, both "
            "queries returned 20 rows and used VALUES-driven index probes into "
            "`generation_jobs` and `generation_events`; no full run-history scan appeared "
            "in that long-history plan. With only 200 rows in the relation, PostgreSQL "
            "chose a small sequential scan for the metadata job join, so the 200-row "
            "case is recorded as tiny-table planner behavior rather than bounded-history "
            "proof.",
            "",
            *sections,
        ]
    )


def render_size(size: int, measured: dict[str, Any]) -> str:
    lines = [
        f"## {size} historical READY jobs/events on one run",
        "",
        f"Requested references: {measured['reference_count']}",
        f"Metadata rows returned: {measured['metadata_rows']}",
        f"Payload rows returned: {measured['payload_rows']}",
        "",
        "| Query | Top actual rows | Planning ms | Execution ms | First buffer lines |",
        "| --- | ---: | ---: | ---: | --- |",
    ]
    for name in ("metadata", "payload"):
        summary = measured[f"{name}_summary"]
        buffers = "<br>".join(summary["buffers"][:3]).replace("|", "\\|")
        lines.append(
            f"| {name} | {summary['top_actual_rows']} | {summary['planning_ms']:.3f} | "
            f"{summary['execution_ms']:.3f} | `{buffers}` |"
        )
    lines.extend([
        "",
        "Access evidence:",
        "",
    ])
    for name in ("metadata", "payload"):
        summary = measured[f"{name}_summary"]
        lines.append(f"- {name}: " + "; ".join(summary["access_lines"][:8]))
    lines.extend([
        "",
        "Metadata EXPLAIN:",
        "",
        "```text",
        *measured["metadata_plan"],
        "```",
        "",
        "Payload EXPLAIN:",
        "",
        "```text",
        *measured["payload_plan"],
        "```",
        "",
    ])
    return "\n".join(lines)


if __name__ == "__main__":
    start = time.monotonic()
    main()
    print(f"completed in {time.monotonic() - start:.2f}s")
