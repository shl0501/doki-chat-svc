"""Regression coverage for the declared local release-verification policy."""

import math

import pytest

from scripts.capacity.profiles import load_profile, validate_profile
from scripts.capacity.runtime import (
    api_capacity_environment,
    capacity_environment,
    driver_timeout_seconds,
    execute,
)


def test_normal1000_probe_declares_real_finite_allocations():
    profile = load_profile("normal-1000-probe")
    result = validate_profile(profile)
    assert (profile["users"], profile["active_users"], profile["duration"]) == (1000, 300, 300)
    assert result["target_turns_per_second"] == 15
    assert result["db_connections"] == 73
    assert result["provider_allocation"]["concurrency"] == 48
    assert result["generation"]["slots"] == 16
    assert result["generation"]["required_slots"] == 11
    assert result["generation"]["conservative_generated_opening_required_slots"] == 13
    assert result["assessment"]["required_slots"] == 27
    assert result["assessment"]["slots"] == 28
    assert result["clip"]["required_slots"] == 3
    assert result["clip"]["slots"] == 4
    assert result["confirmed_provider_quota"] is False
    assert result["synthetic_provider_quota"]["concurrency"] == 64
    assert result["provider_allocation"]["tpm"] == 135_000_000
    assert result["synthetic_provider_quota"]["tpm"] == 160_000_000


def test_pinned_opening_is_labeled_without_claiming_zero_lifecycle_cost():
    result = validate_profile(load_profile("normal-1000-probe"))
    assert result["opening"]["source"] == "pinned"
    assert result["opening"]["model_calls_per_call"] == 0
    assert result["opening"]["calls_per_second"] == 1.875
    assert result["lifecycle"]["session_requests_per_second"] == 1.875
    assert result["lifecycle"]["end_requests_per_second"] == 1.875
    assert result["lifecycle"]["combined_requests_per_second"] == 3.75
    assert result["lifecycle"]["initial_sessions"] == 1000
    assert result["lifecycle"]["execution_slots"] == 4
    assert result["lifecycle"]["http_reserved_slots"] == 4
    assert result["lifecycle"]["measured_service_p95_seconds"] is None
    assert result["lifecycle"]["capacity_proven"] is False


def test_generated_opening_allowance_is_actually_used_to_reject_undersizing():
    profile = load_profile("normal-1000-probe")
    profile.update(opening_source="generated", generation_slots=12)
    with pytest.raises(ValueError, match="generation capacity needs 13"):
        validate_profile(profile)


def test_high_general_opening_budget_needs_at_least54_slots():
    profile = load_profile("normal-1000-probe")
    profile.update(
        rate=1000 / 15,
        opening_source="generated",
        generation_slots=53,
        workers=8,
        worker_slots=16,
        worker_pool=18,
        api_provider_slots=10,
        db_connection_budget=200,
        synthetic_provider_concurrency=256,
    )
    with pytest.raises(ValueError, match="generation capacity needs 54"):
        validate_profile(profile)


def test_clip_demand_cannot_be_omitted_from_capacity_check():
    profile = load_profile("normal-1000-probe")
    profile["api_provider_slots"] = 2
    with pytest.raises(ValueError, match="clip capacity needs 3"):
        validate_profile(profile)


def test_synthetic_quota_stays_finite_and_allocation_is_enforced():
    profile = load_profile("normal-1000-probe")
    profile["synthetic_provider_concurrency"] = 47
    with pytest.raises(ValueError, match="exceeds quota"):
        validate_profile(profile)
    with pytest.raises(ValueError, match="confirmed provider quota"):
        validate_profile(load_profile("normal-1000-probe"), require_confirmed=True)


@pytest.mark.parametrize(
    "field,value",
    [
        ("api_provider_slots", 0),
        ("api_provider_slots", True),
        ("api_finalization_slots", 0),
        ("api_finalization_http_slots", False),
        ("turns_per_call", 0),
        ("lifecycle_overhead_seconds", 0),
        ("lifecycle_overhead_seconds", math.inf),
        ("synthetic_provider_concurrency", True),
        ("synthetic_provider_rpm", 0),
        ("synthetic_provider_tpm", 0),
    ],
)
def test_new_budget_fields_reject_unbounded_or_invalid_values(field, value):
    profile = load_profile("normal-1000-probe")
    profile[field] = value
    with pytest.raises(ValueError):
        validate_profile(profile)


@pytest.mark.parametrize("field", ["dialogue_seconds", "assessment_seconds", "clip_seconds"])
@pytest.mark.parametrize("value", [0, -1, math.nan, math.inf, True])
def test_capacity_durations_must_be_finite_positive_numbers(field, value):
    profile = load_profile("normal-1000-probe")
    profile[field] = value
    with pytest.raises(ValueError):
        validate_profile(profile)


def test_lifecycle_runner_slots_do_not_consume_the_rest_reserve():
    profile = load_profile("normal-1000-probe")
    profile["api_finalization_slots"] = 5
    assert validate_profile(profile)["lifecycle"]["execution_slots"] == 5


def test_lifecycle_http_reserve_cannot_spend_existing_other_lanes():
    profile = load_profile("normal-1000-probe")
    profile["api_finalization_http_slots"] = 48
    with pytest.raises(ValueError, match="REST.*reserve"):
        validate_profile(profile)


def test_runtime_receives_declared_runner_clip_and_finite_timeout():
    profile = load_profile("normal-1000-probe")
    env = api_capacity_environment(profile)
    assert env["CALL_FINALIZATION_CONCURRENCY"] == "4"
    assert env["CHAT_FINALIZATION_HTTP_CONCURRENCY"] == "4"
    assert env["API_PROVIDER_MAX_CONCURRENT"] == "4"
    assert driver_timeout_seconds(profile) == 1200
    profile["api_provider_slots"] = 6
    assert api_capacity_environment(profile)["API_PROVIDER_MAX_CONCURRENT"] == "6"


def test_existing_high_profile_keeps_old_quota_configuration():
    profile = load_profile("high-100")
    result = validate_profile(profile)
    assert result["lifecycle"]["execution_slots"] == 8
    assert result["synthetic_provider_quota"]["concurrency"] == 32
    assert api_capacity_environment(profile)["CALL_FINALIZATION_CONCURRENCY"] == "8"
    assert driver_timeout_seconds(profile) == 420


def test_wrong_opening_source_is_not_silently_counted_as_pinned():
    profile = load_profile("normal-1000-probe")
    profile["opening_source"] = "anything"
    with pytest.raises(ValueError, match="opening_source"):
        validate_profile(profile)


@pytest.mark.parametrize("field,value", [("api_pool", 4), ("api_overflow", 0), ("api_pool", 5.0)])
def test_db_reservation_cannot_understate_the_api_engine_floor(field, value):
    profile = load_profile("normal-1000-probe")
    profile[field] = value
    with pytest.raises(ValueError, match="API engine requires api_pool>=5 and api_overflow>=10"):
        validate_profile(profile)


def test_a_larger_api_pool_is_allowed_inside_the_fleet_budget():
    profile = load_profile("end-throughput-100")
    profile["api_pool"], profile["api_overflow"] = 10, 30
    validate_profile(profile)
    env = api_capacity_environment(profile)
    assert (env["DB_POOL_SIZE"], env["DB_MAX_OVERFLOW"]) == ("10", "30")
    # Seven workers' pools plus this one would not fit the budget; the fence holds.
    profile = load_profile("normal-1000-probe")
    profile["api_pool"], profile["api_overflow"] = 10, 30
    with pytest.raises(ValueError, match="fleet DB connections exceed"):
        validate_profile(profile)


def test_generated_opening_allowance_cannot_claim_actual_fixture_execution(tmp_path):
    profile = load_profile("normal-1000-probe")
    profile["opening_source"] = "generated"
    # The generated-opening planning allowance also needs its extra TPM.
    profile["chat_provider_tpm"] = 60_000_000
    # The arithmetic remains useful, but the real published fixture is pinned.
    assert validate_profile(profile)["generation"]["required_slots"] == 13
    output = tmp_path / "must-not-create-runtime"
    with pytest.raises(ValueError, match="unsupported fixture.*opening_source.*pinned"):
        execute(profile, api_source=tmp_path / "unused-api", output=output)
    assert not output.exists()


def test_planned_generation_tokens_use_later_cycle_max_and_declared_utilization():
    result = validate_profile(load_profile("normal-1000-probe"))
    plan = result["generation"]["token_plan"]
    assert plan["reserved_tokens_per_request"] == 39_899
    assert plan["planned_reservation_tokens_per_minute"] == 35_909_100
    assert plan["configured_tpm"] == 55_000_000
    assert plan["required_tpm_at_target_utilization"] == 51_298_715
    assert plan["billed_tokens"] is False


def test_first_turn_only50m_budget_cannot_pass_later_prompt_plan():
    profile = load_profile("normal-1000-probe")
    profile["chat_provider_tpm"] = 50_000_000
    with pytest.raises(ValueError, match="generation planned TPM needs 51298715"):
        validate_profile(profile)


def test_runtime_and_fleet_use_exact_same_per_role_rpm_tpm_allocations():
    profile = load_profile("normal-1000-probe")
    profile.update(
        chat_provider_rpm=9000,
        chat_provider_tpm=55_000_000,
        worker_provider_rpm=8000,
        worker_provider_tpm=9_000_000,
        api_provider_rpm=7000,
        api_provider_tpm=8_000_000,
    )
    chat = capacity_environment(profile)
    worker = capacity_environment(profile, worker=True)
    api = api_capacity_environment(profile)
    assert (chat["RQC_PROVIDER_RPM"], chat["RQC_PROVIDER_TPM"]) == (9000, 55_000_000)
    assert (worker["RQC_PROVIDER_RPM"], worker["RQC_PROVIDER_TPM"]) == (8000, 9_000_000)
    assert (api["API_PROVIDER_RPM"], api["API_PROVIDER_TPM"]) == ("7000", "8000000")
    totals = validate_profile(profile)["provider_allocation"]
    assert totals["rpm"] == 72_000
    assert totals["tpm"] == 126_000_000


def test_increasing_actual_role_tpm_cannot_outgrow_fleet_declaration():
    profile = load_profile("normal-1000-probe")
    profile["synthetic_provider_tpm"] = 134_999_999
    with pytest.raises(ValueError, match="fleet tpm allocation 135000000 exceeds quota"):
        validate_profile(profile)


@pytest.mark.parametrize("role", ["chat", "worker", "api"])
def test_undersized_role_rpm_fails_even_if_fleet_allocation_fits(role):
    profile = load_profile("normal-1000-probe")
    profile[f"{role}_provider_rpm"] = 100
    with pytest.raises(ValueError, match="RPM capacity"):
        validate_profile(profile)


@pytest.mark.parametrize("role", ["chat", "worker", "api"])
@pytest.mark.parametrize("suffix,value", [("rpm", 0), ("tpm", 0), ("rpm", True), ("tpm", math.inf)])
def test_role_rate_budgets_must_be_finite_positive_integers(role, suffix, value):
    profile = load_profile("normal-1000-probe")
    profile[f"{role}_provider_{suffix}"] = value
    with pytest.raises(ValueError):
        validate_profile(profile)


@pytest.mark.parametrize("value", [0, True, 1.5, math.nan])
def test_invalid_planned_reservation_never_claims_valid_token_capacity(value):
    profile = load_profile("normal-1000-probe")
    profile["planned_generation_reserved_tokens"] = value
    with pytest.raises(ValueError, match="planned_generation_reserved_tokens"):
        validate_profile(profile)


def test_old_profile_keeps10m_role_tpm_and_unknown_token_demand():
    profile = load_profile("high-100")
    assert capacity_environment(profile)["RQC_PROVIDER_TPM"] == 10_000_000
    assert capacity_environment(profile, worker=True)["RQC_PROVIDER_TPM"] == 10_000_000
    assert api_capacity_environment(profile)["API_PROVIDER_TPM"] == "10000000"
    result = validate_profile(profile)
    assert result["generation"]["token_plan"]["reserved_tokens_per_request"] is None
    assert result["generation"]["token_plan"]["required_tpm_at_target_utilization"] is None
