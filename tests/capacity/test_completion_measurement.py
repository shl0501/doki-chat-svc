"""Offline correctness tests only: no listeners, Docker, database, or load."""

import importlib.util
import json
import shutil
import subprocess
import sys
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
