"""Offline correctness tests only: no listeners, Docker, database, or load."""

import hashlib
import importlib.util
import json
import shutil
import subprocess
import sys
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

from scripts.capacity.lifecycle_end_probe import _percentile, _verdict


def verdict(rows, *, api=(), chat=(), results=None):
    return _verdict(
        None,
        SimpleNamespace(requests=rows),
        results if results is not None else [row["ok"] for row in rows],
        sum(row["ok"] for row in rows),
        api,
        chat,
    )


def end(seconds, *, ok=True, status=200):
    return {"operation": "end", "elapsed": seconds, "ok": ok, "status": status}


def test_end_probe_converts_seconds_and_uses_same_nearest_rank_for_gate():
    # Exactly 95/100 ends meet the 3s bound. The old index selected rank 96.
    report = verdict([end(3.0)] * 95 + [end(4.0)] * 5)
    assert report["end_latency_ms"]["p50"] == 3000
    assert report["end_latency_ms"]["p95"] == 3000
    assert report["end_latency_ms"]["p99"] == 4000
    assert report["end_latency_ms"]["max"] == 4000
    assert report["gates"]["end_p95_under_three_seconds"] is True


@pytest.mark.parametrize(
    "values,fraction,want",
    [
        ([4, 1, 3, 2], 0.5, 2),
        ([1, 2, 3, 4], 0.95, 4),
        ([], 0.95, None),
    ],
)
def test_percentile_sorts_and_uses_nearest_rank(values, fraction, want):
    assert _percentile(values, fraction) == want


def test_empty_end_probe_does_not_pass_vacuously():
    report = verdict([])
    assert not report["functional_passed"]
    assert not report["gates"]["every_request_ended"]
    assert report["end_latency_ms"]["p95"] is None


def test_rejection_events_are_counted_and_http_errors_are_not_all_called_503():
    report = verdict(
        [end(0.1, ok=False, status=500)],
        api=[
            {
                "event": "api.capacity.event",
                "reason": "observer_capacity_full",
            }
        ],
        chat=[{"event": "db.call_rejected"}],
    )
    assert report["api_reject_reasons"] == {"observer_capacity_full": 1}
    assert report["chat_rejection_events"] == 1
    assert report["end_counts"]["http_503"] == 0
    assert report["end_counts"]["failed"] == 1
    assert not report["functional_passed"]


def test_telemetry_envelope_cannot_be_treated_as_events():
    with pytest.raises(ValueError, match="event sequence"):
        verdict([end(0.1)], api={"events": [], "ok": True})


def sidecar(module):
    name = f"scripts.capacity.{module}"
    assert importlib.util.find_spec(name) is not None, "measurement sidecar must exist"
    return __import__(name, fromlist=[module])


def test_raw_reducer_preserves_failures_and_recalculates_ms():
    report = sidecar("completion_measurement_report")
    rows = [
        end(1),
        end(2, ok=False, status=503),
        {
            "operation": "message",
            "elapsed": 0.25,
            "ok": True,
            "status": 200,
        },
    ]
    result = report.summarize_requests(rows)
    assert result["requests"] == 3
    assert result["failures"] == 1
    assert result["error_rate"] == pytest.approx(1 / 3)
    assert result["end_latency_ms"]["p50_ms"] == 1000
    assert result["end_latency_ms"]["p95_ms"] == 2000
    assert result["operations"]["message"]["count"] == 1


def test_phase_reducer_retains_missing_and_signed_state_before_completion():
    report = sidecar("completion_measurement_report")
    result = report.summarize_phases(
        [
            {
                "run_id": "one",
                "chat_completed_at": "2026-09-12T00:00:00+00:00",
                "api_received_at": "2026-09-12T00:00:02+00:00",
                "api_state_applied_at": "2026-09-12T00:00:01+00:00",
                "api_settled_at": "2026-09-12T00:00:03+00:00",
            },
            {"run_id": "two"},
        ]
    )
    phase = result["received_to_state"]
    assert phase["missing"] == 1
    assert phase["negative"] == 1
    assert phase["latency_ms"]["p50_ms"] == -1000
    assert result["ready_to_settlement"]["latency_ms"]["p50_ms"] == 1000


def test_schedule_counts_do_not_drop_busy_arrivals():
    report = sidecar("completion_measurement_report")
    result = report.summarize_schedule(
        [
            {"outcome": "started"},
            {"outcome": "busy"},
            {"outcome": "started"},
        ],
        planned=4,
        window=2,
    )
    assert result["planned"] == 4
    assert result["recorded"] == 3
    assert result["unrecorded"] == 1
    assert result["missed_busy"] == 1
    assert result["started_tps"] == 1


def saved_baseline(tmp_path, profile):
    tmp_path.mkdir(exist_ok=True)
    manifest = {
        "profile": profile,
        "processes": [
            "fake",
            "chat",
            "api",
            *[f"worker{i}" for i in range(profile["workers"])],
        ],
    }
    (tmp_path / "manifest.json").write_text(json.dumps(manifest))
    (tmp_path / "runtime.json").write_text(
        json.dumps(
            {
                "PROFILE": profile,
                "INTERNAL_TOKEN": "private-must-not-be-copied",
            }
        )
    )
    return tmp_path


def test_saved_profile_replayed_without_current_defaults_or_secrets(tmp_path):
    from scripts.capacity.lifecycle_end_probe import profile_for

    runner = sidecar("completion_measurement_run")
    profile = profile_for()
    profile["api_finalization_slots"] = 4
    profile["api_finalization_http_slots"] = 4
    baseline = saved_baseline(tmp_path, profile)
    result = runner.saved_profile(baseline, "end100")
    assert result == profile
    assert "private-must-not-be-copied" not in json.dumps(result)
    profile["workers"] = 2
    saved_baseline(tmp_path, profile)
    with pytest.raises(ValueError):
        runner.saved_profile(baseline, "end100")


def test_default_check_cannot_launch_anything(tmp_path):
    from scripts.capacity.lifecycle_end_probe import profile_for

    sidecar("completion_measurement_run")
    profile = profile_for()
    profile["api_finalization_slots"] = profile["api_finalization_http_slots"] = 4
    baseline = saved_baseline(tmp_path / "baseline", profile)
    output = tmp_path / "must-not-exist"
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "scripts.capacity.completion_measurement_run",
            "--scenario",
            "end100",
            "--baseline",
            str(baseline),
            "--output",
            str(output),
            "--api-source",
            str(tmp_path / "absent-api"),
        ],
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["execution_requested"] is False
    assert not output.exists()
    assert "private-must-not-be-copied" not in result.stdout + result.stderr


def test_rejection_reducer_scans_real_events_and_preserves_missing_telemetry(tmp_path):
    from scripts.capacity.completion_measurement_report import rejection_evidence
    from scripts.capacity.telemetry import TelemetrySink

    sink = TelemetrySink(tmp_path / "api.telemetry.jsonl")
    sink.emit({"event": "api.capacity.event", "reason": "capacity_wait_expired"})
    sink.close()
    (tmp_path / "chat.log").write_text('INFO {"event":"db.call_rejected"}\n')
    result = rejection_evidence(tmp_path)
    assert result["api"]["capacity_reasons"] == {"capacity_wait_expired": 1}
    assert result["api"]["telemetry_ok"] is True
    assert result["chat"]["telemetry_ok"] is False
    assert result["chat"]["log_rejection_events"] == {"db.call_rejected": 1}


def test_missing_artifacts_are_not_reported_as_a_success(tmp_path):
    from scripts.capacity.completion_measurement_report import artifact_summary

    report = artifact_summary(tmp_path, "end100")
    assert report["raw_requests_present"] is False
    assert report["original_passed"] is None
    assert report["requests"]["error_rate"] is None
    assert report["database_phases"] is None


def test_profile_mismatch_rejected_without_leaking_runtime(tmp_path):
    from scripts.capacity.completion_measurement_run import saved_profile
    from scripts.capacity.lifecycle_end_probe import profile_for

    profile = profile_for()
    saved_baseline(tmp_path, profile)
    (tmp_path / "runtime.json").write_text(
        json.dumps(
            {
                "PROFILE": {},
                "INTERNAL_TOKEN": "never-print-this",
            }
        )
    )
    with pytest.raises(ValueError, match="profiles disagree") as caught:
        saved_profile(tmp_path, "end100")
    assert "never-print-this" not in str(caught.value)


def test_source_guard_rejects_main_checkout_even_with_matching_package_name(tmp_path):
    guard = sidecar("completion_measurement_identity")
    chat, api = tmp_path / "chat-worktree", tmp_path / "api-worktree"
    origins = {
        "relationship_quest_chat": str(chat / "src/relationship_quest_chat/__init__.py"),
        "app": str(api / "app/__init__.py"),
        "scripts.capacity": str(chat / "scripts/capacity/__init__.py"),
    }
    guard.validate_origins(origins, chat=chat, api=api)
    origins["relationship_quest_chat"] = str(
        tmp_path / "main/src/relationship_quest_chat/__init__.py"
    )
    with pytest.raises(ValueError, match="source origin"):
        guard.validate_origins(origins, chat=chat, api=api)


def test_runtime_guard_rejects_stale_sources_and_extra_replicas(tmp_path):
    guard = sidecar("completion_measurement_identity")
    chat, api = tmp_path / "chat", tmp_path / "api"
    profile = {"users": 1000, "workers": 7}
    config = {"SOURCE_CHAT": str(chat), "SOURCE_API": str(api), "PROFILE": profile}
    guard.validate_runtime(config, chat=chat, api=api, profile=profile)
    with pytest.raises(ValueError):
        guard.validate_runtime(
            {**config, "SOURCE_API": str(tmp_path / "old-api")}, chat=chat, api=api, profile=profile
        )
    with pytest.raises(ValueError):
        guard.validate_runtime(
            {**config, "API_URLS": ["http://127.0.0.1:1"]}, chat=chat, api=api, profile=profile
        )


def test_child_bootstrap_pins_worktree_over_api_scripts_and_editable_install(tmp_path):
    from scripts.capacity import completion_measurement_identity as guard
    from scripts.capacity.runtime import clean_environment

    chat, api, output = (tmp_path / name for name in ("chat", "api", "output"))
    for path in (
        chat / "src/relationship_quest_chat",
        chat / "scripts/capacity",
        api / "app",
        api / "scripts",
        output,
    ):
        path.mkdir(parents=True)
    for path in (
        chat / "src/relationship_quest_chat/__init__.py",
        chat / "scripts/capacity/__init__.py",
        api / "app/__init__.py",
        api / "scripts/__init__.py",
    ):
        path.write_text("")
    (api / "scripts/stage_preflight.py").write_text("MARKER = 'migration-helper'\n")
    shutil.copyfile(guard.__file__, chat / "scripts/capacity/completion_measurement_identity.py")
    profile = {"users": 1000, "workers": 7}
    config = {
        "SOURCE_CHAT": str(chat),
        "SOURCE_API": str(api),
        "PROFILE": profile,
        "INTERNAL_TOKEN": "never-expose-this",
    }
    (output / "runtime.json").write_text(json.dumps(config))
    env = guard.guarded_environment(clean_environment, api=api, profile=profile)(chat, output)
    command = [
        sys.executable,
        "-c",
        ("import scripts.capacity, scripts.stage_preflight;print(scripts.stage_preflight.MARKER)"),
    ]
    result = subprocess.run(command, cwd=api, env=env, capture_output=True, text=True, timeout=15)
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "migration-helper"
    proof = json.loads(next((output / "source-identities").glob("*.json")).read_text())
    assert proof["origins"]["scripts.capacity"] == str(chat / "scripts/capacity/__init__.py")
    assert proof["origins"]["app"] == str(api / "app/__init__.py")
    assert "never-expose-this" not in json.dumps(proof)
    config["SOURCE_API"] = str(tmp_path / "stale-api")
    (output / "runtime.json").write_text(json.dumps(config))
    failed = subprocess.run(command, cwd=api, env=env, capture_output=True, text=True, timeout=15)
    assert failed.returncode == 78
    assert "migration-helper" not in failed.stdout
    assert "never-expose-this" not in failed.stdout + failed.stderr


def running_proof_fixture(tmp_path):
    chat, api = tmp_path / "chat", tmp_path / "api"
    profile = {"workers": 1}
    config = {"SOURCE_CHAT": str(chat), "SOURCE_API": str(api), "PROFILE": profile}
    (tmp_path / "source-identities").mkdir()
    inventory = {
        role: {"pid": pid} for pid, role in enumerate(("fake", "chat", "api", "worker0"), 1)
    }
    proofs = {}
    for role, entry in inventory.items():
        runtime = tmp_path / ("worker0-runtime.json" if role == "worker0" else "runtime.json")
        runtime.write_text(json.dumps(config))
        proof = {
            "pid": entry["pid"],
            "role": role,
            "profile": profile,
            "origins": {
                "relationship_quest_chat": str(chat / "src/relationship_quest_chat/__init__.py"),
                "app": str(api / "app/__init__.py"),
                "scripts.capacity": str(chat / "scripts/capacity/__init__.py"),
            },
            "runtime_path": str(runtime),
            "runtime_sha256": hashlib.sha256(runtime.read_bytes()).hexdigest(),
        }
        path = tmp_path / "source-identities" / f"{entry['pid']}.json"
        if role != "worker0":
            path.write_text(json.dumps(proof))
        proofs[role] = (path, proof)
    processes = {}
    for role, entry in inventory.items():
        process = SimpleNamespace(pid=entry["pid"], returncode=None)
        process.poll = lambda process=process: process.returncode
        processes[role] = process
    return dict(
        output=tmp_path,
        config=config,
        inventory=inventory,
        chat=chat,
        api=api,
        profile=profile,
        processes=processes,
    ), proofs


@pytest.mark.parametrize("initial_partial", [False, True])
def test_live_worker_proof_can_arrive_after_verification_starts(
    tmp_path,
    monkeypatch,
    initial_partial,
):
    from scripts.capacity.completion_measurement_identity import (
        publish_identity,
        verify_running_sources,
    )

    kwargs, proofs = running_proof_fixture(tmp_path)
    path, proof = proofs["worker0"]
    # A completed --check process has a different PID and cannot prove the live worker.
    (path.parent / "999.json").write_text(json.dumps({**proof, "pid": 999}))
    if initial_partial:
        path.write_text('{"pid":')
    attempted = threading.Event()
    original_read = type(path).read_text

    def observed_read(current, *args, **kwargs):
        try:
            return original_read(current, *args, **kwargs)
        finally:
            if current == path:
                attempted.set()

    monkeypatch.setattr(type(path), "read_text", observed_read)
    errors = []

    def publish_later():
        try:
            assert attempted.wait(1)
            if initial_partial:
                path.write_text(json.dumps(proof))  # Simulate an older publisher finishing.
            else:
                publish_identity(path, proof)
        except Exception as exc:
            errors.append(exc)

    publisher = threading.Thread(target=publish_later)
    publisher.start()
    try:
        result = verify_running_sources(**kwargs)
        assert result["worker0"]["pid"] == 4
        assert set(result) == {"fake", "chat", "api", "worker0"}
    finally:
        publisher.join(timeout=1)
    assert not errors


def test_source_wait_has_one_bounded_deadline(tmp_path, monkeypatch):
    from scripts.capacity import completion_measurement_identity as guard

    kwargs, proofs = running_proof_fixture(tmp_path)
    proofs["chat"][0].unlink()  # Multiple missing PIDs share the same overall deadline.
    clock = [0.0]
    monkeypatch.setattr(
        guard,
        "time",
        SimpleNamespace(
            monotonic=lambda: clock[0],
            sleep=lambda seconds: clock.__setitem__(0, clock[0] + seconds),
        ),
        raising=False,
    )
    with pytest.raises(TimeoutError, match="worker0"):
        guard.verify_running_sources(**kwargs, timeout_seconds=0.2)
    assert clock[0] == pytest.approx(0.2)


@pytest.mark.parametrize("exiting_role", ["worker0", "api"])
def test_source_wait_detects_child_exit_while_worker_proof_is_missing(
    tmp_path,
    monkeypatch,
    exiting_role,
):
    from scripts.capacity import completion_measurement_identity as guard

    kwargs, _ = running_proof_fixture(tmp_path)
    clock = [0.0]

    def sleep(seconds):
        clock[0] += seconds
        kwargs["processes"][exiting_role].returncode = 78

    monkeypatch.setattr(
        guard, "time", SimpleNamespace(monotonic=lambda: clock[0], sleep=sleep), raising=False
    )
    with pytest.raises(RuntimeError, match=f"{exiting_role}.*exited"):
        guard.verify_running_sources(**kwargs, timeout_seconds=30)
    assert clock[0] == pytest.approx(0.05)


def test_complete_but_wrong_proof_fails_without_waiting(tmp_path):
    from scripts.capacity.completion_measurement_identity import verify_running_sources

    kwargs, proofs = running_proof_fixture(tmp_path)
    path, proof = proofs["worker0"]
    path.write_text(json.dumps({**proof, "pid": 999}))
    with pytest.raises(ValueError, match="different process"):
        verify_running_sources(**kwargs)


def test_identity_publication_leaves_no_partial_final_file_on_serialization_error(tmp_path):
    from scripts.capacity import completion_measurement_identity as guard

    assert hasattr(guard, "publish_identity"), "identity publication must be atomic"
    path = tmp_path / "123.json"
    with pytest.raises(TypeError):
        guard.publish_identity(path, {"pid": 123, "unserializable": object()})
    assert not path.exists()
    assert not list(tmp_path.iterdir())


def test_identity_publication_is_atomic_and_does_not_overwrite(tmp_path, monkeypatch):
    from scripts.capacity import completion_measurement_identity as guard

    assert hasattr(guard, "publish_identity"), "identity publication must be atomic"
    path = tmp_path / "123.json"
    evidence = {"pid": 123, "role": "worker0"}
    writing, finish = threading.Event(), threading.Event()

    def paused_dump(value, handle, **kwargs):
        payload = json.dumps(value)
        handle.write(payload[:5])
        handle.flush()
        writing.set()
        assert finish.wait(1)
        handle.write(payload[5:])

    monkeypatch.setattr(guard.json, "dump", paused_dump)
    errors = []

    def publish():
        try:
            guard.publish_identity(path, evidence)
        except Exception as exc:
            errors.append(exc)

    publisher = threading.Thread(target=publish)
    publisher.start()
    try:
        assert writing.wait(1)
        assert not path.exists()
    finally:
        finish.set()
        publisher.join(timeout=1)
    assert not errors
    assert json.loads(path.read_text()) == evidence
    assert path.stat().st_mode & 0o777 == 0o600
    with pytest.raises(FileExistsError):
        guard.publish_identity(path, {"pid": 999})
    assert json.loads(path.read_text()) == evidence
    assert list(tmp_path.iterdir()) == [path]


def test_every_launched_process_gets_its_own_command_stage_destination():
    """A destination has to be wired, and one file per process, not one shared.

    clean_environment deliberately keeps almost nothing from the caller, so an
    inherited COMMAND_STAGE_LOG never survives into a child. That is correct, and
    it is also why the destination has to be chosen here or there is none.
    """
    import os

    from scripts.capacity.runtime import clean_environment

    source = Path("scripts/capacity/runtime.py").read_text()
    launch = source.split("def launch(descriptor", 1)[1].split("\n        for descriptor", 1)[0]
    assert '"COMMAND_STAGE_LOG": str(output / f"{artifact}.command-stages.jsonl")' in launch

    os.environ["COMMAND_STAGE_LOG"] = "/tmp/should-not-be-inherited.jsonl"
    try:
        inherited = clean_environment(Path("."), Path("/tmp"))
    finally:
        del os.environ["COMMAND_STAGE_LOG"]
    assert "COMMAND_STAGE_LOG" not in inherited


def test_the_expectation_names_only_the_roles_whose_tree_has_a_sink(tmp_path):
    from scripts.capacity.completion_measurement_report import command_stage_expectation

    chat, api = tmp_path / "chat", tmp_path / "api"
    (api / "app/services/common").mkdir(parents=True)
    (api / "app/services/common/command_stages.py").write_text("")
    (chat / "src/relationship_quest_chat/operations").mkdir(parents=True)
    # Baseline Chat has no command-stage module at all, so it owes no evidence.
    expectation = command_stage_expectation(chat=chat, api=api)
    assert expectation["roles"] == ["api"]
    assert expectation["instrumented"] == {"api": True, "chat": False}

    (chat / "src/relationship_quest_chat/operations/command_stages.py").write_text("")
    assert command_stage_expectation(chat=chat, api=api)["roles"] == ["api", "chat"]


def summary_for(*, observed, expected, instrumented):
    return {
        "command_stage_expectation": {"instrumented": instrumented},
        "command_stages": {
            "integrity": {"observed_roles": observed, "expected_roles": expected}
        },
    }


def test_a_side_with_no_sink_is_reported_as_revised_only_not_as_a_difference():
    """Comparing a populated side against a structurally empty one is not a result."""
    from scripts.capacity.completion_measurement_report import _evidence_sides

    sides = _evidence_sides(
        summary_for(observed=["api"], expected=["api"], instrumented={"api": True, "chat": False}),
        summary_for(
            observed=["api", "chat"], expected=["api", "chat"],
            instrumented={"api": True, "chat": True},
        ),
    )["command_stages"]
    assert sides["api"]["side"] == "both" and sides["api"]["comparable"] is True
    assert sides["chat"]["side"] == "revised_only"
    assert sides["chat"]["comparable"] is False
    assert sides["chat"]["structurally_revised_only"] is True


def test_a_revised_side_that_simply_failed_to_report_is_not_excused():
    from scripts.capacity.completion_measurement_report import _evidence_sides

    sides = _evidence_sides(
        summary_for(
            observed=["api", "chat"], expected=["api", "chat"],
            instrumented={"api": True, "chat": True},
        ),
        summary_for(
            observed=["api"], expected=["api", "chat"],
            instrumented={"api": True, "chat": True},
        ),
    )["command_stages"]
    assert sides["chat"]["side"] == "baseline_only"
    assert sides["chat"]["structurally_revised_only"] is False
    assert sides["chat"]["current"]["expected"] is True
