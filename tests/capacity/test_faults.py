import asyncio
import copy
import json
from types import SimpleNamespace

import httpx
import pytest

from scripts.capacity.faults import (
    ObservedClient,
    canonical_expected,
    check_paced,
    check_sequence,
    owners_idle,
)
from tests.support.capacity_scenarios import fake_pg_dsn
from tests.support.paths import REPO_ROOT


def evidence(*, completion_won=False, case="provider_429"):
    def frame(kind, event_id, attempt, **extra):
        return {
            "event": kind,
            "id": str(event_id),
            "data": {
                "generationJobId": "job",
                "runId": "run",
                "turnNo": 1,
                "attempt": attempt,
                **extra,
            },
        }

    accepted = frame("accepted", 10, 1)
    terminal = frame(
        "output_ready" if completion_won else "failed",
        11,
        1,
        **(
            {"segments": [{"text": "reply"}]}
            if completion_won
            else {
                "errorCode": "PROVIDER_RATE_LIMITED"
                if case == "provider_429"
                else "CLIENT_DISCONNECTED",
                "retryable": True,
            }
        ),
    )
    ready = (
        terminal if completion_won else frame("output_ready", 13, 2, segments=[{"text": "reply"}])
    )
    retry_frames = [ready] if completion_won else [frame("accepted", 12, 2), ready]
    sequence = {
        "case": case,
        "member_id": 1,
        "run_id": "run",
        "client_message_id": "message",
        "attempts": [
            {
                "ok": False,
                "frames": [accepted] + ([terminal] if case == "provider_429" else []),
                "request": {
                    "api_turn_id": "api-turn",
                    "client_message_id": "message",
                    "member_id": 1,
                    "ok": False,
                    "code": "PROVIDER_RATE_LIMITED"
                    if case == "provider_429"
                    else "INTENTIONAL_DISCONNECT",
                },
            },
            {
                "ok": True,
                "frames": retry_frames,
                "request": {
                    "ok": True,
                    "api_turn_id": "api-turn",
                    "client_message_id": "message",
                    "member_id": 1,
                },
            },
        ],
        "settled": {
            "runId": "run",
            "clientMessageId": "message",
            "generationJobId": "job",
            "attempt": 1,
            "terminal": {"eventType": terminal["event"], "eventId": 11, "data": terminal["data"]},
        },
    }
    all_frames = [accepted, terminal] + ([] if completion_won else retry_frames)
    events = [
        {"job_id": "job", "event_id": int(f["id"]), "event_type": f["event"], "payload": f["data"]}
        for f in all_frames
    ]
    job = {
        "job_id": "job",
        "attempts": ready["data"]["attempt"],
        "status": "READY",
        "client_message_id": "message",
        "run_id": "run",
        "committed_segments": [{"text": "reply"}],
    }
    return sequence, events, job


def test_failed_provider_attempt_remains_exactly_proven_after_retry():
    assert check_sequence(*evidence()) == []


def test_public_api_frames_without_private_run_id_keep_exact_durable_identity_proof():
    sequence, events, job = evidence(case="disconnect")
    for attempt in sequence["attempts"]:
        for frame in attempt["frames"]:
            frame["data"].pop("runId", None)
    assert check_sequence(sequence, events, job) == []
    job["run_id"] = "other-run"
    assert "CANONICAL_JOB_DIFFERS_FROM_RETRY" in check_sequence(sequence, events, job)


def test_disconnect_can_retry_a_failed_attempt_or_replay_commit_winner():
    for completion in (False, True):
        assert check_sequence(*evidence(completion_won=completion, case="disconnect")) == []


@pytest.mark.parametrize(
    "mutation",
    [
        lambda s, e, j: s["attempts"][0]["request"].update(ok=True),
        lambda s, e, j: s["attempts"][1]["frames"][-1]["data"].update(generationJobId="other"),
        lambda s, e, j: s["attempts"][1]["frames"][-1]["data"].update(attempt=3),
        lambda s, e, j: s["attempts"][1]["frames"][-1]["data"].update(attempt=1),
        lambda s, e, j: e.pop(1),
        lambda s, e, j: e.append({**e[1], "event_id": 99, "event_type": "output_ready"}),
        lambda s, e, j: s["settled"].update(clientMessageId="another-message"),
        lambda s, e, j: j.update(committed_segments=[{"text": "different"}]),
        lambda s, e, j: e[0].update(event_id=99),
        lambda s, e, j: s["attempts"][1]["request"].update(api_turn_id="other"),
        lambda s, e, j: s["attempts"][1]["request"].update(client_message_id="other"),
        lambda s, e, j: s["attempts"][1]["frames"][-1]["data"].update(runId="other"),
    ],
)
def test_retry_cannot_hide_identity_terminal_or_first_failure_loss(mutation):
    values = copy.deepcopy(evidence())
    mutation(*values)
    assert check_sequence(*values)


def test_paced_gate_requires_every_start_and_exact_twenty_disconnect_sequences():
    schedule = [
        {
            "index": i,
            "disconnect": i % 5 == 0,
            "outcome": "completed",
            "scheduled_offset": i / 1.5,
            "actual_offset": i / 1.5 + 0.001,
        }
        for i in range(100)
    ]
    sequences = [{"case": "paced_disconnect", "index": i} for i in range(0, 100, 5)]
    assert check_paced(schedule, sequences) == []
    assert check_paced(schedule[:-1], sequences)
    assert check_paced(schedule, sequences[:-1])
    schedule[7]["outcome"] = "failed"
    assert check_paced(schedule, sequences)


def test_canonical_subset_does_not_erase_recorded_failure():
    failed = {"member_id": 1, "client_message_id": "same", "status": "disconnected"}
    ready = {"member_id": 1, "client_message_id": "same", "status": "committed"}
    recorded = [failed, ready]
    selected = canonical_expected(recorded)
    assert selected == [ready]
    selected[0]["status"] = "changed"
    assert recorded == [failed, ready]
    assert len(recorded) == 2 and recorded[0]["status"] == "disconnected"


def test_absent_or_nonzero_ownership_cannot_pass():
    fake = {"roles": {"dialogue": {"active": 0}, "assessment": {"active": 0}}}
    operations = {"inlineAdmission": {"active": 0, "waiting": 0}}
    assert owners_idle(fake, operations)
    assert not owners_idle({}, operations)
    assert not owners_idle(fake, {})
    fake["roles"]["dialogue"]["active"] = 1
    assert not owners_idle(fake, operations)


def test_accepted_hook_runs_with_real_response_open_and_close_is_forwarded(tmp_path):
    from scripts.capacity.driver import Driver, User
    from scripts.capacity.measure import Measurements

    class Wire(httpx.AsyncByteStream):
        closed = False

        async def __aiter__(self):
            yield b'event: accepted\nid: 1\ndata: {"generationJobId":"job","attempt":1}\n\n'
            yield b": still-open\n\n"

        async def aclose(self):
            self.closed = True

    wire = Wire()
    observed = []

    async def exercise():
        async def after_accepted(frame):
            observed.append((frame["event"], wire.closed))
            await asyncio.sleep(0)

        async with httpx.AsyncClient(
            transport=httpx.MockTransport(lambda r: httpx.Response(200, stream=wire)),
            base_url="http://127.0.0.1:1234",
        ) as client:
            m = Measurements(tmp_path)
            try:
                driver = Driver(
                    ObservedClient(client, after_accepted), m, SimpleNamespace(stream_deadline=1)
                )
                result = await driver.stream(
                    User(1, "synthetic", 1, 1),
                    "/messages",
                    {},
                    "message",
                    "id",
                    disconnect_after="accepted",
                )
                assert result[2]["code"] == "INTENTIONAL_DISCONNECT"
                assert not result[0]
            finally:
                m.close()

    asyncio.run(exercise())
    assert observed == [("accepted", False)]
    assert wire.closed
    assert json.loads((tmp_path / "requests.jsonl").read_text())["code"] == "INTENTIONAL_DISCONNECT"


def test_extra_accepted_event_cannot_hide_under_one_terminal():
    sequence, events, job = evidence()
    events.append({**events[0], "event_id": 99})
    assert check_sequence(sequence, events, job)


def test_runtime_guard_rejects_non_disposable_db_and_nonprivate_seed(tmp_path):

    from scripts.capacity.faults import load_fault_runtime

    runtime = {
        "API_URL": "http://127.0.0.1:1000",
        "CHAT_URL": "http://127.0.0.1:1001",
        "FAKE_URL": "http://127.0.0.1:1002",
        "RQC_DATABASE_URL": fake_pg_dsn("rqc_test_faults"),
        "API_DATABASE_URL": "postgresql+asyncpg://fixture@127.0.0.1:1003/api_test_faults",
        "INTERNAL_TOKEN": "synthetic",
        "SOURCE_CHAT": str(REPO_ROOT),
        "PG_PORT": 1003,
        "CHAT_DATABASE": "rqc_test_faults",
        "API_DATABASE": "api_test_faults",
    }
    config = tmp_path / "runtime.json"
    config.write_text(json.dumps(runtime))
    config.chmod(0o600)
    seed = tmp_path / "seed.json"
    seed.write_text(
        json.dumps(
            {
                "character_id": 1,
                "members": [{"member_id": i, "token": "synthetic"} for i in range(100)],
            }
        )
    )
    seed.chmod(0o600)
    _, users = load_fault_runtime(config, seed)
    assert len(users) == 100
    seed.chmod(0o644)
    with pytest.raises(ValueError, match="private"):
        load_fault_runtime(config, seed)
    seed.chmod(0o600)
    runtime.update(
        API_DATABASE="user_database",
        API_DATABASE_URL="postgresql+asyncpg://fixture@127.0.0.1:1003/user_database",
    )
    config.write_text(json.dumps(runtime))
    with pytest.raises(ValueError, match="disposable"):
        load_fault_runtime(config, seed)


def test_slow_reader_requires_its_exact_committed_result_and_provider_completion():
    from scripts.capacity.faults import slow_recovery_proven

    before = {"roles": {"dialogue": {"started": 5, "completed": 4, "active": 0}}}
    observation = {
        "fake": {
            "roles": {
                "dialogue": {"started": 6, "completed": 5, "active": 0},
                "assessment": {"active": 0},
            }
        },
        "operations": {"inlineAdmission": {"active": 0, "waiting": 0}},
    }
    settled = {
        "clientMessageId": "slow",
        "runId": "run",
        "generationJobId": "job",
        "attempt": 1,
        "terminal": {"eventType": "output_ready", "eventId": 20, "data": {"attempt": 1}},
    }
    assert slow_recovery_proven(
        before, observation, settled, run_id="run", client_message_id="slow", reader_paused=True
    )
    for mutation in (
        lambda b, o, s: o["fake"]["roles"]["dialogue"].update(completed=4),
        lambda b, o, s: s.update(clientMessageId="other"),
        lambda b, o, s: s["terminal"].update(eventType="failed"),
        lambda b, o, s: o["operations"]["inlineAdmission"].update(active=1),
    ):
        values = copy.deepcopy((before, observation, settled))
        mutation(*values)
        assert not slow_recovery_proven(
            *values, run_id="run", client_message_id="slow", reader_paused=True
        )
    assert not slow_recovery_proven(
        before, observation, settled, run_id="run", client_message_id="slow", reader_paused=False
    )


def test_paced_gate_rejects_late_missing_or_faster_than_planned_starts():
    schedule = [
        {
            "index": i,
            "disconnect": i % 5 == 0,
            "outcome": "completed",
            "scheduled_offset": i / 1.5,
            "actual_offset": i / 1.5 + 0.001,
        }
        for i in range(100)
    ]
    sequences = [{"case": "paced_disconnect", "index": i} for i in range(0, 100, 5)]
    for value in (99 / 1.5 + 0.251, None, float("nan"), 0):
        changed = copy.deepcopy(schedule)
        changed[-1]["actual_offset"] = value
        assert check_paced(changed, sequences)
