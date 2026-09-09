import sys
import pytest
from scripts.capacity import fleet_load, runtime
from scripts.capacity.profiles import load_profile


@pytest.mark.parametrize('enabled', [False, True])
def test_cli_records_explicit_experiment_without_changing_profile(monkeypatch, enabled):
    captured = {}
    monkeypatch.setattr(runtime, 'execute', lambda profile, **kw: captured.update(profile=profile) or 0)
    args = ['fleet-load', '--profile', 'normal-1000-probe', '--api-source', '/unused', '--output', '/unused']
    if enabled:
        args.append('--reserve-receipt-slot')
    monkeypatch.setattr(sys, 'argv', args)
    with pytest.raises(SystemExit) as stopped:
        fleet_load.main()
    assert stopped.value.code == 0
    profile = captured['profile']
    assert profile['reserve_receipt_slot'] is enabled
    baseline = load_profile('normal-1000-probe')
    assert all(profile[key] == value for key, value in baseline.items() if key != 'reserve_receipt_slot')
    assert runtime.driver_timeout_seconds(profile) == 1200
    off = dict(profile, reserve_receipt_slot=False)
    on = dict(profile, reserve_receipt_slot=True)
    assert fleet_load.chat_allocations(off, 2) == fleet_load.chat_allocations(on, 2)
    assert fleet_load.api_load_allocations(off, 2) == fleet_load.api_load_allocations(on, 2)
    off_env, on_env = runtime.api_capacity_environment(off), runtime.api_capacity_environment(on)
    assert off_env.pop('CHAT_RECEIPT_RESERVED_SLOT_ENABLED') == 'false'
    assert on_env.pop('CHAT_RECEIPT_RESERVED_SLOT_ENABLED') == 'true'
    assert off_env == on_env


def test_profile_default_and_no_ambient_opt_in(monkeypatch):
    monkeypatch.setenv('CHAT_RECEIPT_RESERVED_SLOT_ENABLED', 'true')
    assert load_profile('normal-1000-probe')['reserve_receipt_slot'] is False
    assert runtime.api_capacity_environment()['CHAT_RECEIPT_RESERVED_SLOT_ENABLED'] == 'false'
