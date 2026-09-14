import pytest

from scripts.capacity.operational_evidence import assess_operations
from tests.capacity.test_operational_evidence import (
    api_lifecycle_health,
    evidence,
    lifecycle_stream_events,
)

HTTP = {'stream_capacity', 'lifecycle_observers'}
CONTROL = {'lifecycle_completion', 'lifecycle_execution.budget', 'rest_lanes.finalization'}


def fleet():
    data = evidence()
    del data['api']
    for role, sources in [('api-http-0', HTTP), ('api-http-1', HTTP), ('api-control', CONTROL)]:
        data[role] = {'ok': True, 'errors': [],
                      'events': [event for event in lifecycle_stream_events()
                                 if event.get('source') in sources]}
    return data


def check(data):
    return assess_operations(data, list(data), {'generation_slots': 2, 'worker_slots': 2},
        assessment_keys=[{'run_id': 'run-1', 'turn_no': 1}], require_provider_activity=True,
        api_health=api_lifecycle_health(), api_health_by_process={
            role: api_lifecycle_health() for role in ('api-http-0', 'api-http-1')})


def test_role_sources_do_not_require_control_events_from_http():
    result = check(fleet())
    assert result['errors'] == []
    assert result['ok']


@pytest.mark.parametrize('role,source', [('api-http-1', source) for source in HTTP]
                         + [('api-control', source) for source in CONTROL])
def test_missing_required_role_source_still_fails(role, source):
    data = fleet()
    data[role]['events'] = [event for event in data[role]
        ['events'] if event.get('source') != source]
    result = check(data)
    assert not result['ok']
    assert {'code': 'API_LIFECYCLE_TELEMETRY_SOURCE_MISSING',
        'source': source, 'role': role} in result['errors']


def test_missing_control_stream_is_not_hidden_by_http_sources():
    data = fleet()
    data['api-control']['events'] = None
    result = check(data)
    assert not result['ok']
    assert {'code': 'API_LIFECYCLE_TELEMETRY_INCOMPLETE', 'role': 'api-control'} in result['errors']


def test_relay_bytes_if_reported_must_be_zero():
    from scripts.capacity.fleet_load import http_health_drained
    health = api_lifecycle_health()
    health['rest_lanes'].update({name: {'active': 0, 'waiting': 0}
                                for name in ('short', 'history')})
    health['stream_capacity']['relay_retained_bytes'] = 1
    assert not http_health_drained(health)
    health['stream_capacity']['relay_retained_bytes'] = 0
    assert http_health_drained(health)


def test_role_check_preserves_assessment_inventory_counts():
    result = check(fleet())
    assert result['assessment_observed_jobs'] == 1
    assert result['assessment_expected_jobs'] == 1


def test_new_fleet_requires_actual_relay_bytes():
    from scripts.capacity.fleet_load import http_health_drained
    health = api_lifecycle_health()
    health['rest_lanes'].update({name: {'active': 0, 'waiting': 0}
                                for name in ('short', 'history')})
    assert not http_health_drained(health, require_relay_bytes=True)
    for value in (None, 1, 0.0, False, float('nan')):
        health['stream_capacity']['relay_retained_bytes'] = value
        assert not http_health_drained(health, require_relay_bytes=True)
    health['stream_capacity']['relay_retained_bytes'] = 0
    assert http_health_drained(health, require_relay_bytes=True)


def test_clip_relay_metric_uses_actual_snapshot_without_fallback():
    from types import SimpleNamespace

    from scripts.capacity.api_server import _stream_relay_snapshot
    assert _stream_relay_snapshot(SimpleNamespace()) == {}
    assert _stream_relay_snapshot(SimpleNamespace(snapshot=lambda: {})) == {}
    present = SimpleNamespace(snapshot=lambda: {'relay_retained_bytes': 17})
    assert _stream_relay_snapshot(present) == {'relay_retained_bytes': 17}
    absent = SimpleNamespace(snapshot=lambda: {'relay_retained_bytes': None})
    assert _stream_relay_snapshot(absent) == {'relay_retained_bytes': None}
