import copy

import pytest

from scripts.capacity import audit


def rejected_opening():
    return {
        "member_id": 101,
        "character_id": 7,
        "call_id": 9,
        "client_message_id": None,
        "api_turn_id": None,
        "kind": "opening",
        "status": "rejected",
        "accepted": False,
        "end_expected": True,
    }


def closed_call():
    return {
        "api_turns": [],
        "jobs": [],
        "dialogue": [],
        "calls": [
            {
                "id": 9,
                "member_id": 101,
                "character_id": 7,
                "status": "ended",
                "ended_at": "time",
                "mission_cleared": False,
            }
        ],
        "intents": [
            {
                "call_id": 9,
                "run_id": "run",
                "end_requested_at": "time",
                "completed_at": "time",
                "call_end_history_id": 11,
            }
        ],
        "markers": [{"id": 11, "video_chatting_id": 9}],
        "runs": [
            {"id": "run", "user_id": "101", "status": "COMPLETED", "assessed_through_turn": 0}
        ],
        "aggregates": [{"run_id": "run", "assessed_through_turn": 0}],
        "projections": [{"run_id": "run", "requested_version": 0, "processed_version": 0}],
        "finalizations": [
            {
                "run_id": "run",
                "state": "succeeded",
                "settlement": {"passed": False},
                "lease_token": None,
                "lease_until": None,
            }
        ],
        "settlements": [{"run_id": "run", "outcome": "FAIL"}],
        "api_settlements": [{"run_id": "run", "outcome": "FAIL"}],
    }


def test_missing_turn_opening_is_strictly_audited_by_owned_call_binding(monkeypatch):
    original = rejected_opening()
    data = closed_call()

    def collect(expected, runtime):
        expected[0]["run_id"] = "run"
        return data

    monkeypatch.setattr(audit, "_collect", collect)
    result = audit.audit_expected([original])
    assert result["ok"]
    assert result["summary"]["expected_rejected"] == 1
    assert result["summary"]["end_expected_entries"] == 1
    assert result["summary"].get("expected_accepted", 0) == 0
    assert result["enriched"][0]["client_message_id"] is None
    assert result["enriched"][0]["api_turn_id"] is None
    assert "run_id" not in original


@pytest.mark.parametrize(
    "mutation",
    [
        lambda d: d["calls"][0].update(member_id=102),
        lambda d: d["calls"][0].update(character_id=8),
        lambda d: d["intents"][0].update(run_id="different"),
        lambda d: d["runs"][0].update(user_id="102"),
        lambda d: d["calls"].clear(),
        lambda d: d["intents"].clear(),
        lambda d: d["intents"].append(dict(d["intents"][0])),
    ],
)
def test_missing_turn_opening_cannot_guess_call_identity(mutation):
    data = closed_call()
    mutation(data)
    result = audit._evaluate([dict(rejected_opening(), run_id="run")], data)
    assert not result["ok"]
    assert result["unverifiable_count"] > 0


@pytest.mark.parametrize(
    "mutation,code",
    [
        (
            lambda d: d["jobs"].append(
                {
                    "job_id": "j",
                    "run_id": "run",
                    "turn_no": 0,
                    "client_message_id": "opening-real",
                    "status": "READY",
                }
            ),
            "REJECTED_MESSAGE_HAS_GENERATION_OR_DIALOGUE",
        ),
        (
            lambda d: d["api_turns"].append(
                {
                    "id": "t",
                    "member_id": 101,
                    "character_id": 7,
                    "video_chatting_id": 9,
                    "operation_kind": "opening",
                    "chat_svc_run_id": "run",
                    "client_message_id": "opening-real",
                    "status": "completed",
                }
            ),
            "REJECTED_MESSAGE_COMPLETED_IN_API",
        ),
        (lambda d: d["calls"][0].update(status="active"), "CALL_END_NOT_DURABLE"),
        (lambda d: d["markers"].clear(), "CALL_END_MARKER_MISSING_OR_DUPLICATE"),
        (lambda d: d["finalizations"].clear(), "FINALIZATION_LEDGER_NOT_SUCCEEDED"),
        (lambda d: d["settlements"].clear(), "SETTLEMENT_COUNT_NOT_ONE_IN_BOTH_DATABASES"),
    ],
)
def test_rejected_opening_has_no_success_and_requires_finite_end(mutation, code):
    data = closed_call()
    mutation(data)
    result = audit._evaluate([dict(rejected_opening(), run_id="run")], data)
    assert not result["ok"]
    assert code in result["error_counts"]


def test_normal_rejected_message_still_requires_end_proof():
    row = dict(rejected_opening(), kind="message", client_message_id="rejected", run_id="run")
    data = closed_call()
    data["intents"][0]["completed_at"] = None
    result = audit._evaluate([row], data)
    assert not result["ok"]
    assert "CALL_END_INTENT_NOT_COMPLETE" in result["error_counts"]


@pytest.mark.parametrize(
    "change",
    [
        {"kind": "message"},
        {"accepted": True},
        {"status": "committed"},
        {"call_id": None},
        {"character_id": None},
        {"member_id": True},
    ],
)
def test_missing_id_fallback_is_not_generalized_to_unidentifiable_requests(monkeypatch, change):
    monkeypatch.setattr(audit, "_collect", lambda *args: pytest.fail("must reject before DB read"))
    with pytest.raises(audit.AuditError):
        audit.audit_expected([dict(rejected_opening(), **change)])


@pytest.mark.parametrize("kind,client_id", [("opening", None), ("message", "rejected-message")])
def test_collector_loads_bound_run_for_rejection_without_inventing_turn_ids(
    monkeypatch, kind, client_id
):
    from contextlib import nullcontext

    data = closed_call()
    queried = []
    monkeypatch.setattr(audit, "_connection", lambda *args: nullcontext(None))

    def rows(conn, query, args):
        queried.append((query, args))
        for table, key in (
            ("FROM video_chatting ", "calls"),
            ("FROM call_finalization_intent ", "intents"),
            ("FROM runtime.chapter_runs ", "runs"),
        ):
            if table in query:
                return copy.deepcopy(data[key])
        return []

    monkeypatch.setattr(audit, "_rows", rows)
    row = dict(rejected_opening(), kind=kind, client_message_id=client_id)
    audit._collect([row], "unused-runtime")
    assert row.get("run_id") == "run"
    assert row["client_message_id"] == client_id
    assert row["api_turn_id"] is None
    assert any("FROM runtime.generation_jobs " in q and args == (["run"],) for q, args in queried)


def opening_retry_evidence():
    data = closed_call()
    segments = [{"text": "canonical opening"}]
    data["jobs"] = [
        {
            "job_id": "opening-job",
            "run_id": "run",
            "client_message_id": "opening-real",
            "status": "READY",
            "turn_no": 0,
            "committed_turn_no": 0,
            "attempts": 1,
            "committed_segments": segments,
        }
    ]
    data["api_turns"] = [
        {
            "id": "opening-turn",
            "member_id": 101,
            "character_id": 7,
            "client_message_id": "opening-real",
            "chat_svc_run_id": "run",
            "generation_job_id": "opening-job",
            "generation_attempt": 1,
            "terminal_event_id": 1,
            "status": "completed",
            "operation_kind": "opening",
            "video_chatting_id": 9,
        }
    ]
    data["events"] = [
        {
            "job_id": "opening-job",
            "event_id": 1,
            "event_type": "output_ready",
            "payload": {"attempt": 1, "segments": segments},
        }
    ]
    data["history"] = [
        {
            "chat_stream_turn_id": "opening-turn",
            "chat_segment_index": 0,
            "sender_type": "character",
            "content": None,
        }
    ]
    rejected = dict(rejected_opening(), run_id="run", opening_request_attempt=1)
    committed = dict(
        rejected,
        status="committed",
        opening_request_attempt=2,
        api_turn_id="opening-turn",
        client_message_id="opening-real",
        generation_job_id="opening-job",
        generation_attempt=1,
        terminal_event_id=1,
        turn_no=0,
        http_segments=segments,
    )
    return [rejected, committed], data


def test_explicit_same_call_opening_retry_checks_success_without_erasing_rejection():
    expected, data = opening_retry_evidence()
    original = copy.deepcopy(expected)
    result = audit._evaluate(expected, data)
    assert result["ok"], result
    assert result["summary"]["expected_unique"] == 1
    assert result["summary"].get("expected_rejected", 0) == 0
    assert result["summary"]["expected_accepted"] == 1
    assert result["summary"]["rejected_opening_attempts_with_proven_retry"] == 1
    assert expected == original
    assert expected[0]["status"] == "rejected" and expected[0]["api_turn_id"] is None


@pytest.mark.parametrize("field,value", [("call_id", 10), ("member_id", 102), ("character_id", 8)])
def test_other_call_member_or_character_success_cannot_redeem_opening_rejection(field, value):
    expected, data = opening_retry_evidence()
    expected[1][field] = value
    result = audit._evaluate(expected, data)
    assert not result["ok"]
    assert "REJECTED_MESSAGE_HAS_GENERATION_OR_DIALOGUE" in result["error_counts"]
    assert not result["summary"].get("rejected_opening_attempts_with_proven_retry")


@pytest.mark.parametrize(
    "field", ["run_id", "api_turn_id", "client_message_id", "generation_job_id"]
)
def test_opening_retry_conflicting_identity_never_redeems_rejection(field):
    expected, data = opening_retry_evidence()
    expected[0][field] = "conflicting-identity"
    result = audit._evaluate(expected, data)
    assert not result["ok"]
    assert "OPENING_RETRY_IDENTITY_CONFLICT" in result["error_counts"]
    assert not result["summary"].get("rejected_opening_attempts_with_proven_retry")


@pytest.mark.parametrize("attempts", [(None, 2), (1, 3), (2, 1), (1, 1), (True, 2)])
def test_retry_requires_explicit_complete_ordered_attempt_association(attempts):
    expected, data = opening_retry_evidence()
    for row, number in zip(expected, attempts, strict=True):
        row["opening_request_attempt"] = number
    result = audit._evaluate(expected, data)
    assert not result["ok"] and result["unverifiable_count"] > 0
    assert not result["summary"].get("rejected_opening_attempts_with_proven_retry")


def test_duplicate_turn_zero_job_cannot_hide_behind_successful_retry():
    expected, data = opening_retry_evidence()
    data["jobs"].append(
        dict(data["jobs"][0], job_id="extra-job", client_message_id="other-opening")
    )
    result = audit._evaluate(expected, data)
    assert not result["ok"]
    assert "OPENING_RETRY_CANONICAL_CARDINALITY_INVALID" in result["error_counts"]


def test_successful_opening_replays_each_require_exact_wire_evidence():
    expected, data = opening_retry_evidence()
    expected.append(dict(expected[-1], opening_request_attempt=3))
    assert audit._evaluate(expected, data)["ok"]
    expected[-1]["http_segments"] = [{"text": "wrong replay"}]
    result = audit._evaluate(expected, data)
    assert not result["ok"]
    assert "REPLAY_HTTP_SEGMENT_TEXT_MISMATCH" in result["error_counts"]


def test_rejected_group_without_success_keeps_negative_absence_check():
    expected, data = opening_retry_evidence()
    expected = [expected[0], dict(expected[0], opening_request_attempt=2)]
    result = audit._evaluate(expected, data)
    assert not result["ok"]
    assert "REJECTED_MESSAGE_HAS_GENERATION_OR_DIALOGUE" in result["error_counts"]


def test_first_successful_retry_gets_full_history_and_end_proof():
    expected, data = opening_retry_evidence()
    data["history"].clear()
    data["intents"][0]["completed_at"] = None
    result = audit._evaluate(expected, data)
    assert not result["ok"]
    assert "API_HISTORY_REFERENCE_GAP_OR_DUPLICATE" in result["error_counts"]
    assert "CALL_END_INTENT_NOT_COMPLETE" in result["error_counts"]
