"""One accepted attempt replays through a different API/Chat process pair."""
from __future__ import annotations

import asyncio
import hashlib
import json
from types import SimpleNamespace


def assert_active_boundary(status, chat_health):
    if status != 'GENERATING_TEXT' or len(chat_health) != 2:
        raise RuntimeError('NOT_EXERCISED')
    if [row.get('inlineAdmission', {}).get('active') for row in chat_health] != [0, 1]:
        raise RuntimeError('NOT_EXERCISED')


def job_status(path, identity):
    from scripts.capacity.audit import _connection, _rows
    with _connection(path, 'chat') as conn:
        rows = _rows(conn, 'SELECT status,attempts FROM runtime.generation_jobs WHERE job_id=%s',
                     (identity['job_id'],))
    if len(rows) != 1 or rows[0]['attempts'] != identity['attempt']:
        raise ValueError('attempt changed')
    return rows[0]['status']


def canonical_hash(path, identity, text):
    from scripts.capacity.audit import _connection, _rows
    with _connection(path, 'chat') as conn:
        rows = _rows(conn, 'SELECT user_message,character_dialogue FROM runtime.dialogue_turns '
                     "WHERE run_id=%s AND turn_no=%s AND route='NORMAL'",
                     (identity['run_id'], identity['turn_no']))
    if len(rows) != 1 or rows[0]['user_message'] != text or not rows[0]['character_dialogue']:
        raise ValueError('one exact canonical dialogue required')
    payload = json.dumps(rows[0], ensure_ascii=False, sort_keys=True).encode()
    return hashlib.sha256(payload).hexdigest()


def assert_topology(config, descriptors, processes):
    from urllib.parse import urlsplit
    mapping = config['API_CHAT_MAPPING']
    for index in (0, 1):
        if mapping[f'api-http-{index}'] != config['CHAT_URLS'][index]:
            raise ValueError('API to Chat mapping differs')
        child = json.loads(descriptors[f'api-http-{index}'].runtime_path.read_text())
        if (child['CHAT_URL'] != config['CHAT_URLS'][index]
            or urlsplit(child['CHAT_URL']).port != descriptors[f'chat-{index}'].port):
            raise ValueError('actual Chat listener mapping differs')
    if (len(set(config['CHAT_URLS'])) != 2 or
        processes['chat-0'].pid == processes['chat-1'].pid or
        descriptors['chat-0'].port == descriptors['chat-1'].port):
        raise ValueError('distinct Chat listeners/processes required')


async def replay_case(*, config, output, processes, inventory, descriptors, launch):
    import httpx

    from scripts.capacity.audit import audit_expected, audit_history_responses, audit_run_inventory
    from scripts.capacity.driver import Driver, User, capture_audit, persist_observations
    from scripts.capacity.final_history import wait_for_final_history_boundary
    from scripts.capacity.fleet_load import collect_health, final_health
    from scripts.capacity.measure import Measurements
    from scripts.capacity.replica_fixture import (
        FrameObservedClient,
        ReplayClient,
        assert_replay_identity,
        assert_terminal_source,
        durable_identity,
    )
    path = output / 'runtime.json'
    seed = json.loads((output / 'seed.json').read_text())
    row = seed['members'][0]
    user = User(int(row.get('member_id', row.get('id'))),
                row.get('token', row.get('access_token')), int(seed['character_id']))
    m = Measurements(output / 'wire')
    clients = [httpx.AsyncClient(base_url=url, timeout=15, trust_env=False)
               for url in config['API_URLS']]
    driver = Driver(clients[1], m, SimpleNamespace(stream_deadline=15))
    report = {'passed': False,
              'scope': 'cross-replica durable replay; not live draft fanout or capacity',
              'deadline_seconds': 90, 'provider_delay_seconds': 3, 'errors': []}
    original = None
    headers = {'X-RQC-Internal-Token': config['INTERNAL_TOKEN']}
    body = {'message': 'Cross replica synthetic hello.',
        'client_message_id': f'cross-chat-{user.member_id}'}
    try:
        async with asyncio.timeout(90):
            assert_topology(config, descriptors, processes)
            report['routing'] = {role: {'pid': processes[role].pid, 'port': descriptors[role].port}
                                 for role in ('api-http-0', 'api-http-1', 'chat-0', 'chat-1')}
            for index in (0, 1):
                response = await clients[index].get('/internal/capacity', headers=headers)
                response.raise_for_status()
                if response.json()['process_id'] != processes[f'api-http-{index}'].pid:
                    raise ValueError('actual API PID differs')
            if not await driver.begin(user):
                raise RuntimeError('initialization failed')
            response = await clients[0].post(config['FAKE_URL'] + '/control', headers=headers,
                                            json={'role': 'dialogue', 'delay_seconds': 3})
            response.raise_for_status()
            before = (await clients[0].get(config['FAKE_URL'] + '/metrics', headers=headers)).json()
            async def accepted_hook(frame, turn_id, accepted):
                nonlocal original
                original = await asyncio.to_thread(
                    durable_identity, path, turn_id, user, body['client_message_id'])
                assert_replay_identity(original, original, frame['data'], turn_id)
                original['accepted_event_id'] = frame['id']
            driver.client = FrameObservedClient(clients[1], 'accepted', accepted_hook)
            first = await driver.stream(
                user, f'/api/v1/conversations/{user.character_id}/messages:stream', body,
                'message', body['client_message_id'], disconnect_after='accepted')
            if original is None or first[0] or first[2].get('code') != 'INTENTIONAL_DISCONNECT':
                raise RuntimeError('accepted disconnect not exercised')
            health = await collect_health(clients[0], config['CHAT_URLS'],
                                          '/internal/operations', headers)
            status = await asyncio.to_thread(job_status, path, original)
            assert_active_boundary(status, health)
            report['before_get'] = {'job_status': status, 'chat_health': health}
            driver.client = ReplayClient(
                clients[0], user, original['api_turn_id'], original['accepted_event_id'])
            replay = await driver.stream(
                user, '/unused-no-post-fallback', body, 'message_reconnect',
                body['client_message_id'])
            if not replay[0]:
                raise RuntimeError('GET replay failed')
            terminal = next(frame for frame in replay[1] if frame['event'] == 'output_ready')
            current = await asyncio.to_thread(
                durable_identity, path, original['api_turn_id'], user, body['client_message_id'])
            assert_replay_identity(
                original, current, terminal['data'], replay[2].get('api_turn_id'))
            await asyncio.to_thread(assert_terminal_source, path, original, terminal)
            digest = await asyncio.to_thread(canonical_hash, path, original, body['message'])
            after = (await clients[0].get(config['FAKE_URL'] + '/metrics', headers=headers)).json()
            before_dialogue = before['roles']['dialogue']
            after_dialogue = after['roles']['dialogue']
            delta = after_dialogue['started'] - before_dialogue['started']
            if (delta != 1 or after_dialogue['active'] != 0
                    or after_dialogue['completed'] - before_dialogue['completed'] != 1):
                raise ValueError('duplicate provider call')
            report.update(original=original, current=current,
                          terminal_event_id=terminal['id'], canonical_sha256=digest,
                          provider_call_delta=delta)
            driver.client = clients[0]
            if not await driver.end(user):
                raise RuntimeError('end failed')
            boundary = await wait_for_final_history_boundary(
                clients[0], config, path, timeout_seconds=15)
            if not boundary['ok']:
                raise RuntimeError('history boundary failed')
            driver.final_history_boundary = boundary
            history_path = f'/api/v1/conversations/{user.character_id}/messages?limit=50'
            ok, _ = await driver.json_request(user, 'GET', history_path, 'final_history')
            if not ok:
                raise RuntimeError('history failed')
            http, chat, control, drain = await final_health(
                clients[0], config['API_URLS'], config['CHAT_URLS'],
                config['CONTROL_URL'], config['INTERNAL_TOKEN'], processes['api-control'].pid,
                require_relay_bytes=True)
            report['final_health'] = dict(http=http, chat=chat, control=control, observations=drain)
            if not drain[-1]['drained']:
                raise RuntimeError('resources not drained')
            # Interrupted wire evidence is retained; canonical audit uses the successful GET.
            committed = [row for row in m.expected if row['status'] == 'committed']
            report['audits'] = {
                'canonical': await capture_audit(audit_expected, committed, path,
                                                 require_drained=True),
                'history': await capture_audit(audit_history_responses, driver.histories, path),
                'inventory': await capture_audit(audit_run_inventory, driver.calls, path)}
            if len(committed) != 2 or not all(row.get('ok') for row in report['audits'].values()):
                raise RuntimeError('canonical audit failed')
            report['passed'] = True
    except Exception as exc:
        report['errors'].append(
            {'type': type(exc).__name__, 'not_exercised': str(exc) == 'NOT_EXERCISED'})
    finally:
        await asyncio.gather(*(client.aclose() for client in clients))
        persist_observations(output / 'wire', m, driver)
        m.close()
        (output / 'cross-chat-replay-report.json').write_text(
            json.dumps(report, indent=2, default=str))
    return 0 if report['passed'] else 1


def main():
    import argparse
    from pathlib import Path

    from scripts.capacity.profiles import load_profile
    from scripts.capacity.runtime import execute
    parser = argparse.ArgumentParser()
    parser.add_argument('--api-source', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    profile = load_profile('normal-1000-probe')
    profile.update(name='cross-chat-replay', users=1, active_users=1, duration=1, rate=.1,
                   api_http_replicas=2, chat_replicas=2, require_relay_bytes=True,
                   execution_state=True, process_owned_generation=True, run_events=True,
                   session_heads=True, bound_run_admission=True, event_driven_recovery=True)
    raise SystemExit(execute(profile, api_source=args.api_source, output=args.output,
                            case_runner=lambda **kwargs: asyncio.run(replay_case(**kwargs))))


if __name__ == '__main__':
    main()
