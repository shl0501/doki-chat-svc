"""Residual integrity and attribution regressions using persisted evidence."""
import json
from pathlib import Path

import pytest

from scripts.capacity.completion_measurement_report import (
    artifact_summary,
    command_stage_expectation,
    comparison,
    summarize_command_stages,
    summarize_request_owner,
)


def write_evidence(root, *, include_second=False, baseline=False):
    root.mkdir(exist_ok=True)
    processes = {
        "api-0.command-stages.jsonl": {"label": "api-0", "role": "api", "pid": 11, "generation": 1},
        "api-1.command-stages.jsonl": {"label": "api-1", "role": "api", "pid": 12, "generation": 1},
    }
    if not baseline:
        processes["worker.command-stages.jsonl"] = {
            "label": "worker", "role": "chat", "pid": 13, "generation": 1,
        }
    (root / "command-stage-expectation.json").write_text(json.dumps({
        "roles": ["api"] if baseline else ["api", "chat"],
        "instrumented": {"api": True, "chat": not baseline},
        "processes": processes,
    }))
    for source, process in processes.items():
        if process["label"] == "api-1" and not include_second:
            continue
        row = {
            "schema_version": 1, "event": "command_stage_rejection", "role": process["role"],
            "segment": "preparation", "reason": "probe", "pid": process["pid"],
        }
        marker = {
            "schema_version": 1, "event": "command_stage_drain", "role": process["role"],
            "pid": process["pid"], "final": True, "sequence": 1,
            "records": 1, "dropped": 0, "write_failures": 0,
        }
        (root / source).write_text(json.dumps(row) + "\n" + json.dumps(marker) + "\n")


@pytest.mark.parametrize("empty_file", [False, True])
def test_silent_process_cannot_borrow_its_peers_final_marker(tmp_path, empty_file):
    write_evidence(tmp_path)
    if empty_file:
        (tmp_path / "api-1.command-stages.jsonl").touch()
    gate = artifact_summary(tmp_path, "end100")["command_stages"]["integrity"]
    assert gate["status"] == "incomplete"
    assert gate["missing_evidence_processes"] == ["api-1.command-stages.jsonl"]


def test_wrong_process_marker_does_not_complete_an_expected_process(tmp_path):
    write_evidence(tmp_path, include_second=True)
    path = tmp_path / "api-1.command-stages.jsonl"
    path.write_text(path.read_text().replace('"pid": 12', '"pid": 99'))
    gate = artifact_summary(tmp_path, "end100")["command_stages"]["integrity"]
    assert gate["status"] == "incomplete"
    assert gate["process_identity_mismatches"] == ["api-1.command-stages.jsonl"]


def test_role_only_artifact_cannot_certify_process_completeness(tmp_path):
    write_evidence(tmp_path, include_second=True)
    path = tmp_path / "command-stage-expectation.json"
    value = json.loads(path.read_text())
    del value["processes"]
    path.write_text(json.dumps(value))
    gate = artifact_summary(tmp_path, "end100")["command_stages"]["integrity"]
    assert gate["status"] == "incomplete"


def test_expected_processes_remain_side_aware(tmp_path):
    baseline, current = tmp_path / "baseline", tmp_path / "current"
    write_evidence(baseline, baseline=True, include_second=True)
    write_evidence(current, include_second=True)
    result = comparison(baseline, current, "end100")
    assert result["baseline"]["command_stages"]["integrity"]["status"] == "ok"
    assert result["current"]["command_stages"]["integrity"]["status"] == "ok"
    sides = result["evidence_sides"]["command_stages"]
    assert sides["chat"]["structurally_revised_only"] is True
    assert sides["chat"]["comparable"] is False
    assert sides["api"]["baseline"]["processes"]["api-1.command-stages.jsonl"]["present"] is True
    assert sides["chat"]["baseline"]["processes"] == {}


def test_expectation_uses_launched_process_inventory_and_source_capability(tmp_path):
    chat, api = tmp_path / "chat", tmp_path / "api"

    def write(root, relative, text=""):
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)

    write(api, "app/services/common/command_stages.py")
    write(api, "app/main.py", "await command_stages.stop_and_drain()  # drain_on_shutdown\n")
    inventory = {
        "api-0": {"script": "scripts.capacity.api_server", "pid": 11, "generation": 1,
                  "command_stage_file": "api-0.command-stages.jsonl"},
        "api-1": {"script": "scripts.capacity.api_server", "pid": 12, "generation": 2,
                  "command_stage_file": "api-1-2.command-stages.jsonl"},
        "chat": {"script": "scripts.capacity.chat_server", "pid": 13, "generation": 1,
                 "command_stage_file": "chat.command-stages.jsonl"},
        "worker0": {"script": "scripts.capacity.chat_worker", "pid": 14, "generation": 1,
                    "command_stage_file": "worker0.command-stages.jsonl"},
        "fake": {"script": "scripts.capacity.fake_provider", "pid": 15, "generation": 1},
    }
    expected = command_stage_expectation(chat=chat, api=api, processes=inventory)
    assert expected["processes"] == {
        "api-0.command-stages.jsonl": {"label": "api-0", "role": "api", "pid": 11, "generation": 1},
        "api-1-2.command-stages.jsonl": {
            "label": "api-1", "role": "api", "pid": 12, "generation": 2,
        },
    }
    assert expected["processes_owing_nothing"] == {
        "chat": "the chat tree has no command-stage sink",
        "worker0": "the chat tree has no command-stage sink",
        "fake": "fake_provider is not a command-stage process",
    }


def test_a_process_whose_entrypoint_never_drains_owes_no_evidence(tmp_path):
    """The assessment worker runs from an instrumented tree and still writes nothing.

    Its entrypoint never touches the sink, so a fleet of seven of them would be
    reported as seven silent processes on every single run, and a gate that is
    always incomplete distinguishes nothing.
    """
    chat, api = tmp_path / "chat", tmp_path / "api"

    def write(root, relative, text=""):
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)

    write(chat, "src/relationship_quest_chat/operations/command_stages.py")
    write(
        chat,
        "src/relationship_quest_chat/adapters/http/app.py",
        "await command_stages.stop_and_drain()  # drain_on_shutdown\n",
    )
    write(
        chat,
        "src/relationship_quest_chat/assessment_worker/__main__.py",
        "worker.run_forever(stop=stop)\n",
    )
    inventory = {
        "chat": {"script": "scripts.capacity.chat_server", "pid": 21, "generation": 1,
                 "command_stage_file": "chat.command-stages.jsonl"},
        "worker0": {"script": "scripts.capacity.chat_worker", "pid": 22, "generation": 1,
                    "command_stage_file": "worker0.command-stages.jsonl"},
    }
    expected = command_stage_expectation(chat=chat, api=api, processes=inventory)
    assert list(expected["processes"]) == ["chat.command-stages.jsonl"]
    assert expected["processes_owing_nothing"] == {
        "worker0": "chat_worker never drains the chat sink",
    }
    # The role is still expected, because the chat server does produce evidence.
    assert expected["roles"] == ["chat"]


def test_final_marker_followed_by_records_is_not_terminal_evidence():
    marker = {"schema_version": 1, "event": "command_stage_drain",
              "role": "api", "final": True, "dropped": 0}
    row = {"schema_version": 1, "event": "command_stage_link", "role": "api", "learned": {}}
    gate = summarize_command_stages(sources={"api": [marker, row]})["integrity"]
    assert gate["status"] == "incomplete"


def producer_cases():
    return json.loads((Path(__file__).parent / "fixtures/binding_producer_rows.json").read_text())


@pytest.mark.parametrize("case,expected", [
    ("partial", {"binding_ms": 100.0, "attributed_ms": 60.0, "unattributed_ms": 40.0,
                 "overlapping_attempt_ms": 0.0,
                 "by_reason_ms": {"session_due": 40.0, "session_http": 20.0}}),
    ("excess", {"binding_ms": 100.0, "attributed_ms": 140.0, "unattributed_ms": 0.0,
                "overlapping_attempt_ms": 40.0,
                "by_reason_ms": {"session_due": 80.0, "session_http": 60.0}}),
    ("empty", {"binding_ms": 100.0, "attributed_ms": 0.0, "unattributed_ms": 100.0,
               "overlapping_attempt_ms": 0.0, "by_reason_ms": {}}),
])
def test_actual_api_reason_breakdown_is_attributed(case, expected):
    report = summarize_request_owner([], command_stage_rows=producer_cases()[case])
    assert report["binding_reasons"]["totals"] == expected
    for reason, duration in expected["by_reason_ms"].items():
        assert report["binding_reasons"]["by_reason"][reason]["p50_ms"] == duration


def test_unattributed_and_excess_on_different_owners_do_not_cancel():
    cases = producer_cases()
    report = summarize_request_owner([], command_stage_rows=cases["partial"] + cases["excess"])
    assert report["binding_reasons"]["totals"] == {
        "binding_ms": 200.0, "attributed_ms": 200.0,
        "unattributed_ms": 40.0, "overlapping_attempt_ms": 40.0,
        "by_reason_ms": {"session_due": 120.0, "session_http": 80.0},
    }
