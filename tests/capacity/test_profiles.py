"""Capacity promises must fit actual process slots before the workload starts."""

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
RUNNER = ROOT / "scripts/capacity/run.py"


def check(*args):
    return subprocess.run(
        [sys.executable, str(RUNNER), "--check", *args],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=10,
    )


def test_high_load_profile_has_actual_capacity_without_calling_a_provider():
    result = check("--profile", "high-100")
    assert result.returncode == 0, result.stderr
    value = json.loads(result.stdout)
    assert value["assessment"]["slots"] >= 10
    assert value["generation"]["slots"] >= 5
    assert value["target_turns_per_second"] == 100 / 15
    assert value["external_requests"] == 0


def test_undersized_high_load_configuration_is_rejected(tmp_path):
    # A caller changing only worker count must not retain the high100 claim.
    result = check("--profile", "high-100", "--workers", "1")
    assert result.returncode != 0
    assert "assessment capacity" in result.stderr


def test_overload_profile_preserves_a_finite_work_budget():
    result = check("--profile", "overload-100")
    assert result.returncode == 0, result.stderr
    value = json.loads(result.stdout)
    assert value["expected_overload"] is True
    assert value["admission"]["global_limit"] == 24
    assert value["admission"]["member_limit"] == 4
    assert value["target_turns_per_second"] > value["assessment"]["theoretical_tps"]


def test_no_profile_is_misrepresented_as_verified_provider_quota():
    result = check("--profile", "high-100", "--require-confirmed")
    assert result.returncode != 0
    assert "confirmed provider quota" in result.stderr
