from pathlib import Path
from types import SimpleNamespace
import pytest
from scripts.capacity.fleet_load import chat_allocations, RoutedClient
from scripts.capacity.profiles import load_profile
from scripts.capacity.runtime import ProcessDescriptor


def test_chat_split_keeps_total_budgets():
    profile = load_profile('normal-1000-probe')
    rows = chat_allocations(profile, 2)
    assert [row['RQC_DB_POOL_SIZE'] for row in rows] == [4, 4]
    assert [row['RQC_INLINE_GENERATION_MAX_IN_FLIGHT'] for row in rows] == [8, 8]
    assert sum(row['RQC_PROVIDER_RPM'] for row in rows) == profile['chat_provider_rpm']
    assert all(row['RQC_DB_MAX_OVERFLOW'] == 0 for row in rows)


def test_explicit_chat_descriptors():
    ProcessDescriptor('chat-1', 'chat_server', Path('.'), Path('runtime'), 9000, 1)
    with pytest.raises(ValueError):
        ProcessDescriptor('chat-99', 'chat_server', Path('.'), Path('runtime'), 9000, 1)


def test_stable_member_route_and_unknown_identity_rejection():
    users = [SimpleNamespace(member_id=n, token=str(n)) for n in range(4)]
    client = RoutedClient(None, ['http://localhost:1', 'http://localhost:2'], users)
    assert client.url('/x', {'headers': {'Authorization': 'Bearer 3'}}) == 'http://localhost:2/x'
    with pytest.raises(ValueError):
        client.url('/x', {'headers': {}})


def test_invalid_split_rejected_without_rounding():
    profile = load_profile('normal-1000-probe')
    profile['generation_slots'] = 15
    with pytest.raises(ValueError, match='divide exactly'):
        chat_allocations(profile, 2)


def test_health_requires_every_shape_and_preserves_busy_replica():
    from scripts.capacity.fleet_load import sum_health
    assert sum_health([{'active': 0}, {'active': 1}]) == {'active': 1}
    with pytest.raises(ValueError):
        sum_health([{'active': 0}, {}])
    with pytest.raises(ValueError):
        sum_health([])


@pytest.mark.parametrize('field', ['chat_provider_rpm', 'chat_provider_tpm'])
def test_chat_quota_invalid_split(field):
    profile = load_profile('normal-1000-probe')
    profile[field] = 3
    with pytest.raises(ValueError):
        chat_allocations(profile, 2)


@pytest.mark.parametrize('field', ['api_provider_rpm', 'api_provider_tpm'])
def test_api_quota_invalid_split(field):
    from scripts.capacity.fleet_load import api_load_allocations
    profile = load_profile('normal-1000-probe')
    profile[field] = 3
    with pytest.raises(ValueError):
        api_load_allocations(profile, 2)


def test_api_fair_pair_budgets():
    from scripts.capacity.fleet_load import api_load_allocations
    profile = load_profile('normal-1000-probe')
    for replicas in (1, 2):
        rows, _ = api_load_allocations(profile, replicas)
        assert sum(row['DB_POOL_SIZE'] for row in rows) == 14
        assert sum(row['API_PROVIDER_MAX_CONCURRENT'] for row in rows[:-1]) == 4
        assert sum(row['API_PROVIDER_RPM'] for row in rows[:-1]) == profile['api_provider_rpm']
        assert rows[-1]['CALL_FINALIZATION_CONCURRENCY'] == 4


def test_control_stream_absence_is_role_specific():
    from scripts.capacity.operational_evidence import _assess_api_lifecycle_capacity
    from tests.capacity.test_operational_evidence import api_lifecycle_health, lifecycle_stream_events
    health = api_lifecycle_health()
    health['stream_capacity'] = None
    evidence = {'ok': True, 'errors': [], 'events': [
        event for event in lifecycle_stream_events() if event.get('source') != 'stream_capacity'
    ]}
    assert _assess_api_lifecycle_capacity(health, evidence, control_only=True)['ok']
    assert not _assess_api_lifecycle_capacity(health, evidence)['ok']


def test_missing_numeric_gauge_cannot_be_hidden_by_first_replica():
    from scripts.capacity.fleet_load import sum_health
    with pytest.raises(ValueError, match='missing numeric'):
        sum_health([{'active': 0}, {'active': None}])


def test_cli_preserves_offered_workload(monkeypatch, tmp_path):
    import sys
    from scripts.capacity import fleet_load, runtime
    captured = []
    monkeypatch.setattr(runtime, 'execute', lambda profile, **kwargs: captured.append(profile) or 0)
    monkeypatch.setattr(sys, 'argv', ['fleet', '--profile', 'normal-1000-probe',
                                    '--api-source', str(tmp_path), '--output', str(tmp_path / 'new')])
    with pytest.raises(SystemExit) as result:
        fleet_load.main()
    assert result.value.code == 0
    original = load_profile('normal-1000-probe')
    for field in ('users', 'active_users', 'rate', 'duration', 'workers', 'turns_per_call'):
        assert captured[0][field] == original[field]


@pytest.mark.parametrize('invalid', [float('nan'), float('inf'), '0'])
def test_nonfinite_or_wrong_type_gauge_cannot_pass(invalid):
    from scripts.capacity.fleet_load import sum_health
    with pytest.raises(ValueError):
        sum_health([{'active': 0}, {'active': invalid}])


def test_db_waiters_are_split_and_allowlisted():
    from scripts.capacity.fake_provider import CAPACITY_KEYS
    rows = chat_allocations(load_profile('normal-1000-probe'), 2)
    assert [row['RQC_INLINE_DB_MAX_WAITERS'] for row in rows] == [4, 4]
    assert 'RQC_INLINE_DB_MAX_WAITERS' in CAPACITY_KEYS


def test_control_health_requires_exact_pid_and_every_budget_zero():
    from scripts.capacity.fleet_load import control_health_drained
    import copy
    row = {'schema_version': 1, 'role': 'control', 'process_id': 42,
           'stream': None, 'provider': None, 'observers': 0,
           'control': {'active': 0, 'waiting': 0},
           'rest': {key: {'active': 0, 'waiting': 0} for key in ('short', 'history', 'finalization')}}
    assert control_health_drained(row, 42)
    assert not control_health_drained(row, 43)
    for key in ('short', 'history', 'finalization'):
        wrong = copy.deepcopy(row)
        wrong['rest'][key]['waiting'] = 1
        assert not control_health_drained(wrong, 42)
    del row['control']
    assert not control_health_drained(row, 42)


def test_nonzero_http_terminal_gauge_fails_gate():
    from scripts.capacity.operational_evidence import _assess_api_lifecycle_capacity
    from tests.capacity.test_operational_evidence import api_lifecycle_health, lifecycle_stream_events
    health = api_lifecycle_health()
    health['lifecycle_execution']['active'] = 1
    evidence = {'ok': True, 'errors': [], 'events': lifecycle_stream_events()}
    assert not _assess_api_lifecycle_capacity(health, evidence)['ok']


def test_final_health_polls_all_processes_until_drained(monkeypatch):
    import asyncio
    from scripts.capacity import fleet_load
    from tests.capacity.test_operational_evidence import api_lifecycle_health
    seen = []
    async def collect(client, urls, path, headers):
        seen.append((tuple(urls), path))
        if path.endswith('clip-metrics'):
            rows = [api_lifecycle_health() for _ in urls]
            for row in rows:
                row['rest_lanes'].update({key: {'active': 0, 'waiting': 0} for key in ('short', 'history')})
            if len(seen) == 1:
                rows[-1]['lifecycle_execution']['active'] = 1
            return rows
        return [{'inlineAdmission': {'active': 0, 'waiting': 0}} for _ in urls]
    monkeypatch.setattr(fleet_load, 'collect_health', collect)
    _, _, _, observations = asyncio.run(fleet_load.final_health(
        None, ['api0', 'api1'], ['chat0', 'chat1'], None, 'token', None, timeout=1))
    assert [row['drained'] for row in observations] == [False, True]
    assert (('api0', 'api1'), '/capacity-local/v1/clip-metrics') in seen
    assert (('chat0', 'chat1'), '/internal/operations') in seen
