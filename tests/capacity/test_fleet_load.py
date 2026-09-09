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
