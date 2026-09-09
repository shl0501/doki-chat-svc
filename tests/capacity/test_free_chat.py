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


def test_large_message_keeps_exact_utf8_size_and_turn_identity():
    from scripts.capacity.free_chat import user_message

    assert len(user_message(1, 1024).encode("utf-8")) == 1024
    assert len(user_message(100, 1024).encode("utf-8")) == 1024
    assert user_message(1, 1024) != user_message(100, 1024)
    assert user_message(1, 0).startswith("자유 통화 1번째")


def test_sdk_input_metrics_count_prompt_and_history_text_not_just_current_user():
    import json

    from scripts.capacity.fake_provider import request_input_metrics

    native = {
        "systemInstruction": {"parts": [{"text": "system"}]},
        "contents": [
            {"role": "user", "parts": [{"text": "earlier"}]},
            {"role": "model", "parts": [{"text": "reply"}]},
            {"role": "user", "parts": [{"text": "안녕"}]},
        ],
    }
    raw = json.dumps(native, ensure_ascii=False).encode()
    metrics = request_input_metrics(native, raw)
    assert metrics["input_bytes"] == len(raw)
    assert metrics["input_text_utf8_bytes"] == len("systemearlierreply안녕".encode())
    assert metrics["input_text_characters"] == len("systemearlierreply안녕")
    assert metrics["estimated_input_tokens"] == len(raw) // 4
    assert metrics["token_accounting"] == "synthetic_wire_bytes_div4_not_billed"
    for body in (
        {
            "messages": [
                {"role": "system", "content": "system"},
                {"role": "user", "content": [{"type": "text", "text": "안녕"}]},
            ]
        },
        {
            "instructions": "system",
            "input": [{"role": "user", "content": [{"type": "input_text", "text": "안녕"}]}],
        },
    ):
        assert request_input_metrics(body, json.dumps(body).encode())[
            "input_text_utf8_bytes"
        ] == len("system안녕".encode())


def _growth_samples():
    return [
        {
            "phase": "first_call",
            "turn": i,
            "client_message_id": f"c{i}",
            "fake_request_id": f"f{i}",
            "user_input_bytes": 1024,
            "input_bytes": 11000 + (i - 1) * 1100,
            "input_text_utf8_bytes": 10000 + (i - 1) * 1050,
            "estimated_input_tokens": (11000 + (i - 1) * 1100) // 4,
            "token_accounting": "synthetic_wire_bytes_div4_not_billed",
        }
        for i in range(1, 101)
    ] + [
        {
            "phase": "reentry",
            "turn": 1,
            "client_message_id": "reentry",
            "fake_request_id": "f101",
            "user_input_bytes": 1024,
            "input_bytes": 130000,
            "input_text_utf8_bytes": 120000,
            "estimated_input_tokens": 32500,
            "token_accounting": "synthetic_wire_bytes_div4_not_billed",
        }
    ]


def test_long_free_chat_requires_complete_and_growing_sdk_history_input():
    from scripts.capacity.free_chat import input_growth_report

    samples = _growth_samples()
    result = input_growth_report(samples, turns=100, input_bytes=1024)
    assert result["ok"]
    assert result["actual_billed_tokens"] is None
    assert (
        result["first_call"]["last_input_text_utf8_bytes"]
        > result["first_call"]["first_input_text_utf8_bytes"]
    )
    for change in (
        lambda rows: rows.pop(50),
        lambda rows: rows[20].update(input_text_utf8_bytes=10000),
        lambda rows: rows[20].update(user_input_bytes=512),
        lambda rows: rows[20].update(fake_request_id="f1"),
        lambda rows: rows[-1].update(input_text_utf8_bytes=10000),
        lambda rows: rows[20].update(token_accounting="billed"),
        lambda rows: rows[20].update(estimated_input_tokens=None),
    ):
        broken = deepcopy(samples)
        change(broken)
        assert not input_growth_report(broken, turns=100, input_bytes=1024)["ok"]


def test_history_pagination_keeps_all_pages_and_rejects_repeated_cursor():
    import asyncio
    from types import SimpleNamespace

    from scripts.capacity.free_chat import full_history

    class Driver:
        def __init__(self, repeat=False):
            self.paths = []
            self.repeat = repeat

        async def json_request(self, user, method, path, operation):
            self.paths.append(path)
            if len(self.paths) == 1:
                return True, {"messages": [{"id": 3}], "next_cursor": "next/+="}
            return True, {
                "messages": [{"id": 1}, {"id": 2}],
                "next_cursor": "next/+=" if self.repeat else None,
            }

    driver = Driver()
    messages = asyncio.run(
        full_history(driver, SimpleNamespace(character_id=1), "final_history", max_pages=5)
    )
    assert {m["id"] for m in messages} == {1, 2, 3}
    assert "cursor=next%2F%2B%3D" in driver.paths[1]
    with pytest.raises(RuntimeError, match="cursor"):
        asyncio.run(
            full_history(
                Driver(True), SimpleNamespace(character_id=1), "final_history", max_pages=5
            )
        )


def test_free_chat_long_profile_retains_twelve_turn_regression():
    from scripts.capacity.profiles import load_profile, validate_profile

    long = load_profile("free-chat-long")
    assert long["turns"] == 100 and long["user_input_bytes"] == 1024
    assert long["scenario"] == "free-chat"
    assert load_profile("free-chat-12")["turns"] == 12
    assert validate_profile(long)["external_requests"] == 0


def test_sdk_wire_metrics_retain_only_sizes_and_hashes_for_sequential_requests():
    import hashlib
    import json

    from fastapi.testclient import TestClient

    from scripts.capacity.fake_provider import create_fake_app
    from scripts.capacity.free_chat import input_sample

    headers = {"X-RQC-Internal-Token": "local-unit-token", "X-Capacity-Role": "dialogue"}
    with TestClient(create_fake_app("local-unit-token")) as client:
        assert (
            client.post(
                "/control", headers=headers, json={"role": "dialogue", "delay_seconds": 0}
            ).status_code
            == 200
        )
        bodies = [
            {"contents": [{"role": "user", "parts": [{"text": "earlier"}]}]},
            {
                "contents": [
                    {"role": "user", "parts": [{"text": "earlier"}]},
                    {"role": "model", "parts": [{"text": "reply"}]},
                    {"role": "user", "parts": [{"text": "current"}]},
                ]
            },
        ]
        for turn, body in enumerate(bodies, 1):
            before = client.get("/metrics", headers=headers).json()
            raw = json.dumps(body).encode()
            response = client.post(
                "/v1beta/models/unit-model:streamGenerateContent",
                headers=headers,
                content=raw,
            )
            assert response.status_code == 200 and "usageMetadata" in response.text
            after = client.get("/metrics", headers=headers).json()
            request = {"ok": True, "client_message_id": f"c{turn}", "api_turn_id": f"t{turn}"}
            frames = [
                {
                    "event": "output_ready",
                    "id": f"terminal-{turn}",
                    "data": {"generationJobId": f"job-{turn}", "attempt": 1},
                }
            ]
            sample = input_sample(
                before,
                after,
                phase="first_call",
                turn=turn,
                call_id=7,
                message="current",
                request=request,
                frames=frames,
            )
            assert sample["fake_request_id"] == f"fake-{turn}"
            assert sample["input_sha256"] == hashlib.sha256(raw).hexdigest()
            assert sample["input_bytes"] == len(raw)
            assert sample["input_text_utf8_bytes"] == (7 if turn == 1 else 19)
            assert "earlier" not in json.dumps(after["recent"])
            assert after["roles"]["dialogue"]["active"] == 0
            for change in (
                lambda snapshot: snapshot["recent"].append({"id": "unrelated"}),
                lambda snapshot, turn=turn: snapshot["roles"]["dialogue"].update(
                    completed=turn - 1
                ),
                lambda snapshot: snapshot["roles"]["dialogue"].update(cancelled=1),
                lambda snapshot: snapshot["recent"][-1].update(role="assessment"),
            ):
                broken = deepcopy(after)
                change(broken)
                with pytest.raises(RuntimeError, match="provider request identity or completion"):
                    input_sample(
                        before,
                        broken,
                        phase="first_call",
                        turn=turn,
                        call_id=7,
                        message="current",
                        request=request,
                        frames=frames,
                    )
            with pytest.raises(RuntimeError, match="exact successful terminal"):
                input_sample(
                    before,
                    after,
                    phase="first_call",
                    turn=turn,
                    call_id=7,
                    message="current",
                    request=request,
                    frames=frames * 2,
                )
