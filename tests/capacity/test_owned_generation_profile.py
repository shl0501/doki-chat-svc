from scripts.capacity.profiles import load_profile
from scripts.capacity.runtime import api_capacity_environment, capacity_environment


def test_process_owned_experiment_enables_both_transport_sides_only_explicitly():
    baseline = load_profile("normal-10")
    assert capacity_environment(baseline)["RQC_PROCESS_OWNED_GENERATION_ENABLED"] == "false"
    assert api_capacity_environment(baseline)["CHAT_STREAM_BOUNDED_RELAY_ENABLED"] == "false"
    candidate = {**baseline, "process_owned_generation": True}
    assert capacity_environment(candidate)["RQC_PROCESS_OWNED_GENERATION_ENABLED"] == "true"
    assert api_capacity_environment(candidate)["CHAT_STREAM_BOUNDED_RELAY_ENABLED"] == "true"
    assert (
        capacity_environment(candidate, worker=True)["RQC_PROCESS_OWNED_GENERATION_ENABLED"]
        == "false"
    )


def test_durable_feed_experiment_enables_api_chat_and_assessment_publishers():
    baseline = load_profile('normal-10')
    assert capacity_environment(baseline)['RQC_RUN_EVENTS_ENABLED'] == 'false'
    assert api_capacity_environment(baseline)['CHAT_RUN_EVENTS_ENABLED'] == 'false'
    candidate = {**baseline, 'run_events': True, 'session_heads': True, 'execution_state': True}
    assert capacity_environment(candidate)['RQC_RUN_EVENTS_ENABLED'] == 'true'
    assert capacity_environment(candidate, worker=True)['RQC_RUN_EVENTS_ENABLED'] == 'true'
    assert capacity_environment(candidate)['RQC_SESSION_HEADS_ENABLED'] == 'true'
    assert capacity_environment(candidate)['RQC_EXECUTION_STATE_ENABLED'] == 'true'
    assert api_capacity_environment(candidate)['CHAT_RUN_EVENTS_ENABLED'] == 'true'


def test_api_local_admission_and_due_recovery_are_explicit_profile_choices():
    baseline = load_profile('normal-10')
    env = api_capacity_environment(baseline)
    assert env['CHAT_BOUND_RUN_ADMISSION_ENABLED'] == 'false'
    assert env['CHAT_EVENT_DRIVEN_RECOVERY_ENABLED'] == 'false'
    env = api_capacity_environment(
        {**baseline, 'bound_run_admission': True, 'event_driven_recovery': True})
    assert env['CHAT_BOUND_RUN_ADMISSION_ENABLED'] == 'true'
    assert env['CHAT_EVENT_DRIVEN_RECOVERY_ENABLED'] == 'true'


def test_recovery_cli_rejects_missing_receipt_dependency():
    import pytest

    from scripts.capacity.run import main
    with pytest.raises(SystemExit) as error:
        main(['--profile', 'normal-10', '--event-driven-recovery', '--check'])
    assert error.value.code == 2
