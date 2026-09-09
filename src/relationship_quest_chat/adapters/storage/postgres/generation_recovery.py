"""Exact accepted-attempt recovery without loading dialogue, segments, or history."""

import json

import sqlalchemy as sa

from relationship_quest_chat.domain.run_event import RunEventV1

FIELDS = ("ownerId", "runId", "jobId", "attempt", "clientMessageId", "executionMode")
ACTIVE = {"PENDING", "GENERATING_TEXT", "TEXT_COMMITTED", "PREPARING_TURN_OUTPUT"}
MAX_RESPONSE_BYTES = 384 * 1024


class RecoveryCapacityUnavailable(RuntimeError):
    pass


def validate_references(references):
    if not isinstance(references, list) or not 1 <= len(references) <= 20:
        raise ValueError("recovery batch must contain 1..20 references")
    keys = []
    for ref in references:
        if not isinstance(ref, dict) or set(ref) != set(FIELDS):
            raise ValueError("invalid recovery reference fields")
        for field in ("ownerId", "runId", "jobId", "clientMessageId"):
            if not isinstance(ref[field], str) or not 1 <= len(ref[field]) <= 128:
                raise ValueError("invalid recovery identifier")
        if type(ref["attempt"]) is not int or not 1 <= ref["attempt"] <= 2**31 - 1:
            raise ValueError("invalid recovery attempt")
        if not isinstance(ref["executionMode"], str) or ref["executionMode"] not in {
            "inline",
            "worker",
        }:
            raise ValueError("invalid recovery execution mode")
        keys.append(tuple(ref[field] for field in FIELDS))
    if len(set(keys)) != len(keys):
        raise ValueError("duplicate recovery reference")


def recover_generations(engine, references):
    validate_references(references)
    values, parameters = [], {}
    for index, ref in enumerate(references):
        values.append(
            f"({index},:owner{index},:run{index},:job{index},"
            f"CAST(:attempt{index} AS integer),:client{index},:mode{index})"
        )
        parameters.update(
            {
                f"{name}{index}": ref[field]
                for name, field in zip(
                    ("owner", "run", "job", "attempt", "client", "mode"), FIELDS, strict=True
                )
            }
        )
    statement = sa.text(
        """
      WITH requested(ord,owner_id,run_id,job_id,attempt,client_message_id,execution_mode) AS
      (VALUES """
        + ",".join(values)
        + """)
      SELECT q.ord,r.id AS authorized_run,
        CASE WHEN length(j.client_message_id)<=128 THEN j.client_message_id END client_message_id,
        j.attempts,j.status,
        CASE WHEN j.execution_mode IN ('inline','worker') THEN j.execution_mode END execution_mode,
        j.turn_no,a.n AS accepted_count,a.mode AS accepted_mode,
        t.n AS terminal_count,t.event_id,t.event_type,t.source,t.mode AS terminal_mode,t.receipt
      FROM requested q
      LEFT JOIN runtime.generation_jobs j ON j.job_id=q.job_id AND j.run_id=q.run_id
      LEFT JOIN runtime.chapter_runs r ON r.id=j.run_id AND r.user_id=q.owner_id
      LEFT JOIN LATERAL (
        SELECT count(*) n,min(x.mode) mode FROM (
          SELECT CASE WHEN e.payload->>'executionMode' IN ('inline','worker')
            THEN e.payload->>'executionMode' END mode FROM runtime.generation_events e
          WHERE r.id IS NOT NULL AND e.job_id=q.job_id AND e.run_id=q.run_id
            AND e.turn_no=j.turn_no AND e.event_type='accepted'
            AND e.payload->>'attempt'=q.attempt::text LIMIT 2
        ) x
      ) a ON true
      LEFT JOIN LATERAL (
        SELECT count(*) n,min(x.event_id) event_id,min(x.event_type) event_type,
          min(x.source) source,min(x.mode) mode,
          CASE WHEN count(*)=1 THEN jsonb_agg(x.receipt)->0 END receipt
        FROM (
          SELECT e.event_id,e.event_type,
            CASE WHEN e.payload->>'source'='pinned' THEN 'pinned' END source,
            CASE WHEN e.payload->>'executionMode' IN ('inline','worker')
              THEN e.payload->>'executionMode' END mode,
            CASE WHEN jsonb_typeof(e.payload->'runEvent')='object'
              AND octet_length((e.payload->'runEvent')::text)<=16384
              THEN e.payload->'runEvent' END receipt
          FROM runtime.generation_events e
          WHERE r.id IS NOT NULL AND e.job_id=q.job_id AND e.run_id=q.run_id
            AND e.turn_no=j.turn_no AND e.event_type IN ('output_ready','failed')
            AND e.payload->>'attempt'=q.attempt::text LIMIT 2
        ) x
      ) t ON true ORDER BY q.ord
    """
    )
    try:
        with engine.begin() as conn:
            conn.exec_driver_sql("SET LOCAL statement_timeout='2s'")
            conn.exec_driver_sql("SET LOCAL lock_timeout='500ms'")
            rows = conn.execute(statement, parameters).mappings().all()
    except sa.exc.DBAPIError as error:
        if getattr(error.orig, "sqlstate", None) in {"57014", "55P03"}:
            raise RecoveryCapacityUnavailable("recovery read deadline exceeded") from error
        raise
    results = [_result(ref, row) for ref, row in zip(references, rows, strict=True)]
    if len(json.dumps({"results": results}, ensure_ascii=False).encode()) > MAX_RESPONSE_BYTES:
        raise RecoveryCapacityUnavailable("recovery response exceeds byte limit")
    return results


def _result(ref, row):
    result = dict(reference=dict(ref), runEvent=None, errorCode=None)

    def error(code):
        return result | {"errorCode": "GENERATION_" + code}

    if row.authorized_run is None:
        return error("NOT_FOUND")
    if row.client_message_id != ref["clientMessageId"]:
        return error("IDENTITY_CONFLICT")
    if row.accepted_count > 1 or row.terminal_count > 1:
        return error("IDENTITY_CONFLICT")
    mode = row.accepted_mode
    if row.accepted_count == 0:
        if (
            row.terminal_count == 1
            and row.turn_no == 0
            and row.event_type == "output_ready"
            and row.source == "pinned"
        ):
            mode = row.terminal_mode
        else:
            return error("RECEIPT_UNAVAILABLE" if row.terminal_count else "NOT_FOUND")
    if mode != ref["executionMode"]:
        return error("IDENTITY_CONFLICT")
    if row.terminal_count == 0:
        if row.attempts == ref["attempt"] and row.status in ACTIVE:
            if row.execution_mode != mode:
                return error("IDENTITY_CONFLICT")
            return result
        return error("RECEIPT_UNAVAILABLE")
    wire = row.receipt
    try:
        if not isinstance(wire, dict) or "digest" not in wire:
            raise ValueError("missing receipt")
        event = RunEventV1.create(wire).to_wire()
        for field in ("ownerId", "runId", "jobId", "attempt"):
            if event[field] != ref[field]:
                raise ValueError("receipt identity differs")
        if (
            event["eventKind"] != "GENERATION_TERMINAL"
            or event["terminalEventId"] != str(row.event_id)
            or event["eventId"] != f"generation:{row.event_id}"
            or event["turnNo"] != row.turn_no
            or event["outcome"] != ("READY" if row.event_type == "output_ready" else "FAILED")
        ):
            raise ValueError("receipt terminal differs")
    except (ValueError, KeyError, TypeError):
        return error("RECEIPT_UNAVAILABLE")
    return result | {"runEvent": event}
