"""Bounded immutable terminal identity lookup; never selects dialogue or current mode."""

import sqlalchemy as sa

from . import schema

FIELDS = ("ownerId", "runId", "jobId", "attempt", "terminalEventId")


class ManifestUnavailable(LookupError):
    pass


class ManifestCapacityUnavailable(RuntimeError):
    pass


class ManifestConflict(ValueError):
    pass


def _key(ref):
    if not isinstance(ref, dict) or set(ref) != set(FIELDS):
        raise ValueError("invalid manifest reference fields")
    for field in ("ownerId", "runId", "jobId", "terminalEventId"):
        if not isinstance(ref[field], str) or not 1 <= len(ref[field]) <= 128:
            raise ValueError("invalid manifest identifier")
    if type(ref["attempt"]) is not int or not 1 <= ref["attempt"] <= 2**31 - 1:
        raise ValueError("invalid manifest attempt")
    event_id = ref["terminalEventId"]
    if not event_id.isascii() or not event_id.isdecimal() or not 0 < int(event_id) <= 2**63 - 1:
        raise ValueError("invalid terminal event identity")
    if event_id != str(int(event_id)):
        raise ValueError("terminal event identity must use canonical decimal form")
    return tuple(ref[field] for field in FIELDS)


def resolve_manifests(engine, references):
    if not isinstance(references, list) or not 1 <= len(references) <= 20:
        raise ValueError("manifest batch must contain 1..20 references")
    keys = [_key(ref) for ref in references]
    if len(set(keys)) != len(keys):
        raise ValueError("duplicate manifest reference")
    runs, jobs, events = schema.chapter_runs, schema.generation_jobs, schema.generation_events
    accepted = events.alias("accepted_identity")
    conditions = [
        sa.and_(
            runs.c.user_id == ref["ownerId"],
            events.c.run_id == ref["runId"],
            events.c.job_id == ref["jobId"],
            events.c.event_id == int(ref["terminalEventId"]),
            events.c.payload["attempt"].as_integer() == ref["attempt"],
        )
        for ref in references
    ]
    statement = (
        sa.select(
            runs.c.user_id,
            events.c.run_id,
            events.c.job_id,
            events.c.event_id,
            events.c.turn_no,
            events.c.payload["attempt"].as_integer().label("attempt"),
            events.c.event_type,
            events.c.payload["source"].as_string().label("source"),
            events.c.payload["executionMode"].as_string().label("terminal_mode"),
            jobs.c.client_message_id,
            accepted.c.payload["executionMode"].as_string().label("accepted_mode"),
        )
        .select_from(
            events.join(
                jobs,
                sa.and_(
                    jobs.c.job_id == events.c.job_id,
                    jobs.c.run_id == events.c.run_id,
                    jobs.c.turn_no == events.c.turn_no,
                ),
            )
            .join(runs, runs.c.id == events.c.run_id)
            .outerjoin(
                accepted,
                sa.and_(
                    accepted.c.job_id == events.c.job_id,
                    accepted.c.run_id == events.c.run_id,
                    accepted.c.turn_no == events.c.turn_no,
                    accepted.c.event_type == "accepted",
                    accepted.c.payload["attempt"].as_integer()
                    == events.c.payload["attempt"].as_integer(),
                ),
            )
        )
        .where(events.c.event_type.in_(("output_ready", "failed")), sa.or_(*conditions))
        .limit(len(references) + 1)
    )
    try:
        with engine.begin() as conn:
            conn.execute(sa.text("SET LOCAL statement_timeout = '2000ms'"))
            conn.execute(sa.text("SET LOCAL lock_timeout = '500ms'"))
            rows = conn.execute(statement).mappings().all()
    except sa.exc.DBAPIError as exc:
        if getattr(exc.orig, "sqlstate", None) in {"57014", "55P03"}:
            raise ManifestCapacityUnavailable("manifest read deadline exceeded") from exc
        raise
    found = {}
    for row in rows:
        key = (row.user_id, row.run_id, row.job_id, row.attempt, str(row.event_id))
        if key in found:
            raise ManifestConflict("ambiguous immutable attempt identity")
        mode = row.accepted_mode
        if (
            mode is None
            and row.turn_no == 0
            and row.event_type == "output_ready"
            and row.source == "pinned"
        ):
            mode = row.terminal_mode
        if mode not in {"inline", "worker"}:
            raise ManifestConflict("immutable execution mode unavailable")
        found[key] = dict(zip(FIELDS, key, strict=True)) | {
            "clientMessageId": row.client_message_id,
            "turnNo": row.turn_no,
            "executionMode": mode,
            "kind": "OPENING" if row.turn_no == 0 else "MESSAGE",
        }
    if len(found) != len(keys) or any(key not in found for key in keys):
        raise ManifestUnavailable("one or more exact terminal references are unavailable")
    return [found[key] for key in keys]
