"""Read-only, loopback-only database audit for the disposable capacity exercise."""

from __future__ import annotations

import argparse
import copy
import hashlib
import json
import re
from collections import Counter, defaultdict
from contextlib import contextmanager
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

from scripts.capacity.paths import run_root

DEFAULT_RUNTIME = run_root() / "runtime.json"


class AuditError(RuntimeError):
    """Sanitized audit setup/query error; never includes a DSN or database payload."""


@contextmanager
def _connection(runtime_path, role):
    import psycopg
    from psycopg.conninfo import conninfo_to_dict
    from psycopg.rows import dict_row

    try:
        path = Path(runtime_path)
        if path.stat().st_mode & 0o077:
            raise AuditError("runtime_file_must_be_private")
        runtime = json.loads(path.read_text())
        key, name_key = (
            ("API_DATABASE_URL", "API_DATABASE")
            if role == "api"
            else ("RQC_DATABASE_URL", "CHAT_DATABASE")
        )
        dsn = re.sub(r"^postgresql\+[^:]+://", "postgresql://", runtime[key])
        config = conninfo_to_dict(dsn)
    except AuditError:
        raise
    except Exception as exc:
        raise AuditError(f"runtime_config_{type(exc).__name__}") from None
    if (
        config.get("host") not in {"127.0.0.1", "localhost", "::1"}
        or config.get("port") != str(runtime["PG_PORT"])
        or config.get("dbname") != runtime[name_key]
    ):
        raise AuditError("disposable_loopback_database_guard_failed")
    conn = None
    try:
        conn = psycopg.connect(
            dsn,
            connect_timeout=3,
            application_name="capacity-readonly-audit",
            row_factory=dict_row,
            options="-c default_transaction_read_only=on -c statement_timeout=5000 "
            "-c lock_timeout=1000 -c idle_in_transaction_session_timeout=10000",
        )
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        yield conn
    except Exception as exc:
        if isinstance(exc, AuditError):
            raise
        raise AuditError(f"{role}_audit_{type(exc).__name__}") from None
    finally:
        if conn is not None:
            conn.close()


def _rows(conn, query, args=()):
    return conn.execute(query, args).fetchall()


def _value(conn, query, args=()):
    value = next(iter(conn.execute(query, args).fetchone().values()))
    return float(value) if isinstance(value, Decimal) else value


def _activity(conn):
    # Excludes this connection; never emits SQL text, application credentials or PIDs.
    return _rows(
        conn,
        """SELECT coalesce(state, 'unknown') AS state,
        coalesce(wait_event_type, 'none') AS wait_type, count(*) AS count
        FROM pg_stat_activity WHERE datname=current_database() AND pid<>pg_backend_pid()
        GROUP BY state, wait_event_type ORDER BY state, wait_event_type""",
    )


def _snapshot_db(conn, role):
    if role == "chat":
        groups = {
            "runs": ("runtime.chapter_runs", "status"),
            "generation": ("runtime.generation_jobs", "status"),
            "assessment": ("runtime.assessment_jobs", "status"),
            "credits": ("runtime.assessment_admission_credits", "state"),
        }
        counts = {
            "dialogue_committed": "SELECT count(*) FROM runtime.dialogue_turns",
            "outputs": "SELECT count(*) FROM runtime.turn_outputs",
            "raw_assessment_results": "SELECT count(*) FROM runtime.assessment_results",
            "projected_assessments": "SELECT count(*) FROM runtime.turn_assessments",
            "settlements": "SELECT count(*) FROM runtime.settlements",
            "retired_delivery_rows": "SELECT count(*) FROM runtime.terminal_delivery_jobs",
            "max_member_outstanding": (
                "SELECT coalesce(max(n),0) FROM (SELECT count(*) n FROM runtime.assessm"
                "ent_admission_credits c JOIN runtime.chapter_runs r ON r.id=c.run_id W"
                "HERE c.state<>'RELEASED' GROUP BY r.user_id) q"
            ),
            "outstanding_credits": (
                "SELECT count(*) FROM runtime.assessment_admission_credits WHERE state<>'RELEASED'"
            ),
            "projection_jobs_pending": (
                "SELECT count(*) FROM runtime.assessment_projection_jobs WHERE requeste"
                "d_version>processed_version"
            ),
            "projection_version_gap": (
                "SELECT coalesce(sum(requested_version-processed_version),0) FROM runti"
                "me.assessment_projection_jobs"
            ),
            "assessment_cursor_gap": (
                "SELECT coalesce(sum(greatest(current_turn_no-assessed_through_turn,0))"
                ",0) FROM runtime.chapter_runs"
            ),
            "cursor_mismatches": (
                "SELECT count(*) FROM runtime.chapter_runs r JOIN runtime.chapter_run_a"
                "ggregate a ON a.run_id=r.id WHERE a.assessed_through_turn<>r.assessed_"
                "through_turn"
            ),
            "missing_aggregate_rows": (
                "SELECT count(*) FROM runtime.chapter_runs r WHERE NOT EXISTS (SELECT 1"
                " FROM runtime.chapter_run_aggregate a WHERE a.run_id=r.id)"
            ),
            "missing_projection_jobs": (
                "SELECT count(*) FROM runtime.chapter_runs r WHERE NOT EXISTS (SELECT 1"
                " FROM runtime.assessment_projection_jobs p WHERE p.run_id=r.id)"
            ),
            "ready_missing_segments": (
                "SELECT count(*) FROM runtime.generation_jobs WHERE status='READY' AND "
                "(committed_segments IS NULL OR jsonb_typeof(committed_segments)<>'arra"
                "y' OR committed_segments='[]'::jsonb)"
            ),
            "ready_missing_dialogue": (
                "SELECT count(*) FROM runtime.generation_jobs g LEFT JOIN runtime.dialo"
                "gue_turns d ON d.run_id=g.run_id AND d.client_message_id=g.client_mess"
                "age_id WHERE g.status='READY' AND g.turn_no>0 AND d.run_id IS NULL"
            ),
            "ready_missing_terminal": (
                "SELECT count(*) FROM runtime.generation_jobs g WHERE g.status='READY' "
                "AND NOT EXISTS (SELECT 1 FROM runtime.generation_events e WHERE e.job_"
                "id=g.job_id AND e.event_type='output_ready')"
            ),
            "assessment_done_missing_raw": (
                "SELECT count(*) FROM runtime.assessment_jobs j WHERE j.status='DONE' A"
                "ND NOT EXISTS (SELECT 1 FROM runtime.assessment_results r WHERE r.run_"
                "id=j.run_id AND r.turn_no=j.turn_no)"
            ),
            "credit_after_projection": (
                "SELECT count(*) FROM runtime.assessment_admission_credits c JOIN runti"
                "me.chapter_runs r ON r.id=c.run_id WHERE c.state<>'RELEASED' AND c.tur"
                "n_no<=r.assessed_through_turn"
            ),
            "expired_generation_leases": (
                "SELECT count(*) FROM runtime.generation_jobs WHERE status NOT IN ('REA"
                "DY','FAILED') AND lease_expires_at<clock_timestamp()"
            ),
            "expired_assessment_leases": (
                "SELECT count(*) FROM runtime.assessment_jobs WHERE status='RUNNING' AN"
                "D lease_expires_at<clock_timestamp()"
            ),
            "oldest_outstanding_credit_seconds": (
                "SELECT coalesce(max(extract(epoch FROM clock_timestamp()-created_at)),"
                "0) FROM runtime.assessment_admission_credits WHERE state<>'RELEASED'"
            ),
        }
    else:
        groups = {
            "turns": ("chat_stream_turn", "status"),
            "finalization": ("chat_run_finalization", "state"),
            "calls": ("video_chatting", "status"),
        }
        counts = {
            "history_references": (
                "SELECT count(*) FROM chatting_history WHERE chat_stream_turn_id IS NOT NULL"
            ),
            "end_intents_pending": (
                "SELECT count(*) FROM call_finalization_intent WHERE end_requested_at I"
                "S NOT NULL AND completed_at IS NULL"
            ),
            "settlements": "SELECT count(*) FROM member_stage_settlement",
            "duplicate_turn_keys": (
                "SELECT count(*) FROM (SELECT 1 FROM chat_stream_turn GROUP BY member_i"
                "d,client_message_id HAVING count(*)>1) q"
            ),
            "duplicate_history_refs": (
                "SELECT count(*) FROM (SELECT 1 FROM chatting_history WHERE chat_stream"
                "_turn_id IS NOT NULL GROUP BY chat_stream_turn_id,chat_segment_index H"
                "AVING count(*)>1) q"
            ),
            "duplicate_settlements": (
                "SELECT count(*) FROM (SELECT 1 FROM member_stage_settlement GROUP BY r"
                "un_id HAVING count(*)>1) q"
            ),
            "duplicate_end_markers": (
                "SELECT count(*) FROM (SELECT 1 FROM chatting_history WHERE message_typ"
                "e='call_end' GROUP BY video_chatting_id HAVING count(*)>1) q"
            ),
            "completed_message_missing_user_ref": (
                "SELECT count(*) FROM chat_stream_turn t WHERE status='completed' AND o"
                "peration_kind='message' AND NOT EXISTS (SELECT 1 FROM chatting_history"
                " h WHERE h.chat_stream_turn_id=t.id AND h.chat_segment_index=-1)"
            ),
            "plaintext_stream_refs": (
                "SELECT count(*) FROM chatting_history WHERE chat_stream_turn_id IS NOT"
                " NULL AND content IS NOT NULL"
            ),
            "succeeded_missing_settlement": (
                "SELECT count(*) FROM chat_run_finalization f WHERE state='succeeded' A"
                "ND (settlement IS NULL OR NOT EXISTS(SELECT 1 FROM member_stage_settle"
                "ment s WHERE s.run_id=f.run_id))"
            ),
            "completed_intent_missing_end": (
                "SELECT count(*) FROM call_finalization_intent i JOIN video_chatting c "
                "ON c.id=i.call_id WHERE i.completed_at IS NOT NULL AND (c.status<>'end"
                "ed' OR i.call_end_history_id IS NULL)"
            ),
            "expired_finalization_leases": (
                "SELECT count(*) FROM chat_run_finalization WHERE state='running' AND l"
                "ease_until<clock_timestamp()"
            ),
            "oldest_due_finalization_seconds": (
                "SELECT coalesce(max(extract(epoch FROM clock_timestamp()-available_at)"
                "),0) FROM chat_run_finalization WHERE state='pending' AND available_at"
                "<=clock_timestamp()"
            ),
        }
    result = {
        name: _rows(
            conn,
            f"SELECT {column} AS state,count(*) AS count FROM {table} "
            f"GROUP BY {column} ORDER BY {column}",
        )
        for name, (table, column) in groups.items()
    }
    result["counts"] = {name: _value(conn, query) for name, query in counts.items()}
    result["database_activity"] = _activity(conn)
    result["read_only"] = _value(conn, "SHOW transaction_read_only") == "on"
    return result


def snapshot(runtime_path=DEFAULT_RUNTIME, *, include_details=False):
    """Two finite connections, aggregate output only; no recovery or service requests.

    Each DB is internally repeatable-read; the two snapshots are NOT atomic together.
    include_details is reserved: payloads are intentionally never returned.
    """
    result = {
        "observed_at": datetime.now(UTC).isoformat(),
        "scope": "entire disposable databases",
        "cross_database_atomic": False,
    }
    for role in ("chat", "api"):
        with _connection(runtime_path, role) as conn:
            result[role] = _snapshot_db(conn, role)
    return result


def _call_scoped_opening(entry):
    """Only an explicitly rejected pre-admission opening may lack turn IDs."""
    return (
        not entry.get("client_message_id")
        and not entry.get("api_turn_id")
        and entry.get("kind") == "opening"
        and entry.get("status") == "rejected"
        and entry.get("accepted") is False
        and all(
            type(entry.get(k)) is int and entry[k] > 0
            for k in ("member_id", "character_id", "call_id")
        )
    )


def _collect(expected, runtime_path):
    members = sorted({int(e["member_id"]) for e in expected})
    run_ids = {str(e["run_id"]) for e in expected if e.get("run_id")}
    calls = sorted({int(e["call_id"]) for e in expected if e.get("call_id") is not None})
    data = {}
    with _connection(runtime_path, "api") as conn:
        data["api_turns"] = _rows(
            conn,
            "SELECT id,member_id,character_id,client_message_id,chat_svc_run_id,generati"
            "on_job_id,generation_attempt,terminal_event_id,status,operation_kind,video_"
            "chatting_id,user_message_fingerprint FROM chat_stream_turn WHERE member_id="
            "ANY(%s)",
            (members,),
        )
        by_id = {t["id"]: t for t in data["api_turns"]}
        by_client = {(t["member_id"], t["client_message_id"]): t for t in data["api_turns"]}
        for e in expected:
            turn = (
                by_id.get(e["api_turn_id"])
                if e.get("api_turn_id")
                else by_client.get((int(e["member_id"]), str(e.get("client_message_id"))))
            )
            if turn is not None:
                for field, column in (
                    ("client_message_id", "client_message_id"),
                    ("run_id", "chat_svc_run_id"),
                    ("character_id", "character_id"),
                    ("kind", "operation_kind"),
                ):
                    if not e.get(field) and turn.get(column) is not None:
                        e[field] = turn[column]
        expected_keys = {(int(e["member_id"]), str(e.get("client_message_id"))) for e in expected}
        opening_calls = {
            (e["member_id"], e["character_id"], e["call_id"])
            for e in expected
            if _call_scoped_opening(e)
        }
        scoped = [
            t
            for t in data["api_turns"]
            if (t["member_id"], t["client_message_id"]) in expected_keys
            or (
                t["operation_kind"] == "opening"
                and (t["member_id"], t["character_id"], t["video_chatting_id"]) in opening_calls
            )
        ]
        run_ids.update(t["chat_svc_run_id"] for t in scoped if t["chat_svc_run_id"])
        turn_ids = [t["id"] for t in scoped]
        data["history"] = _rows(
            conn,
            "SELECT chat_stream_turn_id,chat_segment_index,sender_type,content FROM chat"
            "ting_history WHERE chat_stream_turn_id=ANY(%s)",
            (turn_ids,),
        )
        data["calls"] = _rows(
            conn,
            "SELECT id,member_id,character_id,status,mission_cleared,ended_at FROM video"
            "_chatting WHERE id=ANY(%s)",
            (calls,),
        )
        data["intents"] = _rows(
            conn,
            "SELECT call_id,run_id,end_requested_at,completed_at,call_end_history_id FRO"
            "M call_finalization_intent WHERE call_id=ANY(%s)",
            (calls,),
        )
        data["markers"] = _rows(
            conn,
            "SELECT id,video_chatting_id,message_type FROM chatting_history WHERE video_"
            "chatting_id=ANY(%s) AND message_type='call_end'",
            (calls,),
        )
        # A rejected request can fail before an API turn exists. The exact
        # owned call's durable intent still identifies its session; do not invent
        # a client or API turn ID to make an absence look like a resolved turn.
        calls_by_id = {c["id"]: c for c in data["calls"]}
        intents_by_call = defaultdict(list)
        for intent in data["intents"]:
            intents_by_call[intent["call_id"]].append(intent)
            if intent.get("run_id"):
                run_ids.add(intent["run_id"])
        for e in expected:
            call = calls_by_id.get(e.get("call_id"))
            intents = intents_by_call[e.get("call_id")]
            if (
                call
                and call["member_id"] == e["member_id"]
                and e.get("character_id") == call["character_id"]
                and len(intents) == 1
                and intents[0].get("run_id")
                and not e.get("run_id")
            ):
                e["run_id"] = intents[0]["run_id"]
        ids = sorted(run_ids)
        data["finalizations"] = _rows(
            conn,
            "SELECT run_id,state,settlement,lease_token,lease_until FROM chat_run_finali"
            "zation WHERE run_id=ANY(%s)",
            (ids,),
        )
        data["api_settlements"] = _rows(
            conn, "SELECT run_id,outcome FROM member_stage_settlement WHERE run_id=ANY(%s)", (ids,)
        )
    queries = {
        "runs": (
            "SELECT id,user_id,status,current_turn_no,assessed_through_turn FROM ru"
            "ntime.chapter_runs WHERE id=ANY(%s)"
        ),
        "jobs": (
            "SELECT job_id,run_id,client_message_id,status,turn_no,committed_turn_n"
            "o,attempts,user_text,committed_segments FROM runtime.generation_jobs W"
            "HERE run_id=ANY(%s)"
        ),
        "dialogue": (
            "SELECT run_id,turn_no,client_message_id,user_message,character_dialogu"
            "e FROM runtime.dialogue_turns WHERE run_id=ANY(%s)"
        ),
        "outputs": (
            "SELECT job_id,run_id,turn_no,segments FROM runtime.turn_outputs WHERE run_id=ANY(%s)"
        ),
        "events": (
            "SELECT job_id,event_id,event_type,payload FROM runtime.generation_even"
            "ts WHERE run_id=ANY(%s) AND event_type IN ('output_ready','failed')"
        ),
        "assessment_jobs": (
            "SELECT run_id,turn_no,status FROM runtime.assessment_jobs WHERE run_id=ANY(%s)"
        ),
        "results": "SELECT run_id,turn_no FROM runtime.assessment_results WHERE run_id=ANY(%s)",
        "assessments": "SELECT run_id,turn_no FROM runtime.turn_assessments WHERE run_id=ANY(%s)",
        "aggregates": (
            "SELECT run_id,assessed_through_turn FROM runtime.chapter_run_aggregate"
            " WHERE run_id=ANY(%s)"
        ),
        "projections": (
            "SELECT run_id,requested_version,processed_version FROM runtime.assessm"
            "ent_projection_jobs WHERE run_id=ANY(%s)"
        ),
        "credits": (
            "SELECT run_id,turn_no,state FROM runtime.assessment_admission_credits "
            "WHERE run_id=ANY(%s)"
        ),
        "settlements": "SELECT run_id,outcome FROM runtime.settlements WHERE run_id=ANY(%s)",
    }
    with _connection(runtime_path, "chat") as conn:
        for key, query in queries.items():
            data[key] = _rows(conn, query, (sorted(run_ids),))
    return data


def _evaluate(expected, data, *, require_drained=True):
    errors, uncertain = [], []
    summary = Counter()
    indices = {}

    def fail(code, e=None):
        item = {"code": code}
        if e:
            for key in ("member_id", "run_id", "client_message_id", "call_id"):
                if e.get(key) is not None:
                    item[key] = e[key]
        errors.append(item)

    def matching(key, **fields):
        columns = tuple(fields)
        index_key = (key, columns)
        if index_key not in indices:
            index = defaultdict(list)
            for row in data.get(key, []):
                index[tuple(str(row.get(k)) for k in columns)].append(row)
            indices[index_key] = index
        return indices[index_key].get(tuple(str(fields[k]) for k in columns), [])

    def check_end(e, run_id, run):
        if e.get("end_expected"):
            summary["end_expected_entries"] += 1
            calls = matching("calls", id=e.get("call_id"))
            intents = matching("intents", call_id=e.get("call_id"))
            finalizations = matching("finalizations", run_id=run_id)
            settles = matching("settlements", run_id=run_id)
            api_settles = matching("api_settlements", run_id=run_id)
            if len(calls) != 1 or calls[0]["status"] != "ended" or calls[0]["ended_at"] is None:
                fail("CALL_END_NOT_DURABLE", e)
            if (
                len(intents) != 1
                or str(intents[0]["run_id"]) != run_id
                or intents[0]["end_requested_at"] is None
                or intents[0]["completed_at"] is None
            ):
                fail("CALL_END_INTENT_NOT_COMPLETE", e)
            markers = matching("markers", video_chatting_id=e.get("call_id"))
            if (
                len(markers) != 1
                or not intents
                or intents[0]["call_end_history_id"] != markers[0]["id"]
            ):
                fail("CALL_END_MARKER_MISSING_OR_DUPLICATE", e)
            if (
                len(finalizations) != 1
                or finalizations[0]["state"] != "succeeded"
                or not finalizations[0].get("settlement")
            ):
                fail("FINALIZATION_LEDGER_NOT_SUCCEEDED", e)
            elif finalizations[0].get("lease_token") or finalizations[0].get("lease_until"):
                fail("SUCCEEDED_FINALIZATION_RETAINS_LEASE", e)
            if len(settles) != 1 or len(api_settles) != 1:
                fail("SETTLEMENT_COUNT_NOT_ONE_IN_BOTH_DATABASES", e)
            elif settles[0]["outcome"] != api_settles[0]["outcome"]:
                fail("SETTLEMENT_OUTCOME_MISMATCH", e)
            elif calls and calls[0]["mission_cleared"] != (settles[0]["outcome"] == "PASS"):
                fail("CALL_MISSION_OUTCOME_MISMATCH", e)
            if not run or run[0]["status"] != "COMPLETED":
                fail("ENDED_CALL_CHAT_RUN_NOT_COMPLETED", e)

    if not expected:
        uncertain.append({"code": "NO_EXPECTED_OPERATIONS_FOR_CORRECTNESS_PROOF"})

    # A final database snapshot cannot prove permanent absence for a rejected
    # request when this inventory explicitly records a later successful retry.
    # Only exact call groups with a complete request sequence can replace that
    # absence assertion with the successful retry's full canonical proof below.
    opening_groups = defaultdict(list)
    for index, entry in enumerate(expected):
        if entry.get("kind") == "opening" and all(
            type(entry.get(k)) is int and entry[k] > 0
            for k in ("member_id", "character_id", "call_id")
        ):
            opening_groups[(entry["member_id"], entry["character_id"], entry["call_id"])].append(
                (index, entry)
            )
    retried_rejections = set()
    for group in opening_groups.values():
        successes = [(i, e) for i, e in group if e.get("status") == "committed"]
        prior_rejections = [
            (i, e)
            for i, e in group
            if e.get("status") == "rejected"
            and e.get("accepted") is False
            and any(later > i for later, _ in successes)
        ]
        if not prior_rejections:
            continue
        anchor = successes[0][1]
        sequence = [e.get("opening_request_attempt") for _, e in group]
        if any(type(n) is not int for n in sequence) or sequence != list(range(1, len(group) + 1)):
            uncertain.append(
                {
                    "code": "OPENING_RETRY_SEQUENCE_UNVERIFIABLE",
                    "member_id": anchor["member_id"],
                    "call_id": anchor["call_id"],
                }
            )
            continue
        if any(
            len({str(e[field]) for _, e in group if e.get(field) is not None}) > 1
            for field in ("run_id", "api_turn_id", "client_message_id", "generation_job_id")
        ):
            fail("OPENING_RETRY_IDENTITY_CONFLICT", anchor)
            continue
        run_id = str(anchor.get("run_id") or "")
        calls = matching("calls", id=anchor["call_id"])
        intents = matching("intents", call_id=anchor["call_id"])
        runs = matching("runs", id=run_id)
        if (
            len(calls) != 1
            or calls[0]["member_id"] != anchor["member_id"]
            or calls[0]["character_id"] != anchor["character_id"]
            or len(intents) != 1
            or not run_id
            or str(intents[0].get("run_id")) != run_id
            or len(runs) != 1
            or str(runs[0]["user_id"]) != str(anchor["member_id"])
        ):
            uncertain.append(
                {
                    "code": "OPENING_RETRY_CALL_IDENTITY_UNVERIFIABLE",
                    "member_id": anchor["member_id"],
                    "call_id": anchor["call_id"],
                }
            )
            continue
        opening_jobs = matching("jobs", run_id=run_id, turn_no=0)
        opening_turns = [
            t
            for t in data.get("api_turns", [])
            if t["operation_kind"] == "opening"
            and (
                str(t.get("chat_svc_run_id")) == run_id
                or (
                    t["member_id"] == anchor["member_id"]
                    and t.get("video_chatting_id") == anchor["call_id"]
                )
            )
        ]
        if len(opening_jobs) != 1 or len(opening_turns) != 1:
            fail("OPENING_RETRY_CANONICAL_CARDINALITY_INVALID", anchor)
            continue
        retried_rejections.update(i for i, _ in prior_rejections)
        summary["opening_retry_groups_identified"] += 1

    checked = set()
    for expected_index, e in enumerate(expected):
        call_scoped = _call_scoped_opening(e)
        client_id = e.get("client_message_id")
        key = (
            ("opening_call", int(e["member_id"]), e["call_id"])
            if call_scoped
            else ("turn", int(e["member_id"]), str(client_id or e.get("api_turn_id")))
        )
        api = (
            matching("api_turns", member_id=e["member_id"], client_message_id=client_id)
            if client_id
            else []
        )
        run_id = str(e.get("run_id") or (api[0].get("chat_svc_run_id") if api else "") or "")
        run = matching("runs", id=run_id)
        if call_scoped:
            calls = matching("calls", id=e["call_id"])
            intents = matching("intents", call_id=e["call_id"])
            if (
                len(calls) != 1
                or calls[0]["member_id"] != e["member_id"]
                or calls[0]["character_id"] != e["character_id"]
                or len(intents) != 1
                or not run_id
                or str(intents[0].get("run_id")) != run_id
                or len(run) != 1
                or str(run[0]["user_id"]) != str(e["member_id"])
            ):
                uncertain.append(
                    {
                        "code": "PRE_ADMISSION_OPENING_CALL_IDENTITY_UNVERIFIABLE",
                        "member_id": e["member_id"],
                        "call_id": e["call_id"],
                    }
                )
            api = [
                t
                for t in data.get("api_turns", [])
                if t["operation_kind"] == "opening"
                and (
                    str(t.get("chat_svc_run_id")) == run_id
                    or (
                        t["member_id"] == e["member_id"]
                        and t.get("video_chatting_id") == e["call_id"]
                    )
                )
            ]
            jobs = matching("jobs", run_id=run_id, turn_no=0)
        else:
            jobs = matching("jobs", run_id=run_id, client_message_id=client_id)
        # Rejected requests still owe the same end/settlement proof. A duplicate
        # entry can add end_expected even when an earlier entry did not have it.
        check_end(e, run_id, run)
        status = e.get("status", "committed")
        if status == "committed":
            for field in ("api_turn_id", "generation_job_id", "turn_no", "http_segments"):
                if e.get(field) is None:
                    fail("COMMITTED_HTTP_EVIDENCE_MISSING_" + field.upper(), e)
        if expected_index in retried_rejections:
            # The successful retry below counts the one logical opening. Keep
            # these original failed attempts separate from rejected groups.
            summary["rejected_opening_attempts_with_proven_retry"] += 1
            # Do not put the failed attempt in checked: the first committed
            # retry must execute every canonical/history check, not replay-only
            # checks. The immutable HTTP failure remains in the request gate.
            continue
        if key in checked:
            summary["duplicate_expected_entries"] += 1
            # Every successful HTTP replay needs its own wire proof, even though
            # durable row cardinality and drain checks are once per operation.
            if status == "committed":
                if len(api) != 1 or api[0]["id"] != e.get("api_turn_id"):
                    fail("REPLAY_HTTP_API_TURN_ID_MISMATCH", e)
                if len(jobs) != 1:
                    fail("REPLAY_HTTP_CANONICAL_JOB_MISSING", e)
                else:
                    job = jobs[0]
                    if (
                        e.get("generation_job_id") != job["job_id"]
                        or e.get("turn_no") != job["turn_no"]
                        or (
                            e.get("generation_attempt") is not None
                            and e["generation_attempt"] != job["attempts"]
                        )
                    ):
                        fail("REPLAY_HTTP_GENERATION_IDENTITY_MISMATCH", e)
                    wire = e.get("http_segments")
                    canonical = job.get("committed_segments")
                    if (
                        not isinstance(wire, list)
                        or not wire
                        or any(
                            not isinstance(s, dict)
                            or not isinstance(s.get("text"), str)
                            or not s["text"].strip()
                            for s in wire
                        )
                        or not isinstance(canonical, list)
                        or [s["text"] for s in wire] != [s.get("text") for s in canonical]
                    ):
                        fail("REPLAY_HTTP_SEGMENT_TEXT_MISMATCH", e)
                    latest = sorted(
                        matching("events", job_id=job["job_id"]), key=lambda r: r["event_id"]
                    )
                    if e.get("terminal_event_id") is not None and (
                        not latest or str(e["terminal_event_id"]) != str(latest[-1]["event_id"])
                    ):
                        fail("REPLAY_HTTP_TERMINAL_EVENT_ID_MISMATCH", e)
            continue
        checked.add(key)
        summary["expected_unique"] += 1
        if status == "disconnected" and "accepted" not in e:
            uncertain.append(
                {
                    "code": "DISCONNECTED_ACCEPTANCE_UNSPECIFIED",
                    "member_id": e["member_id"],
                    "client_message_id": e["client_message_id"],
                }
            )
            continue
        if status == "rejected" or (status == "disconnected" and e.get("accepted") is False):
            summary["expected_rejected"] += 1
            rejected_dialogue = (
                matching("dialogue", run_id=run_id, turn_no=0)
                if call_scoped
                else matching("dialogue", run_id=run_id, client_message_id=client_id)
            )
            if jobs or rejected_dialogue:
                fail("REJECTED_MESSAGE_HAS_GENERATION_OR_DIALOGUE", e)
            if api and any(t["status"] == "completed" for t in api):
                fail("REJECTED_MESSAGE_COMPLETED_IN_API", e)
            if (
                call_scoped
                and require_drained
                and any(t["status"] in {"pending", "streaming"} for t in api)
            ):
                fail("REJECTED_OPENING_API_REFERENCE_UNFINISHED", e)
            continue
        summary["expected_accepted"] += 1
        if len(api) != 1:
            fail("API_TURN_COUNT_NOT_ONE", e)
        if len(jobs) != 1:
            fail("GENERATION_JOB_COUNT_NOT_ONE", e)
            continue
        job = jobs[0]
        if e.get("generation_job_id") is not None and e["generation_job_id"] != job["job_id"]:
            fail("HTTP_GENERATION_JOB_ID_MISMATCH", e)
        if e.get("turn_no") is not None and e["turn_no"] != job["turn_no"]:
            fail("HTTP_TURN_NUMBER_MISMATCH", e)
        if e.get("generation_attempt") is not None and e["generation_attempt"] != job["attempts"]:
            fail("HTTP_GENERATION_ATTEMPT_MISMATCH", e)
        if api:
            turn = api[0]
            if e.get("api_turn_id") and turn["id"] != e["api_turn_id"]:
                fail("API_TURN_ID_MISMATCH", e)
            if str(turn.get("chat_svc_run_id")) != run_id:
                fail("API_RUN_BINDING_MISMATCH", e)
            if e.get("character_id") is not None and turn["character_id"] != e["character_id"]:
                fail("API_CHARACTER_MISMATCH", e)
            if e.get("call_id") is not None and turn.get("video_chatting_id") != e["call_id"]:
                fail("API_CALL_BINDING_MISMATCH", e)
            if turn.get("operation_kind") != e.get("kind", "message"):
                fail("API_OPERATION_MISMATCH", e)
        run = matching("runs", id=run_id)
        if len(run) != 1 or str(run[0]["user_id"]) != str(e["member_id"]):
            fail("CHAT_RUN_OWNER_MISMATCH", e)
        failed_allowed = job["status"] == "FAILED" and e.get("allow_failed") is True
        if job["status"] != "READY" and not failed_allowed:
            fail("ACCEPTED_GENERATION_NOT_READY", e)
        terminals = sorted(matching("events", job_id=job["job_id"]), key=lambda r: r["event_id"])
        latest = terminals[-1] if terminals else None
        event_type = "failed" if failed_allowed else "output_ready"
        if latest is None or latest["event_type"] != event_type:
            fail("GENERATION_TERMINAL_MISSING_OR_WRONG", e)
        elif int(latest.get("payload", {}).get("attempt", job["attempts"])) != job["attempts"]:
            fail("GENERATION_TERMINAL_ATTEMPT_MISMATCH", e)
        if e.get("terminal_event_id") is not None and (
            latest is None or str(e["terminal_event_id"]) != str(latest["event_id"])
        ):
            fail("HTTP_TERMINAL_EVENT_ID_MISMATCH", e)
        terminal_counts = Counter(
            (r["event_type"], r.get("payload", {}).get("attempt", job["attempts"]))
            for r in terminals
        )
        if any(n > 1 for n in terminal_counts.values()):
            fail("DUPLICATE_TERMINAL_EVENT_FOR_ATTEMPT", e)
        if api:
            turn = api[0]
            if turn["status"] != ("failed" if failed_allowed else "completed"):
                fail("API_TERMINAL_NOT_RECONCILED", e)
            if (
                turn.get("generation_job_id") != job["job_id"]
                or turn.get("generation_attempt") != job["attempts"]
                or latest is None
                or turn.get("terminal_event_id") != latest["event_id"]
            ):
                fail("API_GENERATION_TERMINAL_IDENTITY_MISMATCH", e)
        dialogue = matching("dialogue", run_id=run_id, client_message_id=e["client_message_id"])
        opening = e.get("kind", "message") == "opening"
        outputs = matching("outputs", job_id=job["job_id"])
        segments = job.get("committed_segments")
        if not failed_allowed:
            if (
                not isinstance(segments, list)
                or not segments
                or any(
                    not isinstance(s, dict)
                    or not isinstance(s.get("text"), str)
                    or not s["text"].strip()
                    for s in segments
                )
            ):
                fail("COMMITTED_SEGMENTS_INVALID", e)
                segments = []
            # Current inline commits store output in generation_jobs, not the
            # legacy presentation turn_outputs table. If legacy rows exist they
            # still must agree, but their absence is not data loss.
            if len(outputs) > 1 or (outputs and outputs[0]["segments"] != segments):
                fail("LEGACY_OUTPUT_DISAGREES_WITH_COMMITTED_SEGMENTS", e)
            if latest and latest.get("payload", {}).get("segments") != segments:
                fail("TERMINAL_SEGMENTS_DISAGREE_WITH_COMMIT", e)
            http_segments = e.get("http_segments")
            if http_segments is not None:
                if (
                    not isinstance(http_segments, list)
                    or not http_segments
                    or any(
                        not isinstance(s, dict)
                        or not isinstance(s.get("text"), str)
                        or not s["text"].strip()
                        for s in http_segments
                    )
                ):
                    fail("HTTP_SEGMENTS_INVALID", e)
                elif [s["text"] for s in http_segments] != [s["text"] for s in segments]:
                    fail("HTTP_SEGMENT_TEXT_DISAGREES_WITH_COMMIT", e)
            if not opening:
                if len(dialogue) != 1 or not dialogue[0].get("character_dialogue", "").strip():
                    fail("COMMITTED_DIALOGUE_COUNT_OR_TEXT_INVALID", e)
                else:
                    d = dialogue[0]
                    if (
                        d["turn_no"] != job["committed_turn_no"]
                        or d["user_message"] != job["user_text"]
                    ):
                        fail("COMMITTED_DIALOGUE_IDENTITY_MISMATCH", e)
                    if outputs and (
                        outputs[0]["run_id"] != run_id or outputs[0]["turn_no"] != d["turn_no"]
                    ):
                        fail("TURN_OUTPUT_IDENTITY_MISMATCH", e)
                    if " ".join(d["character_dialogue"].split()) != " ".join(
                        " ".join(s["text"] for s in segments).split()
                    ):
                        fail("DIALOGUE_TEXT_DISAGREES_WITH_COMMITTED_SEGMENTS", e)
                    if e.get("user_message") is not None and d["user_message"] != e["user_message"]:
                        fail("EXPECTED_USER_MESSAGE_MISMATCH", e)
                    if api and api[0].get("user_message_fingerprint"):
                        fingerprint = hashlib.sha256(
                            " ".join(d["user_message"].split()).encode()
                        ).hexdigest()
                        if fingerprint != api[0]["user_message_fingerprint"]:
                            fail("API_REQUEST_FINGERPRINT_MISMATCH", e)
            if api:
                refs = matching("history", chat_stream_turn_id=api[0]["id"])
                segment_indices = [r["chat_segment_index"] for r in refs]
                want = list(range(len(segments))) + ([] if opening else [-1])
                skip_opening = (
                    opening and e.get("allow_opening_history_skipped") is True and not refs
                )
                if not skip_opening and sorted(segment_indices) != sorted(want):
                    fail("API_HISTORY_REFERENCE_GAP_OR_DUPLICATE", e)
                for ref in refs:
                    if ref["content"] is not None or ref["sender_type"] != (
                        "user" if ref["chat_segment_index"] == -1 else "character"
                    ):
                        fail("API_HISTORY_REFERENCE_INVALID", e)
        if (
            require_drained
            and not opening
            and not failed_allowed
            and e.get("assessment_expected", True)
        ):
            turn_no = job["committed_turn_no"]
            for table in ("assessment_jobs", "results", "assessments"):
                rows = matching(table, run_id=run_id, turn_no=turn_no)
                if len(rows) != 1 or (table == "assessment_jobs" and rows[0]["status"] != "DONE"):
                    fail(f"{table.upper()}_NOT_COMPLETE", e)
            if not run or run[0]["assessed_through_turn"] < (turn_no or 0):
                fail("ASSESSMENT_CURSOR_BEHIND_COMMITTED_TURN", e)
            if len(matching("credits", run_id=run_id, turn_no=turn_no)) != 1:
                fail("ASSESSMENT_CREDIT_RECORD_MISSING", e)
        if failed_allowed:
            # Failure after TEXT_COMMITTED can legitimately retain durable text;
            # failure before commit must not manufacture dialogue/history.
            if job.get("committed_turn_no") is None and dialogue:
                fail("FAILED_UNCOMMITTED_JOB_HAS_DIALOGUE", e)
            if api and matching("history", chat_stream_turn_id=api[0]["id"]):
                fail("FAILED_JOB_HAS_SUCCESS_HISTORY_REFERENCES", e)
    if require_drained:
        for row in data.get("credits", []):
            if row["state"] != "RELEASED":
                fail("OUTSTANDING_ASSESSMENT_CREDIT", {"run_id": row["run_id"]})
        for row in data.get("projections", []):
            if row["requested_version"] != row["processed_version"]:
                fail("PROJECTION_VERSION_GAP", {"run_id": row["run_id"]})
        for row in data.get("runs", []):
            aggregates = matching("aggregates", run_id=row["id"])
            if len(aggregates) != 1:
                fail("RUN_AGGREGATE_ROW_MISSING_OR_DUPLICATE", {"run_id": row["id"]})
            elif aggregates[0]["assessed_through_turn"] != row["assessed_through_turn"]:
                fail("RUN_AGGREGATE_CURSOR_MISMATCH", {"run_id": row["id"]})
            if len(matching("projections", run_id=row["id"])) != 1:
                fail("RUN_PROJECTION_JOB_MISSING_OR_DUPLICATE", {"run_id": row["id"]})
        for row in data.get("finalizations", []):
            if row["state"] in {"pending", "running"}:
                fail("FINALIZATION_UNFINISHED", {"run_id": row["run_id"]})
        for row in data.get("jobs", []):
            if row["status"] not in {"READY", "FAILED"}:
                fail("GENERATION_UNFINISHED", {"run_id": row["run_id"]})
        for row in data.get("assessment_jobs", []):
            if row["status"] != "DONE":
                fail("ASSESSMENT_UNFINISHED", {"run_id": row["run_id"]})
    owners = {r["id"]: str(r["user_id"]) for r in data.get("runs", [])}
    expected_keys = {(str(e["member_id"]), str(e.get("client_message_id"))) for e in expected}
    unlisted = sum(
        1
        for j in data.get("jobs", [])
        if j["turn_no"] > 0
        and (owners.get(j["run_id"]), j["client_message_id"]) not in expected_keys
    )
    summary["unlisted_message_jobs_in_scoped_runs"] = unlisted
    if unlisted:
        fail("EXPECTED_INVENTORY_DOES_NOT_COVER_SCOPED_GENERATIONS")
    return {
        "ok": not errors and not uncertain,
        "summary": dict(summary),
        "error_count": len(errors),
        "errors": errors[:100],
        "error_counts": dict(Counter(e["code"] for e in errors)),
        "unverifiable_count": len(uncertain),
        "unverifiable": uncertain[:100],
        "require_drained": require_drained,
    }


def audit_expected(expected, runtime_path=DEFAULT_RUNTIME, *, require_drained=True):
    """Cross-check root's synthetic operation inventory; never mutates/reconciles.

    Required: member_id and either client_message_id or api_turn_id. A rejected,
    unaccepted opening may instead supply member_id/character_id/call_id; its
    exact durable call binding scopes absence checks, without synthesizing IDs.
    Opening IDs and run_id are enriched from API metadata when api_turn_id is supplied.
    A rejected opening followed by success needs an explicit contiguous
    opening_request_attempt sequence for the same owned member/character/call;
    otherwise final absence remains required. Request failures are never erased.
    Recommended: run_id, character_id,
    call_id, kind=message|opening, status=committed|rejected|disconnected.
    disconnected requires accepted=True/False; accepted True requires READY unless
    allow_failed=True. end_expected=True checks end/settlement on both services.
    Set assessment_expected=False only for explicitly identified FREE_CHAT turns.
    Root must trigger public reconciliation before requiring API references after
    a disconnect. Supply all operations for scoped runs for complete coverage.
    """
    expected = [dict(e) for e in expected]
    for e in expected:
        if "member_id" not in e or not (
            e.get("client_message_id") or e.get("api_turn_id") or _call_scoped_opening(e)
        ):
            raise AuditError("expected_requires_member_and_client_or_api_turn_id")
        if e.get("status", "committed") not in {"committed", "rejected", "disconnected"}:
            raise AuditError("invalid_expected_status")
        for key in ("run_id", "client_message_id", "api_turn_id"):
            if e.get(key) is not None and not re.fullmatch(r"[A-Za-z0-9_.:/-]{1,160}", str(e[key])):
                raise AuditError("non_synthetic_or_unsafe_identifier")
    data = _collect(expected, runtime_path)
    result = _evaluate(expected, data, require_drained=require_drained)
    result["observed_at"] = datetime.now(UTC).isoformat()
    result["cross_database_atomic"] = False
    result["assessment_job_keys"] = [
        {"run_id": row["run_id"], "turn_no": row["turn_no"]}
        for row in data.get("assessment_jobs", [])
        if row["status"] == "DONE"
    ]
    result["enriched"] = [
        {
            k: e[k]
            for k in ("member_id", "client_message_id", "api_turn_id", "run_id", "kind", "call_id")
            if k in e
        }
        for e in expected
    ]
    return result


def _evaluate_histories(histories, stored, jobs, existing, ordered=None):
    from scripts.capacity.final_history import final_page_errors

    errors = []
    counts = Counter()
    by_id = {r["id"]: r for r in stored}
    by_job = {r["job_id"]: r for r in jobs}

    def fail(code, page, item=None):
        row = {"code": code, "page": page}
        if isinstance(item, dict) and isinstance(item.get("id"), int):
            row["history_id"] = item["id"]
        errors.append(row)

    if not histories:
        fail("NO_HISTORY_RESPONSES_FOR_PROOF", -1)
    for page_no, page in enumerate(histories):
        counts["pages"] += 1
        messages = page.get("messages")
        if not isinstance(messages, list):
            fail("HISTORY_MESSAGES_NOT_ARRAY", page_no)
            continue
        owner = (int(page["member_id"]), int(page["character_id"]))
        for code in final_page_errors(page, None if ordered is None else ordered.get(owner, [])):
            fail(code, page_no)
        counts[
            "final_pages"
            if page.get("operation") == "final_history"
            else "inflight_or_legacy_pages"
        ] += 1
        if not messages and existing.get(owner, 0):
            fail("EMPTY_HISTORY_WITH_STORED_ROWS", page_no)
        seen = set()
        for item in messages:
            counts["items"] += 1
            if (
                not isinstance(item, dict)
                or not {"id", "role", "content", "call_id", "message_type"} <= item.keys()
                or isinstance(item.get("id"), bool)
                or not isinstance(item.get("id"), int)
            ):
                fail("HISTORY_ITEM_SHAPE_INVALID", page_no, item)
                continue
            if item["id"] in seen:
                fail("DUPLICATE_HISTORY_ID_IN_PAGE", page_no, item)
            seen.add(item["id"])
            row = by_id.get(item["id"])
            if row is None:
                fail("HISTORY_ID_NOT_FOUND", page_no, item)
                continue
            if (row["member_id"], row["character_id"]) != owner:
                fail("HISTORY_OWNER_MISMATCH", page_no, item)
            for field, column in (
                ("role", "sender_type"),
                ("call_id", "video_chatting_id"),
                ("message_type", "message_type"),
            ):
                if item[field] != row[column]:
                    fail("HISTORY_" + field.upper() + "_MISMATCH", page_no, item)
            canonical = row["content"]
            if row.get("chat_stream_turn_id") is not None:
                job = by_job.get(row.get("generation_job_id"))
                if (
                    job is None
                    or job["status"] != "READY"
                    or job["run_id"] != row.get("chat_svc_run_id")
                    or str(job["user_id"]) != str(owner[0])
                    or job["client_message_id"] != row.get("client_message_id")
                    or row.get("turn_member_id") != owner[0]
                    or row.get("turn_character_id") != owner[1]
                ):
                    fail("HISTORY_CANONICAL_JOB_BINDING_INVALID", page_no, item)
                    continue
                index = row["chat_segment_index"]
                if index == -1:
                    canonical = job["user_text"]
                elif (
                    not isinstance(index, int)
                    or index < 0
                    or not isinstance(job.get("committed_segments"), list)
                    or index >= len(job["committed_segments"])
                ):
                    fail("HISTORY_CANONICAL_SEGMENT_MISSING", page_no, item)
                    continue
                else:
                    canonical = job["committed_segments"][index].get("text")
                if not isinstance(canonical, str) or not canonical.strip():
                    fail("HISTORY_CANONICAL_TEXT_INVALID", page_no, item)
            if item["content"] != canonical:
                fail("HISTORY_HTTP_TEXT_MISMATCH", page_no, item)
    return {
        "ok": not errors,
        "summary": dict(counts),
        "error_count": len(errors),
        "errors": errors[:100],
        "error_counts": dict(Counter(e["code"] for e in errors)),
    }


def audit_history_responses(histories, runtime_path=DEFAULT_RUNTIME):
    """Validate item content and exact cursor-aware pages after observed quiescence.

    Input: [{member_id, character_id, messages: [public MessageItem, ...]}].
    Call after the expected messages exist and public recovery has completed.
    No transcript text is returned; only synthetic IDs and aggregate failures.
    """
    histories = list(histories)
    if any(
        not isinstance(p, dict) or "member_id" not in p or "character_id" not in p
        for p in histories
    ):
        raise AuditError("history_requires_member_and_character")
    members = sorted({int(p["member_id"]) for p in histories})
    characters = sorted({int(p["character_id"]) for p in histories})
    ids = sorted(
        {
            m["id"]
            for p in histories
            if isinstance(p.get("messages"), list)
            for m in p["messages"]
            if isinstance(m, dict)
            and isinstance(m.get("id"), int)
            and not isinstance(m["id"], bool)
        }
    )
    with _connection(runtime_path, "api") as conn:
        existing_rows = _rows(
            conn,
            """SELECT r.member_id,r.character_id,count(*) AS count
            FROM chatting_history h JOIN chatting_room r ON r.id=h.chatting_room_id
            WHERE r.member_id=ANY(%s) AND r.character_id=ANY(%s)
            GROUP BY r.member_id,r.character_id""",
            (members, characters),
        )
        ordered_rows = _rows(
            conn,
            """SELECT h.id,r.member_id,r.character_id,
            coalesce(h.occurred_at,h.created_at) AS logical_time
            FROM chatting_history h JOIN chatting_room r ON r.id=h.chatting_room_id
            WHERE r.member_id=ANY(%s) AND r.character_id=ANY(%s)""",
            (members, characters),
        )
        stored = _rows(
            conn,
            """SELECT h.id,h.content,h.sender_type,h.message_type,
            h.video_chatting_id,h.chat_stream_turn_id,h.chat_segment_index,
            r.member_id,r.character_id,t.chat_svc_run_id,t.generation_job_id,
            t.client_message_id,t.member_id AS turn_member_id,
            t.character_id AS turn_character_id
            FROM chatting_history h JOIN chatting_room r ON r.id=h.chatting_room_id
            LEFT JOIN chat_stream_turn t ON t.id=h.chat_stream_turn_id
            WHERE h.id=ANY(%s)""",
            (ids,),
        )
    job_ids = sorted({r["generation_job_id"] for r in stored if r.get("generation_job_id")})
    with _connection(runtime_path, "chat") as conn:
        jobs = _rows(
            conn,
            """SELECT g.job_id,g.run_id,g.client_message_id,g.status,
            g.user_text,g.committed_segments,r.user_id
            FROM runtime.generation_jobs g JOIN runtime.chapter_runs r ON r.id=g.run_id
            WHERE g.job_id=ANY(%s)""",
            (job_ids,),
        )
    existing = {(r["member_id"], r["character_id"]): r["count"] for r in existing_rows}
    ordered = defaultdict(list)
    for row in ordered_rows:
        ordered[(row["member_id"], row["character_id"])].append(row)
    result = _evaluate_histories(histories, stored, jobs, existing, ordered)
    result.update(observed_at=datetime.now(UTC).isoformat(), cross_database_atomic=False)
    return result


def _history_self_test():
    page = {
        "member_id": 101,
        "character_id": 1,
        "messages": [
            {
                "id": 1,
                "role": "character",
                "content": "reply",
                "call_id": 1,
                "message_type": "text",
            },
            {"id": 2, "role": "system", "content": None, "call_id": 1, "message_type": "call_end"},
        ],
    }
    stored = [
        {
            "id": 1,
            "member_id": 101,
            "character_id": 1,
            "content": None,
            "sender_type": "character",
            "message_type": "text",
            "video_chatting_id": 1,
            "chat_stream_turn_id": "synthetic-turn",
            "chat_segment_index": 0,
            "generation_job_id": "synthetic-job",
            "chat_svc_run_id": "synthetic-run",
            "client_message_id": "synthetic-message",
            "turn_member_id": 101,
            "turn_character_id": 1,
        },
        {
            "id": 2,
            "member_id": 101,
            "character_id": 1,
            "content": None,
            "sender_type": "system",
            "message_type": "call_end",
            "video_chatting_id": 1,
            "chat_stream_turn_id": None,
        },
    ]
    jobs = [
        {
            "job_id": "synthetic-job",
            "run_id": "synthetic-run",
            "user_id": "101",
            "client_message_id": "synthetic-message",
            "status": "READY",
            "user_text": "hello",
            "committed_segments": [{"text": "reply"}],
        }
    ]
    existing = {(101, 1): 2}
    assert _evaluate_histories([page], stored, jobs, existing)["ok"]
    assert _evaluate_histories([dict(page, messages=page["messages"][:1])], stored, jobs, existing)[
        "ok"
    ]
    changes = [
        lambda p: p["messages"][0].update(content="wrong"),
        lambda p: p["messages"][0].update(role="user"),
        lambda p: p["messages"][0].update(call_id=2),
        lambda p: p["messages"].append(dict(p["messages"][0])),
        lambda p: p["messages"].clear(),
        lambda p: p.update(member_id=102),
        lambda p: p["messages"][1].update(content="wrong marker"),
    ]
    for mutate in changes:
        changed = copy.deepcopy(page)
        mutate(changed)
        assert not _evaluate_histories([changed], stored, jobs, existing)["ok"]
    return 9


def _self_test():
    expected = [
        {
            "member_id": 101,
            "character_id": 1,
            "run_id": "synthetic-run",
            "client_message_id": "synthetic-message",
            "kind": "message",
            "api_turn_id": "synthetic-turn",
            "generation_job_id": "synthetic-job",
            "turn_no": 1,
            "http_segments": [{"text": "reply"}],
            "status": "committed",
            "call_id": 1,
            "end_expected": True,
        }
    ]
    data = {
        "runs": [
            {
                "id": "synthetic-run",
                "user_id": "101",
                "status": "COMPLETED",
                "current_turn_no": 1,
                "assessed_through_turn": 1,
            }
        ],
        "jobs": [
            {
                "job_id": "synthetic-job",
                "run_id": "synthetic-run",
                "client_message_id": "synthetic-message",
                "status": "READY",
                "turn_no": 1,
                "committed_turn_no": 1,
                "attempts": 1,
                "user_text": "hello",
                "committed_segments": [{"text": "reply"}],
            }
        ],
        "dialogue": [
            {
                "run_id": "synthetic-run",
                "turn_no": 1,
                "client_message_id": "synthetic-message",
                "user_message": "hello",
                "character_dialogue": "reply",
            }
        ],
        "outputs": [
            {
                "job_id": "synthetic-job",
                "run_id": "synthetic-run",
                "turn_no": 1,
                "segments": [{"text": "reply"}],
            }
        ],
        "events": [
            {
                "job_id": "synthetic-job",
                "event_id": 7,
                "event_type": "output_ready",
                "payload": {"attempt": 1, "segments": [{"text": "reply"}]},
            }
        ],
        "assessment_jobs": [{"run_id": "synthetic-run", "turn_no": 1, "status": "DONE"}],
        "results": [{"run_id": "synthetic-run", "turn_no": 1}],
        "assessments": [{"run_id": "synthetic-run", "turn_no": 1}],
        "aggregates": [{"run_id": "synthetic-run", "assessed_through_turn": 1}],
        "projections": [
            {"run_id": "synthetic-run", "requested_version": 1, "processed_version": 1}
        ],
        "credits": [{"run_id": "synthetic-run", "turn_no": 1, "state": "RELEASED"}],
        "settlements": [{"run_id": "synthetic-run", "outcome": "PASS"}],
        "api_turns": [
            {
                "id": "synthetic-turn",
                "member_id": 101,
                "character_id": 1,
                "client_message_id": "synthetic-message",
                "chat_svc_run_id": "synthetic-run",
                "generation_job_id": "synthetic-job",
                "generation_attempt": 1,
                "terminal_event_id": 7,
                "status": "completed",
                "operation_kind": "message",
                "video_chatting_id": 1,
            }
        ],
        "history": [
            {
                "chat_stream_turn_id": "synthetic-turn",
                "chat_segment_index": -1,
                "sender_type": "user",
                "content": None,
            },
            {
                "chat_stream_turn_id": "synthetic-turn",
                "chat_segment_index": 0,
                "sender_type": "character",
                "content": None,
            },
        ],
        "calls": [
            {
                "id": 1,
                "member_id": 101,
                "character_id": 1,
                "status": "ended",
                "mission_cleared": True,
                "ended_at": "synthetic-time",
            }
        ],
        "intents": [
            {
                "call_id": 1,
                "run_id": "synthetic-run",
                "end_requested_at": "synthetic-time",
                "completed_at": "synthetic-time",
                "call_end_history_id": 11,
            }
        ],
        "markers": [{"id": 11, "video_chatting_id": 1, "message_type": "call_end"}],
        "finalizations": [
            {
                "run_id": "synthetic-run",
                "state": "succeeded",
                "settlement": {"passed": True},
                "lease_token": None,
                "lease_until": None,
            }
        ],
        "api_settlements": [{"run_id": "synthetic-run", "outcome": "PASS"}],
    }
    assert _evaluate(expected, data)["ok"], "valid committed end should pass"
    mutations = [
        ("lost dialogue", lambda d: d["dialogue"].clear()),
        ("duplicate history", lambda d: d["history"].append(dict(d["history"][0]))),
        ("unreleased credit", lambda d: d["credits"][0].update(state="ASSESSMENT")),
        ("unprocessed projection", lambda d: d["projections"][0].update(processed_version=0)),
        ("missing API terminal", lambda d: d["api_turns"][0].update(status="pending")),
        ("wrong run binding", lambda d: d["api_turns"][0].update(chat_svc_run_id="wrong")),
        ("missing end marker", lambda d: d["markers"].clear()),
        ("lost assessment", lambda d: d["assessment_jobs"].clear()),
        ("missing aggregate cursor", lambda d: d["aggregates"].clear()),
        ("missing projection job", lambda d: d["projections"].clear()),
    ]
    for label, mutate in mutations:
        altered = copy.deepcopy(data)
        mutate(altered)
        assert not _evaluate(expected, altered)["ok"], f"audit missed: {label}"
    for field in ("api_turn_id", "generation_job_id", "turn_no", "http_segments"):
        missing = copy.deepcopy(expected)
        missing[0].pop(field)
        assert not _evaluate(missing, data)["ok"], f"audit missed absent HTTP {field}"
    wrong_http = [dict(expected[0], http_segments=[{"text": "wrong reply"}])]
    assert not _evaluate(wrong_http, data)["ok"], "audit missed wrong HTTP text"
    assert not _evaluate(expected + wrong_http, data)["ok"], "audit missed wrong HTTP replay text"
    uncertain = [dict(expected[0], status="disconnected", end_expected=False)]
    assert not _evaluate(uncertain, data)["ok"], "unknown acceptance must not pass"
    current_inline = copy.deepcopy(data)
    current_inline["outputs"].clear()
    assert _evaluate(expected, current_inline)["ok"], (
        "current inline does not create legacy turn_outputs"
    )
    authored = copy.deepcopy(current_inline)
    authored["runs"][0].update(current_turn_no=0, assessed_through_turn=0)
    authored["aggregates"][0]["assessed_through_turn"] = 0
    authored["jobs"][0].update(turn_no=0, committed_turn_no=0)
    authored["api_turns"][0]["operation_kind"] = "opening"
    authored["projections"][0].update(requested_version=0, processed_version=0)
    for key in ("dialogue", "assessment_jobs", "results", "assessments", "credits"):
        authored[key].clear()
    authored["history"] = [r for r in authored["history"] if r["chat_segment_index"] >= 0]
    opening_expected = [
        dict(expected[0], kind="opening", turn_no=0, accepted=False, end_expected=False)
    ]
    assert _evaluate(opening_expected, authored)["ok"], (
        "authored output_ready does not require accepted frame"
    )
    print(json.dumps({"self_test": "passed", "cases": 20 + _history_self_test()}))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runtime", type=Path, default=DEFAULT_RUNTIME)
    parser.add_argument("--expected", type=Path)
    parser.add_argument(
        "--in-flight", action="store_true", help="skip drain assertions; not final qualification"
    )
    parser.add_argument("--self-test", action="store_true")
    args = parser.parse_args()
    if args.self_test:
        _self_test()
    else:
        try:
            result = (
                audit_expected(
                    json.loads(args.expected.read_text()),
                    args.runtime,
                    require_drained=not args.in_flight,
                )
                if args.expected
                else snapshot(args.runtime)
            )
            print(json.dumps(result, ensure_ascii=False))
            raise SystemExit(0 if result.get("ok", True) else 2)
        except Exception as exc:
            print(
                json.dumps(
                    {
                        "ok": False,
                        "audit_error": str(exc)
                        if isinstance(exc, AuditError)
                        else type(exc).__name__,
                    }
                )
            )
            raise SystemExit(3) from None


def audit_run_inventory(expected_calls, runtime_path=DEFAULT_RUNTIME):
    """No orphan or extra session can hide outside the requested job audit."""
    members = sorted({int(row["member_id"]) for row in expected_calls})
    with _connection(runtime_path, "chat") as conn:
        runs = _rows(
            conn,
            "SELECT id,user_id FROM runtime.chapter_runs WHERE user_id=ANY(%s)",
            ([str(member) for member in members],),
        )
    with _connection(runtime_path, "api") as conn:
        intents = _rows(
            conn,
            """SELECT c.id AS call_id,i.run_id,c.member_id FROM video_chatting c
            LEFT JOIN call_finalization_intent i ON c.id=i.call_id
            WHERE c.member_id=ANY(%s)""",
            (members,),
        )
    return evaluate_call_inventory(expected_calls, runs, intents)


def evaluate_call_inventory(expected_calls, runs, intents):
    actual = {(str(row["id"]), str(row["user_id"])) for row in runs}
    bound = {(str(row["run_id"]), str(row["member_id"])) for row in intents if row["run_id"]}
    expected = {(row["call_id"], row["member_id"]) for row in expected_calls}
    actual_calls = {(row["call_id"], row["member_id"]) for row in intents}
    return {
        "ok": (
            actual == bound
            and len(intents) == len(bound)
            and actual_calls == expected
            and len(expected) == len(expected_calls)
        ),
        "unexpected_calls": sorted(actual_calls - expected),
        "missing_calls": sorted(expected - actual_calls),
        "unbound_calls": [row["call_id"] for row in intents if not row["run_id"]],
        "unbound_chat_runs": sorted(actual - bound),
        "missing_chat_runs": sorted(bound - actual),
        "chat_runs": len(actual),
        "bound_calls": len(intents),
    }
