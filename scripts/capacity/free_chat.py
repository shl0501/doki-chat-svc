"""Exclusive, single-owner FREE_CHAT diagnostic. Never runs by default.

Preparation seeds real domain PASS snapshots directly through the Chat repository
and the real API settlement service. It bypasses prerequisite HTTP, generation,
assessment inference/scheduling, outbox and API finalization delivery. Workload
uses actual HTTP/SDK-wire/PG paths. No finite-chapter audit is modified.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import time
import traceback
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlsplit
from uuid import UUID, uuid4

from scripts.capacity.paths import run_root

ROOT = run_root()
OFFSET = 260
CHARACTER = UUID("c6fca6ba-406f-4ec2-a3dd-9677f7215dfe")
STAGES = tuple(
    map(
        UUID,
        (
            "74d2ca6b-83b0-4cc4-94c2-5d61e0962166",
            "4b0be885-922a-406c-9f66-31a048155c93",
            "d0a2c19d-3ea5-4d37-9f7a-0fcea8a37ac5",
        ),
    )
)
FREE_CHAT = UUID("0a7c5ad6-a7a4-42aa-b1a7-f582ee0d6afa")


def pass_snapshot(content, run_id):
    from relationship_quest_chat.application.assessment_input import pass_archive_of
    from relationship_quest_chat.application.chapter_runtime import ChapterRuntime
    from relationship_quest_chat.domain.assessment.models import TurnAssessment
    from relationship_quest_chat.domain.relationship.models import (
        Direction,
        ImpactProposal,
        Magnitude,
        RelationshipAxis,
    )

    contract = content.chapter.contract
    gate = contract.gate_table
    if gate is None or gate.prerequisite_kind is not None or gate.phase_gate is not None:
        raise RuntimeError("fixture supports only the inspected current Lee contracts")
    if gate.min_positive_meaningful != 4 or gate.min_distinct_reasons != 2:
        raise RuntimeError("published gate changed; fixture needs review")
    engine = ChapterRuntime()
    snapshot = engine.start(
        run_id,
        contract=contract,
        assets=content.chapter.assets,
        initial_state=content.chapter.definition.initial_state,
    )
    steps = (
        ("RESPECTFUL_CURIOSITY", RelationshipAxis.FAMILIARITY),
        ("THOUGHTFUL_SELF_DISCLOSURE", RelationshipAxis.TRUST),
        ("EMPATHETIC_RESPONSE", RelationshipAxis.COMFORT),
        ("PLAYFUL_BANTER", RelationshipAxis.ATTRACTION),
    )
    for turn, (reason, axis) in enumerate(steps, 1):
        text = f"Synthetic prerequisite fixture statement {turn}"
        snapshot = engine.commit_dialogue(
            snapshot, user_message=text, character_dialogue=f"Synthetic prerequisite reply {turn}"
        )
        snapshot = engine.submit_assessment(
            snapshot,
            turn_no=turn,
            assessment=TurnAssessment(
                impacts=(ImpactProposal(axis, Direction.UP, Magnitude.SMALL, reason, text),),
                meaningful=True,
            ),
        )
    snapshot = engine.complete_without_dialogue(
        engine.settle(engine.begin_finalization(snapshot), terminal_action_present=True)
    )
    if (
        snapshot.settlement.outcome.value != "PASS"
        or pass_archive_of(snapshot, chapter_uid=content.chapter.chapter_uid) is None
    ):
        raise RuntimeError("real domain gate did not produce a valid PASS archive")
    return snapshot


def check_free_evidence(data, call_ids, turns, predecessor):
    errors = []
    runs = data.get("runs", [])
    if len(runs) != 2 or len(set(call_ids)) != 2:
        return ["TWO_DISTINCT_FREE_CHAT_CALLS_REQUIRED"]
    if set(data.get("owner_free_run_ids", [])) != {r["id"] for r in runs}:
        errors.append("ORPHAN_OR_MISSING_FREE_CHAT_RUN")
    keys = [intent.get("session_idempotency_key") for intent in data.get("intents", [])]
    if len(keys) != 2 or any(not key for key in keys) or len(set(keys)) != 2:
        errors.append("FREE_CHAT_CALL_SESSION_IDENTITY_INVALID")
    for run, want_turns, carryover in zip(
        runs, (turns, 1), (predecessor, runs[0]["id"]), strict=True
    ):
        if (
            run.get("chapter_uid") != str(FREE_CHAT)
            or run["status"] != "COMPLETED"
            or run["turns"] != want_turns
            or run["turn_limit"] is not None
            or run["assessment_version"] is not None
            or run["carryover"] != carryover
        ):
            errors.append("FREE_CHAT_STATE_OR_LINEAGE_INVALID")
    if turns <= 10:
        errors.append("FINITE_LIMIT_NOT_EXCEEDED")
    for key in (
        "assessment_jobs",
        "results",
        "assessments",
        "credits",
        "settlements",
        "api_settlements",
    ):
        if data.get(key):
            errors.append("UNEXPECTED_FREE_CHAT_" + key.upper())
    for call_id, run in zip(call_ids, runs, strict=True):
        calls = [r for r in data.get("calls", []) if r["id"] == call_id]
        intents = [r for r in data.get("intents", []) if r["call_id"] == call_id]
        markers = [r for r in data.get("markers", []) if r["video_chatting_id"] == call_id]
        finals = [r for r in data.get("finalizations", []) if r["run_id"] == run["id"]]
        if (
            len(calls) != 1
            or calls[0]["status"] != "ended"
            or calls[0]["ended_at"] is None
            or calls[0]["mission_cleared"]
        ):
            errors.append("FREE_CHAT_CALL_NOT_ENDED")
        if (
            len(intents) != 1
            or intents[0]["run_id"] != run["id"]
            or not intents[0]["end_requested_at"]
            or not intents[0]["completed_at"]
            or intents[0].get("end_reason") != "USER_END"
            or not intents[0].get("session_request")
            or intents[0].get("session_claim_token") is not None
            or intents[0].get("session_claim_until") is not None
        ):
            errors.append("FREE_CHAT_END_INTENT_INCOMPLETE")
        if (
            len(markers) != 1
            or len(intents) != 1
            or intents[0]["call_end_history_id"] != markers[0]["id"]
        ):
            errors.append("FREE_CHAT_END_MARKER_MISSING_OR_DUPLICATE")
        if (
            len(finals) != 1
            or finals[0]["state"] != "succeeded"
            or finals[0].get("close_without_settlement") is not True
            or not finals[0].get("completed_at")
            or finals[0]["settlement"] is not None
            or finals[0]["lease_token"] is not None
            or finals[0]["lease_until"] is not None
        ):
            errors.append("FREE_CHAT_FINALIZATION_NOT_RETIRED_UNJUDGED")
    return errors


def guard(runtime_path):
    from scripts.capacity.fake_provider import read_runtime, validate_local_url

    runtime = read_runtime(runtime_path)
    validate_local_url(runtime["API_URL"])
    for key, dbkey in (("RQC_DATABASE_URL", "CHAT_DATABASE"), ("API_DATABASE_URL", "API_DATABASE")):
        parsed = urlsplit(runtime[key])
        if (
            parsed.hostname not in {"127.0.0.1", "localhost", "::1"}
            or parsed.port != int(runtime["PG_PORT"])
            or parsed.path.lstrip("/") != runtime[dbkey]
            or not runtime[dbkey].startswith(
                "rqc_test_" if key == "RQC_DATABASE_URL" else "api_test_"
            )
            or parsed.query
            or parsed.fragment
        ):
            raise RuntimeError("dedicated disposable database guard failed")
    return runtime


def repository(runtime):
    import sqlalchemy as sa

    from relationship_quest_chat.adapters.storage.postgres.repository import (
        PostgresChapterRunRepository,
    )

    engine = sa.create_engine(
        runtime["RQC_DATABASE_URL"],
        pool_size=2,
        max_overflow=0,
        pool_timeout=3,
        connect_args={
            "connect_timeout": 3,
            "options": "-c statement_timeout=5000 -c lock_timeout=1000",
        },
    )
    return engine, PostgresChapterRunRepository(engine)


def diagnostic(path, stage, *, error=None, **fields):
    if path is None:
        return
    row = {"stage": stage, "time": time.time(), **fields}
    if error is not None:
        row["error_type"] = type(error).__name__
        row["stack"] = [
            {"file": Path(x.filename).name, "line": x.lineno, "function": x.name}
            for x in traceback.extract_tb(error.__traceback__)
        ]
    with Path(path).open("a") as output:
        output.write(json.dumps(row) + "\n")


def validate_resume_prefix(existing, contents, member_id, resume_ids):
    if [r.run_id for r in existing] != list(resume_ids) or len(existing) > len(STAGES):
        raise RuntimeError("existing prerequisite IDs do not match the explicit resume prefix")
    previous = None
    result = {}
    for run, uid in zip(existing, STAGES, strict=False):
        content = contents[uid]
        if (
            run.user_id != str(member_id)
            or run.character_uid != CHARACTER
            or run.chapter_uid != uid
            or run.carryover_from_run_id != previous
            or run.content.ref != content.ref
            or run.snapshot != pass_snapshot(content, run.run_id)
        ):
            raise RuntimeError(
                "existing prerequisite content, snapshot, ownership or lineage changed"
            )
        result[uid] = run
        previous = run.run_id
    return result


def seed_chat(runtime, member_id, resume_ids=(), diagnostics=None):
    from relationship_quest_chat.domain.relationship.models import RelationshipAxis
    from relationship_quest_chat.ports.chapter_run_repository import NewRun

    engine, repo = repository(runtime)
    result = []
    try:
        diagnostic(diagnostics, "chat.read_existing")
        existing = repo.list_runs(user_id=str(member_id), character_uid=CHARACTER)
        contents = {
            uid: repo.content_repository.run_content(character_uid=CHARACTER, chapter_uid=uid)
            for uid in STAGES
        }
        resumed = validate_resume_prefix(existing, contents, member_id, resume_ids)
        diagnostic(diagnostics, "chat.resume_verified", run_ids=list(resume_ids))
        previous = None
        for uid in STAGES:
            content = contents[uid]
            run_id = resumed[uid].run_id if uid in resumed else "run_" + uuid4().hex[:12]
            snapshot = pass_snapshot(content, run_id)
            diagnostic(diagnostics, "chat.create_or_reuse", run_id=run_id, reused=uid in resumed)
            if uid not in resumed:
                repo.create_run(
                    NewRun(
                        run_id,
                        str(member_id),
                        CHARACTER,
                        uid,
                        "ARRANGED_INTRODUCTION" if previous is None else None,
                        previous,
                        content,
                    ),
                    initial_snapshot=snapshot,
                )
            diagnostic(diagnostics, "chat.created_or_reused", run_id=run_id)
            stored = repo.load_run(run_id)
            if stored.snapshot != snapshot:
                raise RuntimeError("PASS fixture did not roundtrip through real PostgreSQL")
            result.append(
                {
                    "run_id": run_id,
                    "chapter_uid": str(uid),
                    "axes": {a.value.lower(): snapshot.state.score(a) for a in RelationshipAxis},
                    "base": {
                        a.value.lower(): content.chapter.definition.initial_state.score(a)
                        for a in RelationshipAxis
                    },
                    "release_id": content.ref.release_id,
                }
            )
            previous = run_id
            diagnostic(diagnostics, "chat.roundtrip_verified", run_id=run_id)
        return result
    except BaseException as error:
        diagnostic(diagnostics, "chat.seed_failed", error=error)
        raise
    finally:
        engine.dispose()


async def seed_api(runtime_path, member_id, character_id, chain, diagnostics=None):
    diagnostic(diagnostics, "api.prepare")
    os.environ["CAPACITY_RUNTIME_JSON"] = str(runtime_path)
    from scripts.capacity import api_server

    api_server.prepare_environment()
    import app.models  # noqa: F401
    from app.db.session import AsyncSessionLocal, engine
    from app.models.member.member_character import MemberCharacter
    from app.models.member.member_stage_settlement import MemberStageSettlement
    from app.services.character.chat_svc import resolve_next_chapter
    from app.services.character.relationship import apply_settlement, get_stage
    from sqlalchemy import select

    try:
        async with AsyncSessionLocal() as db:
            pair = await db.scalar(
                select(MemberCharacter).where(
                    MemberCharacter.member_id == member_id,
                    MemberCharacter.character_id == character_id,
                )
            )
            if pair is None:
                raise RuntimeError("reserved API member_character prerequisite is missing")
            diagnostic(
                diagnostics, "api.pair_verified", cleared_stage_count=pair.cleared_stage_count
            )
            for row in chain:
                diagnostic(diagnostics, "api.apply_settlement", run_id=row["run_id"])
                if not await apply_settlement(
                    db,
                    member_id=member_id,
                    character_id=character_id,
                    run_id=row["run_id"],
                    stage_uid=UUID(row["chapter_uid"]),
                    passed=True,
                    axes=row["axes"],
                    affinity_base=row["base"],
                ):
                    raise RuntimeError("unexpected existing API prerequisite settlement")
            next_chapter = await resolve_next_chapter(db, member_id, character_id)
            ledger = list(
                await db.scalars(
                    select(MemberStageSettlement).where(
                        MemberStageSettlement.member_id == member_id,
                        MemberStageSettlement.character_id == character_id,
                    )
                )
            )
            if (
                await get_stage(db, member_id=member_id, character_id=character_id) != 3
                or len(ledger) != 3
                or {x.run_id for x in ledger} != {x["run_id"] for x in chain}
                or next_chapter is None
                or next_chapter.stage_uid != str(FREE_CHAT)
                or next_chapter.carryover_from_run_id is not None
            ):
                raise RuntimeError("API prerequisite ledger/progression mismatch")
            await db.commit()
            diagnostic(diagnostics, "api.committed")
    finally:
        await engine.dispose()


async def seed_api_process(runtime, runtime_path, seed_path, chain_path, diagnostics):
    python = Path(runtime["SOURCE_API"]) / ".venv/bin/python"
    if not python.is_file():
        raise RuntimeError("prepared API Python environment is missing")
    child = await asyncio.create_subprocess_exec(
        str(python),
        "-m",
        "scripts.capacity.free_chat",
        "--execute-exclusive",
        "--runtime",
        str(runtime_path),
        "--seed",
        str(seed_path),
        "--api-seed-chain",
        str(chain_path),
        "--diagnostics",
        str(diagnostics),
        env={
            **{
                key: os.environ[key]
                for key in ("PATH", "HOME", "TMPDIR", "LANG", "TZ")
                if key in os.environ
            },
            "PYTHONPATH": os.pathsep.join(
                (runtime["SOURCE_CHAT"], str(Path(runtime["SOURCE_CHAT"]) / "src"))
            ),
            "CAPACITY_RUN_DIR": str(Path(runtime_path).parent),
        },
        cwd=runtime["SOURCE_CHAT"],
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.DEVNULL,
    )
    try:
        code = await asyncio.wait_for(child.wait(), timeout=60)
    except BaseException:
        if child.returncode is None:
            child.kill()
        await child.wait()
        raise
    if code:
        raise RuntimeError("API settlement fixture process failed; inspect scoped ledgers")


def run_proof(runtime, runtime_path, expected):
    from scripts.capacity.audit import _collect, _connection, _rows

    data = _collect(expected, runtime_path)
    ids = {
        t["video_chatting_id"]: t["chat_svc_run_id"]
        for t in data["api_turns"]
        if t["video_chatting_id"] in {e["call_id"] for e in expected}
    }
    engine, repo = repository(runtime)
    try:
        owners = {str(e["member_id"]) for e in expected}
        data["owner_free_run_ids"] = sorted(
            run.run_id
            for owner in owners
            for run in repo.list_runs(user_id=owner, character_uid=CHARACTER)
            if run.chapter_uid == FREE_CHAT
        )
        data["runs"] = []
        for call_id in dict.fromkeys(e["call_id"] for e in expected):
            run = repo.load_run(ids[call_id])
            if run.chapter_uid != FREE_CHAT:
                raise RuntimeError("workload opened a finite chapter")
            data["runs"].append(
                {
                    "id": run.run_id,
                    "chapter_uid": str(run.chapter_uid),
                    "status": run.snapshot.status.value,
                    "turns": len(run.snapshot.dialogue_turns),
                    "turn_limit": run.snapshot.contract.turn_limit,
                    "assessment_version": run.assessor_version,
                    "carryover": run.carryover_from_run_id,
                }
            )
        call_ids = list(dict.fromkeys(e["call_id"] for e in expected))
        with _connection(runtime_path, "api") as conn:
            data["intents"] = _rows(
                conn,
                "SELECT call_id,run_id,end_reason,end_requested_at,completed_at,"
                "call_end_history_id,"
                "session_idempotency_key,session_request,session_claim_token,session_claim_until "
                "FROM call_finalization_intent WHERE call_id=ANY(%s)",
                (call_ids,),
            )
            data["finalizations"] = _rows(
                conn,
                "SELECT run_id,state,settlement,close_without_settlement,completed_at,"
                "lease_token,lease_until FROM chat_run_finalization WHERE run_id=ANY(%s)",
                ([run["id"] for run in data["runs"]],),
            )
        return data
    finally:
        engine.dispose()


def history_covers_calls(messages, stored_ids):
    received = [message.get("id") for message in messages]
    return (
        bool(stored_ids)
        and len(received) == len(set(received))
        and set(stored_ids) <= set(received)
    )


def stored_history_ids(runtime_path, call_ids):
    from scripts.capacity.audit import _connection, _rows

    with _connection(runtime_path, "api") as conn:
        return [
            row["id"]
            for row in _rows(
                conn, "SELECT id FROM chatting_history WHERE video_chatting_id=ANY(%s)", (call_ids,)
            )
        ]


def counts(runtime_path):
    from scripts.capacity.audit import _connection, _value

    output = {}
    with _connection(runtime_path, "chat") as conn:
        for table in (
            "assessment_jobs",
            "assessment_results",
            "turn_assessments",
            "assessment_admission_credits",
            "settlements",
        ):
            output["chat." + table] = _value(conn, "SELECT count(*) FROM runtime." + table)
    with _connection(runtime_path, "api") as conn:
        output["api.settlements"] = _value(conn, "SELECT count(*) FROM member_stage_settlement")
    return output


async def execute(args):
    import httpx

    from scripts.capacity.audit import audit_expected, audit_history_responses
    from scripts.capacity.driver import Driver, User
    from scripts.capacity.fake_provider import configure_runtime
    from scripts.capacity.measure import Measurements

    runtime = guard(args.runtime)
    seed = json.loads(Path(args.seed).read_text())
    row = seed["members"][OFFSET]
    user = User(
        int(row.get("member_id", row.get("id"))),
        row.get("token", row.get("access_token")),
        int(seed["character_id"]),
    )
    if user.member_id != 100261 or user.character_id != 860001 or not user.token:
        raise RuntimeError("reserved synthetic identity mapping mismatch")
    result_dir = Path(args.runtime).parent / "results" / args.name
    result_dir.mkdir(parents=True, exist_ok=False)
    m = Measurements(result_dir)
    report = {
        "passed": False,
        "offset": OFFSET,
        "member_id": user.member_id,
        "scope": "single-owner FREE_CHAT functional diagnostic; no capacity or real-model claim",
        "setup_bypasses": __doc__,
        "turns_first_call": args.turns,
    }
    driver = None
    diagnostics = result_dir / "stages.jsonl"
    try:
        diagnostic(diagnostics, "fixture.configure")
        configure_runtime(args.runtime)
        chain = await asyncio.to_thread(
            seed_chat, runtime, user.member_id, args.resume_prerequisite_run, diagnostics
        )
        report["prerequisite_chain"] = chain
        (result_dir / "seed-proof.json").write_text(json.dumps(chain, default=str, indent=2))
        await seed_api_process(
            runtime, args.runtime, args.seed, result_dir / "seed-proof.json", diagnostics
        )
        diagnostic(diagnostics, "workload.baseline")
        report["before"] = await asyncio.to_thread(counts, args.runtime)
        async with httpx.AsyncClient(
            base_url=runtime["API_URL"], timeout=httpx.Timeout(60, connect=5), trust_env=False
        ) as client:
            driver = Driver(client, m, SimpleNamespace(name=args.name))
            if not await driver.begin(user):
                raise RuntimeError("FREE_CHAT opening failed")
            first_call = user.call_id
            for turn in range(1, args.turns + 1):
                cmid = "free-local-" + uuid4().hex
                message = f"자유 통화 {turn}번째 이야기예요. 오늘 있었던 일을 편하게 나누고 싶어요."
                ok, _, _ = await driver.stream(
                    user,
                    f"/api/v1/conversations/{user.character_id}/messages:stream",
                    {"message": message, "client_message_id": cmid},
                    "message",
                    cmid,
                )
                if not ok:
                    raise RuntimeError("FREE_CHAT message failed")
            ok, _ = await driver.json_request(
                user,
                "GET",
                f"/api/v1/conversations/{user.character_id}/messages?limit=100",
                "history",
            )
            if not ok:
                raise RuntimeError("FREE_CHAT history failed")
            if not await driver.end(user):
                raise RuntimeError("FREE_CHAT first end failed")
            ok, repeated = await driver.json_request(
                user, "POST", f"/api/v1/calls/{first_call}/end", "repeat_end", {}
            )
            if not ok or repeated.get("status") != "ended":
                raise RuntimeError("FREE_CHAT repeated end failed")
            if not await driver.begin(user):
                raise RuntimeError("FREE_CHAT reopen failed")
            second_call = user.call_id
            if second_call == first_call:
                raise RuntimeError("FREE_CHAT reopen reused call")
            cmid = "free-local-" + uuid4().hex
            ok, _, _ = await driver.stream(
                user,
                f"/api/v1/conversations/{user.character_id}/messages:stream",
                {
                    "message": "다시 만나서 반가워요. 아까 나눈 이야기를 이어가고 싶어요.",
                    "client_message_id": cmid,
                },
                "message",
                cmid,
            )
            if not ok or not await driver.end(user):
                raise RuntimeError("FREE_CHAT reopened call failed")
            ok, _ = await driver.json_request(
                user,
                "GET",
                f"/api/v1/conversations/{user.character_id}/messages?limit=100",
                "final_history",
            )
            if not ok:
                raise RuntimeError("FREE_CHAT final history failed")
            expected = [dict(e, end_expected=False, assessment_expected=False) for e in m.expected]
            report["wire_audit"] = await asyncio.to_thread(audit_expected, expected, args.runtime)
            report["history_audit"] = await asyncio.to_thread(
                audit_history_responses, driver.histories, args.runtime
            )
            proof = await asyncio.to_thread(run_proof, runtime, args.runtime, expected)
            report["free_chat_proof"] = proof
            report["errors"] = check_free_evidence(
                proof, [first_call, second_call], args.turns, chain[-1]["run_id"]
            )
            history_ids = await asyncio.to_thread(
                stored_history_ids, args.runtime, [first_call, second_call]
            )
            if not history_covers_calls(driver.histories[-1]["messages"], history_ids):
                report["errors"].append("FINAL_HISTORY_OMITS_CALL_MESSAGES_OR_MARKERS")
            report["history_required_ids"] = history_ids
            report["after"] = await asyncio.to_thread(counts, args.runtime)
            if report["after"] != report["before"]:
                report["errors"].append("ASSESSMENT_OR_SETTLEMENT_COUNTS_CHANGED")
            if len(m.expected) != args.turns + 3:
                report["errors"].append("EXPECTED_WIRE_COUNT_MISMATCH")
            if any(
                e.get("generation_attempt") is None or not e.get("terminal_event_id")
                for e in m.expected
            ):
                report["errors"].append("WIRE_ATTEMPT_OR_EVENT_ID_MISSING")
            report["passed"] = (
                not report["errors"]
                and report["wire_audit"]["ok"]
                and report["history_audit"]["ok"]
                and all(r["ok"] for r in m.requests)
                and not driver.background_errors
            )
    except BaseException as exc:
        diagnostic(diagnostics, "fixture.failed", error=exc)
        report["error_type"] = type(exc).__name__
        if type(exc) is RuntimeError:
            # All harness RuntimeErrors above have static, credential-free text.
            report["error_step"] = (
                str(exc)
                if str(exc).startswith("FREE_CHAT")
                else "fixture preparation or proof failed"
            )
        if isinstance(exc, (KeyboardInterrupt, asyncio.CancelledError)):
            raise
    finally:
        if report.get("before") is not None:
            try:
                report["after"] = await asyncio.to_thread(counts, args.runtime)
                if m.expected:
                    expected = [
                        dict(e, end_expected=False, assessment_expected=False) for e in m.expected
                    ]
                    report["wire_audit"] = await asyncio.to_thread(
                        audit_expected, expected, args.runtime
                    )
                    report["partial_or_complete_free_chat_proof"] = await asyncio.to_thread(
                        run_proof, runtime, args.runtime, expected
                    )
            except Exception as exc:
                report["failure_evidence_error_type"] = type(exc).__name__
                report["passed"] = False
        report["requests"] = m.requests
        report["expected"] = m.expected
        report["histories"] = driver.histories if driver else []
        (result_dir / "report.json").write_text(
            json.dumps(report, default=str, ensure_ascii=False, indent=2)
        )
        m.close()
    print(json.dumps({"passed": report["passed"], "report": str(result_dir / "report.json")}))
    return 0 if report["passed"] else 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runtime", type=Path, default=ROOT / "runtime.json")
    parser.add_argument("--seed", type=Path, default=ROOT / "seed.json")
    parser.add_argument("--name", default="free-chat-260")
    parser.add_argument("--turns", type=int, default=12, choices=range(12, 21))
    parser.add_argument("--api-seed-chain", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--diagnostics", type=Path, help=argparse.SUPPRESS)
    parser.add_argument(
        "--resume-prerequisite-run",
        action="append",
        default=[],
        help="exact previously verified prerequisite IDs in chapter order; may repeat",
    )
    parser.add_argument(
        "--execute-exclusive",
        action="store_true",
        help="root grants exclusive local DB/provider access; seeds then runs",
    )
    args = parser.parse_args()
    args.runtime = args.runtime.resolve()
    args.seed = args.seed.resolve()
    if not args.execute_exclusive:
        parser.error(
            "prepared only; explicit --execute-exclusive required after measured loads/faults stop"
        )
    if Path(args.name).name != args.name or args.name in {".", ".."}:
        parser.error("name must be one fresh result directory component")
    if args.api_seed_chain is not None:
        from scripts.capacity.fake_provider import loopback_network_guard

        guard(args.runtime)
        seed = json.loads(args.seed.read_text())
        member = seed["members"][OFFSET]
        member_id = int(member.get("member_id", member.get("id")))
        if member_id != 100261 or int(seed["character_id"]) != 860001:
            parser.error("reserved synthetic identity mismatch")
        chain = json.loads(args.api_seed_chain.read_text())
        if len(chain) != 3 or [UUID(r["chapter_uid"]) for r in chain] != list(STAGES):
            parser.error("invalid prerequisite chain")
        loopback_network_guard()
        try:
            asyncio.run(seed_api(args.runtime, member_id, 860001, chain, args.diagnostics))
            return 0
        except BaseException as error:
            diagnostic(args.diagnostics, "api.seed_failed", error=error)
            return 1
    return asyncio.run(execute(args))


if __name__ == "__main__":
    raise SystemExit(main())
