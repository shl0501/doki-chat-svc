import json
from types import SimpleNamespace

import pytest

from scripts.capacity.cross_chat_replay_fixture import assert_active_boundary, assert_topology


def test_active_boundary_requires_origin_only_counted_owner():
    good = [{'inlineAdmission': {'active': 0}}, {'inlineAdmission': {'active': 1}}]
    assert_active_boundary('GENERATING_TEXT', good)
    for state, health in [('READY', good), ('FAILED', good), ('GENERATING_TEXT', good[:1]),
                          ('GENERATING_TEXT', [{'inlineAdmission': {'active': 1}}]*2),
                          ('GENERATING_TEXT', [{}, {}])]:
        with pytest.raises(RuntimeError, match='NOT_EXERCISED'):
            assert_active_boundary(state, health)


def test_config_and_actual_listener_identity_must_differ(tmp_path):
    urls = ['http://127.0.0.1:8001', 'http://127.0.0.1:8002']
    config = {'CHAT_URLS': urls, 'API_CHAT_MAPPING': {f'api-http-{i}': urls[i] for i in (0, 1)}}
    descriptors = {}
    processes = {}
    for i in (0, 1):
        path = tmp_path/f'api{i}.json'
        path.write_text(json.dumps({'CHAT_URL': urls[i]}))
        descriptors[f'api-http-{i}'] = SimpleNamespace(runtime_path=path)
        descriptors[f'chat-{i}'] = SimpleNamespace(port=8001+i)
        processes[f'chat-{i}'] = SimpleNamespace(pid=100+i)
    assert_topology(config, descriptors, processes)
    processes['chat-1'].pid = 100
    with pytest.raises(ValueError, match='distinct'):
        assert_topology(config, descriptors, processes)


def test_get_replay_client_forbids_missing_original_turn():
    from scripts.capacity.replica_fixture import ReplayClient
    with pytest.raises(ValueError, match='POST fallback forbidden'):
        ReplayClient(None, SimpleNamespace(character_id=1), None,
                     None).stream('POST', '/unused', headers={})
