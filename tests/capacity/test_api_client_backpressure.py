import asyncio
import json
from types import SimpleNamespace

from scripts.capacity.api_sender_probe import install_api_transport_probe
from scripts.probe_api_client_backpressure import accepted_frame, evaluate


def test_only_exact_accepted_frame_selects_identity():
    identity = {}
    assert not accepted_frame(b': keepalive\n\n', identity)
    assert accepted_frame(
        b'id: 7\nevent: accepted\n'
        b'data: {"generationJobId":"job","attempt":2,"turnNo":1}\n\n', identity)
    assert identity == dict(job_id='job', attempt=2, turn_no=1, accepted_event_id=7)


def test_canonical_success_without_sender_block_does_not_pass_backpressure():
    identity = {'turn_no': 1}
    initial = {'identity_exact': True, 'status': 'GENERATING_TEXT'}
    final = dict(identity_exact=True, status='READY', terminals=[{'event_type':'output_ready'}],
                 dialogue_exact=True, committed_turn_no=1, lease_released=True)
    sender = dict(production_abort_capable=True, request_finished=True, active_requests=0,
                  pause_writing=0, transport_is_closing=True, connection_lost=True,
                  max_write_buffer_bytes=0, max_send_wait_ms=0)
    capacity = {'harness_response_abort_capable':True,
                'stream': dict.fromkeys(('request_owners','preparing_requests','binding_waiters',
                                         'active_streams','relay_retained_bytes'), 0)}
    checks = evaluate(initial, final, sender, capacity, identity,
                      {'started':0,'completed':0}, {'started':1,'completed':1,'active':0},
                      {'active':0,'waiting':0})
    assert not checks.pop('api_tcp_write_blocked')
    assert not checks.pop('api_bounded_send_abort')
    assert all(checks.values())
    final['dialogue_exact'] = False
    assert not evaluate(initial, final, sender, capacity, identity)['canonical_dialogue_exact']


def test_sender_hook_measures_real_send_lifetime_and_authenticates_snapshot():
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    app = FastAPI()
    @app.get('/stream')
    async def stream():
        return {'synthetic': True}
    wrapped, protocol = install_api_transport_probe(app, probe_id='one', token='secret')
    with TestClient(app) as client:
        assert client.get('/internal/probe-sender').status_code == 401
        snapshot = client.get('/internal/probe-sender',
                              headers={'X-RQC-Internal-Token':'secret'}).json()
        assert snapshot['request_started'] is False
    async def scenario():
        messages = []
        async def send(message):
            messages.append(message)
            await asyncio.sleep(0.006)
        async def receive():
            return {'type':'http.request','body':b''}
        scope = dict(type='http', asgi={'version':'3.0'}, method='GET', path='/stream',
                     raw_path=b'/stream', query_string=b'',
                     headers=[(b'x-capacity-probe-id',b'one'),(b'x-rqc-internal-token',b'secret')],
                     scheme='http', server=('localhost',80), client=('localhost',1),
                     http_version='1.1')
        await wrapped(scope, receive, send)
        await wrapped(scope, receive, send)
        assert [m['status'] for m in messages if m['type']=='http.response.start'] == [200,409]
    asyncio.run(scenario())
    with TestClient(app) as client:
        snapshot = client.get('/internal/probe-sender',
                              headers={'X-RQC-Internal-Token':'secret'}).json()
    assert snapshot['request_finished'] and snapshot['active_requests'] == 0
    assert snapshot['max_send_wait_ms'] >= 5
    assert snapshot['write_high_water'] == 1024
    assert snapshot['write_low_water'] == 256
    assert snapshot['pause_writing'] == 0  # mocked send delay alone is not TCP evidence


def test_accepted_handoff_does_not_prefetch_later_frame_from_same_chunk():
    from scripts.capacity.transport_probe import Target, connect_sse
    async def scenario():
        suffix = b'event: draft_delta\ndata: later\n\n'
        frame = (b'id: 7\nevent: accepted\n'
                 b'data: {"generationJobId":"job","attempt":2,"turnNo":1}\n\n')
        payload = b': heartbeat\n\n' + frame + suffix
        async def serve(reader, writer):
            try:
                await reader.readuntil(b'\r\n\r\n')
                writer.write(b'HTTP/1.1 200 OK\r\n'
                             b'Content-Type: text/event-stream\r\n'
                             b'Transfer-Encoding: chunked\r\n\r\n'
                             + f'{len(payload):x}\r\n'.encode() + payload + b'\r\n0\r\n\r\n')
                await writer.drain()
            finally:
                writer.close()
                await writer.wait_closed()
        server = await asyncio.start_server(serve, '127.0.0.1', 0)
        identity = {}
        async with server:
            target = Target(
                process='one', url=f'http://127.0.0.1:{server.sockets[0].getsockname()[1]}/')
            sock, count = await connect_sse(
                target, accept_frame=lambda f: accepted_frame(f, identity))
            try:
                remaining = await asyncio.get_running_loop().sock_recv(sock, 4096)
                assert remaining.startswith(suffix)
                assert identity['accepted_event_id'] == 7
            finally:
                sock.close()
    asyncio.run(scenario())


def test_unrelated_send_delay_and_transport_pause_cannot_combine_into_block_proof():
    sender = dict(pause_writing=1, max_write_buffer_bytes=20000, max_send_wait_ms=100,
                  blocked_send_count=0, max_blocked_send_wait_ms=0)
    initial = dict(identity_exact=True, status='GENERATING_TEXT')
    final = dict(identity_exact=True, status='READY', terminals=[], dialogue_exact=True,
                 committed_turn_no=1, lease_released=True)
    assert not evaluate(initial, final, sender, {}, {'turn_no':1})['api_tcp_write_blocked']


def test_send_entered_on_paused_flow_is_counted_separately():
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    app = FastAPI()
    @app.get('/stream')
    async def stream():
        return {'synthetic': True}
    wrapped, _ = install_api_transport_probe(app, probe_id='one', token='secret')
    async def scenario():
        async def send(message):
            await asyncio.sleep(0.006)
        async def receive():
            return {'type':'http.request', 'body':b''}
        scope = dict(type='http', asgi={'version':'3.0'}, method='GET', path='/stream',
                     raw_path=b'/stream', query_string=b'',
                     headers=[(b'x-capacity-probe-id',b'one'),(b'x-rqc-internal-token',b'secret')],
                     scheme='http', server=('localhost',80), client=('localhost',1),
                     http_version='1.1',
                     _capacity_probe_flow=SimpleNamespace(write_paused=True))
        await wrapped(scope, receive, send)
    asyncio.run(scenario())
    with TestClient(app) as client:
        data = client.get('/internal/probe-sender',
                          headers={'X-RQC-Internal-Token':'secret'}).json()
    assert data['blocked_send_count'] == 2
    assert data['max_blocked_send_wait_ms'] >= 5
    assert data['pause_writing'] == 0  # unit flow injection is still not real TCP proof


def test_finished_asgi_request_does_not_prove_transport_closed():
    initial = dict(identity_exact=True, status='GENERATING_TEXT')
    final = dict(identity_exact=True, status='READY', terminals=[], dialogue_exact=True,
                 committed_turn_no=1, lease_released=True)
    assert not evaluate(initial, final, {'request_finished':True}, {}, {'turn_no':1})[
        'api_transport_closed_while_client_held']


def test_total_deadline_cancels_preaccepted_connect_and_writes_failure(monkeypatch, tmp_path):
    from contextlib import asynccontextmanager

    import httpx

    from scripts import probe_api_client_backpressure as probe_module
    fixture = dict(internal_token='secret', fake_url='http://127.0.0.1:1',
                   synthetic_output={'draft_bytes':10000,'provider_seconds':1})
    monkeypatch.setattr(probe_module, 'load_fixture', lambda _: (
        fixture, SimpleNamespace(url='http://127.0.0.1:1/')))
    monkeypatch.setattr(probe_module, 'database_url', lambda: 'unused')
    cancelled = []
    async def blocked_connect(*args, **kwargs):
        try:
            await asyncio.sleep(10)
        finally:
            cancelled.append(True)
    monkeypatch.setattr(probe_module, 'connect_sse', blocked_connect)
    class FakeClient:
        def __init__(self, **kwargs): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *args): pass
        @asynccontextmanager
        async def stream(self, method, url):
            if url.endswith('/internal/probe-sender'):
                payload = {'request_started':False,'production_abort_capable':True}
            elif url.endswith('/internal/capacity'):
                payload = {'harness_response_abort_capable':True, 'stream':dict(
                    request_owners=0, active_streams=0, relay_retained_bytes=0)}
            else:
                payload = {'roles':{'dialogue':{'active':0,'started':0,'completed':0}}}
            class Response:
                def raise_for_status(self): pass
                async def aiter_bytes(self): yield json.dumps(payload).encode()
            yield Response()
    monkeypatch.setattr(httpx, 'AsyncClient', FakeClient)
    output = tmp_path/'report.json'
    status = asyncio.run(probe_module.probe(
        SimpleNamespace(fixture=tmp_path/'unused', output=output,
                        mode='no-read', duration=0.03)))
    assert status == 1 and cancelled == [True]
    report = json.loads(output.read_text())
    assert report['error_type'] == 'TimeoutError'
    assert report['client_socket_closed'] is True


def test_deadline_preserves_completed_no_block_observation(monkeypatch, tmp_path):
    from contextlib import asynccontextmanager

    import httpx

    from scripts import probe_api_client_backpressure as module
    fixture = dict(internal_token='secret', fake_url='http://127.0.0.1:1', chat_url='http://127.0.0.1:2',
                   synthetic_output={'draft_bytes':1,'provider_seconds':0.01})
    monkeypatch.setattr(module, 'load_fixture', lambda _: (
        fixture, SimpleNamespace(url='http://127.0.0.1:1/')))
    monkeypatch.setattr(module, 'database_url', lambda: 'unused')
    closed = []
    async def connect(*args, accept_frame, receive_buffer):
        assert receive_buffer == 1024
        accept_frame(
            b'id: 7\nevent: accepted\ndata: {"generationJobId":"job","attempt":2,"turnNo":1}\n\n')
        return SimpleNamespace(close=lambda: closed.append(True), getsockopt=lambda *args:1024), 100
    monkeypatch.setattr(module, 'connect_sse', connect)
    inspections = []
    def inspect(*args):
        inspections.append(True)
        return dict(identity_exact=True,
                    status='GENERATING_TEXT' if len(inspections)==1 else 'READY',
                    terminals=[{'event_type':'output_ready'}], dialogue_exact=True,
                    committed_turn_no=1, lease_released=True)
    monkeypatch.setattr(module, 'inspect_canonical', inspect)
    class FakeClient:
        def __init__(self, **kwargs): self.sender_reads = self.provider_reads = 0
        async def __aenter__(self): return self
        async def __aexit__(self, *args): pass
        @asynccontextmanager
        async def stream(self, method, url):
            if url.endswith('/internal/probe-sender'):
                self.sender_reads += 1
                payload = dict(production_abort_capable=True,
                               request_started=self.sender_reads>1,
                               request_finished=True, active_requests=0,
                               transport_is_closing=True, connection_lost=True)
            elif url.endswith('/internal/capacity'):
                payload = {'harness_response_abort_capable':True,
                           'stream':dict.fromkeys(
                               ('request_owners','preparing_requests','binding_waiters',
                                'active_streams','relay_retained_bytes'),0)}
            elif url.endswith('/internal/operations'):
                payload = {'inlineAdmission':{'active':0,'waiting':0}}
            else:
                self.provider_reads += 1
                n = int(self.provider_reads>1)
                payload = {'roles':{'dialogue':{'active':0,'started':n,'completed':n}}}
            class Response:
                def raise_for_status(self): pass
                async def aiter_bytes(self): yield json.dumps(payload).encode()
            yield Response()
    monkeypatch.setattr(httpx, 'AsyncClient', FakeClient)
    output = tmp_path/'report.json'
    assert asyncio.run(module.probe(SimpleNamespace(fixture=tmp_path/'unused', output=output,
                                                    mode='no-read', duration=0.05))) == 1
    result = json.loads(output.read_text())
    assert result['result'] == 'NOT_EXERCISED'
    assert result['observations'] and result['checks']['canonical_dialogue_exact']
    assert result['checks']['api_tcp_write_blocked'] is False
    assert closed == [True] and result['client_held_through_checks']


def test_unfinished_or_empty_checks_fail_at_deadline():
    from scripts.probe_api_client_backpressure import classify_checks
    assert classify_checks({}) == 'FAIL'
    assert classify_checks({'api_tcp_write_blocked':False,
                           'canonical_dialogue_exact':False}) == 'FAIL'


def test_padding_only_at_complete_boundaries_and_exact_total_cap():
    from scripts.capacity.api_sender_probe import comment_padding
    frame = b'id: 1\nevent: accepted\ndata: {"ok":true}\n\n'
    padded = comment_padding(frame, 4096, 4096)
    assert padded[:len(frame)] == frame and len(padded)-len(frame) == 4096
    assert all(line.startswith(b':') or not line for line in padded[len(frame):].splitlines())
    assert comment_padding(frame[:-1], 4096, 4096) == frame[:-1]
    assert comment_padding(b'data: \xe3\x81', 4096, 4096) == b'data: \xe3\x81'
    assert comment_padding(frame, 4096, 4095) == frame
    assert comment_padding(b'', 4096, 4096) == b''


def test_authenticated_padding_preserves_business_frames_and_tracks_retention():
    from fastapi import FastAPI
    from fastapi.responses import StreamingResponse
    from fastapi.testclient import TestClient
    app = FastAPI()
    chunks = [b'id: 1\nevent: accepted\ndata: {"ok":', b'true}\n\n', b': heartbeat\n\n']
    @app.get('/stream')
    async def stream():
        async def body():
            for part in chunks:
                yield part
        return StreamingResponse(body(), media_type='text/event-stream')
    wrapped, _ = install_api_transport_probe(app, probe_id='one', token='secret')
    with TestClient(wrapped) as client:
        unauthorized = client.get('/stream', headers={'X-Capacity-Probe-Id':'one'})
        assert unauthorized.content == b''.join(chunks)
        response = client.get(
            '/stream', headers={'X-Capacity-Probe-Id':'one','X-RQC-Internal-Token':'secret'})
        actual = [line for line in response.content.splitlines()
                  if line and not line.startswith(b':')]
        expected = [line for line in b''.join(
            chunks).splitlines() if line and not line.startswith(b':')]
        assert actual == expected
        metrics = client.get('/internal/probe-sender',
                             headers={'X-RQC-Internal-Token':'secret'}).json()
        assert metrics['padding_added_bytes'] == 8192 and metrics['padding_body_count'] == 2
        assert metrics['padding_skipped_bodies'] == 1
        assert metrics['padding_retained_bytes'] == 0
        assert 4096 < metrics['padding_retained_peak_bytes'] <= 262144+4096
        assert metrics['padding_total_cap'] == 4*1024*1024
    from scripts.capacity.api_sender_probe import comment_padding
    remaining = 4*1024*1024
    for _ in range(1025):
        body = b'data: x\n\n'
        remaining -= len(comment_padding(body,4096,remaining))-len(body)
    assert remaining == 0


def test_closing_snapshot_is_live_before_connection_lost(monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from uvicorn.protocols.http.h11_impl import H11Protocol
    app = FastAPI()
    _, protocol_type = install_api_transport_probe(app, probe_id='one', token='secret')
    monkeypatch.setattr(H11Protocol, 'handle_events', lambda self: None)
    protocol = object.__new__(protocol_type)
    protocol.scope = {'type':'http', 'headers':[
        (b'x-capacity-probe-id', b'one'), (b'x-rqc-internal-token', b'secret')]}
    protocol.transport = SimpleNamespace(is_closing=lambda: True)
    protocol.handle_events()
    with TestClient(app) as client:
        metrics = client.get('/internal/probe-sender',
                             headers={'X-RQC-Internal-Token':'secret'}).json()
    assert metrics['transport_is_closing'] is True
    assert metrics['connection_lost'] is False


def test_probe_inherits_product_protocol_and_only_observes_delegate(monkeypatch):
    import sys
    from types import ModuleType

    from fastapi import FastAPI, Request
    from fastapi.testclient import TestClient
    from uvicorn.protocols.http.h11_impl import H11Protocol
    module = ModuleType('app.server_protocol')
    class ProductProtocol(H11Protocol):
        pass
    module.BoundedH11Protocol = ProductProtocol
    package = ModuleType('app')
    package.__path__ = []
    monkeypatch.setitem(sys.modules, 'app', package)
    monkeypatch.setitem(sys.modules, 'app.server_protocol', module)
    app = FastAPI()
    called = []
    @app.get('/call')
    async def call(request: Request):
        assert request.scope['extensions']['rqc.response_abort']['abort']() is True
        return {'ok':True}
    # FastAPI resolves postponed annotations from module globals.
    call.__annotations__['request'] = Request
    wrapped, protocol = install_api_transport_probe(app, probe_id='one', token='secret')
    assert issubclass(protocol, ProductProtocol)
    extension = {'version':1,'abort':lambda: called.append(True) or True}
    async def scenario():
        scope = dict(type='http', asgi={'version':'3.0'}, method='GET', path='/call',
                     raw_path=b'/call', query_string=b'',
                     headers=[(b'x-capacity-probe-id',b'one'),(b'x-rqc-internal-token',b'secret')],
                     scheme='http', server=('localhost',80), client=('localhost',1),
                     http_version='1.1',
                     extensions={'rqc.response_abort':extension})
        async def send(message): pass
        async def receive(): return {'type':'http.request','body':b''}
        await wrapped(scope,receive,send)
        assert scope['extensions']['rqc.response_abort'] is extension
    asyncio.run(scenario())
    assert called == [True]
    with TestClient(app) as client:
        data = client.get('/internal/probe-sender',headers={'X-RQC-Internal-Token':'secret'}).json()
    assert data['production_abort_capable'] is True
    assert data['production_abort_calls'] == data['production_abort_successes'] == 1
