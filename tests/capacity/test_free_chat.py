"""The FREE_CHAT exception requires exact, completed, unjudged close evidence."""

from copy import deepcopy

import pytest

from scripts.capacity.free_chat import FREE_CHAT, check_free_evidence, history_covers_calls


def valid_proof():
    runs = [
        dict(
            id="free1",
            chapter_uid=str(FREE_CHAT),
            status="COMPLETED",
            turns=12,
            turn_limit=None,
            assessment_version=None,
            carryover="prerequisite",
        ),
        dict(
            id="free2",
            chapter_uid=str(FREE_CHAT),
            status="COMPLETED",
            turns=1,
            turn_limit=None,
            assessment_version=None,
            carryover="free1",
        ),
    ]
    return {
        "runs": runs,
        "owner_free_run_ids": ["free1", "free2"],
        "calls": [
            dict(id=i, status="ended", ended_at="now", mission_cleared=False) for i in (1, 2)
        ],
        "intents": [
            dict(
                call_id=i,
                run_id=f"free{i}",
                end_reason="USER_END",
                end_requested_at="now",
                completed_at="now",
                call_end_history_id=i,
                session_idempotency_key=f"key{i}",
                session_request={"version": 1},
                session_claim_token=None,
                session_claim_until=None,
            )
            for i in (1, 2)
        ],
        "markers": [dict(id=i, video_chatting_id=i) for i in (1, 2)],
        "finalizations": [
            dict(
                run_id=f"free{i}",
                state="succeeded",
                settlement=None,
                close_without_settlement=True,
                completed_at="now",
                lease_token=None,
                lease_until=None,
            )
            for i in (1, 2)
        ],
    }


def test_completed_unjudged_free_chat_is_valid():
    assert check_free_evidence(valid_proof(), [1, 2], 12, "prerequisite") == []


@pytest.mark.parametrize(
    "mutation",
    [
        lambda d: d["finalizations"][0].update(state="idle"),
        lambda d: d["finalizations"][0].update(close_without_settlement=False),
        lambda d: d["finalizations"][0].update(completed_at=None),
        lambda d: d["finalizations"][0].update(settlement={"outcome": "PASS"}),
        lambda d: d["intents"][0].update(end_reason="ABANDONED_REENTRY"),
        lambda d: d["intents"][0].update(completed_at=None),
        lambda d: d["intents"][0].update(run_id="wrong"),
        lambda d: d["runs"][0].update(chapter_uid="finite"),
        lambda d: d["runs"][0].update(status="ABANDONED"),
        lambda d: d["owner_free_run_ids"].append("orphan"),
        lambda d: d["intents"][1].update(session_idempotency_key="key1"),
        lambda d: d["intents"][0].update(session_claim_token="claimed"),
        lambda d: d.update(results=[{"run_id": "free1"}]),
        lambda d: d.update(assessments=[{"run_id": "free1"}]),
        lambda d: d.update(credits=[{"run_id": "free1"}]),
        lambda d: d.update(api_settlements=[{"run_id": "free1"}]),
        lambda d: d["markers"].append(deepcopy(d["markers"][0])),
    ],
)
def test_free_chat_proof_rejects_incomplete_or_broad_exemptions(mutation):
    data = valid_proof()
    mutation(data)
    assert check_free_evidence(data, [1, 2], 12, "prerequisite")


def test_history_requires_every_message_and_one_copy_of_each_marker():
    assert history_covers_calls([{"id": 1}, {"id": 2}], [1, 2])
    assert not history_covers_calls([{"id": 1}], [1, 2])
    assert not history_covers_calls([{"id": 1}, {"id": 1}, {"id": 2}], [1, 2])


def test_disposable_database_guard_uses_runtime_port(monkeypatch, tmp_path):
    from scripts.capacity import fake_provider
    from scripts.capacity.free_chat import guard

    runtime = {
        "API_URL": "http://127.0.0.1:31001",
        "PG_PORT": 31002,
        "RQC_DATABASE_URL": "postgresql+psycopg://fixture@127.0.0.1:31002/rqc_test_fresh",
        "API_DATABASE_URL": "postgresql+asyncpg://fixture@127.0.0.1:31002/api_test_fresh",
        "CHAT_DATABASE": "rqc_test_fresh",
        "API_DATABASE": "api_test_fresh",
    }
    monkeypatch.setattr(fake_provider, "read_runtime", lambda _: runtime)
    assert guard(tmp_path / "runtime.json") == runtime
    runtime["PG_PORT"] = 31003
    with pytest.raises(RuntimeError, match="disposable database guard"):
        guard(tmp_path / "runtime.json")
    runtime["PG_PORT"] = 31002
    runtime["CHAT_DATABASE"] = "development"
    with pytest.raises(RuntimeError, match="disposable database guard"):
        guard(tmp_path / "runtime.json")
