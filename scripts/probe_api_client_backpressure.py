#!/usr/bin/env python3
"""One exact API accepted attempt under no-read/trickle; private owned fixture only.

No processes are launched or killed. RQC_API_BP_DATABASE_URL selects a migrated
loopback rqc_test_* Chat DB. The fixture owner supplies API sender instrumentation.
"""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import socket
from pathlib import Path
from urllib.parse import urlsplit

from scripts.capacity.transport_probe import Target, connect_sse, private_report, validate_target


def accepted_frame(frame, identity):
    event, parts, identifier = '', [], None
    for line in frame.decode().splitlines():
        if line.startswith('event:'):
            event = line[6:].strip()
        elif line.startswith('data:'):
            parts.append(line[5:].lstrip())
        elif line.startswith('id:'):
            identifier = line[3:].strip()
    if event != 'accepted':
        if event in {'failed', 'output_ready'}:
            raise ValueError('terminal_before_accepted')
        return False
    data = json.loads('\n'.join(parts))
    if (not isinstance(identifier, str) or not identifier.isascii() or not identifier.isdecimal()
        or not 0 < int(identifier) <= 2**63-1
        or type(data.get('attempt')) is not int or data['attempt'] < 1
        or not isinstance(data.get('generationJobId'), str)
        or not 1 <= len(data['generationJobId']) <= 128
        or type(data.get('turnNo')) is not int or data['turnNo'] < 1):
        raise ValueError('invalid_accepted_identity')
    identity.update(job_id=data['generationJobId'], attempt=data['attempt'],
                    turn_no=data['turnNo'], accepted_event_id=int(identifier))
    return True


def database_url():
    import sqlalchemy as sa
    url = os.environ['RQC_API_BP_DATABASE_URL']
    parsed = sa.engine.make_url(url)
    if (parsed.host not in {'127.0.0.1', 'localhost'}
            or not (parsed.database or '').startswith('rqc_test_')):
        raise ValueError('disposable_loopback_database_required')
    return url


def inspect_canonical(fixture, identity):
    import sqlalchemy as sa
    url = database_url()
    engine = sa.create_engine(url, pool_size=1, max_overflow=0, pool_timeout=1,
        connect_args={'connect_timeout': 2,
                      'options': '-c statement_timeout=2000 -c lock_timeout=500'})
    try:
        with engine.connect() as db:
            row = db.execute(sa.text('''
                SELECT j.job_id,j.attempts,j.turn_no,j.status,
                    j.lease_expires_at IS NULL AS lease_released,
                    r.user_id,j.client_message_id,j.committed_turn_no,
                    encode(sha256(convert_to(j.user_text,'UTF8')),'hex') AS user_sha256
                FROM runtime.generation_jobs j JOIN runtime.chapter_runs r ON r.id=j.run_id
                WHERE j.run_id=:run AND j.job_id=:job
            '''), {'run': fixture['run_id'], 'job': identity['job_id']}).mappings().one()
            exact = (row['user_id'] == fixture['owner_id']
                and row['client_message_id'] == fixture['client_message_id']
                and row['attempts'] == identity['attempt'] and row['turn_no'] == identity['turn_no']
                and row['user_sha256'] == fixture['user_sha256'])
            accepted = db.execute(sa.text('''
                SELECT event_id FROM runtime.generation_events WHERE job_id=:job
                AND event_type='accepted' AND payload->>'attempt'=:attempt ORDER BY event_id LIMIT 2
            '''), {'job': identity['job_id'], 'attempt': str(identity['attempt'])}).scalars().all()
            terminals = db.execute(sa.text('''
                SELECT event_id,event_type FROM runtime.generation_events WHERE job_id=:job
                AND event_type IN ('output_ready','failed') AND payload->>'attempt'=:attempt
                ORDER BY event_id LIMIT 2
            '''), {'job': identity['job_id'], 'attempt': str(identity['attempt'])}).all()
            dialogue = db.execute(sa.text('''
                SELECT encode(sha256(convert_to(user_message,'UTF8')),'hex') AS user_sha256,
                       encode(sha256(convert_to(character_dialogue,'UTF8')),'hex')
                       AS dialogue_sha256
                FROM runtime.dialogue_turns
                WHERE run_id=:run AND turn_no=:turn AND route='NORMAL' LIMIT 2
            '''), {'run': fixture['run_id'], 'turn': identity['turn_no']}).mappings().all()
        return {'identity_exact': exact and accepted == [identity['accepted_event_id']],
                'status': row['status'], 'lease_released': row['lease_released'],
                'committed_turn_no': row['committed_turn_no'],
                'terminals': [dict(event_id=r[0], event_type=r[1]) for r in terminals],
                'dialogue_exact': len(dialogue) == 1
                    and dialogue[0]['user_sha256'] == fixture['user_sha256']
                    and dialogue[0]['dialogue_sha256'] == fixture['dialogue_sha256']}
    finally:
        engine.dispose()


def evaluate(initial, final, sender, capacity, identity,
             before_provider=None, provider=None, chat=None):
    stream = capacity.get('stream') or {}
    return {
        'production_abort_capable': sender.get('production_abort_capable') is True
            and capacity.get('harness_response_abort_capable') is True,
        'api_bounded_send_abort': sender.get('production_abort_successes',0) > 0
            and sender.get('cancelled_sends',0) > 0
            and sender.get('max_blocked_send_wait_ms',0) >= 4900,
        'accepted_identity_exact': initial['identity_exact'] and final['identity_exact'],
        'canonical_after_accept': initial['status'] == 'GENERATING_TEXT'
            and final['status'] == 'READY',
        'exact_one_terminal': len(final['terminals']) == 1
            and final['terminals'][0]['event_type'] == 'output_ready',
        'canonical_dialogue_exact': final['dialogue_exact']
            and final['committed_turn_no'] == identity['turn_no'],
        'lease_released': final['lease_released'],
        'provider_and_chat_capacity_released': bool(
            before_provider is not None and provider is not None
            and chat is not None and provider.get('active') == 0
            and provider.get('started') == before_provider.get('started', -2) + 1
            and provider.get('completed') == before_provider.get('completed', -2) + 1
            and chat.get('active') == 0 and chat.get('waiting') == 0),
        'api_observer_released_while_client_held': sender.get('request_finished') is True
            and sender.get('active_requests') == 0
            and all(stream.get(k) == 0
                    for k in ('request_owners','preparing_requests','binding_waiters',
                              'active_streams','relay_retained_bytes')),
        'api_transport_closed_while_client_held': sender.get('transport_is_closing') is True
            and sender.get('connection_lost') is True,
        'api_tcp_write_blocked': sender.get('pause_writing', 0) > 0
            and sender.get('max_write_buffer_bytes', 0) >= sender.get('write_high_water', 16384)
            and sender.get('blocked_send_count', 0) > 0
            and sender.get('max_blocked_send_wait_ms', 0) >= 5,
    }


def classify_checks(checks):
    if not checks:
        return 'FAIL'
    if all(checks.values()):
        return 'OBSERVED'
    if (checks.get('api_tcp_write_blocked') is False
            or checks.get('api_bounded_send_abort') is False) and all(
            value for key,value in checks.items()
            if key not in {'api_tcp_write_blocked','api_bounded_send_abort'}):
        return 'NOT_EXERCISED'
    return 'FAIL'


def load_fixture(path):
    if path.stat().st_size > 32768:
        raise ValueError('fixture_too_large')
    value = json.loads(path.read_text())
    if value.get('synthetic_only') is not True:
        raise ValueError('synthetic_fixture_required')
    target = Target(**value['target'])
    validate_target(target)
    if (target.method != 'POST'
            or json.loads(target.body).get('client_message_id') != value['client_message_id']):
        raise ValueError('immutable_message_identity_required')
    message = json.loads(target.body).get('message')
    if (not isinstance(message, str)
            or hashlib.sha256(message.encode()).hexdigest() != value['user_sha256']):
        raise ValueError('immutable_message_hash_required')
    for name in ('user_sha256', 'dialogue_sha256'):
        if len(value[name]) != 64 or any(c not in '0123456789abcdef' for c in value[name]):
            raise ValueError('exact_synthetic_content_hash_required')
    for name in ('owner_id', 'run_id', 'client_message_id'):
        if not isinstance(value[name], str) or not 1 <= len(value[name]) <= 128:
            raise ValueError('bounded_identity_required')
    if (not isinstance(value['probe_id'], str) or not value['probe_id'].isalnum()
        or not 1 <= len(value['probe_id']) <= 64):
        raise ValueError('bounded_probe_id_required')
    output = value.get('synthetic_output', {})
    if (type(output.get('draft_bytes')) is not int or not 0 <= output['draft_bytes'] <= 64*1024*1024
        or type(output.get('provider_seconds')) not in (int, float)
        or not 0 < output['provider_seconds'] <= 60):
        raise ValueError('bounded_synthetic_output_parameters_required')
    if not isinstance(value['internal_token'], str) or not value['internal_token']:
        raise ValueError('internal_token_required')
    for name in ('chat_url', 'fake_url'):
        validate_target(Target(process='owned', url=value[name]))
    target.headers = {key: value for key, value in target.headers.items() if key.lower()
                                                                        != 'x-capacity-probe-id'}
    target.headers['X-Capacity-Probe-Id'] = value['probe_id']
    target.headers['X-RQC-Internal-Token'] = value['internal_token']
    return value, target


async def probe(args):
    import httpx
    fixture, target = load_fixture(args.fixture)
    database_url()
    if args.output.exists() or not args.output.parent.is_dir():
        raise ValueError("new_output_path_required")
    parsed = urlsplit(target.url)
    origin = f'{parsed.scheme}://{parsed.netloc}'
    identity, observations, checks = {}, [], {}
    deadline = asyncio.get_running_loop().time() + args.duration
    sock = None
    result = {'mode': args.mode,
              'scope': 'API-client real TCP + independent Chat PG, one synthetic attempt',
              'validated_isolation': False, 'hold_seconds': args.duration, 'trickle_bytes': 0,
              'client_receive_buffer_requested':1024,
              'total_async_deadline_seconds': args.duration,
              'inflight_db_completion_bound_seconds': 10,
              'synthetic_output_declared': {k: fixture['synthetic_output'][k]
                                            for k in ('draft_bytes','provider_seconds')},
              'probe_sha256': hashlib.sha256(Path(__file__).read_bytes()).hexdigest()}
    try:
        async with asyncio.timeout_at(deadline), httpx.AsyncClient(timeout=2, trust_env=False,
                headers={'X-RQC-Internal-Token': fixture['internal_token']}) as http:
            async def metrics(path, base=origin):
                stream_target = base.rstrip('/') + path
                async with asyncio.timeout(2), http.stream('GET', stream_target) as response:
                    response.raise_for_status()
                    body = bytearray()
                    async for chunk in response.aiter_bytes():
                        if len(body) + len(chunk) > 65536:
                            raise ValueError('oversized_metrics')
                        body.extend(chunk)
                    return json.loads(body)
            # Require the fixture's bounded sender hook before creating work.
            initial_sender = await metrics('/internal/probe-sender')
            if initial_sender.get('request_started') is not False:
                raise ValueError('unused_sender_probe_required')
            initial_capacity_snapshot = await metrics('/internal/capacity')
            if (initial_sender.get('production_abort_capable') is not True
                    or initial_capacity_snapshot.get('harness_response_abort_capable') is not True):
                raise ValueError('production_abort_protocol_required')
            initial_capacity = initial_capacity_snapshot.get('stream') or {}
            if any(initial_capacity.get(k) != 0
                   for k in ('request_owners','active_streams','relay_retained_bytes')):
                raise ValueError('isolated_idle_api_required')
            provider_roles = (await metrics('/metrics', fixture['fake_url'])).get('roles', {})
            before_provider = provider_roles.get('dialogue')
            if before_provider is None or before_provider.get('active') != 0:
                raise ValueError('isolated_idle_provider_required')
            sock, received = await connect_sse(
                target, accept_frame=lambda f: accepted_frame(f, identity), receive_buffer=1024)
            result['accepted_wire_bytes'] = received
            result['client_receive_buffer_effective'] = sock.getsockopt(
                socket.SOL_SOCKET, socket.SO_RCVBUF)
            initial = await asyncio.to_thread(inspect_canonical, fixture, identity)
            result['initial'] = initial
            final, sender, capacity = initial, {}, {}
            while asyncio.get_running_loop().time() < deadline:
                if args.mode == 'trickle':
                    try:
                        running_loop = asyncio.get_running_loop()
                        part = await asyncio.wait_for(running_loop.sock_recv(sock, 1), 0.05)
                        result['trickle_bytes'] += len(part)
                    except TimeoutError:
                        pass
                final = await asyncio.to_thread(inspect_canonical, fixture, identity)
                sender = await metrics('/internal/probe-sender')
                capacity = await metrics('/internal/capacity')
                provider_roles = (await metrics('/metrics', fixture['fake_url'])).get('roles', {})
                provider_raw = provider_roles.get('dialogue', {})
                provider = {k: provider_raw.get(k) for k in ('active', 'started', 'completed')}
                chat_operations = await metrics('/internal/operations', fixture['chat_url'])
                chat_raw = chat_operations.get('inlineAdmission', {})
                chat = {k: chat_raw.get(k) for k in ('active', 'waiting')}
                elapsed = args.duration - max(0, deadline - asyncio.get_running_loop().time())
                harness_abort = capacity.get('harness_response_abort_capable')
                observations.append({'elapsed': elapsed,
                    'canonical': final, 'sender': sender, 'stream': capacity.get('stream'),
                    'harness_response_abort_capable': harness_abort,
                    'provider': provider, 'chat_inline_admission': chat})
                checks = evaluate(initial, final, sender, capacity,
                                  identity, before_provider, provider, chat)
                if all(checks.values()):
                    break
                await asyncio.sleep(0.05 if args.mode == 'trickle' else 0.2)
            result['result'] = classify_checks(checks)
    except TimeoutError:
        expired = asyncio.get_running_loop().time() >= deadline
        result.update(result=classify_checks(checks)
                      if expired else 'FAIL', deadline_expired=expired)
        if result['result'] == 'FAIL':
            result['error_type'] = 'TimeoutError'
    except Exception as exc:
        result.update(result='FAIL', error_type=type(exc).__name__)
    finally:
        result.update(checks=checks, observations=observations)
        if observations:
            result.update(
                identity_sha256=hashlib.sha256(json.dumps(
                    identity, sort_keys=True).encode()).hexdigest(),
                client_held_through_checks=True)
        if sock is not None:
            sock.close()
        result['client_socket_closed'] = True
        private_report(args.output, result)
    return 0 if result['result'] == 'OBSERVED' else 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--fixture', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--mode', choices=['no-read','trickle'], required=True)
    parser.add_argument('--duration', type=float, default=30)
    args = parser.parse_args()
    if not 1 <= args.duration <= 60:
        parser.error('duration must be 1..60 seconds')
    return asyncio.run(probe(args))


if __name__ == '__main__':
    raise SystemExit(main())
