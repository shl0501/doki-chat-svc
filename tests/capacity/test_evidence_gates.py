"""Strict evidence regressions; no services or PostgreSQL required."""

import asyncio
from contextlib import contextmanager
from types import SimpleNamespace

import httpx
import pytest

from scripts.capacity.audit import _evaluate_histories
from scripts.capacity.driver import Driver, User
from scripts.capacity.measure import Measurements


def history_rows():
    return [
        {
            "id": i,
            "member_id": 101,
            "character_id": 1,
            "content": f"item {i}",
            "sender_type": "system",
            "message_type": "text",
            "video_chatting_id": 9,
        }
        for i in range(1, 5)
    ]


def message(row):
    return {
        "id": row["id"],
        "content": row["content"],
        "role": row["sender_type"],
        "message_type": row["message_type"],
        "call_id": row["video_chatting_id"],
    }


def test_declared_final_page_without_capture_metadata_cannot_pass():
    rows = history_rows()
    result = _evaluate_histories(
        [
            {
                "member_id": 101,
                "character_id": 1,
                "operation": "final_history",
                "messages": [message(rows[0])],
            }
        ],
        rows,
        [],
        {(101, 1): 4},
    )
    assert not result["ok"]
    assert "FINAL_HISTORY_METADATA_MISSING_OR_INVALID" in result["error_counts"]


@pytest.mark.parametrize(
    "body",
    [
        {"status": "ended"},
        {"status": "ended", "call_id": 8},
        {"status": "ended", "call_id": True},
        {"status": "ended", "call_id": 9.0},
    ],
)
def test_repeat_end_uses_the_exact_call_identity_gate(tmp_path, body):
    async def exercise():
        with _measurements(tmp_path) as m:
            async with httpx.AsyncClient(
                base_url="http://127.0.0.1:9000",
                transport=httpx.MockTransport(lambda request: httpx.Response(200, json=body)),
            ) as client:
                driver = Driver(client, m, SimpleNamespace())
                user = User(101, "synthetic", 1, call_id=9, call_state="ending")
                ok, _ = await driver.json_request(
                    user,
                    "POST",
                    "/api/v1/calls/9/end",
                    "repeat_end",
                    {},
                    expected_call_id=9,
                )
                assert not ok
                assert m.requests[0]["code"] == "END_IDENTITY_MISMATCH"
                assert user.call_id == 9 and user.call_state == "ending"
                assert m.summarize(1)["operations"]["repeat_end"]["failures"] == 1

    asyncio.run(exercise())


@contextmanager
def _measurements(path):
    value = Measurements(path)
    try:
        yield value
    finally:
        value.close()


def boundary(**updates):
    from scripts.capacity.final_history import DB_CHECKS, OWNER_CHECKS

    return {
        "checks": dict.fromkeys(DB_CHECKS | OWNER_CHECKS, 0),
        "errors": [],
        "observed_at_monotonic": 10.0,
        **updates,
    }


def ordered_rows():
    from datetime import UTC, datetime

    # IDs 1/2 share a time; the ID is the deterministic tie-breaker.
    return [
        dict(row, logical_time=datetime(2026, 9, 9, 0, 0, row["id"] // 2, tzinfo=UTC))
        for row in history_rows()
    ]


def cursor(row):
    import base64
    import json

    return base64.urlsafe_b64encode(
        json.dumps(
            {
                "id": row["id"],
                "occurred_at": row["logical_time"].isoformat(),
            },
            separators=(",", ":"),
        ).encode()
    ).decode()


def final_page(ids=(3, 4), *, request_cursor=None, next_cursor="default"):
    from urllib.parse import urlencode

    from scripts.capacity.final_history import page_metadata

    rows = ordered_rows()
    next_cursor = cursor(rows[2]) if next_cursor == "default" else next_cursor
    body = {"messages": [message(rows[i - 1]) for i in ids], "next_cursor": next_cursor}
    query = {"limit": 2}
    if request_cursor is not None:
        query["cursor"] = request_cursor
    return {
        "member_id": 101,
        "character_id": 1,
        **body,
        **page_metadata("/messages?" + urlencode(query), "final_history", body, 11, boundary()),
    }


def evaluate_page(page, rows=None):
    rows = ordered_rows() if rows is None else rows
    return _evaluate_histories([page], rows, [], {(101, 1): len(rows)}, {(101, 1): rows})


def test_final_history_requires_exact_latest_limit_in_display_order():
    assert evaluate_page(final_page())["ok"]
    for ids in ((1,), (1, 2), (4, 3), (3,), (3, 3)):
        result = evaluate_page(final_page(ids))
        assert not result["ok"]
        assert "FINAL_HISTORY_LATEST_PAGE_MISMATCH" in result["error_counts"]


def test_final_cursor_pages_match_exact_older_tuple_and_next_cursor():
    rows = ordered_rows()
    page = final_page((1, 2), request_cursor=cursor(rows[2]), next_cursor=None)
    assert evaluate_page(page)["ok"]
    page["response_next_cursor"] = cursor(rows[0])
    assert "FINAL_HISTORY_NEXT_CURSOR_MISMATCH" in evaluate_page(page)["error_counts"]
    page = final_page(next_cursor=None)
    assert "FINAL_HISTORY_NEXT_CURSOR_MISMATCH" in evaluate_page(page)["error_counts"]


@pytest.mark.parametrize("kind", ["other_owner", "bool_id", "wrong_time", "garbage"])
def test_invalid_request_cursor_is_not_accepted_as_latest_page(kind):
    import base64
    import json

    rows = ordered_rows()
    token = {
        "other_owner": cursor(dict(rows[0], id=99)),
        "bool_id": base64.urlsafe_b64encode(json.dumps({"id": True}).encode()).decode(),
        "wrong_time": cursor(dict(rows[0], logical_time=rows[3]["logical_time"])),
        "garbage": "not/base64",
    }[kind]
    assert not evaluate_page(final_page(request_cursor=token))["ok"]


def test_final_empty_owner_page_is_valid_only_with_no_cursor_and_no_stored_rows():
    page = final_page((), next_cursor=None)
    assert evaluate_page(page, rows=[])["ok"]
    assert not evaluate_page(page)["ok"]
    page["messages"] = [{**message(history_rows()[0]), "id": True}]
    result = evaluate_page(page)
    assert "HISTORY_ITEM_SHAPE_INVALID" in result["error_counts"]


@pytest.mark.parametrize(
    "replacement",
    [
        None,
        {},
        {"errors": ["unreadable"]},
        boundary(checks={}),
        boundary(observed_at_monotonic=float("nan")),
        boundary(observed_at_monotonic=12),
    ],
)
def test_missing_or_unreadable_boundary_fails_closed(replacement):
    page = final_page()
    page["final_boundary"] = replacement
    assert not evaluate_page(page)["ok"]


@pytest.mark.parametrize(
    "check",
    [
        "api_lifecycle_pending_acks",
        "chat_lifecycle_incomplete_commands",
        "chat_lifecycle_unacked_completions",
    ],
)
def test_lifecycle_delivery_must_quiesce_before_final_page_claim(check):
    from scripts.capacity.final_history import quiet_boundary

    value = boundary()
    value["checks"][check] = 1
    assert not quiet_boundary(value)


def test_final_boundary_waits_for_ack_drain_and_fails_closed_at_deadline(monkeypatch):
    from scripts.capacity import final_history as module

    pending = boundary(ok=False)
    pending["checks"]["api_lifecycle_pending_acks"] = 1
    ready = boundary(ok=True)
    observations = [pending, ready]

    async def observe(*_args):
        return observations.pop(0)

    async def exercise():
        monkeypatch.setattr(module, "observe_final_history_boundary", observe)
        result = await module.wait_for_final_history_boundary(
            None, None, None, timeout_seconds=1, poll_seconds=0.001
        )
        assert result is ready and not observations

        async def never_quiet(*_args):
            return pending

        monkeypatch.setattr(module, "observe_final_history_boundary", never_quiet)
        result = await module.wait_for_final_history_boundary(
            None, None, None, timeout_seconds=0.001, poll_seconds=0.001
        )
        assert not result["ok"] and result["checks"] == pending["checks"]
        assert result["errors"] == [
            {
                "source": "deadline",
                "error_type": "FinalBoundaryDeadlineExceeded",
            }
        ]

    asyncio.run(exercise())


def test_final_boundary_rejects_quiet_observation_completed_after_deadline(monkeypatch):
    from scripts.capacity import final_history as module

    ready = boundary(ok=True)
    clock = iter((0.0, 10.001))

    async def late_quiet(*_args):
        return ready

    monkeypatch.setattr(module, "time", SimpleNamespace(monotonic=lambda: next(clock)))
    monkeypatch.setattr(module, "observe_final_history_boundary", late_quiet)
    result = asyncio.run(
        module.wait_for_final_history_boundary(
            None, None, None, timeout_seconds=10, poll_seconds=0.1
        )
    )

    assert not result["ok"]
    assert result["checks"] == ready["checks"]
    assert result["errors"] == [
        {"source": "deadline", "error_type": "FinalBoundaryDeadlineExceeded"}
    ]


def test_final_boundary_never_starts_another_observation_after_deadline(monkeypatch):
    from scripts.capacity import final_history as module

    pending = boundary(ok=False)
    pending["checks"]["api_lifecycle_pending_acks"] = 1
    now = [0.0]
    observations = 0

    async def observe(*_args):
        nonlocal observations
        observations += 1
        if observations > 1:
            pytest.fail("a new observation started after the acceptance deadline")
        now[0] = 9.9
        return pending

    async def cross_deadline(_seconds):
        now[0] = 10.0

    monkeypatch.setattr(module, "time", SimpleNamespace(monotonic=lambda: now[0]))
    monkeypatch.setattr(module.asyncio, "sleep", cross_deadline)
    monkeypatch.setattr(module, "observe_final_history_boundary", observe)
    result = asyncio.run(
        module.wait_for_final_history_boundary(
            None, None, None, timeout_seconds=10, poll_seconds=0.1
        )
    )

    assert observations == 1
    assert not result["ok"]
    assert result["checks"]["api_lifecycle_pending_acks"] == 1
    assert result["errors"] == [
        {"source": "deadline", "error_type": "FinalBoundaryDeadlineExceeded"}
    ]


def test_live_owner_or_pending_work_prevents_final_page_claim():
    page = final_page()
    page["final_boundary"]["checks"]["api_turns"] = 1
    result = evaluate_page(page)
    assert "FINAL_HISTORY_NOT_QUIESCENT" in result["error_counts"]
    # Earlier in-flight pages need not equal a later DB snapshot.
    page["operation"] = "history"
    page["messages"] = [message(history_rows()[0])]
    assert evaluate_page(page)["ok"]


def test_boundary_observes_real_counter_responses_and_sanitizes_read_failure(monkeypatch):
    from scripts.capacity import final_history as module

    monkeypatch.setattr(
        module, "_pending_counts", lambda runtime: dict.fromkeys(module.DB_CHECKS, 0)
    )
    runtime = {
        "API_URL": "http://127.0.0.1:1",
        "CHAT_URL": "http://127.0.0.1:2",
        "FAKE_URL": "http://127.0.0.1:3",
        "INTERNAL_TOKEN": "secret-not-evidence",
    }
    observed = []

    def response(request):
        observed.append(request.url.path)
        bodies = {
            "/metrics": {"roles": {"dialogue": {"active": 0}}},
            "/internal/operations": {"inlineAdmission": {"active": 0, "waiting": 0}},
            "/capacity-local/v1/clip-metrics": {
                "provider": {"active": 0, "waiting": 0},
                "stream_capacity": {"active": 0},
                "rest_lanes": {"control": {"active": 0, "waiting": 0}},
            },
        }
        return httpx.Response(200, json=bodies[request.url.path])

    async def exercise():
        async with httpx.AsyncClient(transport=httpx.MockTransport(response)) as client:
            good = await module.observe_final_history_boundary(client, runtime, "unused")
            assert good["ok"] and len(observed) == 3

            def unreadable(runtime):
                raise ValueError("secret-not-evidence")

            monkeypatch.setattr(module, "_pending_counts", unreadable)
            bad = await module.observe_final_history_boundary(client, runtime, "unused")
            assert not bad["ok"] and bad["errors"][0]["error_type"] == "ValueError"
            assert "secret-not-evidence" not in str(bad)

    asyncio.run(exercise())


def test_json_retry_and_history_request_metadata_are_saved_before_actor_changes(tmp_path):
    async def exercise():
        with _measurements(tmp_path) as m:

            def response(request):
                if request.method == "POST":
                    return httpx.Response(
                        503,
                        headers={"Retry-After": "1"},
                        json={
                            "detail": {"code": "CALL_FINALIZATION_IN_PROGRESS", "retryable": True},
                        },
                    )
                return httpx.Response(
                    200, json={"messages": [message(history_rows()[0])], "next_cursor": None}
                )

            async with httpx.AsyncClient(
                base_url="http://127.0.0.1:1", transport=httpx.MockTransport(response)
            ) as client:
                d = Driver(client, m, SimpleNamespace())
                d.final_history_boundary = boundary()
                user = User(101, "synthetic", 1, call_id=9)
                assert not (
                    await d.json_request(
                        user, "POST", "/api/v1/calls/9/end", "end", {}, expected_call_id=9
                    )
                )[0]
                user.call_id = None
                assert m.requests[0]["call_id"] == 9 and m.requests[0]["expected_call_id"] == 9
                assert m.requests[0]["character_id"] == 1
                assert m.requests[0]["retryable"] is True and m.requests[0]["retry_after"] == "1"
                await d.json_request(user, "GET", "/messages?limit=50", "final_history")
                assert d.histories[0]["request_limit"] == 50
                assert d.histories[0]["request_cursor"] is None
                assert d.histories[0]["final_boundary"] == boundary()
                assert m.requests[0]["ok"] is False

    asyncio.run(exercise())
